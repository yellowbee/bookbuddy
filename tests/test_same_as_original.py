"""The copied engine must behave like the original in ollama/: same terminal output, same requests
to the model (prompts, tools and tool results included), same data saved.

The intended changes are first made to a copy of the original (see reference): Page always sees the
current passage, Next goes to the passage after it, the Next opener names the passage, search uses
bge-m3, and the words table has two columns for Japanese entries (see japanese_processing.md)."""
import importlib.util
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
from datetime import datetime

import pytest

from conftest import ORIGINAL, ROOT, TESTS, fill_db
from fake_ollama import FakeOllama

pytestmark = pytest.mark.skipif(not ORIGINAL.exists(), reason="the original engine isn't there")
REAL_DB = ROOT / "book_buddy.db"
BOOK = "Chapter 1\n\n" + "\n\n".join(f"Sentence {i} about the sea and the lamp. " * 5 for i in range(40))


def reference(folder):
    """The original engine with the intended changes, and nothing else."""
    s = ORIGINAL.read_text("utf-8")

    def sub(old, new):
        nonlocal s
        assert s.count(old) == 1, old
        s = s.replace(old, new)

    sub('''    pos = q("SELECT pos FROM books WHERE id=?", (bid,))[0][0]
    rows = q("SELECT idx, chapter, text FROM passages WHERE book_id=? AND idx>=?''',
        '''    pos = q("SELECT pos FROM books WHERE id=?", (bid,))[0][0]
    if get_setting(f"cur_passage_{bid}"):
        pos = current_passage(bid) + 1
    rows = q("SELECT idx, chapter, text FROM passages WHERE book_id=? AND idx>=?''')
    sub('''    set_setting(f"cur_passage_{bid}", idx)
    sec = q(''', '''    set_setting(f"cur_passage_{bid}", idx)
    total = q("SELECT COUNT(*) FROM passages WHERE book_id=?", (bid,))[0][0]
    for ch, t in q("SELECT chapter, text FROM passages WHERE book_id=? AND idx=?", (bid, idx)):
        show(f"[{passage_title(bid, name, idx, ch, total)}]\\n{compact(t)}")
    sec = q(''')
    sub('''        lang = reply_language(bid)
        if lang != "English" or''', '''        here = current_passage(bid)
        if here is not None and not any(i == here for i, _, _ in recent):
            ch, t = q("SELECT chapter, text FROM passages WHERE book_id=? AND idx=?", (bid, here))[0]
            parts.append("The passage the user is on now (it's on their screen):\\n"
                         f"[{ch} · passage {here + 1}]\\n{t}")
        lang = reply_language(bid)
        if lang != "English" or''')
    sub("Type /next to read from there.", "Type /next to read on.")
    sub("move to the start of section n, then /next to read it",
        "move to the start of section n and show it; /next then reads on")
    sub('''EMBED_MODEL = "nomic-embed-text"    # for searching passages by meaning; "bge-m3" is better for
                                    # non-English books (ollama pull bge-m3; books re-index themselves)''',
        '''EMBED_MODEL = "bge-m3"              # for searching passages by meaning, in any language (ollama pull
                                    # bge-m3); books made with another model re-index themselves''')
    sub('''               "WHERE passage IS NULL AND section IS NOT NULL")
    db.commit()
''', '''               "WHERE passage IS NULL AND section IS NOT NULL")
    db.commit()
    if "form" not in [c[1] for c in db.execute("PRAGMA table_info(words)")]:
        db.execute("ALTER TABLE words ADD COLUMN form TEXT")   # Japanese: the word as in its passage
        db.execute("ALTER TABLE words ADD COLUMN kind TEXT")   # Japanese: 'word' or 'phrase'
        db.commit()
''')
    sub('''NEXT_OPENER = "(I just read the passage above. Start the discussion about it.)"   # sent by /next
''', '''NEXT_OPENER = "(I just read the passage above. Start the discussion about it.)"   # sent by /next

def next_opener():
    bid = current_book_id()
    idx = None if bid is None else current_passage(bid)
    if idx is None:
        return NEXT_OPENER
    title = q("SELECT title FROM books WHERE id=?", (bid,))[0][0]
    chapter = q("SELECT chapter FROM passages WHERE book_id=? AND idx=?", (bid, idx))
    where = f"passage {idx + 1} of '{title}'" + (f", {chapter[0][0]}" if chapter else "")
    return f"(I just read the passage above: {where}. Start the discussion about it, in {reply_language(bid)}.)"
''')
    sub("                opener = NEXT_OPENER\n", "                opener = next_opener()\n")
    sub('''                  "Ukrainian": "Нічні підйоми Мари до маяка"}''',
        '''                  "Ukrainian": "Нічні підйоми Мари до маяка",
                  "Japanese": "マラが毎晩灯台に上る"}''')   # Japanese books' section labels
    path = folder / "reference.py"
    path.write_text(s, "utf-8", newline="")
    return path


COMMANDS = """/help
/current
/books
/books 2
/tasks
/sections
/sections all
/sections nothing like this
/nope
/words
/words 1
/words 99999
/words x
/notes
/notes 1
/notes x
/notes 999999
/history
/history 1
/history x
/addnote A new note
/addnote
/notes
/delnotes 1 2, 999999
/delnotes
/delwords
/delwords x
/delwords 1, 999999
/delhistory
/delhistory 3 4 999999
/addwords
/addwords gave up, gave  up, glow
/words
/addwords glow
/findwords
/findwords lit, glow, lamp, shone
/switch
/switch nothing like this
/switch 3
/current
/next
/words
/addwords x
/sections
/history
/jump 1
/switch #1
/lang Klingon
/lang
/jump
/jump x
/jump 999
/jump 1
/next
/next 2
/jump S2
/next
/next abc
/study off
/study 3
/study nothing like this
/nightly x
/nightly
/books
hello there
n-word is not a command""".splitlines()

TALK = ["hello there", "TOOL list_books {}", "TOOL list_tasks {}", "TOOL sections {}",
        'TOOL sections {"book": "#3"}', 'TOOL chapters {}', 'TOOL chapters {"book": "3"}',
        'TOOL read_next {}', 'TOOL go_to {"chapter": "Chapter"}', 'TOOL go_to {"passage": 2}',
        'TOOL go_to {"section": 99}', 'TOOL section_notes {"section": 1}', 'TOOL section_notes {}',
        'TOOL section_notes {"section": 4}', 'TOOL search_book {"query": "lamp"}',
        'TOOL add_book {"title": "New One", "file": "sea.txt"}', 'TOOL add_book {"title": "New One"}',
        'TOOL add_book {"title": "Gone", "file": "missing.txt"}',
        'TOOL attach_file {"file": "sea.txt", "book": "Paper Book"}',
        'TOOL set_reading_task {"time": "21:00", "goal": "read"}', 'TOOL set_reading_task {"time": "late"}',
        'TOOL cancel_task {"task_id": 1}', 'TOOL set_check_ins {"every_hours": 48}',
        'TOOL set_reply_language {"language": "russian"}', 'TOOL set_priority {"book": "#3", "priority": 5}',
        'TOOL update_progress {"progress": "p. 9", "book": "#3"}',
        'TOOL set_book_status {"book": "#3", "status": "paused"}', 'TOOL remove_book {"book": "#3"}',
        'TOOL remove_book {"book": "#3", "confirmed": true}', 'TOOL start_book {"book": "#2"}',
        'TOOL study_session {"on": false}', 'TOOL no_such_tool {}', "ещё один вопрос", "/books", "/history"]

SCENARIOS = {
    "commands": dict(lines=COMMANDS),
    "talk": dict(lines=TALK),
    "russian": dict(lines=["/switch 2", "/next", "/addwords поплёлся, ветер", "/findwords поплестись", "/words",
                           "привет", "/lang English", "привет", "/sections", "/history"]),
    "study, waiting": dict(lines=["/jump 3", "/next", "/next", "/next"], study_delay=0.7),
    "study, typing meanwhile": dict(lines=["/jump 3", "\b\b/current"], wait_keys=list("hi"), study_delay=1.2),
    "study, typing during next": dict(lines=["/jump 2", "/next", "/next", "/next", " there"],
                                      wait_keys=list("hi"), study_delay=1.2),
    "study, Ctrl+C": dict(lines=["/jump 3", "/current"], wait_keys=["a", "\x03"], study_delay=1.5),
    "bare command names": dict(lines=["books", "tasks", "current", "/quit"], answers="y\nmaybe\nn\n\n"),
    "remove, kept": dict(lines=["/remove 3", "/remove", "/remove nothing like this", "/books"], answers="n\n"),
    "remove, done": dict(lines=["/remove 1", "/books", "/current", "hello"], answers="y\n"),
    "model failing": dict(lines=["/addwords glow", "/words"], fail=True),
    "nightly": dict(lines=[], args=["nightly"]),
    "exit": dict(lines=["/exit", "/books"]),
}


def tidy(text):
    """Remove what depends on the clock: times, counters, and the live "studying... 3s" lines."""
    text = re.sub(r"\r[^\r\n]*(?:is studying|is thinking\.\.\.|Explaining \d)[^\r\n]*", "", text)
    text = re.sub(r"\r +(?=\r)", "", text)
    text = re.sub(r"\b\d\d:\d\d\b", "HH:MM", text)
    text = re.sub(r"\d+h \d+m|\d+m \d+s|\b\d+s\b", "Ns", text)
    return text


def play(script, folder, source_db, sc):
    folder.mkdir()
    shutil.copy(script, folder / "book_buddy.py")
    shutil.copy(source_db, folder / "book_buddy.db")
    (folder / "books").mkdir()
    (folder / "books" / "sea.txt").write_text(BOOK, "utf-8")
    (folder / "scenario.json").write_text(json.dumps(sc), "utf-8")
    fake = FakeOllama()
    fake.study_delay, fake.fail = sc.get("study_delay", 0), sc.get("fail", False)
    env = {**os.environ, "OLLAMA_HOST": fake.url, "PYTHONUTF8": "1"}
    env.pop("BOOK_BUDDY_DB", None)
    try:
        p = subprocess.run([sys.executable, str(TESTS / "run_terminal.py"), str(folder / "book_buddy.py"),
                            str(folder / "scenario.json"), *sc.get("args", [])],
                           input=sc.get("answers", "").encode(), capture_output=True, env=env, timeout=180,
                           cwd=folder)
    finally:
        fake.close()
    db = sqlite3.connect(folder / "book_buddy.db")
    dump = "\n".join(db.iterdump())
    db.close()

    def clean(s):
        s = s.replace(json.dumps(str(folder))[1:-1], "FOLDER").replace(str(folder), "FOLDER")
        return re.sub(r"\d{4}-\d\d-\d\d \d\d:\d\d", "NOW", s)

    errors = p.stderr.decode("utf-8", "replace")
    return {"code": p.returncode, "error": errors.strip().splitlines()[-1:], "stderr": errors,
            "out": tidy(clean(p.stdout.decode("utf-8"))), "db": clean(dump),
            "requests": [clean(json.dumps(r, ensure_ascii=False, sort_keys=True)) for r in fake.requests]}


def real_copy(path):
    """A copy of the development database, adjusted so nothing depends on the date or on timing."""
    src = sqlite3.connect(f"file:{REAL_DB.as_posix()}?mode=ro", uri=True)
    db = sqlite3.connect(path)
    src.backup(db)
    src.close()
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    db.execute("UPDATE messages SET ts=? WHERE condensed=0", (now,))
    db.execute("UPDATE sections SET notes='N', label=coalesce(label,'L') WHERE notes IS NULL")
    db.execute("UPDATE sections SET notes=NULL WHERE idx=2")   # one section per book left to study
    db.commit()
    db.close()


@pytest.fixture(scope="module")
def databases(tmp_path_factory):
    d = tmp_path_factory.mktemp("dbs")
    shutil.copy(ORIGINAL, d / "book_buddy.py")   # the original makes the tables
    subprocess.run([sys.executable, "-c", "import book_buddy; book_buddy.db.close()"], cwd=d, check=True)
    (d / "book_buddy.db").rename(d / "small.db")
    fill_db(d / "small.db")
    if REAL_DB.exists():
        real_copy(d / "real.db")
    return d


@pytest.mark.parametrize("which", ["small", "real"])
@pytest.mark.parametrize("name", SCENARIOS)
def test_terminal(name, which, databases, tmp_path):
    source = databases / f"{which}.db"
    if not source.exists():
        pytest.skip("no development database")
    sc = SCENARIOS[name]
    old = play(reference(tmp_path), tmp_path / "old", source, sc)
    new = play(ROOT / "book_buddy.py", tmp_path / "new", source, sc)
    if which == "small":   # the scenario must really run through, not crash the same way twice
        assert old["code"] == 0, old["stderr"]
    for part in ("code", "error", "out", "requests", "db"):
        assert new[part] == old[part], part
    assert old["out"].strip()
    assert name not in ("commands", "talk", "russian", "nightly") or len(old["requests"]) > 2


def load(script, db, name):
    old = os.environ.get("BOOK_BUDDY_DB")
    os.environ["BOOK_BUDDY_DB"] = str(db)
    try:
        spec = importlib.util.spec_from_file_location(name, script)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    finally:
        if old is None:
            os.environ.pop("BOOK_BUDDY_DB")
        else:
            os.environ["BOOK_BUDDY_DB"] = old
    return mod


@pytest.mark.parametrize("which", ["small", "real"])
def test_prompt_tools_and_lists(which, databases, tmp_path):
    """For every book, at several places: the same system prompt and texts. And the same tools."""
    from ollama._utils import convert_function_to_tool
    if not (databases / f"{which}.db").exists():
        pytest.skip("no development database")
    mods = []
    for side, script in (("old", reference(tmp_path)), ("new", ROOT / "book_buddy.py")):
        d = tmp_path / side
        d.mkdir()
        shutil.copy(script, d / "book_buddy.py")
        shutil.copy(databases / f"{which}.db", d / "book_buddy.db")
        m = load(d / "book_buddy.py", d / "book_buddy.db", f"bb_{side}_{which}")
        m.now = lambda: "2026-01-01 00:00"
        mods.append(m)
    old, new = mods
    try:
        tools = [[convert_function_to_tool(f).model_dump() for f in m.TOOLS] for m in mods]
        assert tools[0] == tools[1]
        assert old.PERSONA == new.PERSONA and old.COMMANDS == new.COMMANDS
        assert old.HELP.replace(str(tmp_path / "old"), "") == new.HELP.replace(str(tmp_path / "new"), "")
        for (bid,) in old.q("SELECT id FROM books"):
            total = old.q("SELECT COUNT(*) FROM passages WHERE book_id=?", (bid,))[0][0]
            for m in mods:
                m.set_setting("current_book", bid)
            for pos in {0, 1, total // 2, max(total - 1, 0), total}:
                for m in mods:
                    m.q("UPDATE books SET pos=? WHERE id=?", (pos, bid))
                    m.set_setting(f"cur_passage_{bid}", max(pos - 1, 0))
                assert old.system_prompt() == new.system_prompt()
                for call in (lambda m: m.list_books(), lambda m: m.list_tasks(), lambda m: m.sections(),
                             lambda m: m.chapters(), lambda m: m.describe_check_ins(),
                             lambda m: m.recent_messages()):
                    assert call(old) == call(new)
                for spoiler_safe, show_ahead in ((True, False), (True, True)):
                    for m in mods:
                        m.SPOILER_SAFE = spoiler_safe
                    assert old.sections(show_ahead=show_ahead) == new.sections(show_ahead=show_ahead)
                for m in mods:
                    m.SPOILER_SAFE = False
                for fn in ("show_current", "list_words", "list_notes", "history"):
                    got = []
                    for m in mods:
                        try:
                            got.append(getattr(m, fn)())
                        except ValueError as e:
                            got.append(("error", str(e)))
                    assert got[0] == got[1]
    finally:
        for m in mods:
            m.db.close()
