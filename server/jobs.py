"""The one job slot. The engine's state assumes one action at a time, and files a reply under the
passage that's current when it ends, so replies, moves and book switches never overlap."""
import itertools
import re
import threading
import time

import httpx

import book_buddy as bb
from .events import bus


class Refused(Exception):
    """The action can't be done now. code: busy or moved."""

    def __init__(self, code, text):
        super().__init__(text)
        self.code = code


def here():
    """(current book, current passage or None), with 1-based passages."""
    bid = bb.current_book_id()
    if bid is None or not bb.q("SELECT 1 FROM books WHERE id=?", (bid,)):
        return None, None
    idx = bb.current_passage(bid)
    return bid, None if idx is None else idx + 1


def publish_place(shown=()):
    bid, passage = here()
    bus.publish("place", book_id=bid, passage=passage, shown=list(shown))


class Job:
    def __init__(self, number, kind, user_text=None):
        self.id, self.kind, self.user_text = number, kind, user_text
        self.token = bb.CancelToken()
        self.book_id, self.passage = here()       # where the reply will be filed
        self.from_book, self.from_passage = self.book_id, self.passage   # where the user's message is
        self.last_message = bb.q("SELECT coalesce(MAX(id), 0) FROM messages")[0][0]
        self.phase, self.what = "working", ""     # working | studying | replying
        self.text, self.phase_started = "", time.time()
        self.typed = False                        # the user typed while it was studying

    def set_phase(self, phase, what=""):
        self.phase, self.what, self.phase_started = phase, what, time.time()
        self.publish()

    def moved(self):
        """The user's place changed: the reply will be filed there. So will the user's message,
        unless it's already saved."""
        self.book_id, self.passage = here()
        if self.phase != "replying":
            self.from_book, self.from_passage = self.book_id, self.passage
        self.publish()

    def publish(self):
        bus.publish("job", job=self.data())

    def data(self):
        return {"id": self.id, "kind": self.kind, "phase": self.phase, "what": self.what,
                "book_id": self.book_id, "passage": self.passage, "from_book": self.from_book,
                "from_passage": self.from_passage, "user_text": self.user_text, "text": self.text,
                "last_message": self.last_message, "seconds": time.time() - self.phase_started}


class Runner:
    def __init__(self):
        self.lock = threading.Lock()
        self.current = None
        self.ollama_ok = True
        self.told_studying = False   # what the browser was last told
        self.told_about = None       # and what that studying is for (see bb.study_about)
        self._ids = itertools.count(1)

    def start(self, kind, fn, place=None, user_text=None, shown=None):
        """Run fn(job) in the slot, in its own thread. place: the (book, passage) the browser showed.
        user_text: what the user wrote; shown: how it appears, if that differs."""
        with self.lock:
            if self.current:
                raise Refused("busy", "Page is busy. Wait until that's done, or stop it first.")
            if place is not None and place != here():
                raise Refused("moved", "Your place has changed since. Nothing was done; please try again.")
            job = self.current = Job(next(self._ids), kind, shown or user_text)
        bb.touch()
        job.publish()
        threading.Thread(target=self._run, args=(job, fn, user_text), daemon=True).start()
        return job

    def _run(self, job, fn, user_text):
        state, error, restore = "done", None, None
        try:
            with bb.cancellable(job.token):
                fn(job)
            if job.phase == "replying":
                self.set_ollama(True)
        except bb.Stopped as e:
            restore = None if e.partial else user_text   # nothing had appeared: the message comes back
        except Exception as e:
            state, error = "failed", self._explain(e)
            if job.phase == "replying" and not job.text:   # as if it hadn't been sent, so it can be again
                bb.q("DELETE FROM messages WHERE id>? AND role='user'", (job.last_message,))
                restore = user_text
        if job.token.stopped:   # (also when it was cancelled while studying)
            state, error = "stopped", None
        with self.lock:
            self.current = None
        bus.publish("job_end", id=job.id, kind=job.kind, state=state, error=error, restore=restore,
                    replied=bool(job.text), book_id=job.book_id, passage=job.passage)
        bus.publish("changed")

    def _explain(self, e):
        if isinstance(e, (httpx.ConnectError, ConnectionError)):
            self.set_ollama(False)
            return "Ollama isn't running, so Page can't reply."
        return str(e) if isinstance(e, ValueError) else f"Something went wrong: {e}"

    def set_ollama(self, ok):
        if ok != self.ollama_ok:
            self.ollama_ok = ok
            bus.publish("ollama", ok=ok)

    def studying(self):
        """Whether background studying is running now; told_about then says what it's for."""
        self.told_studying = bb.study_busy.is_set()
        self.told_about = bb.study_about if self.told_studying else None
        return self.told_studying

    def study_changed(self):
        busy = bb.study_busy.is_set()
        return self.told_studying != busy or self.told_about != (bb.study_about if busy else None)

    def check_ollama(self):
        """Ask Ollama for its version (this doesn't involve a model)."""
        try:
            httpx.get(bb.OLLAMA_URL + "/api/version", timeout=3).raise_for_status()
            self.set_ollama(True)
        except httpx.HTTPError:
            self.set_ollama(False)
        return self.ollama_ok

    def cancel(self, number):
        job = self.current
        if not job or job.id != number:
            return False
        job.token.stop()
        return True


runner = Runner()


class ServerOutput(bb.Output):
    """Sends what the engine has to say to the browser."""

    def notice(self, text, hide_prompt=False):
        # Of the engine's status lines, only the end of a study session is news here: the header
        # already shows what is being studied.
        if text.startswith("Study session done"):
            bus.publish("notice", text=re.sub(r"#\d+ '(.*)'", r"“\1”", text), kind="status")

    def result(self, text, kind="", **data):
        if kind not in ("place", "hint") or (kind == "place" and not text.startswith(("Moved", "Now reading"))):
            bus.publish("notice", text=text, kind=kind)   # (a move shows as the passage itself)

    def error(self, text):
        bus.publish("notice", text=text, kind="error")

    def passages(self, items):
        if runner.current:
            runner.current.moved()
        publish_place(p["idx"] + 1 for p in items)

    def show(self, text):
        bus.publish("notice", text=text.strip("[]"), kind="status")

    def failed(self, what, error):
        bus.publish("notice", text=f"{what.capitalize()} error: {error}", kind="error")

    def word(self, event, **d):
        if event in ("saving", "explained"):   # the word appears, then its explanation
            if event == "explained":
                runner.set_ollama(True)
            bus.publish("changed")
        elif event == "failed":
            e = d["error"]
            text = (runner._explain(e) if isinstance(e, (httpx.ConnectError, ConnectionError))
                    else f"Couldn't explain {d['word']}: {e}")
            bus.publish("notice", text=text, kind="error")
        elif event == "exists":
            bus.publish("notice", text=f"{d['word']} is already saved.", kind="status")

    def run(self, fn, *args, what):
        job = runner.current
        if job:
            job.set_phase("working", what)   # e.g. "Explaining 1/1: поплёлся"
        return fn(*args)

    def reply(self, fn, *args):
        job = runner.current
        job.set_phase("replying")

        def on_token(piece):
            at, job.text = len(job.text), job.text + piece
            bus.publish("token", id=job.id, at=at, text=piece)

        def on_tool(name, arguments, result):
            if here() != (job.book_id, job.passage):   # e.g. start_book, which shows no passage itself
                job.moved()
                publish_place()
            bus.publish("changed")

        return fn(*args, on_token=on_token, on_tool=on_tool)

    def wait_for_study(self, what):
        job = runner.current
        job.set_phase("studying", what)
        while not bb._target_done.wait(0.1):
            if job.token.stopped:   # the Cancel button
                bb.cancel_target()
                return "", True
        job.set_phase("working")
        return "", job.typed
