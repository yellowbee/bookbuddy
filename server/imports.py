"""Adding a book from the Library. Reading a file and embedding its passages take minutes, so they
run outside the job slot, and the app stays usable; only the final save takes the slot, waiting if
it's busy. One import at a time."""
import threading

import book_buddy as bb
from .events import bus
from .jobs import Refused, here, publish_place, runner


class Cancelled(Exception):
    pass


class Importer:
    def __init__(self):
        self.lock = threading.Lock()
        self.current = None   # the import under way: title, file, step, done, total

    def data(self):
        c = self.current
        return c and {k: c[k] for k in ("title", "file", "step", "done", "total")}

    def publish(self):
        bus.publish("import", importing=self.data())

    def start(self, title, author, file, start_now):
        with self.lock:
            if self.current:
                raise Refused("busy", f"“{self.current['title']}” is still being imported. Wait for it, "
                                      "or cancel it first.")
            self.current = {"title": title, "author": author, "file": file, "start": start_now,
                            "step": "reading", "done": 0, "total": 0, "cancel": threading.Event()}
        self.publish()
        threading.Thread(target=self._run, args=(self.current,), daemon=True).start()

    def cancel(self):
        c = self.current
        if c:
            c["cancel"].set()
        return bool(c)

    def _progress(self, c, done, total):
        if c["cancel"].is_set():
            raise Cancelled
        c.update(step="indexing", done=done, total=total)
        self.publish()

    def _run(self, c):
        try:
            prepared = bb.prepare_import(c["file"], progress=lambda d, t: self._progress(c, d, t))
            if c["cancel"].is_set():
                raise Cancelled
            c["step"] = "saving"
            self.publish()
            while True:   # wait for the slot (a reply may be under way)
                try:
                    runner.start("import", lambda job: self._save(c, prepared, job))
                    return   # the save job ends the import
                except Refused as e:
                    if e.code != "busy":
                        raise
                if c["cancel"].wait(0.5):
                    raise Cancelled
        except Cancelled:
            self._end(c, f"Stopped importing “{c['title']}”. Nothing was added.", "status")
        except Exception as e:
            self._end(c, f"Couldn't import “{c['title']}”: {e}", "error")

    def _save(self, c, prepared, job):
        text, kind = None, "error"
        try:
            before = here()
            bid = bb.add_prepared_book(c["title"], c["author"], prepared, c["start"])
            if here() != before:
                job.moved()
                publish_place()
            passages, sections = (bb.q(f"SELECT COUNT(*) FROM {t} WHERE book_id=?", (bid,))[0][0]
                                  for t in ("passages", "sections"))
            text, kind = (f"Added “{c['title']}”: {passages} passages in {sections} sections. "
                          f"{bb.NAME} is studying it in the background."), "status"
        except Exception as e:   # (reported here, not as the job's error too)
            text = f"Couldn't import “{c['title']}”: {e}"
        finally:
            self._end(c, text, kind)

    def _end(self, c, text, kind):
        with self.lock:
            if self.current is c:
                self.current = None
        self.publish()
        if text:
            bus.publish("notice", text=text, kind=kind)
        bus.publish("changed")


importer = Importer()
