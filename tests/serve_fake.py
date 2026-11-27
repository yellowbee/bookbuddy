"""The real server on a throwaway database and the fake Ollama, for browser tests (and for trying the
UI without the model):  uv run python tests/serve_fake.py [port]
POST /fake with e.g. {"delay": 5} sets how the fake model behaves; {"reset": true} starts afresh."""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
port = int(sys.argv[1]) if len(sys.argv) > 1 else 8399

from fake_ollama import FakeOllama   # noqa: E402

fake = FakeOllama()
db = Path(tempfile.mkdtemp(prefix="bookbuddy-")) / "fake.db"
os.environ["BOOK_BUDDY_DB"], os.environ["OLLAMA_HOST"] = str(db), fake.url

import uvicorn   # noqa: E402

import book_buddy as bb   # noqa: E402
from conftest import AOZORA, fill_db   # noqa: E402
from fastapi import Request   # noqa: E402
from server.main import app   # noqa: E402

TEXT = ["Mara climbed the last turn of the stair with the oil can against her hip, counting as her father "
        "had taught her: ninety-one, ninety-two. Nobody sensible would be out tonight.",
        "She trimmed the wick, wiped the glass with her sleeve, and lit the lamp. It caught slowly, as "
        "though it resented being needed.", "“You could leave it dark,” Tomas had said at supper.",
        "トマスは黙って灯台を見上げた。灯台守の娘は猫の手も借りたいほど忙しかった。"]   # for Japanese words


def reset():
    tables = [t for (t,) in bb.q("SELECT name FROM sqlite_master WHERE type='table'")]
    for t in tables:
        bb.q(f"DELETE FROM {t}")
    fill_db(db)
    for (i,) in bb.q("SELECT idx FROM passages WHERE book_id=1"):
        bb.q("UPDATE passages SET text=? WHERE book_id=1 AND idx=?",
             (f"Passage number {i + 1} begins here.\n\n" + "\n\n".join(TEXT), i))
    fake.delay = fake.study_delay = fake.word_delay = 0
    fake.hang_after, fake.fail = None, False
    fake.requests.clear()


reset()
control = []
# Book files to import, in a folder of their own (never the real books folder)
bb.BOOKS_DIR = db.parent / "books"
bb.BOOKS_DIR.mkdir()
(bb.BOOKS_DIR / "tomoshibi.txt").write_bytes(AOZORA.replace("\n", "\r\n").encode("cp932"))
(bb.BOOKS_DIR / "the_sea.txt").write_text("Chapter 1\n\n" + "The sea was grey and the wind was cold. " * 80, "utf-8")


@app.post("/fake")
async def set_fake(request: Request):
    body = await request.json()
    if body.pop("reset", False):
        reset()
    for key, value in body.items():
        setattr(fake, key, value)
    return {"requests": len(fake.requests), "db": list(bb.db.iterdump())}


uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning", timeout_graceful_shutdown=1)
