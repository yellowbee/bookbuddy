"""The server's API, on a temporary database and the fake Ollama."""
import importlib
import json
import sys
import time

import ollama
import pytest
from fastapi.testclient import TestClient

from conftest import make_db
from fake_ollama import FakeOllama


@pytest.fixture
def srv(tmp_path, monkeypatch):
    """The server, freshly imported. srv.http is a client; srv.events collects what tabs would get."""
    class S:
        pass
    s = S()
    s.fake = FakeOllama()
    make_db(tmp_path / "test.db")
    monkeypatch.setenv("BOOK_BUDDY_DB", str(tmp_path / "test.db"))
    monkeypatch.setenv("OLLAMA_HOST", s.fake.url)
    client = ollama.Client(host=s.fake.url)
    for name in ("chat", "embed"):
        monkeypatch.setattr(ollama, name, getattr(client, name))
    for name in [m for m in sys.modules if m == "book_buddy" or m.split(".")[0] == "server"]:
        del sys.modules[name]
    main = importlib.import_module("server.main")
    s.bb, s.jobs, s.bus = main.bb, sys.modules["server.jobs"], main.bus
    s.events = []
    real = s.bus.publish

    def publish(type, **data):
        s.events.append({"type": type, **data})
        real(type, **data)
    monkeypatch.setattr(s.bus, "publish", publish)
    with TestClient(main.app, base_url="http://localhost:8377") as s.http:
        yield s
        s.fake.delay = s.fake.study_delay = 0
        if s.jobs.runner.current:
            s.jobs.runner.current.token.stop()
        idle(s)
    s.bb.db.close()
    s.fake.close()


def wait_for(condition, seconds=10):
    end = time.time() + seconds
    while not condition():
        assert time.time() < end, "timed out"
        time.sleep(0.02)


def idle(s):
    wait_for(lambda: s.jobs.runner.current is None)
    time.sleep(0.05)


def state(s):
    return s.http.get("/api/state").json()


def post(s, path, **body):
    """Post from a tab that shows the current place."""
    st = state(s)
    body = {"book_id": (st["book"] or {}).get("id"), "passage": st["passage"], **body}
    return s.http.post("/api" + path, json=body)


def done(s, path, **body):
    r = post(s, path, **body)
    assert r.status_code == 200, r.text
    idle(s)
    return [e for e in s.events if e["type"] == "job_end"][-1]


def history(s, n, bid=1):
    return [(m["role"], m["text"]) for m in s.http.get(f"/api/books/{bid}/passages/{n}/history").json()]


def dump(s):
    return list(s.bb.db.iterdump())


REPLY = "Reply to a user message.\n\nSecond paragraph, about it."


# ---------- reading ----------
def test_state(srv):
    st = state(srv)
    assert st["book"]["id"] == 1 and st["passage"] == 3 and st["book"]["next"] == 4 and st["book"]["started"]
    assert st["job"] is None and st["ollama"] and [b["id"] for b in st["books"]] == [1, 2, 3]


def test_passage(srv):
    p = srv.http.get("/api/books/1/passages/4").json()
    assert (p["passage"], p["total"], p["section"], p["sections"]) == (4, 7, 3, 5)
    assert p["chapter"] == "Part I › Chapter 2" and "\n\n" in p["text"]
    assert len(srv.http.get("/api/books/1/passages/3/words").json()) == 2
    assert len(srv.http.get("/api/books/1/passages/3/notes").json()) == 1
    for bad in ("/api/books/1/passages/8", "/api/books/1/passages/0", "/api/books/9/passages/1",
                "/api/books/3/passages/1", "/api/books/9/history", "/api/nothing"):
        assert srv.http.get(bad).status_code == 404


def test_browsing_never_involves_the_model_or_changes_anything(srv):
    prompt = srv.bb.system_prompt()
    before, requests, activity = dump(srv), len(srv.fake.requests), srv.bb._last_activity
    for n in range(1, 8):   # studied and unstudied sections, and back matter
        for part in ("", "/words", "/notes", "/history"):
            assert srv.http.get(f"/api/books/1/passages/{n}{part}").status_code == 200
    srv.http.get("/api/state"), srv.http.get("/api/books"), srv.http.get("/api/history")
    assert dump(srv) == before and len(srv.fake.requests) == requests
    assert srv.bb.system_prompt().replace(srv.bb.now(), "") == prompt.replace(srv.bb.now(), "")
    assert srv.bb._last_activity == activity and state(srv)["passage"] == 3


def test_browsing_doesnt_disturb_a_reply_or_studying(srv):
    srv.fake.study_delay = 1
    post(srv, "/move", to=6)
    wait_for(lambda: srv.bb.study_busy.is_set())
    for n in range(1, 8):
        assert srv.http.get(f"/api/books/1/passages/{n}").status_code == 200
    idle(srv)
    assert srv.bb.sections_data(1)[3]["state"] == "studied"
    srv.fake.delay = 1
    post(srv, "/input", text="hello")
    wait_for(lambda: state(srv)["job"]["phase"] == "replying")
    for n in range(1, 8):
        assert srv.http.get(f"/api/books/1/passages/{n}/history").status_code == 200
    idle(srv)
    assert history(srv, 6) == [("user", "hello"), ("assistant", REPLY)]


# ---------- talking ----------
def test_chat(srv):
    end = done(srv, "/input", text=" hello ")
    assert end["state"] == "done" and end["replied"]
    assert history(srv, 3)[-2:] == [("user", "hello"), ("assistant", REPLY)]
    tokens = [e for e in srv.events if e["type"] == "token"]
    assert "".join(t["text"] for t in tokens) == REPLY
    text = ""
    for t in tokens:
        assert t["at"] == len(text)
        text += t["text"]


def test_the_state_includes_a_reply_in_progress(srv):
    srv.fake.hang_after = 3
    post(srv, "/input", text="hello")
    wait_for(lambda: (state(srv)["job"] or {}).get("text") == "Reply to a")
    job = state(srv)["job"]
    assert (job["passage"], job["user_text"], job["phase"]) == (3, "hello", "replying")
    shown = [m for m in srv.http.get("/api/books/1/passages/3/history").json() if m["id"] <= job["last_message"]]
    assert "hello" not in [m["text"] for m in shown]   # (it's in the job, so it doesn't show twice)


def test_busy(srv):
    srv.fake.delay = 1
    post(srv, "/input", text="one")
    for path, body in (("/input", {"text": "two"}), ("/next", {}), ("/move", {"to": 1}), ("/books/2/current", {}),
                       ("/input", {"text": "/jump 1"})):
        r = post(srv, path, **body)
        assert r.status_code == 409 and r.json()["detail"]["code"] == "busy"
    idle(srv)
    assert state(srv)["passage"] == 3
    assert [t for r, t in history(srv, 3) if r == "user"].count("two") == 0


def test_moved_meanwhile(srv):
    before = dump(srv)
    for path, body in (("/input", {"text": "x"}), ("/next", {}), ("/move", {"to": 1})):
        r = srv.http.post("/api" + path, json={"book_id": 1, "passage": 2, **body})
        assert r.status_code == 409 and r.json()["detail"]["code"] == "moved"
    assert dump(srv) == before and srv.jobs.runner.current is None


def test_stop_before_the_first_word(srv):
    srv.fake.delay = 30
    before = history(srv, 3)
    job = post(srv, "/input", text="hello").json()["job"]
    wait_for(lambda: len(srv.fake.requests) == 1)
    assert srv.http.post(f"/api/jobs/{job}/cancel").json() == {"stopped": True}
    idle(srv)
    end = [e for e in srv.events if e["type"] == "job_end"][-1]
    assert (end["state"], end["restore"], end["error"]) == ("stopped", "hello", None)
    assert history(srv, 3) == before
    assert srv.http.post(f"/api/jobs/{job}/cancel").json() == {"stopped": False}


def test_stop_in_the_middle(srv):
    srv.fake.hang_after = 3
    job = post(srv, "/input", text="hello").json()["job"]
    wait_for(lambda: (state(srv)["job"] or {}).get("text") == "Reply to a")
    srv.http.post(f"/api/jobs/{job}/cancel")
    idle(srv)
    end = [e for e in srv.events if e["type"] == "job_end"][-1]
    assert (end["state"], end["restore"]) == ("stopped", None)
    assert history(srv, 3)[-1] == ("assistant", "Reply to a\n\n(stopped)")


def test_a_failing_model(srv):
    before = history(srv, 3)
    srv.fake.fail = True
    end = done(srv, "/input", text="hello")
    assert end["state"] == "failed" and "fake failure" in end["error"] and end["restore"] == "hello"
    assert history(srv, 3) == before and srv.jobs.runner.current is None


def test_ollama_not_running(srv, monkeypatch):
    dead = ollama.Client(host="http://127.0.0.1:9")
    monkeypatch.setattr(ollama, "chat", dead.chat)
    monkeypatch.setattr(srv.bb, "OLLAMA_URL", "http://127.0.0.1:9")
    end = done(srv, "/input", text="hello")
    assert end["state"] == "failed" and "Ollama isn't running" in end["error"] and end["restore"] == "hello"
    assert state(srv)["ollama"] is False
    assert srv.http.get("/api/books/1/passages/1").status_code == 200   # reading still works
    assert srv.http.post("/api/ollama/check").json() == {"ok": False}


# ---------- place ----------
def test_next(srv):
    srv.bb.q("UPDATE sections SET notes='N' WHERE notes IS NULL")
    done(srv, "/next")
    assert state(srv)["passage"] == 4
    assert history(srv, 4) == [("user", "(read the next passage)"), ("assistant", REPLY)]
    n = len(srv.fake.requests)
    done(srv, "/next", count=2, discuss=False)
    assert state(srv)["passage"] == 6 and len(srv.fake.requests) == n
    place = [e for e in srv.events if e["type"] == "place"][-1]
    assert (place["passage"], place["shown"]) == (6, [5, 6])


def test_next_at_the_end(srv):
    srv.bb.q("UPDATE sections SET notes='N' WHERE notes IS NULL")
    done(srv, "/move", to=7)
    assert state(srv)["book"]["next"] is None
    done(srv, "/next")
    assert state(srv)["passage"] == 7 and any(e["type"] == "notice" and e["kind"] == "end" for e in srv.events)


def test_set_current_then_next(srv):
    srv.bb.q("UPDATE sections SET notes='N' WHERE notes IS NULL")
    n = len(srv.fake.requests)
    done(srv, "/move", to=5)
    assert state(srv)["passage"] == 5 and len(srv.fake.requests) == n   # no discussion
    prompt = srv.bb.system_prompt()
    assert prompt.count(srv.bb.passage_data(1, 4)["text"]) == 1
    done(srv, "/next", discuss=False)
    assert state(srv)["passage"] == 6


def test_set_current_studies_the_section_first(srv):
    srv.fake.study_delay = 0.5
    post(srv, "/move", to=6)
    wait_for(lambda: (state(srv)["job"] or {}).get("phase") == "studying")
    assert "section 4" in state(srv)["job"]["what"] and state(srv)["passage"] == 6
    srv.http.post("/api/activity", json={"draft": True})   # typing doesn't cancel it
    idle(srv)
    assert srv.bb.sections_data(1)[3]["state"] == "studied"


def test_cancel_studying(srv):
    srv.fake.study_delay = 30
    job = post(srv, "/next").json()["job"]
    wait_for(lambda: (state(srv)["job"] or {}).get("phase") == "studying")
    wait_for(lambda: srv.bb.study_busy.is_set())
    srv.http.post(f"/api/jobs/{job}/cancel")
    idle(srv)
    assert [e for e in srv.events if e["type"] == "job_end"][-1]["state"] == "stopped"
    assert state(srv)["passage"] == 4 and history(srv, 4) == []   # moved, but no discussion
    wait_for(lambda: not srv.bb.study_busy.is_set())
    assert srv.bb.sections_data(1)[2]["state"] == "unstudied"


def test_typing_while_next_studies_leaves_the_opener_out(srv):
    srv.fake.study_delay = 0.7
    post(srv, "/next")
    wait_for(lambda: (state(srv)["job"] or {}).get("phase") == "studying")
    srv.http.post("/api/activity", json={"draft": True})
    idle(srv)
    assert history(srv, 4) == [] and srv.bb.sections_data(1)[2]["state"] == "studied"


def test_next_studies_then_discusses(srv):
    srv.fake.study_delay = 0.3
    done(srv, "/next")
    assert history(srv, 4)[-1] == ("assistant", REPLY)


def test_page_moves_you(srv):
    """Asked to move: the place changes, and the reply is filed at the new place."""
    srv.bb.q("UPDATE sections SET notes='N' WHERE notes IS NULL")
    done(srv, "/input", text='TOOL go_to {"passage": 6}')
    assert state(srv)["passage"] == 6
    assert history(srv, 3)[-1][0] == "user" and history(srv, 6) == [
        ("assistant", "Reply to a tool message.\n\nSecond paragraph, about it.")]
    jobs = [e["job"] for e in srv.events if e["type"] == "job"]
    assert (jobs[-1]["passage"], jobs[-1]["from_passage"]) == (6, 3)


def test_switch_book(srv):
    done(srv, "/books/2/current")
    st = state(srv)
    assert (st["book"]["id"], st["passage"], st["book"]["started"], st["book"]["next"]) == (2, 1, False, 1)
    done(srv, "/books/3/current")
    st = state(srv)
    assert (st["book"]["id"], st["passage"], st["book"]["next"]) == (3, None, None)
    done(srv, "/input", text="about the paper book")
    assert len(srv.http.get("/api/books/3/history").json()) == 2
    assert srv.http.post("/api/books/99/current").status_code == 404


def test_page_switches_books(srv):
    done(srv, "/input", text='TOOL start_book {"book": "#2"}')
    assert [e for e in srv.events if e["type"] == "place"][-1]["book_id"] == 2


def test_no_current_book(srv):
    srv.bb.set_setting("current_book", "")
    assert state(srv)["book"] is None and state(srv)["passage"] is None
    done(srv, "/input", text="hi")
    assert len(srv.http.get("/api/history").json()) == 2
    done(srv, "/next")
    assert any("No current book" in (e.get("error") or "") for e in srv.events)
    assert post(srv, "/move", to=1).status_code == 400


# ---------- typed commands ----------
def test_typed_commands(srv):
    srv.bb.q("UPDATE sections SET notes='N' WHERE notes IS NULL")
    done(srv, "/input", text="/jump 4")
    assert state(srv)["passage"] == 6
    done(srv, "/input", text="/books")
    assert "The Lamp" in [e for e in srv.events if e["type"] == "notice"][-1]["text"]
    done(srv, "/input", text="/jump 99")
    assert "no section 99" in [e for e in srv.events if e["type"] == "notice"][-1]["text"]
    done(srv, "/input", text="/switch 2")
    assert [e for e in srv.events if e["type"] == "place"][-1]["book_id"] == 2
    n = len(srv.fake.requests)
    for text in ("/nope", "/delwords 1"):
        assert post(srv, "/input", text=text).status_code == 400
    assert len(srv.fake.requests) == n   # never sent to the model
    assert post(srv, "/input", text="  ").status_code == 400


# ---------- selecting words ----------
def find(srv, text, n=3):
    r = srv.http.get(f"/api/books/1/passages/{n}/words/find", params={"text": text})
    assert r.status_code == 200, r.text
    return [w["word"] for w in r.json()]


def test_finding_a_selected_word_only_reads(srv):
    before, requests = dump(srv), len(srv.fake.requests)
    assert find(srv, "Lit") == ["lit"] and find(srv, " lamp, ") == ["lamp"]
    assert find(srv, "light") == ["lit"]   # the dictionary form saved in its notes
    assert find(srv, "oil") == [] and find(srv, ",") == [] and find(srv, "lit", n=4) == []
    assert dump(srv) == before and len(srv.fake.requests) == requests
    assert srv.http.get("/api/books/1/passages/9/words/find", params={"text": "x"}).status_code == 404


def test_saving_a_selected_word(srv):
    end = done(srv, "/words", text="oil, can")   # commas aren't separators here: one phrase
    assert end["state"] == "done" and end["kind"] == "word"
    words = srv.http.get("/api/books/1/passages/3/words").json()
    assert words[-1]["word"] == "oil can" and words[-1]["notes"].startswith("(word, verb) Fake explanation.")
    assert find(srv, "oil can") == ["oil can"]
    jobs = [e["job"] for e in srv.events if e["type"] == "job"]
    assert any(j["what"] == "Explaining 1/1: oil can" for j in jobs)
    assert any(e["type"] == "changed" for e in srv.events)


def test_saving_a_word_needs_your_place_and_a_free_slot(srv):
    r = srv.http.post("/api/words", json={"book_id": 1, "passage": 4, "text": "oil"})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "moved"
    assert post(srv, "/words", text=" , ").status_code == 400
    srv.fake.delay = 5
    assert post(srv, "/input", text="hi").status_code == 200
    assert post(srv, "/words", text="oil").json()["detail"]["code"] == "busy"
    assert len(srv.http.get("/api/books/1/passages/3/words").json()) == 2


def test_stop_explaining_a_word(srv):
    srv.fake.delay = 5
    job = post(srv, "/words", text="oil").json()["job"]
    wait_for(lambda: srv.fake.requests)
    srv.http.post(f"/api/jobs/{job}/cancel")
    idle(srv)
    assert [e for e in srv.events if e["type"] == "job_end"][-1]["state"] == "stopped"
    words = srv.http.get("/api/books/1/passages/3/words").json()
    assert words[-1]["word"] == "oil" and words[-1]["notes"] is None   # kept, to explain later


def test_a_word_that_cant_be_explained(srv):
    srv.fake.fail = True
    end = done(srv, "/words", text="oil")
    assert end["state"] == "done"
    assert "Couldn't explain oil" in [e for e in srv.events if e["type"] == "notice"][-1]["text"]


# ---------- security, events ----------
def test_only_our_own_page(srv):
    get = lambda **h: srv.http.get("/api/state", headers=h).status_code
    assert get() == 200 and get(origin="http://localhost:8377") == 200
    assert get(host="evil.example") == 403 and get(host="evil.example:8377") == 403
    assert get(origin="http://evil.example") == 403 and get(origin="http://localhost:3000") == 403
    assert get(origin="null") == 403 and get(**{"sec-fetch-site": "cross-site"}) == 403
    r = srv.http.post("/api/input", json={"text": "x"}, headers={"origin": "http://evil.example"})
    assert r.status_code == 403
    for path in ("/docs", "/openapi.json", "/book_buddy.db", "/books/", "/assets/../../book_buddy.db"):
        assert srv.http.get(path).status_code in (403, 404)
    assert "default-src 'self'" in srv.http.get("/api/state").headers["content-security-policy"]


def test_lock(srv):
    import os
    import subprocess
    from conftest import ROOT
    p = subprocess.run([sys.executable, "-m", "server"], cwd=ROOT, capture_output=True, text=True, timeout=60,
                       env={**os.environ, "BOOK_BUDDY_PORT": "8398"})
    assert p.returncode == 1 and "already running (the server" in p.stderr and "Traceback" not in p.stderr


def test_event_stream(srv):
    """Two tabs get the same events in order; a closed tab is forgotten."""
    import asyncio

    async def run():
        tabs = [srv.bus.stream() for _ in range(2)]
        first = [await anext(t) for t in tabs]
        srv.bus.publish("notice", text="Привет")
        srv.bus.publish("changed")
        got = [[json.loads((await anext(t))[6:]) for _ in range(2)] for t in tabs]
        for t in tabs:
            await t.aclose()
        return first, got

    first, got = asyncio.run(run())
    assert all(json.loads(f[6:]) == {"type": "hello"} for f in first)
    assert got[0] == got[1] == [{"type": "notice", "text": "Привет"}, {"type": "changed"}]
    assert srv.bus._tabs == []
