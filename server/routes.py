"""The API. Every GET is read-only and never involves the model."""
import time

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse

import book_buddy as bb
from .events import bus
from .jobs import Refused, here, publish_place, runner
from .schemas import Activity, Input, Move, NewWord, Next, Place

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
                "next": following + 1 if following < book["passages"] else None}
    job = runner.current
    return {"books": books, "book": book, "passage": passage, "job": job.data() if job else None,
            "studying": runner.studying(), "ollama": runner.ollama_ok, "name": bb.NAME}


@router.get("/events")
async def events():
    return StreamingResponse(bus.stream(), media_type="text/event-stream")


@router.get("/books")
def books():
    return bb.books_data()


@router.get("/books/{bid}/passages/{n}")
def passage(bid: int, n: int):
    check_passage(bid, n)
    p = bb.passage_data(bid, n - 1)
    sections = bb.q("SELECT COUNT(*) FROM sections WHERE book_id=?", (bid,))[0][0]
    return {"book_id": bid, "book": p["book"], "passage": n, "total": p["total"], "chapter": p["chapter"],
            "section": None if p["section"] is None else p["section"] + 1, "sections": sections,
            "text": p["text"]}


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
    plain = lambda w: w.casefold().replace("ё", "е")
    return ([w for w in rows if plain(w["word"]) == plain(word)]
            or [w for w in rows if bb.word_forms(word) & bb.word_forms(w["word"], w["notes"])])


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
    """Save a word or phrase under the current passage, then have the model explain it."""
    word = one_word(body.text)
    if not word:
        refuse(400, "bad", "There's no word to save.")
    if body.book_id is None or body.passage is None:
        refuse(400, "bad", "There's no passage to save it under.")
    return start("word", lambda job: bb.add_words(word), placed(body))


@router.post("/move")
def move(body: Move):
    """Set current: make a passage of the current book the current one."""
    if body.book_id is None:
        refuse(400, "bad", "There's no current book.")
    check_passage(body.book_id, body.to)
    return start("move", lambda job: bb.move_to(passage=body.to), placed(body))


@router.post("/books/{bid}/current")
def switch(bid: int):
    check_book(bid)

    def run(job):
        bb.start_book(f"#{bid}")
        job.moved()
        publish_place()
    return start("switch", run)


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
    else:
        bb.interrupt_study()   # (not a section that Next or Set current is waiting for)
    return {}


@router.post("/ollama/check")
def check_ollama():
    return {"ok": runner.check_ollama()}
