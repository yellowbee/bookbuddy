"""The API. Every GET is read-only and never involves the model."""
import time

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse

import book_buddy as bb
from .events import bus
from .jobs import Refused, here, publish_place, runner
from .imports import importer
from .schemas import Activity, Input, Move, NewBook, NewNote, NewWord, Next, Place

router = APIRouter(prefix="/api")
# Typed commands that work in the browser so far; the rest come with Phase 3.
COMMANDS = {"/next", "/jump", "/switch", "/books", "/sections", "/tasks"}


def refuse(status, code, text):
    raise HTTPException(status, {"code": code, "text": text})


def start(*args, **kw):
    try:
        return {"job": runner.start(*args, **kw).id}
    except Refused as e:
        refuse(409, e.code, str(e))


def placed(p: Place):
    return p.book_id, p.passage


def one_word(text):
    """A selection as a single word or phrase: the word commands treat commas as separators."""
    return " ".join(text.replace(",", " ").split())


def check_book(bid):
    if not bb.q("SELECT 1 FROM books WHERE id=?", (bid,)):
        refuse(404, "gone", f"There's no book #{bid}.")


def check_passage(bid, n):
    check_book(bid)
    if not bb.q("SELECT 1 FROM passages WHERE book_id=? AND idx=?", (bid, n - 1)):
        refuse(404, "gone", f"This book has no passage {n}.")


# ---------- reading ----------
@router.get("/state")
def state():
    bid, passage = here()
    books = bb.books_data()
    book = next((b for b in books if b["id"] == bid), None)
    if book:
        following = bb.next_passage(bid)
        book = {**book, "started": following > 0,
                "next": following + 1 if following < book["passages"] else None,
                # every section studied and the reader's guide written: Study book has nothing to do
                "fully_studied": book["sections"] > 0 and book["studied"] == book["sections"]
                and bb.q("SELECT overview FROM books WHERE id=?", (bid,))[0][0] is not None}
    job = runner.current
    return {"books": books, "book": book, "passage": passage, "job": job.data() if job else None,
            "studying": runner.studying(), "study_about": runner.told_about, "session": bb._session_book,
            "ollama": runner.ollama_ok, "name": bb.NAME, "importing": importer.data()}


@router.get("/events")
async def events():
    return StreamingResponse(bus.stream(), media_type="text/event-stream")


@router.get("/books")
def books():
    return bb.books_data()


BOOK_FILES = (".txt", ".pdf")


def book_files():
    return sorted((p.name for p in bb.BOOKS_DIR.iterdir() if p.is_file() and p.suffix.lower() in BOOK_FILES),
                  key=str.casefold) if bb.BOOKS_DIR.is_dir() else []


@router.get("/books/files")
def files():
    """The book files in the books folder, to choose from when adding a book."""
    return {"folder": str(bb.BOOKS_DIR), "files": book_files()}


@router.get("/books/{bid}/passages/{n}")
def passage(bid: int, n: int):
    check_passage(bid, n)
    p = bb.passage_data(bid, n - 1)
    rows = bb.sections_data(bid)
    # the section's label from studying it (None until it's studied, or ahead of you in spoiler-safe mode)
    label = rows[p["section"]]["label"] if p["section"] is not None else None
    return {"book_id": bid, "book": p["book"], "passage": n, "total": p["total"], "chapter": p["chapter"],
            "section": None if p["section"] is None else p["section"] + 1, "sections": len(rows),
            "label": label, "text": p["text"]}


@router.get("/books/{bid}/search")
def search(bid: int, text: str = Query(max_length=200)):
    """The first 5 passages of a book that contain text exactly, with how many contain it in all.
    Only reads (no model)."""
    check_book(bid)
    return bb.search_passages(bid, text)


@router.get("/books/{bid}/sections")
def sections(bid: int, all: bool = False):
    """A book's study sections and whether each is studied (1-based numbers, like the passages).
    In spoiler-safe mode, labels past the user's place are hidden unless all is true. "here" marks
    the section of the current passage. Only reads."""
    check_book(bid)
    cur = bb.current_passage(bid)
    out = []
    for s in bb.sections_data(bid, all):
        idx, start, end = s.pop("idx"), s["start"], s["end"]
        out.append({"section": idx + 1, **s, "start": start + 1, "end": end + 1,
                    "here": cur is not None and start <= cur <= end})
    return out


@router.get("/books/{bid}/passages/{n}/words")
def words(bid: int, n: int):
    check_passage(bid, n)
    return bb.words_data(bid, n - 1)


@router.get("/books/{bid}/passages/{n}/words/find")
def find_word(bid: int, n: int, text: str = Query(max_length=200)):
    """The saved words of a passage that match a selection: the same spelling, or else another form
    of the same word, as /findwords matches. Only reads (the dictionary, not the model)."""
    check_passage(bid, n)
    word, rows = one_word(text), bb.words_data(bid, n - 1)
    if not word:
        return []
    if bb.is_japanese(word):   # as a phrase first, then by its words (japanese_processing.md, 6.1)
        return bb.find_japanese(word, bb.passage_data(bid, n - 1)["text"], rows)
    plain = lambda w: w.casefold().replace("ё", "е")
    return ([w for w in rows if plain(w["word"]) == plain(word)]
            or [w for w in rows if bb.word_forms(word) & bb.word_forms(w["word"], w["notes"])])


@router.get("/books/{bid}/passages/{n}/words/split")
def split_words(bid: int, n: int, text: str = Query(max_length=200)):
    """The words of a Japanese selection to choose from, with dictionary forms and readings. Only
    reads (the dictionaries, not the model)."""
    check_passage(bid, n)
    if not bb.is_japanese(text):
        refuse(400, "bad", "Only Japanese text is split into words.")
    import japanese
    return japanese.words_to_save(text.strip(), bb.passage_data(bid, n - 1)["text"])


@router.get("/books/{bid}/passages/{n}/notes")
def notes(bid: int, n: int):
    check_passage(bid, n)
    return bb.notes_data(bid, n - 1)


@router.get("/books/{bid}/passages/{n}/history")
def history(bid: int, n: int):
    check_passage(bid, n)
    return bb.history_data(bid, n - 1)


@router.get("/books/{bid}/history")
def book_history(bid: int):
    """Discussion that isn't tied to a passage (a book without a file)."""
    check_book(bid)
    return bb.history_data(bid, None)


@router.get("/history")
def loose_history():
    """Conversation from when there was no current book."""
    return bb.history_data(None, None)


# ---------- acting ----------
@router.post("/input")
def send(body: Input):
    text = body.text.strip()
    if not text:
        refuse(400, "bad", "There's nothing to send.")
    if not text.startswith("/"):
        return start("input", lambda job: bb.handle_input(text), placed(body), user_text=text)
    command = text.split()[0]
    if command not in bb.COMMANDS:
        refuse(400, "bad", f"Command not found: {command}.")
    if command not in COMMANDS:
        refuse(400, "bad", f"{command} isn't available in the browser yet.")
    return start("command", lambda job: run_command(job, text), placed(body),
                 shown=bb.shown_message("user", bb.NEXT_OPENER) if command == "/next" else None)


def run_command(job, text):
    before = here()
    bb.run_command(text)
    if here() != before and (job.book_id, job.passage) != here():   # /switch, which shows no passage itself
        job.moved()
        publish_place()


@router.post("/next")
def next_passage(body: Next):
    return start("next", lambda job: bb.next_passages(body.count, body.discuss), placed(body),
                 shown=bb.shown_message("user", bb.NEXT_OPENER) if body.discuss else None)


@router.post("/words")
def save_word(body: NewWord):
    """Save a word or phrase under the current passage, then have it explained. Japanese: a phrase as
    it is, or the words checked in the list (japanese_processing.md, 6.2)."""
    if body.book_id is None or body.passage is None:
        refuse(400, "bad", "There's no passage to save it under.")
    if body.kind == "words":
        entries = [{"word": w.word.strip(), "form": w.form.strip(), "kind": "word"} for w in body.words]
        if not entries or not all(e["word"] and e["form"] for e in entries):
            refuse(400, "bad", "There's no word to save.")
        return start("word", lambda job: bb.save_entries(entries), placed(body))
    word = one_word(body.text)
    if not word:
        refuse(400, "bad", "There's no word to save.")
    if body.kind == "phrase":
        entry = {"word": word, "form": word, "kind": "phrase"}
        return start("word", lambda job: bb.save_entries([entry]), placed(body))
    return start("word", lambda job: bb.add_words(word), placed(body))


@router.post("/notes")
def add_note(body: NewNote):
    """Save one of the user's own notes under the current passage. Right away, like deleting a word:
    the model doesn't see notes."""
    if body.book_id is None or body.passage is None:
        refuse(400, "bad", "There's no passage to save it under.")
    if (body.book_id, body.passage) != here():
        refuse(409, "moved", "Your place has changed since. Nothing was saved; please try again.")
    text = body.text.strip()
    if not text:
        refuse(400, "bad", "The note is empty.")
    nid = bb.save_note(body.book_id, body.passage - 1, text)
    bus.publish("changed")   # every tab reloads the list
    return {"id": nid}


@router.delete("/notes/{nid}")
def delete_note(nid: int, book_id: int, passage: int):
    """Delete one of the user's notes on the current passage."""
    if (book_id, passage) != here():
        refuse(409, "moved", "Your place has changed since. Nothing was deleted; please try again.")
    if not bb.delete_note(book_id, passage - 1, nid):
        refuse(404, "gone", "That note isn't on this passage any more.")
    bus.publish("changed")
    return {"deleted": nid}


@router.delete("/words/{wid}")
def delete_word(wid: int, book_id: int, passage: int):
    """Delete a word saved under the current passage (book_id and passage: the place the browser
    shows, as for saving). Right away: it doesn't involve the model, so it doesn't wait for Page."""
    if (book_id, passage) != here():
        refuse(409, "moved", "Your place has changed since. Nothing was deleted; please try again.")
    if not bb.delete_word(book_id, passage - 1, wid):
        refuse(404, "gone", "That word isn't saved on this passage any more.")
    bus.publish("changed")   # every tab reloads the list
    return {"deleted": wid}


@router.post("/move")
def move(body: Move):
    """Set current: make a passage of the current book the current one."""
    if body.book_id is None:
        refuse(400, "bad", "There's no current book.")
    check_passage(body.book_id, body.to)
    return start("move", lambda job: bb.move_to(passage=body.to), placed(body))


@router.post("/books")
def add_book(body: NewBook):
    """Add a book to the Library. With a file from the books folder, it's imported in the background
    (see imports.py); without one, it's a paper book, added at once."""
    title, author = " ".join(body.title.split()), " ".join(body.author.split())
    if not title:
        refuse(400, "bad", "The book needs a title.")
    if bb.q("SELECT 1 FROM books WHERE lower(title)=lower(?) AND lower(coalesce(author,''))=lower(?)",
            (title, author)):
        refuse(409, "exists", f"“{title}” is already in the Library.")
    if body.file is None:
        return start("add", lambda job: add_paper_book(job, title, author, body.start))
    if body.file not in book_files():   # (only a file in the books folder, by its name)
        refuse(404, "gone", f"There's no {body.file} in the books folder.")
    try:
        importer.start(title, author, body.file, body.start)
    except Refused as e:
        refuse(409, e.code, str(e))
    return {"importing": True}


def add_paper_book(job, title, author, start_now):
    bb.add_book(title, author, start_now=start_now)
    if here() != (job.book_id, job.passage) or start_now:
        job.moved()
        publish_place()


@router.post("/import/cancel")
def cancel_import():
    return {"stopped": importer.cancel()}


@router.post("/books/{bid}/current")
def switch(bid: int):
    check_book(bid)

    def run(job):
        bb.start_book(f"#{bid}")
        job.moved()
        publish_place()
    return start("switch", run)


@router.get("/books/{bid}/removal")
def removal(bid: int):
    """What removing a book would delete, to ask before doing it. Only reads."""
    check_book(bid)
    title = bb.q("SELECT title FROM books WHERE id=?", (bid,))[0][0]
    return {"book_id": bid, "title": title, "counts": bb.book_counts(bid)}


@router.delete("/books/{bid}")
def remove(bid: int, confirmed: bool = False):
    """Remove a book and everything about it (as /remove does). The book file stays in the books
    folder. confirmed must be true: the user has seen what will be deleted (see removal)."""
    check_book(bid)
    if not confirmed:
        refuse(400, "bad", "Removing a book needs confirming.")
    title = bb.q("SELECT title FROM books WHERE id=?", (bid,))[0][0]

    def run(job):
        if bb._session_book == bid:   # a study session on it ends
            bb.stop_session()
            bus.publish("session", book_id=None)
        if (bb.study_about or {}).get("book_id") == bid:
            bb.interrupt_study()   # (it finds the book gone and moves on)
        bb.remove_book(f"#{bid}", confirmed=True)
        job.moved()
        publish_place()
        bus.publish("notice", text=f"Removed “{title}” and everything about it. The book file, "
                                   "if it had one, is still in the books folder.", kind="status")
    return start("remove", run)


@router.post("/jobs/{number}/cancel")
def cancel(number: int):
    return {"stopped": runner.cancel(number)}


@router.post("/activity")
def activity(body: Activity):
    """The user is typing: stop background studying, so the model is free when they send."""
    bb._last_key = time.time()
    bb.touch()
    job = runner.current
    if job and job.phase == "studying" and body.draft:
        job.typed = True   # /next then leaves the opener out
    if bb._session_book is not None:
        bb.end_session_by_key()
        bus.publish("session", book_id=None)
        bus.publish("notice", text="Study session stopped because you started typing. "
                                   "Choose Study book to continue it.", kind="status")
    else:
        bb.interrupt_study()   # (not a section that Next or Set current is waiting for)
    return {}


@router.post("/study")
def study():
    """Study book: study the current book nonstop, section after section, until it's done (and its
    reader's guide is written). Typing in the message box stops it (see activity), as does Stop study."""
    bid, _ = here()
    if bid is None:
        refuse(400, "bad", "There's no current book.")
    if not runner.ollama_ok:
        refuse(409, "ollama", f"Ollama isn't running, so {bb.NAME} can't study.")
    bb.start_session(str(bid))
    if bb._session_book is None:   # nothing to study
        title = bb.q("SELECT title FROM books WHERE id=?", (bid,))[0][0]
        if not bb.q("SELECT 1 FROM sections WHERE book_id=?", (bid,)):
            refuse(409, "nothing", f"“{title}” has no file, so there's nothing to study.")
        refuse(409, "nothing", f"“{title}” is already fully studied.")
    bus.publish("session", book_id=bid)   # (main.watch_study tells when it ends by itself)
    return {"session": bid}


@router.delete("/study")
def stop_study():
    """Stop study: end the study session, and the section it's on."""
    bb.stop_session()
    bb.touch()   # the usual studying of your section waits as after any input, not starting again at once
    bb.interrupt_study()   # (not a section that Next or Set current waits for)
    bus.publish("session", book_id=None)
    return {"session": None}


@router.post("/ollama/check")
def check_ollama():
    return {"ok": runner.check_ollama()}
