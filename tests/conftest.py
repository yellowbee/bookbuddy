import importlib.util
import os
import sqlite3
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pytest

from fake_ollama import FakeOllama

ROOT = Path(__file__).parent.parent
TESTS = Path(__file__).parent
ORIGINAL = ROOT.parent / "ollama" / "book_buddy.py"
NOW = datetime.now().strftime("%Y-%m-%d %H:%M")


def make_db(path):
    """A small database; the engine under test creates the tables, so the schema is always its own."""
    env = {**os.environ, "BOOK_BUDDY_DB": str(path)}
    subprocess.run([sys.executable, "-c", "import book_buddy; book_buddy.db.close()"], cwd=ROOT,
                   env=env, check=True)
    fill_db(path)


def fill_db(path):
    """An English and a Russian book, a paper book, and some discussion."""
    db = sqlite3.connect(path)
    db.executemany("INSERT INTO books(id,title,author,added,status,priority,pos,progress,overview,memory,"
                   "next_up) VALUES (?,?,?,?,?,?,?,?,?,?,?)", [
        (1, "The Lamp", "A. Writer", "2026-01-01", "reading", 2, 3, "", "A guide.", "Talked a lot.", "Go on."),
        (2, "Маяк", "", "2026-01-02", "queued", 0, 0, "", "", "", ""),
        (3, "Paper Book", "B. Author", "2026-01-03", "reading", 0, 0, "ch. 4", "", "", "")])
    chapters = ["Preface", "Part I › Chapter 1", "Part I › Chapter 1", "Part I › Chapter 2",
                "Part I › Chapter 2", "Part II › Chapter 3", "Index"]
    db.executemany("INSERT INTO passages VALUES (1,?,?,?,?)", [
        (i, ch, f"She lit the lamp {i}.\n\nNobody looked up at {i}.", f"[{i + 1}.0, 2.0, 1.0]")
        for i, ch in enumerate(chapters)])
    db.executemany("INSERT INTO sections(book_id,idx,start,end,chapter,notes,label,skip) "
                   "VALUES (1,?,?,?,?,?,?,?)", [
        (0, 0, 0, "Preface", "Notes 0", "Opening words", 0),
        (1, 1, 2, "Part I › Chapter 1", "Notes 1", "Lighting the lamp", 0),
        (2, 3, 4, "Part I › Chapter 2", None, None, 0),
        (3, 5, 5, "Part II › Chapter 3", None, None, 0),
        (4, 6, 6, "Index", None, None, 1)])
    db.executemany("INSERT INTO passages VALUES (2,?,?,?,?)", [
        (i, "Глава 1", f"Он поплёлся домой {i}.\n\nВетер торопил его.", f"[{i + 1}.0, 1.0, 1.0]")
        for i in range(3)])
    db.execute("INSERT INTO sections(book_id,idx,start,end,chapter) VALUES (2,0,0,2,'Глава 1')")
    db.executemany("INSERT INTO settings VALUES (?,?)", [
        ("current_book", "1"), ("cur_passage_1", "2"), ("disc_section_1", "1"), ("language_1", "English"),
        ("reader_profile", "Likes lamps."), ("checkin_paused_until", "2999-01-01")])
    db.executemany("INSERT INTO messages(ts,role,content,book_id,proactive,condensed,section,passage) "
                   "VALUES (?,?,?,1,?,?,1,?)", [
        ("2026-01-05 20:00", "user", "An old thought.", 0, 1, 2),
        ("2026-01-05 20:01", "assistant", "An old answer.", 0, 1, 2),
        (NOW, "user", "(I just read the passage above. Start the discussion about it.)", 0, 0, 2),
        (NOW, "assistant", "What about\n\nthe lamp?", 0, 0, 2),
        (NOW, "assistant", "Hello again.", 1, 0, 2)])
    db.execute("INSERT INTO journal(day,book_id,summary,open_questions,next_up) "
               "VALUES ('2026-01-05',1,'S','[\"Who lit it?\"]','N')")
    db.execute("INSERT INTO tasks(book_id,days,time,goal,last_sent) VALUES (1,'daily','20:30','a chapter',?)",
               (NOW[:10],))
    db.execute("INSERT INTO words(book_id,passage,word,notes,added) VALUES "
               "(1,2,'lit','(light, verb) To start burning.\nConjugation: x',?)", (NOW,))
    db.execute("INSERT INTO words(book_id,passage,word,added) VALUES (1,2,'lamp',?)", (NOW,))
    db.execute("INSERT INTO passage_notes(book_id,passage,text,added) VALUES (1,2,'My note',?)", (NOW,))
    db.commit()
    db.close()


@pytest.fixture
def fake():
    f = FakeOllama()
    yield f
    f.close()


@pytest.fixture
def bb(tmp_path, fake, monkeypatch):
    """The engine, freshly imported on a small temporary database and the fake Ollama."""
    path = tmp_path / "test.db"
    make_db(path)
    monkeypatch.setenv("BOOK_BUDDY_DB", str(path))
    monkeypatch.setenv("OLLAMA_HOST", fake.url)
    import ollama
    client = ollama.Client(host=fake.url)
    for name in ("chat", "embed"):   # the module-level functions keep the host they started with
        monkeypatch.setattr(ollama, name, getattr(client, name))
    spec = importlib.util.spec_from_file_location("bb_under_test", ROOT / "book_buddy.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.DB_PATH == path
    yield mod
    mod.db.close()


# A Japanese book as Aozora Bunko publishes them (in Shift_JIS, with markup), for importing.
AOZORA = """灯台守の娘
作者不詳

-------------------------------------------------------
【テキスト中に現れる記号について】

《》：ルビ
（例）灯台《とうだい》
-------------------------------------------------------

［＃５字下げ］第一章［＃「第一章」は中見出し］

　マラは油の缶を腰に抱え、灯台《とうだい》の階段をゆっくりと上っていった。九十一、九十二。父に教わったとおり、段を数えながら上る。
　最上階に着くと、彼女は芯を切りそろえ、袖でガラスを拭いてから、ランプに火を灯した。火はなかなかつかなかった。
""" + "　窓の外では、灰色の港が闇に沈みかけていた。波止場には一艘の舟も見えない。風が強くなり、ガラスがかすかに鳴った。\n" * 12 + """
［＃５字下げ］第二章［＃「第二章」は中見出し］

　夜半過ぎ、沖の方で小さな光がまたたいた。マラは立ち上がり、望遠鏡をのぞいた。
""" + "　舟が砂に乗り上げたとき、トマスは膝まで海に入って、男を引きずり出した。\n" * 12 + """

底本：「灯台守の娘」テスト文庫
"""
