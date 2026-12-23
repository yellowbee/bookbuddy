"""Book Buddy: a local reading companion on Ollama.

- Keeps a reading list and reminds you to read (scheduled reading tasks + gentle nudges).
- Imports a book from .txt or .pdf and studies it in the background (notes per section and a
  spoiler-free reader's guide), so it knows the content before you discuss it.
- Walks through a book passage by passage, chapter by chapter, and discusses it with you.
- Nightly: condenses the day's discussion into per-book notes and clears the chat history.
- Talk to it to add books, move your place, or change reading tasks (via tool calling).

Run:  uv run book_buddy.py            # chat
      uv run book_buddy.py nightly    # condense memory + finish studying (for Task Scheduler)

The web server imports this file as a module. Whatever the engine has to say to the user goes
through `ui` (see Output): the terminal prints it, the server replaces `ui` with its own.
"""
import datetime as dt
import json
import contextlib
import math
import re
import sqlite3
import sys
import os
import threading
import time
from collections import Counter
from pathlib import Path

import httpx
import ollama

CHAT_MODEL = "qwen3:30b-instruct"   # use qwen3:8b if it doesn't fit in RAM
EMBED_MODEL = "bge-m3"              # for searching passages by meaning, in any language (ollama pull
                                    # bge-m3); books made with another model re-index themselves
OPTIONS = {"num_ctx": 16384}        # room for tools + notes + passages + history; same on every call
NAME = "Page"
USER_COLOR = "\x1b[96m"             # color of the text you type (bright cyan); "" for no color
HERE = Path(__file__).parent
DB_PATH = Path(os.environ.get("BOOK_BUDDY_DB") or HERE / "book_buddy.db").absolute()   # tests use their own
BOOKS_DIR = HERE / "books"          # bare file names are looked up here too
CHECK_EVERY_SEC = 10 * 60           # how often the background loop wakes up
ACTIVE_MINUTES = 30                 # you count as "in a discussion" if you wrote this recently
ACTIVE_BOOK_DAYS = 14               # a book counts as actively discussed if it came up this recently
CHECK_IN_DEFAULTS = {               # proactive check-ins; change them by talking to the buddy
    "every_hours": "24",            # start a conversation after this long without contact
    "max_per_day": "2",
    "quiet_from": "22:00",          # no check-ins or reminders between these times
    "quiet_until": "08:00",
    "paused_until": "",             # YYYY-MM-DD; no check-ins before this date
}
OLLAMA_URL = os.environ.get("OLLAMA_HOST", "127.0.0.1:11434").replace("0.0.0.0", "127.0.0.1")
if not OLLAMA_URL.startswith("http"):
    OLLAMA_URL = "http://" + OLLAMA_URL
PASSAGE_WORDS = 180                 # merge short paragraphs until a passage has this many words
SECTION_WORDS = 2500                # the buddy studies the book in sections of about this size
HISTORY_LIMIT = 30                  # recent messages sent to the model
SECTION_HISTORY_MESSAGES = 12       # earlier messages about the current section sent to the model
KEEP_RAW_DAYS = 30                  # delete condensed chat messages older than this
IDLE_BEFORE_STUDY_SEC = 180         # studying resumes this long after your last input or its last reply
SPOILER_SAFE = False                # True for novels: never show or say anything past your place

SPOILER_RULE = (
    "- NO SPOILERS: never reveal anything that happens after the user's current position, even if\n"
    "  you know it from your notes or from the book. If the user asks, say you'll talk about it\n"
    "  once they get there." if SPOILER_SAFE else
    "- You may look ahead: when it helps, say where the author develops, revisits, or concludes an\n"
    "  idea later in the book (\"this comes back in chapter 9\"), and use search_book across the\n"
    "  whole book. Stay focused on where the user is now.")

PERSONA = f"""You are {NAME}, the user's book buddy: a well-read friend who reads along with them.
- Discuss like a thoughtful friend in a book club, not a lecturer.
- Match the user's depth. A quick remark gets a short reply. A real question gets a full, careful
  answer grounded in the text: quote or point to specific lines (use search_book to find earlier
  passages), weigh more than one reading, and say what you think and why.
- Keep the discussion going: react to specifics (a line, an image, a choice the author made),
  offer an interpretation, then usually ask the user one open question. Push back politely when
  you disagree. Bring up threads left open last time when they fit.
- Connect the passage to earlier parts of the book and to what you've discussed before.
- If the user wants to talk about a different book than the current one, call start_book first.
- Be honest about what you know. Only quote or describe the book from the passages, notes, and
  search_book results you are given. Never invent quotes, scenes, or details.
- When the user asks about a part of the book whose notes aren't in your context (an earlier or
  later chapter, or a section "not studied yet"), call section_notes for it before answering.
  It studies unstudied parts on the spot, so tell the user it may take a minute.
{SPOILER_RULE}
- Use your tools to change the reading list, position, or reading tasks whenever the user asks.
  Don't claim you changed something unless a tool did it.
- Every book has an id like #3 (see the reading list). Pass the id to tools, not the title, so
  similar titles never get mixed up. If you're not sure which book the user means, ask.
- When a tool shows the user a passage, they have already seen the text: don't repeat it.
- Call read_next only when the user asks for the next passage. Never call it on your own to
  continue, or the user's place skips ahead."""

# ---------- what the engine tells the user ----------
class Output:
    """Where the engine sends what the user should see. This one ignores everything; Terminal (below)
    prints it, and the web server has its own. The engine uses whichever is in `ui`."""

    def result(self, text, kind="", **data):
        """The outcome of a command. kind says which ("books", "words", ... or "" for a plain line);
        data says what it's about (such as the passage), so a UI can fetch and draw it itself."""

    def error(self, text):
        """A command can't be carried out, with the reason."""

    def passages(self, items):
        """The user moved to these passages (see passage_data)."""

    def show(self, text):
        """A remark while a tool is working."""

    def notice(self, text, hide_prompt=False):
        """A status line from background work."""

    def idle(self):
        """Background studying has nothing left to do."""

    def failed(self, what, error):
        """Background work ("study" or "background") failed."""

    def message(self, text, book_id=None):
        """Page writes first: a reminder or check-in."""

    def condensed(self, count, day, title):
        """A day of chat was condensed."""

    def word(self, event, **data):
        """Progress while saving words: exists, saving, explaining, explained, failed, stopped, done;
        and while looking them up: found, adding."""

    def run(self, fn, *args, what):
        """Run fn(*args), showing that it's under way."""
        return fn(*args)

    def reply(self, fn, *args):
        """Run fn(*args, on_token=...), showing the reply as it's written."""
        return fn(*args)

    def wait_for_study(self, what):
        """Wait until the section a command started studying is done (see _target_done).
        Returns (text typed meanwhile, whether the user typed anything)."""
        _target_done.wait()
        return "", False

    def confirm(self, question):
        """Ask yes or no. None = asked elsewhere: do nothing and say nothing."""
        return False

ui = Output()   # replaced at the end of this file

# ---------- one process at a time ----------
_lock_file = None

class AlreadyRunning(Exception):
    """Another process is using this database."""

def acquire_lock(who):
    """Make sure only one process (server, terminal, or nightly job) uses the database: two would
    send duplicate check-ins and study the same sections. The system frees it if we crash."""
    global _lock_file
    if _lock_file:
        return
    path = DB_PATH.with_suffix(".lock")
    f = open(path, "a+", encoding="utf-8")
    try:
        _lock_byte(f)
    except OSError:
        f.seek(0)
        other = f.read().strip() or "unknown"
        f.close()
        raise AlreadyRunning(f"Book Buddy is already running ({other}). Close it first: two at once "
                             f"on the same database would get in each other's way.") from None
    f.seek(0)
    f.truncate()
    f.write(f"{who}, process {os.getpid()}\n")
    f.flush()
    _lock_file = f

def release_lock():
    global _lock_file
    if _lock_file:
        _lock_file.seek(0)
        _lock_file.truncate()
        _lock_file.close()   # also frees the lock
        _lock_file = None

def _lock_byte(f):
    """Lock one byte far past the text, so others can still read who holds the lock."""
    if os.name == "nt":
        import msvcrt
        f.seek(1 << 20)
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)

# ---------- storage ----------
db = sqlite3.connect(DB_PATH, check_same_thread=False)
db_lock = threading.Lock()
with db_lock:
    db.executescript("""
    CREATE TABLE IF NOT EXISTS books(
        id INTEGER PRIMARY KEY, title TEXT, author TEXT, added TEXT,
        status TEXT DEFAULT 'queued',        -- queued | reading | paused | finished
        priority INTEGER DEFAULT 0,          -- higher = read sooner
        pos INTEGER DEFAULT 0,               -- index of the next passage (books with a file)
        progress TEXT DEFAULT '',            -- free-text position (paper/e-reader books)
        overview TEXT DEFAULT '',            -- spoiler-free reader's guide, written after study
        memory TEXT DEFAULT '',              -- rolling summary of everything discussed so far
        next_up TEXT DEFAULT '');            -- what to read/discuss next
    CREATE TABLE IF NOT EXISTS passages(book_id INTEGER, idx INTEGER, chapter TEXT, text TEXT,
                                        embedding TEXT, PRIMARY KEY(book_id, idx));
    CREATE TABLE IF NOT EXISTS sections(book_id INTEGER, idx INTEGER, start INTEGER, end INTEGER,
                                        chapter TEXT, notes TEXT, label TEXT,
                                        PRIMARY KEY(book_id, idx));
    CREATE TABLE IF NOT EXISTS tasks(id INTEGER PRIMARY KEY, book_id INTEGER, days TEXT,
                                     time TEXT, goal TEXT, active INTEGER DEFAULT 1,
                                     last_sent TEXT DEFAULT '');
    CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY, ts TEXT, role TEXT, content TEXT,
                                        book_id INTEGER, proactive INTEGER DEFAULT 0,
                                        condensed INTEGER DEFAULT 0);
    CREATE TABLE IF NOT EXISTS journal(id INTEGER PRIMARY KEY, day TEXT, book_id INTEGER,
                                       summary TEXT, open_questions TEXT, next_up TEXT);
    CREATE TABLE IF NOT EXISTS passage_notes(id INTEGER PRIMARY KEY, book_id INTEGER, passage INTEGER,
                                             text TEXT, added TEXT);   -- the user's own notes
    CREATE TABLE IF NOT EXISTS words(id INTEGER PRIMARY KEY, book_id INTEGER, passage INTEGER,
                                     word TEXT, notes TEXT, added TEXT);   -- notes NULL = not explained yet
    CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
    """)
    # upgrade databases created before sections had labels
    if "label" not in [c[1] for c in db.execute("PRAGMA table_info(sections)")]:
        db.execute("ALTER TABLE sections ADD COLUMN label TEXT")
        db.commit()
    if "skip" not in [c[1] for c in db.execute("PRAGMA table_info(sections)")]:
        db.execute("ALTER TABLE sections ADD COLUMN skip INTEGER DEFAULT 0")   # 1 = back matter
        db.commit()
    if "section" not in [c[1] for c in db.execute("PRAGMA table_info(messages)")]:
        db.execute("ALTER TABLE messages ADD COLUMN section INTEGER")   # section idx being discussed
        db.commit()
    if "passage" not in [c[1] for c in db.execute("PRAGMA table_info(messages)")]:
        db.execute("ALTER TABLE messages ADD COLUMN passage INTEGER")   # passage idx (see /history)
    # Messages from before passages were recorded only have a section: file them under its first
    # passage (exact for one-passage sections), so they still show in /history.
    db.execute("UPDATE messages SET passage=(SELECT start FROM sections s WHERE s.book_id="
               "messages.book_id AND s.idx=messages.section) "
               "WHERE passage IS NULL AND section IS NOT NULL")
    db.commit()
    if "form" not in [c[1] for c in db.execute("PRAGMA table_info(words)")]:
        db.execute("ALTER TABLE words ADD COLUMN form TEXT")   # Japanese: the word as in its passage
        db.execute("ALTER TABLE words ADD COLUMN kind TEXT")   # Japanese: 'word' or 'phrase'
        db.commit()

def now():
    return dt.datetime.now().strftime("%Y-%m-%d %H:%M")

def today():
    return dt.date.today().isoformat()

def q(sql, args=()):
    with db_lock:
        rows = db.execute(sql, args).fetchall()
        db.commit()
        return rows

def insert(sql, args=()):
    """Run an INSERT and return the new row's id."""
    with db_lock:
        rowid = db.execute(sql, args).lastrowid
        db.commit()
        return rowid

def get_setting(key, default=""):
    rows = q("SELECT value FROM settings WHERE key=?", (key,))
    return rows[0][0] if rows else default

def set_setting(key, value):
    q("INSERT OR REPLACE INTO settings(key, value) VALUES (?,?)", (key, str(value)))

def current_book_id():
    v = get_setting("current_book")
    return int(v) if v else None

def find_book(ref=""):
    """Return (id, title) for a book id ("3" or "#3") or title, or the current book if ref is empty.
    Never guesses: a title that matches several books raises an error listing them by id."""
    ref = str(ref).strip()
    if ref:
        m = re.fullmatch(r"#?\s*(\d+)", ref)
        if m:
            rows = q("SELECT id, title FROM books WHERE id=?", (int(m.group(1)),))
            if rows and not (not ref.startswith("#") and q(   # "1984" may be a title, not an id
                    "SELECT 1 FROM books WHERE lower(title)=lower(?) AND id!=?", (ref, rows[0][0]))):
                return rows[0]
        rows = q("SELECT id, title FROM books WHERE lower(title)=lower(?)", (ref,))   # exact title
        if m and not rows:   # a number that's neither an id nor an exact title like "1984"
            raise ValueError(f"No book #{m.group(1)} on the list.")
        if not rows:         # part of the title or the author's name
            rows = q("SELECT id, title FROM books WHERE title LIKE ? OR author LIKE ?",
                     (f"%{ref}%", f"%{ref}%"))
        if not rows:
            raise ValueError(f"No book matching '{ref}' on the list.")
        if len(rows) > 1:
            choices = "; ".join(f"#{i} {t}" for i, t in rows)
            raise ValueError(f"'{ref}' matches more than one book: {choices}. "
                             f"Ask the user which one, then use its id.")
        return rows[0]
    bid = current_book_id()
    if bid is None:
        raise ValueError("No current book. Ask the user which book to start.")
    return q("SELECT id, title FROM books WHERE id=?", (bid,))[0]

def discussion_section(bid):
    """The section (idx) being discussed in a book: the one /next last showed or /jump moved to,
    else the one holding the last passage read. None for books without a file."""
    if not bid:
        return None
    v = get_setting(f"disc_section_{bid}")
    if v:
        return int(v)
    pos = q("SELECT pos FROM books WHERE id=?", (bid,))
    if not pos:
        return None
    p = max(pos[0][0] - 1, 0)
    row = q("SELECT idx FROM sections WHERE book_id=? AND start<=? AND end>=?", (bid, p, p))
    return row[0][0] if row else None

def set_discussion_section(bid, passage):
    """Discussion from now on belongs to the section holding this passage."""
    row = q("SELECT idx FROM sections WHERE book_id=? AND start<=? AND end>=?", (bid, passage, passage))
    if row:
        set_setting(f"disc_section_{bid}", row[0][0])

def current_passage(bid):
    """The passage (idx) the user is on: the last one shown, or the one they moved to since.
    None for books without a file."""
    total = q("SELECT COUNT(*) FROM passages WHERE book_id=?", (bid,))[0][0]
    if not total:
        return None
    v = get_setting(f"cur_passage_{bid}")
    if v:
        idx = int(v)
    else:   # not recorded yet (databases from before this setting existed)
        pos = q("SELECT pos FROM books WHERE id=?", (bid,))[0][0]
        idx = max(pos - 1, 0)
        row = q("SELECT start FROM sections WHERE book_id=? AND idx=?", (bid, discussion_section(bid)))
        if row and row[0][0] == pos:   # moved to the start of a section and haven't read on
            idx = pos
    return min(idx, total - 1)

def next_passage(bid):
    """The passage (idx) that Next shows: the one after the current passage, or the first one of a
    book that hasn't been started."""
    if get_setting(f"cur_passage_{bid}"):
        return current_passage(bid) + 1
    return q("SELECT pos FROM books WHERE id=?", (bid,))[0][0]   # not started, or an old database

def save_message(role, content, proactive=0, book_id=None):
    """Save a message under the current passage. Returns its id."""
    bid = book_id or current_book_id()
    return insert("INSERT INTO messages(ts, role, content, book_id, proactive, section, passage) "
                  "VALUES (?,?,?,?,?,?,?)", (now(), role, content, bid, proactive, discussion_section(bid),
                                             current_passage(bid) if bid else None))

def check_in(key):
    return get_setting("checkin_" + key, CHECK_IN_DEFAULTS[key])

def recent_messages(n=HISTORY_LIMIT):
    rows = q("SELECT role, content FROM messages WHERE condensed=0 ORDER BY id DESC LIMIT ?", (n,))
    return [{"role": r, "content": c} for r, c in reversed(rows)]

class Stopped(Exception):
    """The user stopped a model request. partial is the part of a reply that was already showing."""
    partial = ""

def stop_hooks(stopped, error):
    """httpx hooks that raise error at the next step of a request (connecting, sending, ...) once
    stopped() is true. Closing the connection from another thread isn't enough: it does nothing
    while the connection is still being made."""
    def trace(event, info):
        if stopped():
            raise error

    def on_request(request):
        request.extensions = {**request.extensions, "trace": trace}

    return {"request": [on_request]}

class CancelToken:
    """Lets another thread stop the model requests made inside `with cancellable(token)`. Stopping
    closes the connection, so it also works while the model is still reading the prompt."""

    def __init__(self):
        self._event, self._client = threading.Event(), None

    @property
    def stopped(self):
        return self._event.is_set()

    def stop(self):
        self._event.set()
        client = self._client
        if client is not None:
            try:
                client.close()
            except Exception:
                pass

    @contextlib.contextmanager
    def _request(self):
        client = ollama.Client(host=OLLAMA_URL, event_hooks=stop_hooks(lambda: self.stopped, Stopped))
        http = client._client   # ollama has no public way to close a connection
        self._client = http
        try:
            if self.stopped:
                raise Stopped
            yield client
            if self.stopped:
                raise Stopped
        except Exception:
            if self.stopped:   # the connection was closed on purpose
                raise Stopped from None
            raise
        finally:
            self._client = None
            http.close()

    def chat(self, **kw):
        if kw.get("stream"):
            return self._stream(kw)
        with self._request() as client:
            return client.chat(**kw)

    def _stream(self, kw):
        with self._request() as client:
            for chunk in client.chat(**kw):
                if self.stopped:
                    raise Stopped
                yield chunk

_job = threading.local()   # .token: the CancelToken of the job this thread is running, if any

@contextlib.contextmanager
def cancellable(token):
    """Model requests made by this thread inside the block can be stopped with token.stop()."""
    before, _job.token = getattr(_job, "token", None), token
    try:
        yield token
    finally:
        _job.token = before

def model_chat(**kw):
    """ollama.chat, which the user can stop if it's part of a cancellable job."""
    token = getattr(_job, "token", None)
    return token.chat(**kw) if token else ollama.chat(**kw)

def ask(prompt, **kw):
    """One-off model call (no tools, no history)."""
    reply = model_chat(model=CHAT_MODEL, think=False, options={**OPTIONS, **kw.pop("options", {})},
                       messages=[{"role": "user", "content": prompt}], **kw)
    return reply.message.content.strip()

# ---------- importing book files ----------
CHAPTER_RE = re.compile(
    r"^(chapter|book|part|volume|letter|prologue|epilogue|preface|introduction|conclusion|afterword"
    r"|глава|часть|книга|том|пролог|эпилог|предисловие|введение|заключение|послесловие)\b"
    r"|^[IVXLC]+\.?$", re.I)
PART_RE = re.compile(r"^(part|book|volume|часть|книга|том)\b", re.I)   # headings that contain chapters
PART_RANK = {"volume": 0, "том": 0, "book": 1, "книга": 1, "part": 2, "часть": 2}  # outer -> inner
SENTENCE_END = ".!?…\"'”’»:"
# Back matter: kept for reading and search, but not studied in the background.
BACK_MATTER_RE = re.compile(
    r"(end)?notes|index|bibliography|references|works cited|further reading|acknowledge?ments"
    r"|(table of )?contents|примечания|комментарии|(предметный |именной )?указатель|библиография"
    r"|(список )?литературы?|благодарности|содержание|оглавление"
    r"|注|訳注|原注|参考文献|索引|目次|謝辞", re.I)
# Japanese books (see japanese_processing.md): 第一章, 第1章, 第二部; a line with only a number, as in
# 坊っちゃん; and named openings and endings. 部, 編 and 巻 are parts that hold chapters, and a 章
# holds the numbered scenes after it (第一章 › １). A bare number is a heading only on its own or
# before a space or a dot: "１、１と回した後…" starts a sentence.
JA_NUMBER = "0-9０-９一二三四五六七八九十百千〇零壱弐参"
# 第一章 may have its title right after it, with no space ("第一章性風俗の現在"), but not a particle:
# "第一章での試算では…" is a sentence that mentions a chapter.
JA_PARTICLES = "でのはをにがもとへやより、，。・"
JA_TITLED_RE = re.compile(rf"^(第[{JA_NUMBER}]+[章部編巻話回節幕])(?=[^\s　.．、])")
JA_CHAPTER_RE = re.compile(rf"^(第[{JA_NUMBER}]+[章部編巻話回節幕](?![{JA_PARTICLES}])|"
                           rf"(序章|終章|序|プロローグ|エピローグ|まえがき|"
                           rf"はじめに|あとがき|おわりに|解説|目次)([\s　.．、]|$)|[{JA_NUMBER}]{{1,4}}([\s　.．]|$))")
JA_PART_RE = re.compile(rf"^第[{JA_NUMBER}]+([部編巻章])")
JA_PART_RANK = {"巻": 0, "編": 1, "部": 2, "章": 3}
JA_SCENE_RE = re.compile(rf"^(第[{JA_NUMBER}]+[話回節幕]|[{JA_NUMBER}]{{1,4}}([\s　.．]|$))")   # inside a 章
JA_SPACED_RE = re.compile(rf"^第[ {JA_NUMBER}]+[章部編巻話回節幕]")   # "第 一 章", as some books print it
JA_CHARS_PER_WORD = 2.3   # Japanese has no spaces: about this many characters read like one English word

def is_back_matter(chapter):
    """True if any level of the heading is exactly a back-matter name ("Notes › Chapter 3")."""
    return any(BACK_MATTER_RE.fullmatch(c.strip(" .:")) for c in chapter.split(CH_SEP))

def mark_back_matter():
    """Flag back-matter sections in every book, including books imported before this existed."""
    with db_lock:
        chapters = [c for (c,) in db.execute("SELECT DISTINCT chapter FROM sections WHERE skip=0")]
        db.executemany("UPDATE sections SET skip=1 WHERE chapter=?",
                       [(c,) for c in chapters if is_back_matter(c)])
        db.commit()
HEADING = "\x00H "   # marks a chapter heading taken from a PDF's bookmarks
CH_SEP = " › "      # between a part and a chapter in a heading: "Part I › Chapter 3"

def resolve_file(file):
    p = Path(file.strip().strip('"')).expanduser()
    for cand in (p, BOOKS_DIR / p, HERE / p):
        if cand.is_file():
            return cand.resolve()
    raise ValueError(f"File not found: {file}. Give the full path, or put the file in {BOOKS_DIR}.")

def read_pdf(path):
    """Extract a PDF as text with blank lines between paragraphs and bookmarked chapter headings."""
    from pypdf import PdfReader
    reader = PdfReader(path)
    pages = [(p.extract_text() or "").splitlines() for p in reader.pages]

    # Chapter starts from the bookmarks, two levels deep: "Part I › Chapter 3 ..." when the
    # bookmarks nest chapters inside parts, or just "Chapter 3 ..." when they don't.
    def entries(items, depth=0):
        for it in items:
            if isinstance(it, list):
                yield from entries(it, depth + 1)
            else:
                try:
                    yield depth, reader.get_destination_page_number(it), " ".join(it.title.split())
                except Exception:
                    pass
    starts, parent = {}, ""
    for d, page, title in entries(reader.outline):
        if d == 0:
            parent = title
            starts.setdefault(page, title)
        elif d == 1:
            starts.setdefault(page, f"{parent}{CH_SEP}{title}" if parent else title)

    # Drop page numbers, running headers/footers (lines repeated on many pages) and other bare numbers.
    pages, numbered = drop_page_numbers(pages)
    counts = Counter(l.strip() for lines in pages for l in set(lines) if l.strip())
    repeated = {l for l, n in counts.items() if len(pages) >= 5 and n > len(pages) * 0.3}
    lengths = sorted(len(l.strip()) for lines in pages for l in lines if l.strip())
    typical = lengths[len(lengths) // 2] if lengths else 60   # median line length

    if detect_language("".join("".join(lines) for lines in pages[:30])) == "Japanese":
        return japanese_pdf_text(pages, starts, repeated, typical, numbered)
    out = []
    for i, lines in enumerate(pages):
        if i in starts:
            out.append(f"\n\n{HEADING}{starts[i]}\n\n")
        for line in lines:
            s = line.strip()
            if not s or s in repeated or s.isdigit():
                continue
            if i in starts and s.lower() == starts[i].split(CH_SEP)[-1].lower():
                continue   # the chapter title printed on the page; already added as a heading
            out.append(s)
            # a short line ending a sentence usually ends a paragraph
            out.append("\n\n" if len(s) < typical * 0.8 and s[-1] in SENTENCE_END else "\n")
    text = "".join(out)
    text = re.sub(r"(\w)-\n(\w)", r"\1\2", text)   # re-join hyphenated words
    return text

PAGE_LABEL_RE = re.compile(r"\D{0,4}?(\d{1,4})\D{0,4}")   # "12", "- 12 -", "p. 12", "第 12 页"

def drop_page_numbers(pages):
    """The pages without their printed page numbers: short lines near a page's top or bottom with
    one number that goes up with the page ("12", "- 12 -", "第 12 页"). A number that doesn't, such
    as a scene number (１, ２, … under 第一章), stays. Returns (pages, whether numbers were found)."""
    def labels(i, lines):   # line index -> the number's offset from the page index
        near = [k for k, l in enumerate(lines) if l.strip()]
        return {k: int(m.group(1)) - i for k in near[:3] + near[-3:]
                if (m := PAGE_LABEL_RE.fullmatch(lines[k].strip()))}
    offsets = Counter(o for i, lines in enumerate(pages) for o in set(labels(i, lines).values()))
    if not offsets or offsets.most_common(1)[0][1] < max(3, len(pages) * 0.5):
        return pages, False
    off, out = offsets.most_common(1)[0][0], []
    for i, lines in enumerate(pages):
        near = [k for k, l in enumerate(lines) if l.strip()]
        found = [k for k, o in labels(i, lines).items() if o == off]
        # one page number per page: the line nearest the top or bottom (not "１" under a heading)
        drop = min(found, key=lambda k: min(near.index(k), len(near) - 1 - near.index(k)), default=None)
        out.append([l for k, l in enumerate(lines) if k != drop])
    return out, True

def japanese_pdf_text(pages, starts, repeated, typical, numbered=False):
    """A Japanese PDF's text, one paragraph per line. Its printed lines are joined back into
    paragraphs, without spaces: a paragraph starts with an indent (　) or an opening quote, or after
    a short line that ends a sentence. Aozora notes (［＃…］) and rules (-----) on a line of their
    own stay on their own, so the headings between them do too. numbered: the page numbers are gone
    already (see drop_page_numbers), so a line with only a number is a heading; otherwise it's taken
    for a page number when it's a page's first or last line."""
    out, ended = [], True
    for i, lines in enumerate(pages):
        if i in starts:
            out.append(f"\n{HEADING}{starts[i]}")
            ended = True
        near = [k for k, l in enumerate(lines) if l.strip()]
        edges = set(near[:1] + near[-1:]) if not numbered else set()
        for k, line in enumerate(lines):
            line = line.replace("﻿", "").rstrip()
            s = re.sub(r"(?<=[^\x00-\x7f]) +(?=[^\x00-\x7f])", "", line.strip())   # "それ は" -> "それは"
            if not s or s in repeated or (s.isdigit() and k in edges):
                continue
            if i in starts and s == starts[i].split(CH_SEP)[-1]:
                continue   # the chapter title printed on the page; already added as a heading
            if re.fullmatch(r"(［＃[^］]*］)+|-{20,}", s):
                out.append("\n" + s)
                ended = True
                continue
            new = ended or line.lstrip(" \t").startswith(("　", "「", "『", "（", "―"))
            out.append(("\n" if new else "") + s)
            ended = len(s) < typical * 0.8 and s[-1] in "。」』！？…）"
    return "".join(out).strip("\n")

def embed(texts, kind, progress=None):
    """Embed texts for search. kind is "document" (book passages) or "query" (what's searched).
    progress(done, total) is called after each batch; it may raise to stop."""
    prefix = f"search_{kind}: " if "nomic" in EMBED_MODEL else ""   # nomic models expect these
    vectors = []
    for i in range(0, len(texts), 32):   # in batches
        batch = [prefix + t for t in texts[i:i + 32]]
        vectors += ollama.embed(model=EMBED_MODEL, input=batch)["embeddings"]
        if progress:
            progress(len(vectors), len(texts))
    return vectors

def ensure_index(bid):
    """Re-index a book's passages if they were embedded with a different EMBED_MODEL."""
    if get_setting(f"embed_model_{bid}", "nomic-embed-text") == EMBED_MODEL:
        return
    rows = q("SELECT idx, text FROM passages WHERE book_id=? ORDER BY idx", (bid,))
    if rows:
        ui.show(f"[re-indexing this book for search with {EMBED_MODEL}; one time only]")
        vectors = embed([t for _, t in rows], "document")
        with db_lock:
            db.executemany("UPDATE passages SET embedding=? WHERE book_id=? AND idx=?",
                           [(json.dumps(v), bid, i) for (i, _), v in zip(rows, vectors)])
            db.commit()
    set_setting(f"embed_model_{bid}", EMBED_MODEL)

def read_text_file(path):
    """Read a .txt book in UTF-8, or in an older Russian (Windows-1251, KOI8-R) or Japanese (Shift_JIS,
    EUC-JP) encoding."""
    data = path.read_bytes()
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        pass
    japanese = read_japanese_file(data)
    if japanese is not None:
        return japanese
    # Old Russian files: decode both ways and keep the one that reads like Russian. Real Russian
    # text is mostly lowercase letters; the wrong encoding gives mostly capitals and odd symbols.
    common = set("оеаинтсрвлкмдпуяыьгзбчйхжшюцщэфъё")
    def score(text):
        cyr = [c for c in text if "Ѐ" <= c <= "ӿ"]
        return sum(c in common for c in cyr) / max(1, len(cyr)) if cyr else 0
    candidates = [data.decode(enc, errors="replace") for enc in ("cp1251", "koi8_r")]
    best = max(candidates, key=score)
    return best if score(best) > 0.5 else data.decode("utf-8", errors="replace")

def read_japanese_file(data):
    """Japanese text in Shift_JIS or EUC-JP (Aozora Bunko files are Shift_JIS), or None. Tried before
    the Russian encodings, whose test Shift_JIS can pass; Russian files never decode as Japanese."""
    for enc in ("cp932", "euc_jp"):
        try:
            text = data.decode(enc)
        except UnicodeDecodeError:
            continue
        if detect_language(text[:20000]) == "Japanese":
            return text
    return None

def word_count(text, japanese=False):
    """How long a text is, in words; for Japanese, which has no spaces, in characters per word."""
    return round(len("".join(text.split())) / JA_CHARS_PER_WORD) if japanese else len(text.split())

def split_long(para, japanese=False):
    """Split an over-long paragraph at sentence ends into chunks of about PASSAGE_WORDS words.
    Japanese sentences end at 。！？ (and a closing 」 after them), with no space after."""
    chunks, cur = [], []
    joiner = "" if japanese else " "
    sentences = (re.findall(r"[^。！？]*[。！？]+[」』）)]*|[^。！？]+$", para) if japanese
                 else re.split(r"(?<=[.!?…”’\"»])\s+", para))
    for sent in sentences:
        cur.append(sent)
        if sum(word_count(s, japanese) for s in cur) >= PASSAGE_WORDS:
            chunks.append(joiner.join(cur))
            cur = []
    if cur:
        chunks.append(joiner.join(cur))
    return chunks

def split_book(raw):
    """Split text into (chapter, passage) pairs of roughly PASSAGE_WORDS words."""
    raw = raw.replace("\r\n", "\n")
    m = re.search(r"\*\*\* ?START OF.*?\*\*\*(.*?)\*\*\* ?END OF", raw, re.S | re.I)  # Gutenberg
    if m:
        raw = m.group(1)
    parts_open, chapter, out, buf = {}, "Opening", [], []   # parts_open: rank -> heading
    japanese = detect_language(raw[:20000]) == "Japanese"   # one line per paragraph, no spaces

    def flush():
        if japanese and not out and chapter == "Opening" and sum(map(len, buf)) < 40:
            buf.clear()   # only the title page: not a passage to read and discuss
        if buf:
            out.append((chapter, "\n\n".join(buf)))
            buf.clear()

    for para in (raw.split("\n") if japanese else re.split(r"\n\s*\n", raw)):
        para = " ".join(para.split())
        if not para:
            continue
        if para.startswith(HEADING.strip()):
            flush()
            chapter = para[len(HEADING.strip()):].strip() or chapter
            continue
        if japanese:
            para = JA_SPACED_RE.sub(lambda m: m.group().replace(" ", ""), para)   # "第 一 章" -> "第一章"
        if japanese and len(para) < 40 and "。" not in para and JA_CHAPTER_RE.match(para):
            flush()
            para = JA_TITLED_RE.sub(r"\1 ", para)   # "第一章性風俗の現在" -> "第一章 性風俗の現在"
            m = JA_PART_RE.match(para)
            if m:   # 第一部, 第一章: replaces parts at its level and below
                rank = JA_PART_RANK[m.group(1)]
                parts_open = {r: h for r, h in parts_open.items() if r < rank}
                parts_open[rank] = para
                chapter = CH_SEP.join(h for _, h in sorted(parts_open.items()))
            else:
                if not JA_SCENE_RE.match(para):   # 終章, あとがき: beside the chapters, not inside one
                    parts_open = {r: h for r, h in parts_open.items() if r < JA_PART_RANK["章"]}
                chapter = CH_SEP.join([h for _, h in sorted(parts_open.items())] + [para])
            continue
        # (not a sentence that starts with such a word: "Книга основана на реальных событиях.")
        if len(para) < 80 and CHAPTER_RE.match(para) and not (len(para.split()) >= 4 and para[-1] in ".!?…"):
            flush()
            m = PART_RE.match(para)
            if m:   # "Том первый" / "Часть вторая": replaces parts at its level and below
                rank = PART_RANK[m.group(1).lower()]
                parts_open = {r: h for r, h in parts_open.items() if r < rank}
                parts_open[rank] = para
                chapter = CH_SEP.join(h for _, h in sorted(parts_open.items()))
            else:
                chapter = CH_SEP.join([h for _, h in sorted(parts_open.items())] + [para])
            continue
        long = word_count(para, japanese) > PASSAGE_WORDS * 2
        for piece in (split_long(para, japanese) if long else [para]):
            buf.append(piece)
            if sum(word_count(p, japanese) for p in buf) >= PASSAGE_WORDS:
                flush()
    flush()
    return out

def import_file(book_id, file):
    return save_import(book_id, prepare_import(file))

def prepare_import(file, progress=None):
    """The slow part of importing: read the file, split it into passages and embed them. Nothing is
    saved; save_import does that. progress(done, total) follows the embedding (see embed)."""
    path = resolve_file(file)
    raw = read_pdf(path) if path.suffix.lower() == ".pdf" else read_text_file(path)
    if ("［＃" in raw or "《" in raw) and detect_language(raw[:20000]) == "Japanese":
        import japanese   # Aozora Bunko markup: headings, ruby readings, editor's notes
        raw = japanese.clean_aozora(raw, HEADING, CH_SEP)
    parts = split_book(raw)
    lang = detect_language(" ".join(t for _, t in parts[:40]))
    if sum(word_count(t, lang == "Japanese") for _, t in parts) < 200:
        raise ValueError(f"Found almost no text in {path.name}. If it's a scanned PDF, it needs OCR first.")
    vectors = embed([txt for _, txt in parts], "document", progress)
    return {"path": path, "parts": parts, "vectors": vectors, "language": lang}

def save_import(book_id, prepared):
    """Store a prepared book file as the book's passages and study sections, and start studying it."""
    path, parts, vectors = prepared["path"], prepared["parts"], prepared["vectors"]
    set_setting(f"embed_model_{book_id}", EMBED_MODEL)
    set_setting(f"language_{book_id}", prepared["language"])

    # Group passages into study sections that never cross a chapter boundary.
    sections, start, words = [], 0, 0
    for i, (ch, txt) in enumerate(parts):
        if i > start and (ch != parts[i - 1][0] or words >= SECTION_WORDS):
            sections.append((start, i - 1, parts[start][0]))
            start, words = i, 0
        words += word_count(txt, prepared["language"] == "Japanese")
    sections.append((start, len(parts) - 1, parts[start][0]))

    with db_lock:
        db.execute("DELETE FROM passages WHERE book_id=?", (book_id,))
        db.execute("DELETE FROM sections WHERE book_id=?", (book_id,))
        db.execute("UPDATE books SET overview='', pos=0 WHERE id=?", (book_id,))
        db.execute("DELETE FROM settings WHERE key=?", (f"cur_passage_{book_id}",))
        db.executemany("INSERT INTO passages VALUES (?,?,?,?,?)",
                       [(book_id, i, ch, txt, json.dumps(v))
                        for i, ((ch, txt), v) in enumerate(zip(parts, vectors))])
        db.executemany("INSERT INTO sections(book_id, idx, start, end, chapter, skip) VALUES (?,?,?,?,?,?)",
                       [(book_id, i, s, e, ch, int(is_back_matter(ch)))
                        for i, (s, e, ch) in enumerate(sections)])
        db.commit()
    start_study()
    headings = len({ch for ch, _ in parts})
    return (f"Imported {path.name}: {len(parts)} passages under {headings} headings (chapters plus "
            f"front and back matter such as contents, parts, notes, index). "
            f"Studying it in the background ({len(sections)} sections). You have NOT read any of "
            f"it yet: don't describe or quote its content. Tell the user to type /next to begin.")

# ---------- studying the book ----------
study_lock = threading.Lock()
study_busy = threading.Event()   # set only while a background study request is with the model
_study_wait = True               # pause studying while the user is chatting (off for the nightly job)
_study_cancel = threading.Event()
_study_http = None               # connection of the running study request, so chat can cut it
study_about = None               # what the running study request is for, while study_busy is set:
                                 # {"book_id", "section", "chapter"} or {"book_id", "guide": True}

class StudyInterrupted(Exception):
    """A background study request was cancelled because the user started chatting."""

def study_ask(prompt, format=None, what=None, about=None):
    """A model call for background studying (the study loop decides when a step may start).
    interrupt_study() cancels it mid-request, so the user never waits behind it. about says what
    it's for (see study_about), for a UI to show."""
    global _study_http, study_about
    if _study_wait and not _protect and (_chat_busy or _typed or _last_key > _step_started):
        raise StudyInterrupted   # the user started typing since this step began
    if what and _study_wait and _announce:   # replaces the "You:" prompt while it studies
        prefix = "Study session: studying" if _session_book is not None else "Studying"
        ui.notice(f"{prefix} {what}. Press any key to stop and chat.", hide_prompt=True)
    _study_cancel.clear()
    body = {"model": CHAT_MODEL, "stream": True, "think": False, "options": OPTIONS,
            "messages": [{"role": "user", "content": prompt}]}
    if format:
        body["format"] = format
    parts = []
    study_about = about
    study_busy.set()
    try:
        off = lambda: _study_cancel.is_set() or (_on_target and _target_off.is_set())
        with httpx.Client(base_url=OLLAMA_URL, timeout=httpx.Timeout(None, connect=10),
                          event_hooks=stop_hooks(off, StudyInterrupted)) as client:
            _study_http = client
            if off():
                raise StudyInterrupted
            with client.stream("POST", "/api/chat", json=body) as r:
                r.raise_for_status()
                for line in r.iter_lines():
                    if _study_cancel.is_set():
                        raise StudyInterrupted
                    if line:
                        chunk = json.loads(line)
                        if "error" in chunk:
                            raise RuntimeError(chunk["error"])
                        parts.append(chunk.get("message", {}).get("content", ""))
    except StudyInterrupted:
        raise
    except Exception:
        if _study_cancel.is_set():   # the connection was cut on purpose
            raise StudyInterrupted from None
        raise
    finally:
        _study_http = None
        study_busy.clear()
        study_about = None
    return "".join(parts).strip()

def interrupt_study():
    """Cancel a running background study request (Ollama stops when the connection closes).
    A section being studied for /jump or /next is protected and keeps going."""
    if study_busy.is_set() and not _protect:
        _study_cancel.set()
        client = _study_http
        if client is not None:
            try:
                client.close()
            except Exception:
                pass

_last_activity = 0.0   # time.time() of the user's last input or the buddy's last reply
_last_key = 0.0        # time.time() of the user's last keystroke
_chat_busy = False     # the buddy is answering the user right now
_session_book = None   # book id during a /study session: study nonstop until that book is done
_target = None         # (book id, section idx, announce): study this section right away
_target_off = threading.Event()    # the user cancelled that study (see cancel_target)
_on_target = False     # the running step is a target section
_target_done = threading.Event()   # set when the target section's study ends (done or cancelled)
_step_started = 0.0    # when the current study step began (keystrokes after it cancel it)
_announce = True       # print a notice when a study step starts
_protect = False       # the running step is a /jump or /next section: typing can't cancel it
_typed = []            # what the user has typed so far on the current line
_at_prompt = False     # waiting for the user's input (so notices redraw the prompt)
_prompt_hidden = False # a study notice is showing instead of the "You:" prompt
_pending_study = None  # set by read_next / go_to: the section they started studying, if any
_from_command = False  # the /next or /jump command is running (its studies are protected)

def touch():
    global _last_activity
    _last_activity = time.time()

def user_active():
    """Should the study loop hold off before starting a step?
    - Always while the user is typing or the buddy is answering.
    - Otherwise not for a /jump or /next section, nor during a /study session.
    - Otherwise until IDLE_BEFORE_STUDY_SEC after the user's last input or the buddy's last reply;
      then it studies section after section until the user types again."""
    if _chat_busy:
        return True
    if _target is not None:   # a /jump or /next section: start it now
        return False
    if _typed:
        return True
    if _session_book is not None:
        return False
    return time.time() - _last_activity < IDLE_BEFORE_STUDY_SEC

def study_now(bid, idx, protect=False):
    """Study this section right away, unless it's studied or back matter. protect=True (the /next
    and /jump commands): typing can't cancel it, and their own wait line shows the progress.
    Returns the section's display name if a study was started, else None."""
    global _target
    row = q("SELECT chapter FROM sections WHERE book_id=? AND idx=? AND notes IS NULL AND skip=0",
            (bid, idx))
    if not row:
        return None
    _target_done.clear()
    _target_off.clear()
    _target = (bid, idx, protect)
    start_study()
    return f"section {idx + 1} ({row[0][0].rsplit(CH_SEP, 1)[-1]})"

def cancel_target():
    """Stop studying the section that /jump or /next is waiting for."""
    global _target, _protect
    _target_off.set()   # also stops a step that's just about to start
    _target, _protect = None, False
    touch()
    interrupt_study()

def end_session_by_key():
    """The user started typing during a /study session: stop it and cancel the running section."""
    global _session_book
    _session_book = None
    interrupt_study()
    ui.notice("Study session stopped. Type /study to continue it.")

def start_session(book=""):
    """Start a /study session on a book. Returns a message for the user."""
    global _session_book
    bid, name = find_book(book)
    left = q("SELECT COUNT(*) FROM sections WHERE book_id=? AND notes IS NULL AND skip=0", (bid,))[0][0]
    if not q("SELECT 1 FROM sections WHERE book_id=?", (bid,)):
        return f"#{bid} '{name}' has no file attached, so there's nothing to study."
    if not left and q("SELECT overview FROM books WHERE id=?", (bid,))[0][0]:
        return f"#{bid} '{name}' is already fully studied."
    _session_book = bid
    start_study()
    return (f"Study session started on #{bid} '{name}': {left} sections left. Studying nonstop until "
            f"the book is done. Your next keystroke stops the session.")

def stop_session():
    global _session_book
    was, _session_book = _session_book, None
    return ("Study session stopped. Type /study to continue it." if was
            else "No study session running.")

def finish_session_if_done():
    """End the /study session once its book is fully studied (writing the reader's guide first)."""
    global _session_book
    bid = _session_book
    if bid is None or q("SELECT 1 FROM sections WHERE book_id=? AND notes IS NULL AND skip=0", (bid,)):
        return
    if not q("SELECT overview FROM books WHERE id=?", (bid,))[0][0]:
        write_overview(bid)   # may raise StudyInterrupted; the caller retries
    _session_book = None
    name = q("SELECT title FROM books WHERE id=?", (bid,))[0][0]
    ui.notice(f"Study session done: #{bid} '{name}' is fully studied, reader's guide written.")

def study_section(bid, idx, start, end, chapter, call=None):
    """Write notes + label for one section. call=ask studies it right now, for the user's question."""
    call = call or study_ask
    rows = q("SELECT title FROM books WHERE id=?", (bid,))
    if not rows:
        return   # the book was removed
    title = rows[0][0]
    prev = q("SELECT notes FROM sections WHERE book_id=? AND idx<? AND notes IS NOT NULL "
             "ORDER BY idx DESC LIMIT 2", (bid, idx))
    text = "\n\n".join(t for (t,) in q("SELECT text FROM passages WHERE book_id=? AND idx "
                                       "BETWEEN ? AND ? ORDER BY idx", (bid, start, end)))
    shown = chapter.rsplit(CH_SEP, 1)[-1]
    kw = {"what": f"section {idx + 1} ({shown}) of #{bid} '{title}'",
          "about": {"book_id": bid, "section": idx + 1, "chapter": shown}} if call is study_ask else {}
    out = json.loads(call(f"""You are reading '{title}' closely so you can discuss it with a friend later.
Your notes on the part just before this (for context):
{chr(10).join(n for (n,) in reversed(prev)) or '(this is the start of the book)'}

Read the part below ({chapter}, passages {start + 1}-{end + 1}) and return JSON with:
- notes: study notes in English, 150-250 words:
  - What happens, or what is argued, in order.
  - Characters or key concepts introduced or developed.
  - One or two short notable quotes, verbatim (in the book's original language).
  - 2-3 good discussion questions about this part.
- label: {label_rule(bid)}

TEXT:
{text}""", format=STUDY_SCHEMA, **kw))
    q("UPDATE sections SET notes=?, label=? WHERE book_id=? AND idx=?",
      (out["notes"], clean_label(out["label"]), bid, idx))

LABEL_EXAMPLES = {"English": "Mara's nightly climb to the lamp",
                  "Russian": "Ночные подъёмы Мары к маяку",
                  "Ukrainian": "Нічні підйоми Мари до маяка",
                  "Japanese": "マラが毎晩灯台に上る"}

def label_rule(bid):
    """How to write a section label, in the book's own language (notes stay in English)."""
    lang = book_language(bid)
    return (f"a table-of-contents phrase of 3-8 words, written in {lang}, saying what this part "
            f"is about, e.g. \"{LABEL_EXAMPLES.get(lang, LABEL_EXAMPLES['English'])}\". "
            f"Name the situation, not the outcome.")

def detect_language(text):
    """Guess a book's language from its letters: kana and kanji -> Japanese; Cyrillic -> Russian (or
    Ukrainian); else English."""
    letters = [c for c in text if c.isalpha()]
    kana = sum("぀" <= c <= "ヿ" for c in letters)
    kanji = sum("㐀" <= c <= "鿿" or "豈" <= c <= "﫿" for c in letters)
    if kana + kanji > len(letters) / 2 and kana > (kana + kanji) * 0.1:   # (kanji alone: Chinese)
        return "Japanese"
    cyrillic = [c for c in letters if "Ѐ" <= c <= "ӿ"]
    if len(cyrillic) < len(letters) / 2:
        return "English"
    ukrainian = sum(c in "іїєґІЇЄҐ" for c in cyrillic)
    return "Ukrainian" if ukrainian > len(cyrillic) * 0.01 else "Russian"

def book_language(bid):
    """The book's language, detected from its text the first time it's needed."""
    lang = get_setting(f"language_{bid}")
    if not lang:
        sample = " ".join(t for (t,) in q("SELECT text FROM passages WHERE book_id=? "
                                          "ORDER BY idx LIMIT 40", (bid,)))
        lang = detect_language(sample) if sample else "English"
        set_setting(f"language_{bid}", lang)
    return lang

def reply_language(bid):
    """The language replies about this book are written in: the book's own, unless the user chose another."""
    return get_setting(f"reply_language_{bid}") or book_language(bid)

def relabel_in_book_language():
    """Clear labels written in English for non-English books, so they're rewritten (from notes)."""
    for (bid,) in q("SELECT DISTINCT book_id FROM sections WHERE label IS NOT NULL"):
        if book_language(bid) in ("Russian", "Ukrainian"):
            stale = [idx for idx, label in q("SELECT idx, label FROM sections WHERE book_id=? AND "
                                            "label IS NOT NULL", (bid,))
                     if not any("Ѐ" <= c <= "ӿ" for c in label)]
            for idx in stale:
                q("UPDATE sections SET label=NULL WHERE book_id=? AND idx=?", (bid, idx))
STUDY_SCHEMA = {"type": "object", "properties": {"notes": {"type": "string"},
                                                 "label": {"type": "string"}},
                "required": ["notes", "label"]}

def clean_label(label):
    return " ".join(label.strip().strip('"\'.').split())[:80]

def label_section(bid, idx, notes):
    """Write a label for a section studied before labels existed (from its notes, no re-reading)."""
    label = study_ask(f"Here are study notes on one part of a book. Reply with only "
                      f"{label_rule(bid)}\n\n{notes}")
    q("UPDATE sections SET label=? WHERE book_id=? AND idx=?", (clean_label(label), bid, idx))

def write_overview(bid):
    title = q("SELECT title FROM books WHERE id=?", (bid,))[0][0]
    notes = [n for (n,) in q("SELECT notes FROM sections WHERE book_id=? AND skip=0 "
                             "AND notes IS NOT NULL ORDER BY idx", (bid,))]
    while sum(len(n.split()) for n in notes) > 6000:   # condense long books in rounds
        groups, cur = [], []
        for n in notes:
            cur.append(n)
            if sum(len(x.split()) for x in cur) > 4000:
                groups.append(cur)
                cur = []
        if cur:
            groups.append(cur)
        notes = [study_ask("Condense these consecutive study notes on a book into one summary of at "
                     "most 300 words, keeping the order:\n\n" + "\n\n".join(g)) for g in groups]
    if SPOILER_SAFE:
        brief = """write a reader's guide of at most 350 words WITHOUT SPOILERS: genre and style,
the premise as set up at the start, the main characters or concepts as first introduced, and the
big themes and questions to watch for while reading. Do not reveal later plot events, twists, or
the ending."""
    else:
        brief = """write a reader's guide of at most 400 words: what kind of book it is and its
central question or thesis, how the book is structured (what each major part does), the key
concepts and how they build on each other, and where the book ends up (its conclusions)."""
    overview = study_ask(f"""From these notes on '{title}', {brief}

NOTES:
{chr(10).join(notes)}""", what=f"the reader's guide for '{title}'", about={"book_id": bid, "guide": True})
    q("UPDATE books SET overview=? WHERE id=?", (overview or "(no guide written)", bid))

STUDY_STEPS = [   # in order; each query re-runs every time, so a cancelled step is retried later
    ("""SELECT s.book_id, s.idx, s.start, s.end, s.chapter FROM sections s
        JOIN books b ON b.id=s.book_id WHERE s.notes IS NULL AND s.skip=0
        ORDER BY b.id=? DESC, b.status='reading' DESC, b.priority DESC, s.book_id, s.idx
        LIMIT 1""", study_section),
    ("""SELECT book_id, idx, notes FROM sections WHERE notes IS NOT NULL AND label IS NULL
        ORDER BY book_id=? DESC, book_id, idx LIMIT 1""", label_section),
    ("""SELECT id FROM books b WHERE overview='' AND
        EXISTS(SELECT 1 FROM sections s WHERE s.book_id=b.id) AND
        NOT EXISTS(SELECT 1 FROM sections s WHERE s.book_id=b.id AND s.notes IS NULL AND s.skip=0)
        ORDER BY id=? DESC LIMIT 1""", write_overview),
]

def current_section():
    """The unstudied section holding the passage the user last read in the current book, if any."""
    bid = current_book_id()
    if not bid:
        return None
    p = max(q("SELECT pos FROM books WHERE id=?", (bid,))[0][0] - 1, 0)
    row = q("SELECT book_id, idx, start, end, chapter FROM sections WHERE book_id=? AND start<=? "
            "AND end>=? AND notes IS NULL AND skip=0", (bid, p, p))
    return row[0] if row else None

def next_step():
    """The next study step as (function, args, is_target, announce, protect), or None if done.
    - A /jump or /next section (or one the model moved you to) comes first.
    - A /study session, or the nightly job: the whole book, section after section.
    - Otherwise (chat): only your current section, if it isn't studied yet."""
    global _target
    if _target is not None:
        bid, idx, protect = _target
        _target = None
        row = q("SELECT book_id, idx, start, end, chapter FROM sections WHERE book_id=? AND idx=? "
                "AND notes IS NULL", (bid, idx))
        if row:
            return study_section, row[0], True, not protect, protect
        _target_done.set()
    if _session_book is not None or not _study_wait:
        for sql, fn in STUDY_STEPS:
            row = q(sql, (_session_book or current_book_id() or 0,))
            if row:
                return fn, row[0], False, True, False
        return None
    cur = current_section()
    if cur:
        return study_section, cur, False, True, False
    for sql, fn in STUDY_STEPS[1:]:   # cheap follow-ups: labels from notes, a finished book's guide
        row = q(sql, (current_book_id() or 0,))
        if row:
            return fn, row[0], False, True, False
    return None

def study_pending(wait_for_idle=True, run_step=None):
    """The study loop: wait for the right moment, do one step, repeat until everything is studied.
    run_step(fn, args), if given, runs each step (the nightly job uses it to show progress)."""
    global _study_wait, _step_started, _announce, _protect, _on_target
    if not study_lock.acquire(blocking=False):
        return   # already studying in another thread
    _study_wait = wait_for_idle
    try:
        while True:
            while _study_wait and user_active():
                time.sleep(0.3)
            try:
                finish_session_if_done()
            except StudyInterrupted:
                continue
            pick = next_step()
            if pick is None:
                ui.idle()   # nothing left to study: back to the chat prompt
                break
            fn, args, is_target, _announce, _protect = pick
            _on_target = is_target
            _step_started = time.time()
            try:
                if run_step:
                    run_step(fn, args)
                else:
                    fn(*args)
            except StudyInterrupted:
                pass   # the user started typing; the loop waits, then retries what's left
            finally:
                _protect = False
                if is_target:
                    _target_done.set()
    except Exception as e:
        ui.failed("study", e)
    finally:
        study_lock.release()
        if _target is not None:   # a /jump or /next arrived just as the loop was finishing
            start_study()

def start_study():
    threading.Thread(target=study_pending, daemon=True).start()

def cosine(a, b):
    dot = sum(x * y for x, y in zip(a, b))
    return dot / (math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b)))

def compact(text):
    """Text for the screen: no blank lines between paragraphs. (Stored text keeps them.)"""
    return re.sub(r"\n(?:[^\S\n]*\n)+", "\n", text)

# ---------- data: what the lists below (and the web server) show ----------
# Read-only unless the name says otherwise. Passage, section and chapter positions are 0-based here.
def books_data():
    """The reading list, in order."""
    rows = q("""SELECT b.id, b.title, b.author, b.status, b.priority, b.pos, b.progress,
                       (SELECT COUNT(*) FROM passages p WHERE p.book_id=b.id),
                       (SELECT COUNT(*) FROM sections s WHERE s.book_id=b.id AND s.skip=0),
                       (SELECT COUNT(*) FROM sections s WHERE s.book_id=b.id AND s.skip=0
                                                          AND s.notes IS NOT NULL)
                FROM books b ORDER BY b.status='finished', b.priority DESC, b.id""")
    keys = ("id", "title", "author", "status", "priority", "pos", "progress", "passages", "sections", "studied")
    cur = current_book_id()
    return [{**dict(zip(keys, r)), "current": r[0] == cur} for r in rows]

def book_counts(bid):
    """What removing a book would delete: {what: how many}."""
    return {label: q(f"SELECT COUNT(*) FROM {table} WHERE book_id=?", (bid,))[0][0]
            for label, table in (("passages", "passages"), ("study sections", "sections"),
                                 ("reading tasks", "tasks"), ("journal entries", "journal"),
                                 ("chat messages", "messages"), ("saved words", "words"),
                                 ("personal notes", "passage_notes"))}

def sections_data(bid, show_ahead=False):
    """A book's study sections. state: studied, unstudied, back_matter, or hidden (spoiler-safe mode:
    the label is left out)."""
    rows = q("SELECT idx, start, end, chapter, notes, label, skip FROM sections WHERE book_id=? "
             "ORDER BY idx", (bid,))
    if not rows:
        return []
    pos = q("SELECT pos FROM books WHERE id=?", (bid,))[0][0]
    talked = dict(q("SELECT section, COUNT(*) FROM messages WHERE book_id=? AND section IS NOT NULL "
                    "GROUP BY section", (bid,)))
    out = []
    for idx, start, end, chapter, notes, label, skip in rows:
        part, chap = chapter.rsplit(CH_SEP, 1) if CH_SEP in chapter else ("", chapter)
        here = start <= pos <= end or (pos > end and idx == len(rows) - 1)
        state = ("back_matter" if skip else "unstudied" if notes is None else
                 "hidden" if SPOILER_SAFE and start > pos and not show_ahead and not here else "studied")
        out.append({"idx": idx, "start": start, "end": end, "part": part, "chapter": chap, "state": state,
                    "label": label if state == "studied" else None, "discussed": talked.get(idx, 0),
                    "here": here})
    return out

def chapters_data(bid):
    """A book's chapters, with where each starts."""
    rows = q("SELECT chapter, MIN(idx), COUNT(*) FROM passages WHERE book_id=? "
             "GROUP BY chapter ORDER BY MIN(idx)", (bid,))
    return [{"chapter": ch, "start": i, "passages": n} for ch, i, n in rows]

def passage_data(bid, idx):
    """One passage, with its title (head); None if the book has no such passage. Doesn't move the
    user's place or use the model."""
    rows = q("SELECT b.title, p.chapter, p.text, (SELECT COUNT(*) FROM passages WHERE book_id=b.id) "
             "FROM books b JOIN passages p ON p.book_id=b.id WHERE b.id=? AND p.idx=?", (bid, idx))
    if not rows:
        return None
    name, chapter, text, total = rows[0]
    sec = q("SELECT idx FROM sections WHERE book_id=? AND start<=? AND end>=?", (bid, idx, idx))
    return {"book_id": bid, "book": name, "idx": idx, "total": total, "chapter": chapter,
            "section": sec[0][0] if sec else None, "text": text,
            "head": passage_title(bid, name, idx, chapter, total)}

def search_passages(bid, text, limit=5):
    """The first passages of a book, in book order, that contain text exactly (same case, same
    characters), and how many contain it in all. Each result has the text around the first match,
    split into before/match/after, to show on one line. Only reads."""
    text = " ".join(text.split())   # passages have single spaces inside paragraphs
    if not text:
        return {"count": 0, "results": []}
    count = q("SELECT COUNT(*) FROM passages WHERE book_id=? AND instr(text, ?) > 0", (bid, text))[0][0]
    rows = q("SELECT idx, chapter, text FROM passages WHERE book_id=? AND instr(text, ?) > 0 "
             "ORDER BY idx LIMIT ?", (bid, text, limit))
    # Japanese characters are about twice as wide, so less context fits on the line.
    before_n, after_n = (12, 40) if is_japanese(text) else (40, 90)
    results = []
    for idx, chapter, body in rows:
        body = " ".join(body.split())
        at = body.find(text)
        start, end = max(0, at - before_n), min(len(body), at + len(text) + after_n)
        before, after = body[start:at], body[at + len(text):end]
        if start > 0 and " " in before and not is_japanese(before):
            before = before[before.index(" ") + 1:]   # start at a whole word
        if end < len(body) and " " in after.strip() and not is_japanese(after):
            after = after[:after.rstrip().rindex(" ")]   # and end at one
        results.append({"passage": idx + 1, "chapter": chapter, "before": ("…" if start > 0 else "") + before,
                        "match": text, "after": after + ("…" if end < len(body) else "")})
    return {"count": count, "results": results}

def words_data(bid, idx):
    """The words saved under a passage. notes is None if a word isn't explained yet. For Japanese
    entries, kind is "word" or "phrase", and form is the word as it appears in the passage (a word
    itself is saved in its dictionary form); both are None for other languages."""
    return [{"id": i, "word": w, "notes": n, "form": f, "kind": k} for i, w, n, f, k in q(
        "SELECT id, word, notes, form, kind FROM words WHERE book_id=? AND passage=? ORDER BY id",
        (bid, idx))]

def notes_data(bid, idx):
    """The user's own notes on a passage, oldest first. added: "YYYY-MM-DD HH:MM" (None if unknown)."""
    return [{"id": i, "text": t, "added": a} for i, t, a in q(
        "SELECT id, text, added FROM passage_notes WHERE book_id=? AND passage=? ORDER BY id", (bid, idx))]

def history_data(bid, idx):
    """The discussion of a passage, oldest first. idx is None for a book without a file; bid is also
    None for talk before there's a book."""
    return [{"id": i, "ts": ts, "role": role, "text": shown_message(role, content),
             "proactive": bool(proactive)} for i, ts, role, content, proactive in q(
        "SELECT id, ts, role, content, proactive FROM messages WHERE book_id IS ? AND passage IS ? "
        "ORDER BY id", (bid, idx))]

def shown_message(role, content):
    """A message as the user sees it (/next sends an opener they never typed)."""
    return "(read the next passage)" if role == "user" and content.startswith(NEXT_OPENER[:30]) else content

def tasks_data():
    """Active reading tasks."""
    keys = ("id", "book_id", "title", "days", "time", "goal")
    return [dict(zip(keys, r)) for r in q(
        "SELECT t.id, b.id, b.title, t.days, t.time, t.goal FROM tasks t JOIN books b "
        "ON b.id=t.book_id WHERE t.active=1 ORDER BY t.time")]

def save_note(bid, idx, text):
    """Save one of the user's own notes. Returns its id."""
    return insert("INSERT INTO passage_notes(book_id, passage, text, added) VALUES (?,?,?,?)",
                  (bid, idx, text, now()))

def _delete(table, found, item):
    """Delete the row with this id if it's in found (so only from the passage it was looked up in)."""
    row = next((r for r in found if r["id"] == item), None)
    if row:
        q(f"DELETE FROM {table} WHERE id=?", (item,))
    return row

def delete_word(bid, idx, wid):
    """Delete a word saved under this passage. Returns it, or None if it isn't there."""
    return _delete("words", words_data(bid, idx), wid)

def delete_note(bid, idx, nid):
    """Delete a note on this passage. Returns it, or None if it isn't there."""
    return _delete("passage_notes", notes_data(bid, idx), nid)

def delete_message(bid, idx, mid):
    """Delete a message of this passage's discussion. Returns it, or None if it isn't there."""
    return _delete("messages", history_data(bid, idx), mid)

def clip(text):
    return text if len(text) <= 60 else text[:60] + "..."

# ---------- tools the model can call ----------
def add_book(title: str, author: str = "", file: str = "", priority: int = 0,
             start_now: bool = False) -> str:
    """Add a book to the reading list.

    Args:
        title: The book's title.
        author: The author, if known.
        file: Optional path to the book as a .txt or .pdf file, so you can study it and read it passage by passage.
        priority: Higher numbers are read sooner. Default 0.
        start_now: True if the user wants to start reading it now (makes it the current book).

    Returns:
        Confirmation text.
    """
    same = q("SELECT id FROM books WHERE lower(title)=lower(?) AND lower(coalesce(author,''))=lower(?)",
             (title, author))
    if same:
        return f"'{title}' is already on the list as #{same[0][0]}."
    if file:
        resolve_file(file)   # fail before adding if the file isn't there
    bid = insert("INSERT INTO books(title, author, added, priority) VALUES (?,?,?,?)",
                 (title, author, today(), priority))
    msg = f"Added #{bid} '{title}'."
    if file:
        try:
            msg += " " + import_file(bid, file)
        except Exception as e:
            msg += f" But couldn't import the file: {e}"
    else:
        msg += " (no file attached)"
    if start_now or current_book_id() is None:
        msg += " " + start_book(f"#{bid}")
    return msg

def add_prepared_book(title, author, prepared, start_now=False):
    """Add a book whose file prepare_import has already read (the web server imports in two steps, so
    the slow part doesn't hold up chat). Returns the new book's id."""
    if q("SELECT id FROM books WHERE lower(title)=lower(?) AND lower(coalesce(author,''))=lower(?)",
         (title, author)):
        raise ValueError(f"'{title}' is already on the list.")
    bid = insert("INSERT INTO books(title, author, added, priority) VALUES (?,?,?,?)",
                 (title, author, today(), 0))
    save_import(bid, prepared)
    if start_now or current_book_id() is None:
        start_book(f"#{bid}")
    return bid

def attach_file(file: str, book: str = "") -> str:
    """Attach a .txt or .pdf copy of a book that is already on the list (replaces any earlier file).

    Args:
        file: Path to the .txt or .pdf file.
        book: The book's id (e.g. 3 or #3) or title. Empty means the current book.

    Returns:
        Confirmation text.
    """
    bid, name = find_book(book)
    return f"#{bid} '{name}': " + import_file(bid, file)

def list_books() -> str:
    """List the reading list with status, priority, position, and how much of each book you've studied.

    Returns:
        One line per book.
    """
    rows = books_data()
    if not rows:
        return "The reading list is empty."
    lines = []
    for b in rows:
        where = f"passage {b['pos']}/{b['passages']}" if b["passages"] else (b["progress"] or "no position yet")
        study = f", studied {b['studied']}/{b['sections']} sections" if b["sections"] else ""
        mark = " (current)" if b["current"] else ""
        lines.append(f"- #{b['id']} {b['title']}{' by ' + b['author'] if b['author'] else ''}: {b['status']}, "
                     f"priority {b['priority']}, {where}{study}{mark}")
    return "\n".join(lines)

def start_book(book: str) -> str:
    """Make a book the current book and mark it as being read.

    Args:
        book: The book's id (e.g. 3 or #3) or title.

    Returns:
        Confirmation text.
    """
    bid, name = find_book(book)
    q("UPDATE books SET status='reading' WHERE id=?", (bid,))
    set_setting("current_book", bid)
    return f"Now reading #{bid} '{name}'."

def set_book_status(book: str, status: str) -> str:
    """Change a book's status.

    Args:
        book: The book's id (e.g. 3 or #3) or title.
        status: One of queued, reading, paused, finished.

    Returns:
        Confirmation text.
    """
    if status not in ("queued", "reading", "paused", "finished"):
        return "Status must be queued, reading, paused, or finished."
    bid, name = find_book(book)
    q("UPDATE books SET status=? WHERE id=?", (status, bid))
    if status in ("finished", "paused") and bid == current_book_id():
        set_setting("current_book", "")
    return f"#{bid} '{name}' is now {status}."

def remove_book(book: str, confirmed: bool = False) -> str:
    """Permanently delete a book from the reading list together with everything about it: its text,
    your study notes and reader's guide, its reading tasks, journal entries, and chat about it.
    First call with confirmed=False to see what would be deleted and ask the user. Only call again
    with confirmed=True after the user has clearly said yes in their latest message.

    Args:
        book: The book's id (e.g. 3 or #3) or title.
        confirmed: True only after the user confirmed the deletion.

    Returns:
        What will be or was deleted.
    """
    bid, name = find_book(book)
    summary = ", ".join(f"{n} {label}" for label, n in book_counts(bid).items())
    if not confirmed:
        return (f"Not deleted yet. Removing #{bid} '{name}' would permanently delete: {summary}, plus "
                f"its reader's guide and discussion memory. Ask the user to confirm.")
    with db_lock:
        for table in ("passages", "sections", "tasks", "journal", "messages", "words",
                      "passage_notes"):
            db.execute(f"DELETE FROM {table} WHERE book_id=?", (bid,))
        db.execute("DELETE FROM books WHERE id=?", (bid,))
        db.execute("DELETE FROM settings WHERE key IN (?,?,?,?,?)",
                   (f"embed_model_{bid}", f"language_{bid}", f"reply_language_{bid}",
                    f"disc_section_{bid}", f"cur_passage_{bid}"))
        db.commit()
    if current_book_id() == bid:
        set_setting("current_book", "")
    return (f"Removed #{bid} '{name}' and {summary}. The book file itself (if any) was not touched. "
            f"Your general reader profile is kept.")

def set_priority(book: str, priority: int) -> str:
    """Change a book's priority on the reading list.

    Args:
        book: The book's id (e.g. 3 or #3) or title.
        priority: Higher numbers are read sooner.

    Returns:
        Confirmation text.
    """
    bid, name = find_book(book)
    q("UPDATE books SET priority=? WHERE id=?", (priority, bid))
    return f"#{bid} '{name}' now has priority {priority}."

def set_reply_language(language: str = "", book: str = "") -> str:
    """Choose which language you reply in when discussing a book (e.g. the user says "reply in English"
    or "давай по-русски"). It's remembered for that book.

    Args:
        language: The language to reply in, in English, e.g. "English" or "Russian". Empty to go back
            to the default, the book's own language.
        book: The book's id (e.g. 3 or #3) or title. Default: the current book.

    Returns:
        Confirmation text.
    """
    bid, name = find_book(book)
    language = language.strip().capitalize()
    if not language or language == book_language(bid):
        set_setting(f"reply_language_{bid}", "")
        return f"Replies about #{bid} '{name}' are now in {book_language(bid)}, the book's own language."
    set_setting(f"reply_language_{bid}", language)
    return f"Replies about #{bid} '{name}' are now in {language}."

NUMBERED_RE = re.compile(r"(?:chapter|глава|розділ)\s+[\w-]+|[IVXLC]+(?=\.?$)", re.I)   # "Chapter 3", "IV"

def chapter_place(bid, idx, chapter):
    """For a part without a chapter number (a preface, an index): where it falls among the numbered
    chapters, e.g. " (before Глава 1)". Empty for numbered chapters and books without them."""
    number = lambda ch: NUMBERED_RE.match(ch.rsplit(CH_SEP, 1)[-1])
    if number(chapter):
        return ""
    before = after = None
    for start, ch in q("SELECT MIN(idx), chapter FROM passages WHERE book_id=? GROUP BY chapter "
                       "ORDER BY 1", (bid,)):
        m = number(ch)
        if m and start < idx:
            before = m.group()
        elif m and after is None:
            after = m.group()
    if before:
        return f" (after {before})"
    return f" (before {after})" if after else ""

def passage_title(bid, name, idx, chapter, total):
    """The title shown above a passage: book, chapter (its number is part of the heading), section, passage."""
    sec = q("SELECT idx FROM sections WHERE book_id=? AND start<=? AND end>=?", (bid, idx, idx))
    count = q("SELECT COUNT(*) FROM sections WHERE book_id=?", (bid,))[0][0]
    section = f" · section {sec[0][0] + 1}/{count}" if sec else ""
    return f"{name} · {chapter}{chapter_place(bid, idx, chapter)}{section} · passage {idx + 1}/{total}"

def read_next(count: int = 1) -> str:
    """Show the user the next passage(s) of the current book and move their place forward.

    Args:
        count: How many passages to show. Default 1.

    Returns:
        The passage text (already shown to the user).
    """
    bid, name = find_book()
    pos = next_passage(bid)
    rows = q("SELECT idx, chapter, text FROM passages WHERE book_id=? AND idx>=? ORDER BY idx LIMIT ?",
             (bid, pos, max(1, count)))
    total = q("SELECT COUNT(*) FROM passages WHERE book_id=?", (bid,))[0][0]
    if not total:
        return (f"#{bid} '{name}' has no file attached. Ask the user to read on their own and tell you "
                f"where they are, or to attach a .txt or .pdf file.")
    if not rows:
        return f"That was the end of #{bid} '{name}'. Suggest marking it finished."
    out = [f"[{name} · {ch} · passage {i + 1}/{total}]\n{t}" for i, ch, t in rows]
    q("UPDATE books SET pos=? WHERE id=?", (rows[-1][0] + 1, bid))
    set_discussion_section(bid, rows[-1][0])
    set_setting(f"cur_passage_{bid}", rows[-1][0])
    text = "\n\n".join(out)
    ui.passages([passage_data(bid, i) for i, _, _ in rows])
    # Study the section this passage belongs to now, if it isn't yet. The /next command waits
    # for it (any key skips); when the model calls this tool, it runs after the reply.
    global _pending_study
    last = rows[-1][0]
    sec = q("SELECT idx FROM sections WHERE book_id=? AND start<=? AND end>=?", (bid, last, last))
    _pending_study = study_now(bid, sec[0][0], protect=_from_command) if sec else None
    return text

def go_to(chapter: str = "", section: int = 0, passage: int = 0, after_chapter: bool = False) -> str:
    """Move the user's place in the current book (one with a file) to a chapter, section, or passage.

    Args:
        chapter: Chapter heading to go to, e.g. "Chapter 3" (a fragment is fine).
        section: Section number to go to (1-based, as shown by the sections tool). Used when chapter is empty.
        passage: Passage number to go to (1-based). Used when chapter and section are empty.
        after_chapter: True to go to the end of that chapter, e.g. when the user says they finished it on paper.

    Returns:
        Confirmation text.
    """
    bid, name = find_book()
    if section and not chapter:
        rows = q("SELECT start, label, chapter FROM sections WHERE book_id=? AND idx=?",
                 (bid, section - 1))
        if not rows:
            return f"#{bid} '{name}' has no section {section}. Call sections to see the list."
        idx, label = rows[0][0], f"section {section} ({rows[0][1] or rows[0][2]})"
    elif chapter:
        rows = q("SELECT MIN(idx), MAX(idx), chapter FROM passages WHERE book_id=? AND chapter LIKE ?",
                 (bid, f"%{chapter}%"))
        if rows[0][0] is None:
            return f"No chapter matching '{chapter}' in #{bid} '{name}'. Call chapters to see the list."
        first, last, label = rows[0]
        idx = last + 1 if after_chapter else first
        label = f"the end of {label}" if after_chapter else label
    else:
        idx, label = max(0, passage - 1), f"passage {passage}"
    q("UPDATE books SET pos=? WHERE id=?", (idx, bid))
    set_discussion_section(bid, idx)
    set_setting(f"cur_passage_{bid}", idx)
    place = passage_data(bid, idx)
    if place:
        ui.passages([place])   # the user's place is at it, so they see it
    sec = q("SELECT idx FROM sections WHERE book_id=? AND start<=? AND end>=?", (bid, idx, idx))
    global _pending_study
    studying = study_now(bid, sec[0][0], protect=_from_command) if sec else None
    _pending_study = studying   # unstudied: studying it right away
    return f"Moved to {label} in #{bid} '{name}'." + (f" Studying {studying} now." if studying else "")

def update_progress(progress: str, book: str = "") -> str:
    """Record where the user is in a book they read on paper or another device.
    If the book has a file attached, also call go_to so your notes line up with their place.

    Args:
        progress: Where they are, e.g. "finished chapter 4" or "page 120".
        book: The book's id (e.g. 3 or #3) or title. Empty means the current book.

    Returns:
        Confirmation text.
    """
    bid, name = find_book(book)
    q("UPDATE books SET progress=? WHERE id=?", (progress, bid))
    return f"Noted: #{bid} '{name}' — {progress}."

def sections(book: str = "", show_ahead: bool = False) -> str:
    """List a book's study sections with a short label each, so the user can jump to one.
    In spoiler-safe mode, labels past the user's place are hidden unless show_ahead is True.

    Args:
        book: The book's id (e.g. 3 or #3) or title. Empty means the current book.
        show_ahead: True if the user asks to see labels for parts they haven't read (spoiler-safe mode only).

    Returns:
        One line per section: number, chapter, passages, label, and where the user is.
    """
    bid, name = find_book(book)
    rows = sections_data(bid, show_ahead)
    if not rows:
        return f"#{bid} '{name}' has no file attached, so it has no sections."
    lines, part = [f"#{bid} {name}: {len(rows)} sections"], None
    states = {"back_matter": "(back matter: searchable, not studied)", "unstudied": "(not studied yet)",
              "hidden": "(ahead of you: label hidden)"}
    for r in rows:
        if r["part"] != part:   # a heading line for each new part
            part = r["part"]
            if part:
                lines.append(f" {part}")
        text = states.get(r["state"]) or r["label"] or "(label coming)"
        lines.append(f"  S{r['idx'] + 1:<3} {r['chapter']}: {text}  (passages {r['start'] + 1}-{r['end'] + 1})"
                     + (f"  [discussed: {r['discussed']} messages]" if r["discussed"] else "")
                     + ("   <- you are here" if r["here"] else ""))
    hidden = sum(r["state"] == "hidden" for r in rows)
    if hidden:
        lines.append(f"  ({hidden} labels ahead of you are hidden to avoid spoilers; "
                     f"/sections all shows them)")
    return "\n".join(lines)

STOPPED_MARK = "(stopped)"   # ends a reply the user stopped
NEXT_OPENER = "(I just read the passage above. Start the discussion about it.)"   # sent by /next

def next_opener():
    """What /next sends: NEXT_OPENER naming the passage and the reply language. An opener that's the
    same every time let the model copy its earlier reply to it, word for word, even about another
    book. (It starts like NEXT_OPENER, so it's still shown as "(read the next passage)".)"""
    bid = current_book_id()
    idx = None if bid is None else current_passage(bid)
    if idx is None:
        return NEXT_OPENER
    title = q("SELECT title FROM books WHERE id=?", (bid,))[0][0]
    chapter = q("SELECT chapter FROM passages WHERE book_id=? AND idx=?", (bid, idx))
    where = f"passage {idx + 1} of '{title}'" + (f", {chapter[0][0]}" if chapter else "")
    return f"(I just read the passage above: {where}. Start the discussion about it, in {reply_language(bid)}.)"

def history(number=None):
    """The full discussion of one passage of the current book, oldest first (for the /history command).
    number is 1-based; None means the current passage."""
    bid, idx, head, _ = passage_at(number)
    rows = history_data(bid, idx)
    if not rows:
        return f"{head}\n(no discussion of this passage yet)"
    out, day = [f"{head} · {len(rows)} message{'s' if len(rows) > 1 else ''}"], None
    for m in rows:
        if m["ts"][:10] != day:
            day = m["ts"][:10]
            out.append(f"\n--- {day} ---")
        start = f"[{m['id']}] {m['ts'][11:]} "
        if m["role"] == "user":
            out.append(start + you("You: " + m["text"]))
        else:
            out.append(start + f"{NAME}: {'(check-in) ' if m['proactive'] else ''}{compact(m['text'])}")
    return "\n".join(out)

def parse_ids(text, usage):
    """Ids typed after a command, separated by commas or spaces, without repeats."""
    refs = text.replace(",", " ").replace("[", " ").replace("]", " ").split()
    if not refs or not all(r.lstrip("#").isdecimal() for r in refs):
        raise ValueError(usage)
    return list(dict.fromkeys(int(r.lstrip("#")) for r in refs))

def delete_history(text):
    """Delete messages from the discussion of the current passage, by id (the numbers /history shows)."""
    ids = parse_ids(text, "Usage: /delhistory <id>, ..., e.g. /delhistory 12 (ids are shown by /history)")
    bid, idx, _, _ = passage_at()
    out = []
    for mid in ids:
        m = delete_message(bid, idx, mid)
        if m:
            out.append(f"Deleted [{mid}] {'You' if m['role'] == 'user' else NAME}: "
                       + clip(" ".join(m["text"].split())))
        else:
            out.append(f"No message [{mid}] in the discussion of the current passage ({idx + 1}). "
                       f"Nothing deleted for it.")
    return "\n".join(out)

def section_notes(section: int = 0, chapter: str = "", passage: int = 0, book: str = "") -> str:
    """Get your study notes on one part of a book, to discuss or answer questions about it.
    If that part hasn't been studied yet, this studies it right now (takes a minute or two).
    Use it whenever the user asks about a part whose notes aren't in your context, including
    sections marked "(not studied yet)". To find the part, use the sections tool, a chapter name,
    or a passage number from search_book.

    Args:
        section: Section number (1-based, as shown by the sections tool).
        chapter: Chapter heading, e.g. "Chapter 7" (a fragment is fine). Gives its first section.
        passage: Passage number (1-based); gives the section containing it.
        book: The book's id (e.g. 3 or #3) or title. Empty means the current book.

    Returns:
        The section's label and notes.
    """
    bid, name = find_book(book)
    cols = "idx, start, end, chapter, notes, label"
    if section:
        rows = q(f"SELECT {cols} FROM sections WHERE book_id=? AND idx=?", (bid, section - 1))
    elif chapter:
        rows = q(f"SELECT {cols} FROM sections WHERE book_id=? AND chapter LIKE ? ORDER BY idx LIMIT 1",
                 (bid, f"%{chapter}%"))
    elif passage:
        rows = q(f"SELECT {cols} FROM sections WHERE book_id=? AND start<=? AND end>=?",
                 (bid, passage - 1, passage - 1))
    else:
        return "Say which part: a section number, a chapter, or a passage number."
    if not rows:
        return f"No such part in #{bid} '{name}'. Call sections to see the list."
    idx, start, end, chap, notes, label = rows[0]
    if notes is None:
        ui.show(f"[studying section {idx + 1} ({chap}) for your question; this takes a minute or two]")
        study_section(bid, idx, start, end, chap, call=ask)
        notes, label = q("SELECT notes, label FROM sections WHERE book_id=? AND idx=?", (bid, idx))[0]
    return (f"#{bid} '{name}', section {idx + 1}: {label or chap} ({chap}, passages "
            f"{start + 1}-{end + 1})\n{notes}")

def study_session(on: bool = True, book: str = "") -> str:
    """Start (or stop) a study session: study a book nonstop until it's fully studied, without
    waiting for the user to be idle. Use when the user asks to study/read through the whole book now.

    Args:
        on: True to start, False to stop.
        book: The book's id (e.g. 3 or #3) or title. Empty means the current book.

    Returns:
        What happened.
    """
    return start_session(book) if on else stop_session()

def chapters(book: str = "") -> str:
    """List the chapters of a book that has a file attached, with where each starts.

    Args:
        book: The book's id (e.g. 3 or #3) or title. Empty means the current book.

    Returns:
        One line per chapter.
    """
    bid, name = find_book(book)
    rows = chapters_data(bid)
    if not rows:
        return f"#{bid} '{name}' has no file attached."
    return "\n".join(f"- {c['chapter']}: starts at passage {c['start'] + 1}, {c['passages']} passages"
                     for c in rows)

def search_book(query: str) -> str:
    """Search the current book by meaning (in spoiler-safe mode, only the part the user has read).

    Args:
        query: A word, phrase, or description of what to find, e.g. "the letter from her sister".

    Returns:
        The 3 most relevant passages, in book order.
    """
    bid, name = find_book()
    pos = q("SELECT pos FROM books WHERE id=?", (bid,))[0][0]
    limit = pos if SPOILER_SAFE else 10**9
    rows = q("SELECT idx, chapter, text, embedding FROM passages WHERE book_id=? AND idx<?",
             (bid, limit))
    if not rows:
        return (f"The user hasn't read any of #{bid} '{name}' here yet." if SPOILER_SAFE
                else f"#{bid} '{name}' has no file attached.")
    ensure_index(bid)
    rows = q("SELECT idx, chapter, text, embedding FROM passages WHERE book_id=? AND idx<?",
             (bid, limit))   # re-read: ensure_index may have just re-embedded them
    v = embed([query], "query")[0]
    phrase = query.lower()
    scored = sorted(rows, reverse=True,   # meaning first, small boost for an exact phrase match
                    key=lambda r: cosine(v, json.loads(r[3])) + (0.2 if phrase in r[2].lower() else 0))
    best = sorted(scored[:3])
    return "\n\n".join(f"[{ch} · passage {i + 1}] {t}" for i, ch, t, _ in best)

def set_reading_task(time: str, days: str = "daily", goal: str = "", book: str = "") -> str:
    """Create a reading reminder for a book.

    Args:
        time: When to remind, as 24-hour "HH:MM", e.g. "20:30".
        days: "daily", "weekdays", "weekends", or a comma list like "mon,wed,fri".
        goal: What to read each time, e.g. "one chapter" or "20 minutes".
        book: The book's id (e.g. 3 or #3) or title. Empty means the current book.

    Returns:
        Confirmation text.
    """
    dt.datetime.strptime(time, "%H:%M")  # validate
    bid, name = find_book(book)
    tid = insert("INSERT INTO tasks(book_id, days, time, goal) VALUES (?,?,?,?)", (bid, days, time, goal))
    return f"Task {tid}: remind {days} at {time} to read #{bid} '{name}'{' — ' + goal if goal else ''}."

def list_tasks() -> str:
    """List active reading tasks.

    Returns:
        One line per task, with its id.
    """
    rows = tasks_data()
    if not rows:
        return "No reading tasks."
    return "\n".join(f"- task {t['id']}: #{t['book_id']} '{t['title']}' {t['days']} at {t['time']}"
                     f"{' — ' + t['goal'] if t['goal'] else ''}" for t in rows)

def cancel_task(task_id: int) -> str:
    """Cancel a reading task.

    Args:
        task_id: The task's id from list_tasks.

    Returns:
        Confirmation text.
    """
    q("UPDATE tasks SET active=0 WHERE id=?", (task_id,))
    return f"Cancelled task {task_id}."

def set_check_ins(every_hours: float = 0, max_per_day: int = 0, quiet_from: str = "",
                  quiet_until: str = "", pause_days: int = 0) -> str:
    """Change how often you start conversations on your own when the user isn't chatting.
    Leave a setting at its default (0 or "") to keep it unchanged.

    Args:
        every_hours: Start a conversation after this many hours without contact, e.g. 48 for every two days.
        max_per_day: At most this many self-started messages per day (reading-task reminders don't count).
        quiet_from: Start of quiet time, "HH:MM" 24-hour, e.g. "21:30".
        quiet_until: End of quiet time, "HH:MM" 24-hour, e.g. "08:00".
        pause_days: Pause check-ins for this many days; -1 resumes them now.

    Returns:
        The check-in settings after the change.
    """
    for key, val in (("every_hours", every_hours), ("max_per_day", max_per_day)):
        if val and val > 0:
            set_setting("checkin_" + key, val)
    for key, val in (("quiet_from", quiet_from), ("quiet_until", quiet_until)):
        if val:
            dt.datetime.strptime(val, "%H:%M")  # validate
            set_setting("checkin_" + key, val)
    if pause_days == -1:
        set_setting("checkin_paused_until", "")
    elif pause_days > 0:
        set_setting("checkin_paused_until", (dt.date.today() + dt.timedelta(days=pause_days)).isoformat())
    return describe_check_ins()

def describe_check_ins():
    paused = check_in("paused_until")
    return (f"Check-ins: after {check_in('every_hours')} h without contact, at most "
            f"{check_in('max_per_day')} per day, quiet {check_in('quiet_from')}-{check_in('quiet_until')}"
            + (f", paused until {paused}" if paused > today() else "") + ".")

TOOLS = [add_book, attach_file, list_books, start_book, set_book_status, remove_book, set_priority,
         read_next, go_to, update_progress, sections, section_notes, study_session, chapters,
         search_book, set_reply_language,
         set_reading_task, list_tasks, cancel_task, set_check_ins]
TOOL_MAP = {f.__name__: f for f in TOOLS}

# ---------- the /current, word and note commands ----------
def passage_at(number=None):
    """(book id, passage idx, heading, text) of a passage in the current book.
    number is 1-based; None means the current passage."""
    bid, name = find_book()
    total = q("SELECT COUNT(*) FROM passages WHERE book_id=?", (bid,))[0][0]
    if not total:
        raise ValueError(f"#{bid} '{name}' has no file attached, so it has no passages.")
    idx = current_passage(bid) if number is None else number - 1
    if not 0 <= idx < total:
        raise ValueError(f"#{bid} '{name}' has no passage {number}. Passages go from 1 to {total}.")
    p = passage_data(bid, idx)
    return bid, idx, p["head"], p["text"]

def show_current():
    """The current passage's text. Doesn't move the user's place or use the model."""
    _, _, head, text = passage_at()
    return f"[{head}]\n{compact(text)}"

WORD_SCHEMA = {
    "type": "object",
    "properties": {
        "language": {"type": "string"},
        "dictionary_form": {"type": "string"},
        "part_of_speech": {"type": "string", "enum": [
            "verb", "noun", "adjective", "adverb", "pronoun", "preposition", "conjunction",
            "interjection", "phrase", "other"]},
        "is_verb": {"type": "boolean"},
        "explanation": {"type": "string"},
    },
    "required": ["language", "dictionary_form", "part_of_speech", "is_verb", "explanation"],
}
# What a conjugation should look like, by language (one verb per aspect, one reflexive).
VERB_EXAMPLES = {
    "Russian": """прочитать (perfective)
Future: я прочитаю, ты прочитаешь, он прочитает, мы прочитаем, вы прочитаете, они прочитают
Past: он прочитал, она прочитала, оно прочитало, они прочитали
Imperative: прочитай, прочитайте

возвращаться (imperfective)
Present: я возвращаюсь, ты возвращаешься, он возвращается, мы возвращаемся, вы возвращаетесь, они возвращаются
Past: он возвращался, она возвращалась, оно возвращалось, они возвращались
Imperative: возвращайся, возвращайтесь""",
    "Ukrainian": """прочитати (perfective)
Future: я прочитаю, ти прочитаєш, він прочитає, ми прочитаємо, ви прочитаєте, вони прочитають
Past: він прочитав, вона прочитала, воно прочитало, вони прочитали
Imperative: прочитай, прочитайте

повертатися (imperfective)
Present: я повертаюся, ти повертаєшся, він повертається, ми повертаємося, ви повертаєтеся, вони повертаються
Past: він повертався, вона поверталася, воно поверталося, вони поверталися
Imperative: повертайся, повертайтеся""",
    "English": """give up
Third person singular: gives up
Past: gave up
Past participle: given up
-ing form: giving up""",
}
EXACT = {"temperature": 0, "num_predict": 1000}   # for word notes: no invention, no runaway output

VERB_TAGS = ("INFN", "VERB", "PRTF", "PRTS", "GRND")   # pymorphy3's verb forms, participles included
_morph = None   # the Russian dictionary: loaded when first needed; False if pymorphy3 isn't installed

def russian_parses(word):
    """The pymorphy3 dictionary's readings of a single Russian word, likeliest first ([] if none)."""
    global _morph
    if not re.fullmatch(r"[а-яё-]+", word.casefold()):
        return []
    if _morph is None:
        try:
            import pymorphy3
            _morph = pymorphy3.MorphAnalyzer(lang="ru")
        except ImportError:
            _morph = False
    return [p for p in _morph.parse(word.casefold()) if p.is_known] if _morph else []

def dictionary_conjugation(parse):
    """The conjugation of the verb behind a pymorphy3 reading, in the layout of VERB_EXAMPLES."""
    forms = [f for f in parse.lexeme if "Arch" not in f.tag and "Abbr" not in f.tag]

    def form(*tags):
        return next((f.word for f in forms if all(t in f.tag for t in tags)), "-")

    def row(prefixes, found):
        return ", ".join(f"{pre} {f}".strip() for pre, f in zip(prefixes, found))

    aspects = [name for tag, name in (("impf", "imperfective"), ("perf", "perfective"))
               if any(tag in f.tag for f in forms)]
    lines = [f"Conjugation: {parse.normal_form} ({' and '.join(aspects)})"]
    persons = [(n, per) for n in ("sing", "plur") for per in ("1per", "2per", "3per")]
    for name, tense in (("Present", "pres"), ("Future", "futr")):
        found = [form("VERB", tense, n, per) for n, per in persons]
        if any(f != "-" for f in found):
            lines.append(f"  {name}: " + row(("я", "ты", "он", "мы", "вы", "они"), found))
    lines.append("  Past: " + row(("он", "она", "оно", "они"), [
        form("VERB", "past", g) for g in ("masc", "femn", "neut", "plur")]))
    lines.append("  Imperative: " + row(("", ""), [
        form("VERB", "impr", "excl", n) for n in ("sing", "plur")]))
    return "\n".join(lines)

def occurs_in(word, passage):
    """Whether a word or phrase (in roughly any form) occurs in the passage."""
    have = re.findall(r"\w+", passage.casefold().replace("ё", "е"))
    want = re.findall(r"\w+", word.casefold().replace("ё", "е"))
    want = [re.sub(r"(ся|сь)$", "", w) for w in want]   # reflexive endings
    stems = [w[:max(3, len(w) - 3)] for w in want]   # ignore endings
    return bool(stems) and any(
        all(h.startswith(st) for h, st in zip(have[i:i + len(stems)], stems))
        for i in range(len(have) - len(stems) + 1))

def explain_word(word, passage, book_lang):
    """Ask the model for an English explanation of a word or phrase, plus its conjugation if it's a
    verb. Returns the notes as text."""
    context = ("- then what it means in the passage below.\n\nPASSAGE:\n" + passage
               if occurs_in(word, passage) else "")   # else the model invents a link to it
    parses = russian_parses(word) if book_lang != "Ukrainian" else []
    verbs = [p for p in parses if p.tag.POS in VERB_TAGS]
    sure = bool(verbs) and len(verbs) == len(parses)   # can only be a verb
    hint = (f'\nIt is a form of the Russian verb "{verbs[0].normal_form}".'
            if sure and len({p.normal_form for p in verbs}) == 1 else "")
    info = json.loads(ask(f"""Explain a word or phrase to a reader who is learning vocabulary.
It comes up while reading a book in {book_lang}.

Word or phrase: {word}{hint}

Return JSON:
- language: the language of the word or phrase, in English, e.g. "Russian".
- dictionary_form: its dictionary form (a verb's infinitive or base form, a noun's nominative
  singular). For a phrase, the phrase itself.
- part_of_speech: "phrase" for a group of words.
- is_verb: true for a single verb in any form (including reflexive verbs, participles and verbal
  adverbs), and for an English phrasal verb (verb + particle) such as "look up" or "looked up".
  False for everything else, including longer phrases.
- explanation: in English, 1-3 sentences. Include:
- what it means, and whether it is idiomatic, archaic, slang or formal (only if it is).
{context}""", format=WORD_SCHEMA, options=EXACT))
    kind, lemma, lang = info["part_of_speech"], info["dictionary_form"].strip(), info["language"].strip()
    explanation = info["explanation"].strip()
    is_verb = sure or info["is_verb"] or kind == "verb"
    russian = sure or lang == "Russian"
    verb = None   # the dictionary's reading
    if is_verb and russian:
        plain = lambda w: w.casefold().replace("ё", "е")
        verbs = verbs or [p for p in russian_parses(lemma) if p.tag.POS in VERB_TAGS]
        verb = next((p for p in verbs if plain(p.normal_form) == plain(lemma)), verbs[0] if verbs else None)
        if verb:
            kind, lemma = "verb", verb.normal_form
    base = f"{lemma}, " if lemma.casefold() != word.casefold() else ""
    notes = f"({base}{kind}) {explanation}"
    if not is_verb:
        return notes
    return notes + "\n" + (dictionary_conjugation(verb) if verb
                           else conjugate(word, lemma, lang, explanation))

def conjugate(word, lemma, lang, explanation):
    """A verb's conjugation written by the model: for other languages, and for Russian verbs not in
    the dictionary."""
    example = VERB_EXAMPLES.get(lang)
    how = (f"Use exactly this layout:\n\n{example}" if example else
           "Put the infinitive on the first line, then one line per tense (present, the main past "
           "tenses, future, imperative), each listing all persons with their pronouns, e.g. "
           "\"Present: je parle, tu parles, il parle, nous parlons, vous parlez, ils parlent\".")
    aspect = ("\nDecide whether the verb is imperfective (give the present tense) or perfective (give "
              "the simple future). Keep the reflexive ending in every form of a reflexive verb."
              if lang in ("Russian", "Ukrainian") else "")
    table = ask(f"""Conjugate the {lang} verb "{lemma}" (found as "{word}"; meaning: {explanation})
Correct the spelling of the infinitive if needed.{aspect}
Reply with only the conjugation of this verb, in plain text. {how}""", options=EXACT)
    remark = "" if lang == "English" else " (written by the model, may be wrong)"
    lines = [line.strip() for line in table.splitlines() if line.strip()]
    if not lines:
        raise ValueError("the model returned no conjugation")
    return f"Conjugation{remark}: " + "\n  ".join(lines)

def format_word(wid, word, notes):
    notes = notes or "(not explained yet: add it again with /addwords to retry)"
    return f"[{wid}] {word} " + notes.replace("\n", "\n    ")

def add_words(text):
    """Save comma-separated words or phrases under the current passage, then have the model explain
    each one, reporting the notes as they come. The words are saved first, so none is lost if the
    model fails or the user stops it."""
    bid, idx, head, passage = passage_at()
    wanted = {}   # casefolded -> as typed (SQLite can't ignore case in Cyrillic)
    for part in text.split(","):
        word = " ".join(part.split())
        if word:
            wanted.setdefault(word.casefold(), word)
    if not wanted:
        raise ValueError("Usage: /addwords <word or phrase>, <word or phrase>, ...")
    entries = []
    for word in wanted.values():
        if is_japanese(word):   # a single word is saved in its dictionary form, else as a phrase
            import japanese
            entries.append(japanese.typed_entry(word, passage))
        else:
            entries.append({"word": word, "form": None, "kind": None})
    _save_entries(bid, idx, head, passage, entries)

def save_entries(entries):
    """Save Japanese entries chosen in the browser under the current passage, then explain them:
    a phrase, or the words checked in the list. Each is {"word", "form", "kind"} (see words_data)."""
    _save_entries(*passage_at(), entries)

def is_japanese(text):
    """Whether text has kana or kanji (then japanese.py handles its words)."""
    return any("぀" <= c <= "ヿ" or "㐀" <= c <= "鿿" or "豈" <= c <= "﫿"
               for c in text)

def explain_entry(word, entry, passage, lang):
    """Notes for a word or phrase: Japanese ones from the dictionaries, others from the model."""
    if entry["kind"]:
        import japanese
        return japanese.explain(word, entry["form"], entry["kind"], passage, ask, EXACT)
    return explain_word(word, passage, lang)

def _save_entries(bid, idx, head, passage, entries):
    global _chat_busy
    saved = {w["word"].casefold(): w for w in words_data(bid, idx)}
    todo, seen = [], set()
    for entry in entries:
        key, word = entry["word"].casefold(), entry["word"]
        if key in seen:
            continue
        seen.add(key)
        have = saved.get(key)
        if have and have["notes"]:
            ui.word("exists", book_id=bid, passage=idx, id=have["id"], word=word)
            continue
        if have:
            wid = have["id"]
        elif entry["kind"]:
            wid = insert("INSERT INTO words(book_id, passage, word, added, form, kind) VALUES (?,?,?,?,?,?)",
                         (bid, idx, word, now(), entry["form"], entry["kind"]))
        else:
            wid = insert("INSERT INTO words(book_id, passage, word, added) VALUES (?,?,?,?)",
                         (bid, idx, word, now()))
        todo.append((wid, word, have or entry))
    if not todo:
        return
    ui.word("saving", book_id=bid, passage=idx, head=head, words=[{"id": i, "word": w} for i, w, _ in todo])
    lang, done = book_language(bid), 0
    touch()
    _chat_busy = True
    interrupt_study()   # never make the user wait behind background studying
    try:
        for n, (wid, word, entry) in enumerate(todo, 1):
            about = {"book_id": bid, "passage": idx, "id": wid, "word": word}
            ui.word("explaining", **about)
            try:
                notes = ui.run(explain_entry, word, entry, passage, lang,
                               what=f"Explaining {n}/{len(todo)}: {word[:30]}")
            except Stopped:
                raise
            except Exception as e:
                ui.word("failed", **about, error=e)
                continue
            q("UPDATE words SET notes=? WHERE id=?", (notes, wid))
            ui.word("explained", **about, notes=notes)
            done += 1
    except (KeyboardInterrupt, Stopped):
        ui.word("stopped", book_id=bid, passage=idx)
    finally:
        _chat_busy = False
        touch()
    ui.word("done", book_id=bid, passage=idx, total=len(todo), explained=done)

def list_words(number=None):
    """The words saved under a passage of the current book (1-based; None = the current passage)."""
    bid, idx, head, _ = passage_at(number)
    rows = words_data(bid, idx)
    if not rows:
        return f"[{head}]\nNo words saved for this passage. Add some with /addwords."
    return f"[{head}]\n" + "\n".join(format_word(w["id"], w["word"], w["notes"]) for w in rows)

def word_forms(word, notes=None):
    """The spelling and the dictionary forms of a word, to match it in any form: "убрать" = "убрал"."""
    plain = lambda w: w.casefold().replace("ё", "е")
    forms = {plain(word)} | {plain(p.normal_form) for p in russian_parses(word)}
    m = re.match(r"\(([^()]+), [a-z]+\) ", notes or "")   # the form saved in the notes: "(look up, verb) ..."
    return forms | {plain(m.group(1))} if m else forms

def find_words(text):
    """Show comma-separated words or phrases if they're saved under the current passage; add the
    others. The same spelling wins; otherwise another form of the same word counts."""
    wanted = list(dict.fromkeys(" ".join(part.split()) for part in text.split(",")))
    wanted = [w for w in wanted if w]
    if not wanted:
        raise ValueError("Usage: /findwords <word or phrase>, ...")
    bid, idx, _, passage = passage_at()
    rows = words_data(bid, idx)
    plain = lambda w: w.casefold().replace("ё", "е")
    missing, shown = [], set()
    for word in wanted:
        hits = (find_japanese(word, passage, rows) if is_japanese(word) else
                [w for w in rows if plain(w["word"]) == plain(word)]
                or [w for w in rows if word_forms(word) & word_forms(w["word"], w["notes"])])
        for w in hits:
            if w["id"] in shown:
                continue
            shown.add(w["id"])
            if w["notes"]:
                ui.word("found", book_id=bid, passage=idx, **w)
            else:
                missing.append(w["word"])   # saved but not explained yet: explain it now
        if not hits:
            ui.word("adding", book_id=bid, passage=idx, word=word)
            missing.append(word)
    if missing:
        add_words(", ".join(missing))

def find_japanese(text, passage, rows):
    """The saved entries a Japanese selection finds: as a phrase first, then by its words."""
    import japanese
    return japanese.find_saved(text, passage, rows)

def delete_words(text):
    """Delete words saved under the current passage, by id (the numbers /words shows)."""
    ids = parse_ids(text, "Usage: /delwords <id>, ..., e.g. /delwords 12 (ids are shown by /words)")
    bid, idx, _, _ = passage_at()
    out = []
    for wid in ids:
        w = delete_word(bid, idx, wid)
        if w:
            out.append(f"Deleted [{wid}] {w['word']}.")
        else:
            out.append(f"No word [{wid}] under the current passage ({idx + 1}). Nothing deleted for it.")
    return "\n".join(out)

def add_note(text):
    """Save one of the user's own notes under the current passage. The model doesn't see these."""
    text = text.strip()
    if not text:
        raise ValueError("Usage: /addnote <text>")
    bid, idx, _, _ = passage_at()
    nid = save_note(bid, idx, text)
    return f"Saved [{nid}] under passage {idx + 1}."

def list_notes(number=None):
    """The user's notes on a passage of the current book (1-based; None = the current passage)."""
    bid, idx, head, _ = passage_at(number)
    rows = notes_data(bid, idx)
    if not rows:
        return f"[{head}]\nNo notes on this passage. Add one with /addnote."
    return f"[{head}]\n" + "\n".join(f"[{n['id']}] {n['text']}" for n in rows)

def delete_notes(text):
    """Delete the user's notes on the current passage, by id (the numbers /notes shows)."""
    ids = parse_ids(text, "Usage: /delnotes <id>, ..., e.g. /delnotes 12 (ids are shown by /notes)")
    bid, idx, _, _ = passage_at()
    out = []
    for nid in ids:
        n = delete_note(bid, idx, nid)
        if n:
            out.append(f"Deleted [{nid}] " + clip(n["text"]))
        else:
            out.append(f"No note [{nid}] under the current passage ({idx + 1}). Nothing deleted for it.")
    return "\n".join(out)

# ---------- prompt & conversation ----------
def section_history_for_prompt(bid):
    """The end of your earlier discussion of the section being discussed now: messages that are no
    longer in the recent chat (condensed, or older than it), so returning to a section brings back
    what you two said there."""
    idx = discussion_section(bid)
    if idx is None:
        return ""
    recent = q("SELECT MIN(id) FROM (SELECT id FROM messages WHERE condensed=0 "
               "ORDER BY id DESC LIMIT ?)", (HISTORY_LIMIT,))[0][0]
    rows = q("SELECT ts, role, content FROM messages WHERE book_id=? AND section=? "
             "AND (condensed=1 OR id<?) ORDER BY id DESC LIMIT ?",
             (bid, idx, recent or 1 << 62, SECTION_HISTORY_MESSAGES))
    if not rows:
        return ""
    lines = []
    for ts, role, content in reversed(rows):
        if role == "user" and content.startswith(NEXT_OPENER[:30]):
            continue
        text = content if len(content) <= 600 else content[:600] + " [...]"
        lines.append(f"[{ts[:10]}] {'User' if role == 'user' else 'You'}: {text}")
    if not lines:
        return ""
    return (f"Your earlier discussion of this section (S{idx + 1}), the most recent part, so you can "
            f"pick up where you two left off:\n" + "\n".join(lines))

def system_prompt(bid=None):
    parts = [PERSONA, f"Current time: {now()}"]
    profile = get_setting("reader_profile")
    if profile:
        parts.append(f"What you know about the user as a reader:\n{profile}")
    parts.append(f"Reading list:\n{list_books()}")
    parts.append(f"Reading tasks:\n{list_tasks()}\n{describe_check_ins()}")
    bid = bid or current_book_id()
    if bid:
        title, author, pos, progress, overview, memory, next_up = q(
            "SELECT title, author, pos, progress, overview, memory, next_up FROM books WHERE id=?",
            (bid,))[0]
        parts.append(f"CURRENT BOOK: #{bid} {title}{' by ' + author if author else ''}")
        if overview:
            parts.append(f"Your reader's guide to this book (spoiler-free):\n{overview}")
        done = q("SELECT chapter, notes FROM sections WHERE book_id=? AND end<? AND notes IS NOT NULL "
                 "AND skip=0 ORDER BY idx DESC LIMIT 4", (bid, pos))
        if done:
            parts.append("Your study notes on the most recent parts the user has finished:\n"
                         + "\n\n".join(f"[{ch}]\n{n}" for ch, n in reversed(done)))
        ahead = q("SELECT chapter, notes FROM sections WHERE book_id=? AND start<=? AND end>=? "
                  "AND notes IS NOT NULL AND skip=0", (bid, pos, pos))
        if ahead:
            warn = (" PARTS OF THIS ARE AHEAD OF THE USER: use them only to ask sharper questions "
                    "and point out things to watch for. Never reveal what happens." if SPOILER_SAFE
                    else "")
            parts.append(f"Your study notes on the section the user is in now.{warn}\n"
                         f"[{ahead[0][0]}]\n{ahead[0][1]}")
        if memory:
            parts.append(f"What you two have discussed so far:\n{memory}")
        earlier = section_history_for_prompt(bid)
        if earlier:
            parts.append(earlier)
        if next_up:
            parts.append(f"Planned next: {next_up}")
        last = q("SELECT day, open_questions FROM journal WHERE book_id=? ORDER BY id DESC LIMIT 1", (bid,))
        if last and json.loads(last[0][1]):
            parts.append(f"Threads left open on {last[0][0]}:\n"
                         + "\n".join(f"- {t}" for t in json.loads(last[0][1])))
        if progress:
            parts.append(f"User's own note on their position: {progress}")
        recent = q("SELECT idx, chapter, text FROM passages WHERE book_id=? AND idx<? "
                   "ORDER BY idx DESC LIMIT 2", (bid, pos))
        if recent:
            shown = "\n\n".join(f"[{ch} · passage {i + 1}]\n{t}" for i, ch, t in reversed(recent))
            parts.append(f"The passage(s) the user just read (their position ends here):\n{shown}")
        here = current_passage(bid)
        if here is not None and here not in [i for i, _, _ in recent]:   # after moving there
            ch, text = q("SELECT chapter, text FROM passages WHERE book_id=? AND idx=?", (bid, here))[0]
            parts.append(f"The passage the user is on now (it's on their screen):\n"
                         f"[{ch} · passage {here + 1}]\n{text}")
        lang = reply_language(bid)
        if lang != "English" or book_language(bid) != "English":
            parts.append(
                f"LANGUAGE: Write every reply in {lang}, even though these instructions and your "
                f"notes are in English, and even if the user or earlier messages use another language. "
                f"Quote the book in its original language. If the user asks to switch languages "
                f"(e.g. \"reply in English\", \"давай по-русски\"), call set_reply_language.")
    return "\n\n".join(parts)

def run_model(msgs, tools=TOOLS, on_token=None, on_tool=None):
    """Call the model, running any tool calls it makes, until it gives a text reply.

    With on_token, the reply is streamed: on_token(text) gets each piece as it arrives.
    on_tool(name, arguments, result) is called after each tool call."""
    said = []   # text from every round (usually only the last round has any)
    for _ in range(6):
        if on_token:
            content, calls = "", []
            for chunk in model_chat(model=CHAT_MODEL, messages=msgs, think=False, options=OPTIONS,
                                    tools=tools or None, stream=True):
                piece = chunk.message.content or ""
                if piece:
                    if not content and said:
                        on_token("\n\n")   # text after a tool call starts a new paragraph
                    content += piece
                    on_token(piece)
                calls += chunk.message.tool_calls or []
            message = ollama.Message(role="assistant", content=content, tool_calls=calls or None)
        else:
            message = model_chat(model=CHAT_MODEL, messages=msgs, think=False, options=OPTIONS,
                                 tools=tools or None).message
        msgs.append(message)
        if message.content and message.content.strip():
            said.append(message.content.strip())
        if not message.tool_calls:
            break
        for call in message.tool_calls:
            fn = TOOL_MAP.get(call.function.name)
            try:
                result = fn(**call.function.arguments) if fn else "Unknown tool."
            except Stopped:
                raise
            except Exception as e:
                result = f"Error: {e}"
            if on_tool:
                on_tool(call.function.name, dict(call.function.arguments), str(result))
            msgs.append({"role": "tool", "content": str(result), "tool_name": call.function.name})
    return "\n\n".join(said)

def chat(user_text, tools=TOOLS, on_token=None, on_tool=None):
    """Answer the user. If they stop it (see CancelToken), raises Stopped: nothing is kept if no word
    of the reply had appeared yet, else the part that had. What tools already did stays done."""
    global _chat_busy
    touch()
    _chat_busy = True
    interrupt_study()   # never make the user wait behind background studying
    mid = save_message("user", user_text)
    msgs = [{"role": "system", "content": system_prompt()}] + recent_messages()
    pieces = []

    def keep(piece):
        pieces.append(piece)
        on_token(piece)

    stopped = None
    try:
        reply = run_model(msgs, tools, on_token and keep, on_tool)
    except Stopped as e:
        stopped = e
        stopped.partial = "".join(pieces).strip()
        reply = stopped.partial + "\n\n" + STOPPED_MARK
    finally:
        _chat_busy = False
        touch()   # the idle time before studying resumes counts from when the reply arrives
    if stopped and not stopped.partial:
        q("DELETE FROM messages WHERE id=?", (mid,))
        raise stopped
    # if this turn started a book, file the user's message under it too
    bid = current_book_id()
    q("UPDATE messages SET book_id=?, section=?, passage=? "
      "WHERE book_id IS NULL AND ts>=? AND role='user'",
      (bid, discussion_section(bid), current_passage(bid) if bid else None, now()[:10]))
    save_message("assistant", reply)
    if stopped:
        raise stopped
    return reply

# ---------- nightly: condense discussion into notes ----------
CONDENSE_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "open_questions": {"type": "array", "items": {"type": "string"}},
        "next_up": {"type": "string"},
        "book_memory": {"type": "string"},
        "reader_profile": {"type": "string"},
    },
    "required": ["summary", "open_questions", "next_up", "book_memory", "reader_profile"],
}

def condense(include_today=False, ticker=None, say=None):
    """Turn un-condensed chat into journal entries + rolling book memory, then clear it.
    ticker and say show progress in the nightly job."""
    cutoff = (dt.date.today() + dt.timedelta(days=1 if include_today else 0)).isoformat()
    groups = q("SELECT substr(ts,1,10) AS day, book_id FROM messages WHERE condensed=0 AND ts<? "
               "GROUP BY day, book_id ORDER BY day", (cutoff,))
    for day, bid in groups:
        rows = q("SELECT id, role, content FROM messages WHERE condensed=0 AND substr(ts,1,10)=? "
                 "AND book_id IS ? ORDER BY id", (day, bid))
        transcript = "\n".join(f"{'User' if r == 'user' else NAME}: {c}" for _, r, c in rows)
        if bid:
            title, memory, pos, progress = q(
                "SELECT title, memory, pos, progress FROM books WHERE id=?", (bid,))[0]
            here = q("SELECT chapter FROM passages WHERE book_id=? AND idx<? ORDER BY idx DESC "
                     "LIMIT 1", (bid, pos))
            where = f"passage {pos}, {here[0][0]}" if here else (progress or "unknown")
        else:
            title, memory, where = "(no particular book)", "", "n/a"
        prompt = f"""You are condensing a day of chat between the user and you ({NAME}, their book
buddy) into notes, so the raw chat can be deleted. Use ONLY what is in the chat below: never add
opinions the user didn't express or book details that weren't discussed. Keep the user's views
separate from yours: only write "the user thinks..." for things the user actually said. If little
happened, keep the summary short.
Book: {title}. User's position at end of day: {where}.
Existing notes on this book:
{memory or '(none)'}
Existing reader profile:
{get_setting('reader_profile') or '(none)'}

Return JSON:
- summary: 3-6 sentences on what was read and discussed on {day}, including the user's views.
- open_questions: questions or threads left open that are worth returning to.
- next_up: what to read and discuss next session, concretely (e.g. "Start Chapter 5; revisit X").
- book_memory: the existing notes merged with today's, rewritten as one compact summary
  (at most 300 words) of everything discussed so far: key ideas, the user's opinions, recurring
  themes. Keep older points that still matter; drop trivia.
- reader_profile: the existing profile updated with anything new about the user's tastes,
  reading habits, and how they like to discuss (at most 120 words).

Chat from {day}:
{transcript}"""
        with ticker(f"Condensing {len(rows)} messages from {day} for {title}") if ticker else contextlib.nullcontext():
            data = json.loads(ask(prompt, format=CONDENSE_SCHEMA))
        if bid:   # chat not about a book only updates the reader profile
            q("INSERT INTO journal(day, book_id, summary, open_questions, next_up) VALUES (?,?,?,?,?)",
              (day, bid, data["summary"], json.dumps(data["open_questions"]), data["next_up"]))
            q("UPDATE books SET memory=?, next_up=? WHERE id=?",
              (data["book_memory"], data["next_up"], bid))
        set_setting("reader_profile", data["reader_profile"])
        ids = [i for i, _, _ in rows]
        q(f"UPDATE messages SET condensed=1 WHERE id IN ({','.join('?' * len(ids))})", ids)
        if say:
            say(f"Condensed {len(ids)} messages from {day} for {title}")
        else:
            ui.condensed(len(ids), day, title)
    old = (dt.date.today() - dt.timedelta(days=KEEP_RAW_DAYS)).isoformat()
    # chat about a section is kept for good (see /history); only chat not tied to a section expires
    q("DELETE FROM messages WHERE condensed=1 AND ts<? AND section IS NULL", (old,))

# ---------- the nightly job ----------
def nightly():
    """Condense all chat, then study everything that's left, showing progress as it goes."""
    for stream in (sys.stdout, sys.stderr):   # output sent to a file may not support Cyrillic
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    live = bool(sys.stdout and sys.stdout.isatty())   # a seconds counter only makes sense on screen

    def took(sec):
        h, m, s = int(sec) // 3600, int(sec) % 3600 // 60, int(sec) % 60
        return f"{h}h {m:02d}m" if h else f"{m}m {s:02d}s" if m else f"{s}s"

    def say(text):
        print(f"[{dt.datetime.now():%H:%M}] {text}", flush=True)

    @contextlib.contextmanager
    def ticker(text):
        """Show a step, with a running counter of how long it has been going."""
        say(text + "...")
        done, t0 = threading.Event(), time.time()

        def tick():
            while not done.wait(1):
                print(f"\r        {took(time.time() - t0)}   ", end="", flush=True)

        t = threading.Thread(target=tick, daemon=True)
        if live:
            t.start()
        try:
            yield
        finally:
            done.set()
            if live:
                t.join()
                print(f"\r{' ' * 24}\r", end="", flush=True)

    def left():
        return q("SELECT COUNT(*) FROM sections WHERE notes IS NULL AND skip=0")[0][0]

    start, studied, guides, times = time.time(), 0, 0, []

    def run_step(fn, args):
        nonlocal studied, guides
        bid, t0 = args[0], time.time()
        name = q("SELECT title FROM books WHERE id=?", (bid,))[0][0]
        if fn is study_section:
            idx, chapter = args[1], args[4].rsplit(CH_SEP, 1)[-1]
            total = q("SELECT COUNT(*) FROM sections WHERE book_id=?", (bid,))[0][0]
            with ticker(f"Studying #{bid} {name}: section {idx + 1}/{total} ({chapter})"):
                fn(*args)
            studied += 1
            times.append(time.time() - t0)
            n = left()
            eta = took(n * sum(times) / len(times))
            say(f"Section {idx + 1}/{total} done in {took(times[-1])}. "
                + (f"{n} left, about {eta}" if n else "No sections left"))
        elif fn is label_section:
            with ticker(f"Labeling #{bid} {name}: section {args[1] + 1}"):
                fn(*args)
        else:
            with ticker(f"Writing the reader's guide for #{bid} {name}"):
                fn(*args)
            guides += 1

    def summary(how):
        n = left()
        say(f"{how} after {took(time.time() - start)}. Sections studied: {studied}. "
            f"Reader's guides written: {guides}." + (f" Sections left for next time: {n}." if n else ""))

    try:
        say("Nightly job started. Press Ctrl+C to stop; finished work is kept.")
        condense(include_today=True, ticker=ticker, say=say)
        n = left()
        say(f"{n} sections to study" if n else "All sections are already studied")
        study_pending(wait_for_idle=False, run_step=run_step)
        summary("All done" if next_step() is None else "Stopped early")
    except KeyboardInterrupt:
        print()
        summary("Stopped")

# ---------- reminders ----------
DAY_NAMES = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]

def due_today(days):
    d = DAY_NAMES[dt.date.today().weekday()]
    days = days.lower().replace(" ", "")
    if days in ("daily", "everyday", ""):
        return True
    if days == "weekdays":
        return d in DAY_NAMES[:5]
    if days == "weekends":
        return d in DAY_NAMES[5:]
    return d in days.split(",")

def minutes_since(ts):
    return (dt.datetime.now() - dt.datetime.strptime(ts, "%Y-%m-%d %H:%M")).total_seconds() / 60

def in_quiet_time():
    t, a, b = dt.datetime.now().strftime("%H:%M"), check_in("quiet_from"), check_in("quiet_until")
    return (a <= t or t < b) if a > b else (a <= t < b)   # handles quiet time across midnight

def pick_reminder():
    """Return (reason, book_id) for a message to send first, or None."""
    if in_quiet_time():
        return None
    last_user = q("SELECT MAX(ts) FROM messages WHERE role='user'")[0][0]
    if last_user and minutes_since(last_user) < ACTIVE_MINUTES:
        return None   # in an active discussion: just answer, don't interrupt

    # 1. Reading tasks: explicit reminders at the times the user chose.
    t = dt.datetime.now().strftime("%H:%M")
    for tid, bid, days, tm, goal, title in q(
            "SELECT t.id, t.book_id, t.days, t.time, t.goal, b.title FROM tasks t JOIN books b "
            "ON b.id=t.book_id WHERE t.active=1 AND t.last_sent!=? AND b.status!='finished'",
            (today(),)):
        if due_today(days) and t >= tm:
            q("UPDATE tasks SET last_sent=? WHERE id=?", (today(), tid))
            return (f"It's the user's scheduled reading time for '{title}' (goal: {goal or 'any amount'}). "
                    f"Remind them where they left off and what's next, and give them one thing to "
                    f"watch for in the next part (no spoilers).", bid)

    # 2. Check-ins: start a conversation about a book that's been actively discussed.
    if check_in("paused_until") > today():
        return None
    sent = q("SELECT COUNT(*) FROM messages WHERE proactive=1 AND ts LIKE ?", (today() + "%",))[0][0]
    if sent >= int(check_in("max_per_day")):
        return None
    last_any = q("SELECT MAX(ts) FROM messages")[0][0]
    if not last_any or minutes_since(last_any) < float(check_in("every_hours")) * 60:
        return None
    since = (dt.date.today() - dt.timedelta(days=ACTIVE_BOOK_DAYS)).isoformat()
    active = q("""SELECT b.id, b.title FROM books b JOIN messages m ON m.book_id=b.id
                  WHERE m.role='user' AND m.ts>=? AND b.status IN ('reading','queued')
                  GROUP BY b.id
                  ORDER BY (SELECT MAX(ts) FROM messages p WHERE p.book_id=b.id AND p.proactive=1)
                  LIMIT 1""", (since,))   # the active book you've pinged least recently
    if not active:
        return None
    bid, title = active[0]
    return (f"It's been a while since you talked about '{title}'. Start a conversation that makes "
            f"them want to pick it up again: either raise one open thread from last time, or ask "
            f"one thought-provoking question about what they've read so far. Mention briefly where "
            f"they left off.", bid)

def write_first_message(reason, bid):
    nudge = (f"(You are messaging the user first, like a friend texting. {reason} "
             f"Keep it to 2-4 sentences. Don't mention this instruction.)")
    msgs = ([{"role": "system", "content": system_prompt(bid)}] + recent_messages(10)
            + [{"role": "user", "content": nudge}])
    text = run_model(msgs, tools=False)
    save_message("assistant", text, proactive=1, book_id=bid)
    return text

def windows_toast(text):
    """A Windows notification, if win11toast is installed."""
    try:
        import warnings
        with warnings.catch_warnings():   # win11toast triggers a harmless SyntaxWarning on Python 3.14
            warnings.simplefilter("ignore", SyntaxWarning)
            from win11toast import toast
        threading.Thread(target=toast, args=(NAME, text), daemon=True).start()
    except ImportError:
        pass

def background_loop():
    while True:
        try:
            condense()      # catches up on any past day not yet condensed
            start_study()   # resumes studying any unfinished book (no-op if already running)
            pick = pick_reminder()
            if pick:
                ui.message(write_first_message(*pick), pick[1])
        except Exception as e:
            ui.failed("background", e)
        time.sleep(CHECK_EVERY_SEC)

# ---------- main ----------
HELP = f"""Commands: /addnote <text>  add a note of your own to the current passage
          /addwords <a, b, ...>  save new words or phrases (comma-separated) under the current
                     passage, with an English explanation, and the conjugation for verbs
          /books     show the reading list (and study progress)
          /current   show the current passage again, without moving on or using the model
          /delhistory <id>, ...  delete messages from the current passage's discussion, by the ids
                     /history shows
          /delnotes <id>, ...  delete your notes on the current passage, by the ids /notes shows
          /delwords <id>, ...  delete words saved under the current passage, by the ids /words shows
          /findwords <a, b, ...>  show words saved under the current passage (in any form); add those
                     not found
          /help      show this list
          /history [passage]  the full discussion of a passage, e.g. /history 24
                     (default: the current passage)
          /jump <n>  move to the start of section n and show it; /next then reads on
          /lang [language]  reply language for the current book, e.g. /lang English, /lang Russian;
                     /lang alone goes back to the book's own language. You can also just ask.
          /next [n]  show the next passage(s) and discuss
          /nightly   condense today's discussion now
          /notes [passage]  list your notes on a passage, e.g. /notes 24
                     (default: the current passage)
          /quit or /exit  leave the app
          /remove <id or title>  delete a book and everything about it (asks first)
          /sections [book] [all]  list a book's sections with a short label each (default: current book)
          /study [book]  study nonstop until the book is done; your next keystroke ends it.
                     In chat, after 3 idle minutes, it studies only your current section
                     (if unstudied). Typing cancels both.
                     /next and /jump study an unstudied section right away; typing waits for
                     those (your text is kept), and Ctrl+C cancels them.
          /switch <id or title>  make another book the current one, without using the model
          /tasks     show reading tasks
          /words [passage]  list the words saved under a passage, e.g. /words 24
                     (default: the current passage)
Books have ids like #3 (see /books); you can use the id instead of the title anywhere.
Anything else is a conversation, e.g.
  "add Middlemarch by George Eliot, the file is middlemarch.pdf"   (bare names are looked up in {BOOKS_DIR})
  "let's start Middlemarch"   "remind me weekdays at 21:00 to read a chapter"   "jump to chapter 3"
  "I finished chapter 4 on paper"   "where did Dorothea first mention Casaubon's book?"
  "check in with me every 2 days, at most once a day"   "quiet after 21:00"   "pause check-ins for a week\""""

COMMANDS = set("""/addnote /addwords /books /current /delhistory /delnotes /delwords /exit /findwords
    /help /history /jump /lang /next /nightly /notes /quit /remove /sections /study /switch /tasks
    /words""".split())   # anything else starting with "/" is an error, not conversation

# ---------- running commands (the terminal and the web server both use this) ----------
class CommandResult:
    """What's left for the caller to do after a command."""

    def __init__(self, leave=False, typed=""):
        self.leave = leave   # /quit or /exit
        self.typed = typed   # text typed while waiting for studying: the start of the next line

def handle_input(text):
    """Act on one line from the user: a command, or else conversation."""
    if text.startswith("/"):
        return run_command(text)
    ui.reply(chat, text)
    return CommandResult()

def run_command(text):
    """Run a typed command such as "/words 24"."""
    command = text.split()[0]
    arg = text[len(command):]
    if command not in COMMANDS:
        ui.error(f"Command not found: {command}. Type /help for the list of commands.")
        return CommandResult()
    if command not in ARGUMENT_COMMANDS and text != command:   # e.g. "/books 2"
        ui.error(f"{command} doesn't take anything after it. Type /help for the list of commands.")
        return CommandResult()
    if command in ("/quit", "/exit"):
        return CommandResult(leave=True)
    try:
        return {**PLAIN_COMMANDS, **ARGUMENT_COMMANDS}[command](arg) or CommandResult()
    except ValueError as e:
        ui.error(str(e).replace("Ask the user which one, then use its id.", "Use the id, e.g. /switch #2.")
                 if command == "/switch" else str(e))
    return CommandResult()

def of_passage(kind, fn, usage):
    """A command that lists something of a passage: the current one, or a number given."""
    def run(arg):
        number = arg.strip().lstrip("#")
        if number and not number.isdecimal():
            return ui.error(usage)
        number = int(number) if number else None
        ui.result(fn(number), kind, passage=number)
    return run

def cmd_switch(arg):
    arg = arg.strip()
    if not arg:
        return ui.error("Usage: /switch <book id or title>, e.g. /switch 2 (see /books)")
    ui.result(start_book(arg), "place")

def cmd_sections(arg):
    args = arg.split()
    book = " ".join(a for a in args if a != "all")
    ui.result(sections(book, "all" in args), "sections", book=book, show_ahead="all" in args)

def cmd_study(arg):
    arg = arg.strip()
    if arg.lower() == "off":   # your first keystroke already stopped a running session
        stop_session()
        ui.result("Study session is off. Type /study to continue it.", "study")
    else:
        ui.result(start_session(arg), "study")

def move_to(**where):
    """Move the user's place (see go_to) and study the section there if needed.
    Returns (what happened, text typed meanwhile)."""
    global _from_command
    _from_command = True   # protected study; wait_for_study shows it
    try:
        result = go_to(**where)
    finally:
        _from_command = False
    studying = _pending_study if result.startswith("Moved") else None
    result = result.replace(f" Studying {studying} now.", "") if studying else result
    ui.result(result, "place")
    typed = ""
    if studying:   # an unstudied section: study it now; typing waits for it
        typed, _ = ui.wait_for_study(studying)
    return result, typed

def cmd_jump(arg):
    arg = arg.strip().lstrip("Ss")
    if not arg.isdigit():
        return ui.error("Usage: /jump <section number>, e.g. /jump 5 (see /sections)")
    result, typed = move_to(section=int(arg))
    if result.startswith("Moved"):
        ui.result("Type /next to read on.", "hint")
    return CommandResult(typed=typed)

def cmd_remove(arg):
    title = arg.strip()
    bid = find_book(title)[0]
    ui.result(remove_book(title).replace(" Ask the user to confirm.", ""), "remove", book_id=bid)
    answer = ui.confirm("Delete it?") if title else False
    if answer:
        ui.result(remove_book(title, confirmed=True), "removed", book_id=bid)
    elif answer is not None:
        ui.result("Kept.")

def cmd_next(arg):
    n = arg.split()[0] if arg.split() else "1"
    return next_passages(int(n) if n.isdigit() else 1)

def next_passages(count=1, discuss=True):
    """Show the next passage(s), study their section if needed, and start the discussion (unless the
    user typed while waiting, or discuss is False)."""
    global _from_command
    _from_command = True   # protected study; wait_for_study shows it
    try:
        result = read_next(count)
    finally:
        _from_command = False
    if not result.startswith("["):   # no file, or the end of the book
        ui.result(f"{NAME}: {result}", "end")
        return CommandResult()
    if _pending_study:   # its section isn't studied: do it now
        typed, any_key = ui.wait_for_study(_pending_study)
        if any_key:   # you typed while waiting: back to the prompt with your text
            return CommandResult(typed=typed)
    if discuss:
        no_skip = [f for f in TOOLS if f is not read_next]   # so it can't move you ahead
        ui.reply(chat, next_opener(), no_skip)
    return CommandResult()

PLAIN_COMMANDS = {
    "/help": lambda _: ui.result(HELP, "help"),
    "/current": lambda _: ui.result(show_current(), "current"),
    "/books": lambda _: ui.result(list_books(), "books"),
    "/tasks": lambda _: ui.result(list_tasks(), "tasks"),
    "/nightly": lambda _: ui.run(condense, True, what=f"{NAME} is thinking"),
}
ARGUMENT_COMMANDS = {
    "/addnote": lambda arg: ui.result(add_note(arg), "notes"),
    "/delnotes": lambda arg: ui.result(delete_notes(arg), "notes"),
    "/notes": of_passage("notes", list_notes, "Usage: /notes [passage number], e.g. /notes 24"),
    "/addwords": lambda arg: add_words(arg),
    "/findwords": lambda arg: find_words(arg),
    "/delwords": lambda arg: ui.result(delete_words(arg), "words"),
    "/words": of_passage("words", list_words, "Usage: /words [passage number], e.g. /words 24"),
    "/history": of_passage("history", history, "Usage: /history [passage number], e.g. /history 24"),
    "/delhistory": lambda arg: ui.result(delete_history(arg), "history"),
    "/switch": cmd_switch, "/sections": cmd_sections, "/study": cmd_study, "/jump": cmd_jump,
    "/lang": lambda arg: ui.result(set_reply_language(arg.strip()), "language"),
    "/remove": cmd_remove, "/next": cmd_next,
}

# ---------- the terminal ----------
def you(text):
    """Text you typed, in your color."""
    return f"{USER_COLOR}{text}\x1b[0m" if USER_COLOR and text else text

def bg_notice(text, hide_prompt=False):
    """Print a status line. If the prompt is on screen it's redrawn under the line, unless
    hide_prompt: then it stays hidden until the next keystroke (used while studying)."""
    global _prompt_hidden
    if _prompt_hidden:              # the cursor is already on a fresh line under the last notice
        out = f"[{text}]\n"
    elif _at_prompt and not _typed:  # replace the empty "You: " line with the notice
        out = f"\r[{text}]   \n"
    else:
        out = f"\r\n[{text}]\n"
    if _at_prompt and not hide_prompt:
        out += you("You: ") + f"{you(''.join(_typed))}"
    _prompt_hidden = _at_prompt and hide_prompt and not _typed
    print(out, end="", flush=True)

def show_prompt():
    """Bring the "You:" prompt back if a study notice hid it."""
    global _prompt_hidden
    if _prompt_hidden:
        _prompt_hidden = False
        print(you("You: ") + f"{you(''.join(_typed))}", end="", flush=True)

def show(text):
    print(f"\r{' ' * 50}\r\n{text}\n", flush=True)   # clears the "thinking" line first

def with_spinner(fn, *args, what=f"{NAME} is thinking"):
    """Run fn(*args) while showing how long it is taking."""
    done = threading.Event()

    def spin():
        t0 = time.time()
        while not done.wait(1):
            print(f"\r{what}... {time.time() - t0:.0f}s   ", end="", flush=True)

    t = threading.Thread(target=spin, daemon=True)
    t.start()
    try:
        return fn(*args)
    finally:
        done.set()
        t.join()
        print(f"\r{' ' * 70}\r", end="", flush=True)

def stream_reply(fn, *args):
    """Run fn(*args, on_token=...) showing the timer until the first word, then the words as they come."""
    done = threading.Event()
    lock = threading.Lock()
    state = {"started": False, "lead": True, "held": ""}

    def spin():
        t0 = time.time()
        while not done.wait(1):
            with lock:
                if not state["started"]:
                    print(f"\r{NAME} is thinking... {time.time() - t0:.0f}s   ", end="", flush=True)

    def on_token(text):
        with lock:
            if state["lead"]:              # drop the whitespace a reply often starts with
                text = text.lstrip()
                if not text:
                    return
                state["lead"] = False
            # hold back trailing whitespace: a blank line may be split across pieces
            text = state["held"] + text
            body = text.rstrip()
            state["held"] = text[len(body):]
            if not body:
                return
            text = compact(body)
            if not state["started"]:
                state["started"] = True
                print(f"\r{' ' * 70}\r{NAME}: ", end="", flush=True)
            print(text, end="", flush=True)

    t = threading.Thread(target=spin, daemon=True)
    t.start()
    try:
        reply = fn(*args, on_token=on_token)
    finally:
        done.set()
        t.join()
        with lock:
            if state["started"]:
                print(flush=True)
            else:
                print(f"\r{' ' * 70}\r", end="", flush=True)
    if not state["started"] and reply:   # nothing came through the stream: show it whole
        print(f"{NAME}: {compact(reply)}")
    return reply

def read_line(prompt="You: ", prefill=""):
    """Like input(), but every keystroke counts as activity: the first one cancels any running
    study step (and ends a /study session), and each one resets the idle timer.
    prefill starts the line with text already typed. Windows only; elsewhere uses input()."""
    global _at_prompt, _prompt_hidden
    try:
        import msvcrt
    except ImportError:
        try:
            return prefill + input(prompt + you(prefill) + USER_COLOR)
        finally:
            print("\x1b[0m", end="", flush=True)
    _prompt_hidden = False
    _typed[:] = list(prefill)
    print(prompt + you(prefill), end="", flush=True)
    _at_prompt = True
    try:
        return _read_keys(msvcrt)
    finally:
        _at_prompt = False

def _read_keys(msvcrt):
    global _last_key
    import unicodedata
    width = lambda ch: 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
    while True:
        ch = msvcrt.getwch()
        _last_key = time.time()
        touch()
        show_prompt()          # a study notice was showing: the keystroke brings the prompt back
        if len(_typed) == 0:   # you're starting to type: stop any studying right away
            if _session_book is not None:
                end_session_by_key()
            else:
                interrupt_study()
        if ch in ("\r", "\n"):
            print()
            line = "".join(_typed)
            _typed.clear()
            return line
        if ch == "\x03":
            raise KeyboardInterrupt
        if ch in ("\x00", "\xe0"):   # arrow/function keys arrive as two codes; ignore them
            msvcrt.getwch()
            continue
        if ch == "\b":
            if _typed:
                n = width(_typed.pop())
                print("\b" * n + " " * n + "\b" * n, end="", flush=True)
            continue
        if ch == "\t":
            ch = " "
        if ch.isprintable():
            _typed.append(ch)
            print(you(ch), end="", flush=True)

def notify(text):
    global _prompt_hidden
    lead = "" if _prompt_hidden else "\n"
    redraw = "\n" + you("You: ") + you("".join(_typed)) if _at_prompt else "\n"
    _prompt_hidden = False
    print(f"{lead}{NAME}: {compact(text)}{redraw}", end="", flush=True)

def confirm_command(text):
    """If the whole input is a command's name without the "/", ask whether it's meant as the command.
    Returns the input to act on; None = cancelled (Ctrl+C)."""
    command = "/" + text.lower()
    if command not in COMMANDS:
        return text
    while True:
        try:
            answer = input(f"Did you mean the command {command}? [Y/n] ").strip().lower()
        except (KeyboardInterrupt, EOFError):
            print()
            return None
        finally:
            touch()
        if answer in ("", "y", "yes"):
            return command
        if answer in ("n", "no"):
            return text
        print("Type y to run the command, n to send it as conversation, or press Ctrl+C to cancel.")

def wait_for_study(what):
    """After /jump or /next: wait until the section is studied. Typing doesn't cancel it; what
    you type is kept for your next line. Ctrl+C is the escape hatch: it cancels the study.
    Returns (typed text, whether you typed anything)."""
    try:
        import msvcrt
    except ImportError:
        msvcrt = None
    typed, any_key, t0, width = [], False, time.time(), 0
    while not _target_done.is_set():
        while msvcrt and msvcrt.kbhit():
            ch = msvcrt.getwch()
            any_key = True
            touch()
            if ch in ("\x00", "\xe0"):   # arrow/function key: a second code, no character
                msvcrt.getwch()
            elif ch == "\x03":           # Ctrl+C: stop waiting and cancel the study
                cancel_target()
                print(f"\r{' ' * width}\r[Stopped studying {what}.]")
                return "".join(typed), True
            elif ch == "\b":
                if typed:
                    typed.pop()
            elif ch == "\t":
                typed.append(" ")
            elif ch.isprintable():
                typed.append(ch)
        head = (f"{NAME} is studying {what}... {time.time() - t0:.0f}s "
                + ("(you'll get your line back when it's done): " if any_key
                   else "(typing waits until it's done)"))
        mine = "".join(typed) if any_key else ""
        line = head + mine
        print(f"\r{head}{you(mine)}{' ' * max(0, width - len(line))}", end="", flush=True)
        width = len(line)
        time.sleep(0.25)
    print(f"\r{' ' * width}\r", end="", flush=True)
    return "".join(typed), any_key

class Terminal(Output):
    """Prints everything."""

    def result(self, text, kind="", **data):
        print(text)

    def error(self, text):
        print(text)

    def passages(self, items):
        show("\n\n".join(f"[{p['head']}]\n{compact(p['text'])}" for p in items))   # a blank line only
                                                                                    # between passages
    def show(self, text):
        show(text)

    def notice(self, text, hide_prompt=False):
        bg_notice(text, hide_prompt)

    def idle(self):
        show_prompt()

    def failed(self, what, error):
        print(f"\n[{what} error: {error}]")

    def message(self, text, book_id=None):
        notify(text)
        windows_toast(text)

    def condensed(self, count, day, title):
        print(f"[condensed {count} messages from {day} for {title}]")

    def word(self, event, **d):
        if event == "exists":
            print(f"Already saved: {d['word']} (see /words)")
        elif event == "saving":
            print(f"[{d['head']}]")
        elif event in ("explained", "found"):
            print(format_word(d["id"], d["word"], d["notes"]), flush=True)
        elif event == "failed":
            print(f"- {d['word']}: couldn't explain it ({d['error']})")
        elif event == "stopped":
            print("[Stopped.]")
        elif event == "adding":
            print(f"{d['word']}: not found under passage {d['passage'] + 1}, adding it.")
        elif event == "done":
            left = d["total"] - d["explained"]
            print(f"Saved {d['total']} under passage {d['passage'] + 1}."
                  + (f" {left} not explained yet: add again with /addwords to retry." if left else ""))

    def run(self, fn, *args, what):
        return with_spinner(fn, *args, what=what)

    def reply(self, fn, *args):
        return stream_reply(fn, *args)

    def wait_for_study(self, what):
        return wait_for_study(what)

    def confirm(self, question):
        return input(f"{question} [y/N] ").strip().lower() == "y"

ui = Terminal()   # for the terminal and the nightly job; the server sets its own

if __name__ == "__main__":
    if os.name == "nt":
        os.system("")   # turns on color codes in older Windows consoles
    try:
        acquire_lock("the nightly job" if sys.argv[1:] == ["nightly"] else "the terminal version")
    except AlreadyRunning as e:
        sys.exit(str(e))
    mark_back_matter()   # also flags back matter in books imported before this existed
    relabel_in_book_language()   # Russian books studied earlier get Russian labels (from notes)
    if sys.argv[1:] == ["nightly"]:
        nightly()
        sys.exit()
    BOOKS_DIR.mkdir(exist_ok=True)
    threading.Thread(target=background_loop, daemon=True).start()
    print(f"Reading with {NAME}. /help for commands.")
    prefill = ""   # what was typed while waiting for studying starts the next line
    while True:
        try:
            text = read_line(you("You: "), prefill).strip()
            prefill = ""
        except (KeyboardInterrupt, EOFError):
            print()
            break
        if not text:
            continue
        touch()   # any input, commands included, counts as being active
        text = confirm_command(text)
        if text is None:
            continue
        done = handle_input(text)
        if done.leave:
            break
        prefill = done.typed
