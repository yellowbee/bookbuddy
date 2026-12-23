"""The server's API, on a temporary database and the fake Ollama."""
import importlib
import json
import os
import sys
import time
from pathlib import Path

import ollama
import pytest
from fastapi.testclient import TestClient

from conftest import AOZORA, make_db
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
    assert p["label"] is None   # section 3 isn't studied yet
    assert srv.http.get("/api/books/1/passages/3").json()["label"] == "Lighting the lamp"
    assert len(srv.http.get("/api/books/1/passages/3/words").json()) == 2
    assert len(srv.http.get("/api/books/1/passages/3/notes").json()) == 1
    for bad in ("/api/books/1/passages/8", "/api/books/1/passages/0", "/api/books/9/passages/1",
                "/api/books/3/passages/1", "/api/books/9/history", "/api/nothing"):
        assert srv.http.get(bad).status_code == 404


def search(s, text, bid=1):
    r = s.http.get(f"/api/books/{bid}/search", params={"text": text})
    assert r.status_code == 200, r.text
    return r.json()


def test_search(srv):
    found = search(srv, "lit the lamp")   # in all 7 passages: the first 5, in book order
    assert found["count"] == 7 and [r["passage"] for r in found["results"]] == [1, 2, 3, 4, 5]
    first = found["results"][0]
    assert (first["chapter"], first["before"], first["match"]) == ("Preface", "She ", "lit the lamp")
    assert first["after"].startswith(" 0. Nobody looked up")   # paragraphs joined onto one line
    assert [r["passage"] for r in search(srv, "lamp 5.")["results"]] == [6]
    assert search(srv, "  lit   the lamp ")["count"] == 7   # spaces as in the passages
    assert search(srv, "Lit the lamp")["count"] == 0         # exactly: same case
    assert search(srv, "lamp 5. Nobody")["count"] == 0       # not across paragraphs
    assert search(srv, "   ") == {"count": 0, "results": []}
    assert search(srv, "поплёлся", bid=2)["count"] == 3
    assert srv.http.get("/api/books/9/search", params={"text": "x"}).status_code == 404


def test_search_shows_the_match_with_context(srv):
    long = "word " * 60 + "the lighthouse keeper" + " more" * 60
    srv.bb.q("UPDATE passages SET text=? WHERE book_id=1 AND idx=0", (long,))
    r = search(srv, "lighthouse")["results"][0]
    assert r["before"] == "…word word word word word word word the " and r["after"].endswith("more…")
    srv.bb.q("UPDATE passages SET text=? WHERE book_id=1 AND idx=0", ("あ" * 30 + "灯台守" + "い" * 60,))
    r = search(srv, "灯台守")["results"][0]
    assert (r["before"], len(r["after"])) == ("…" + "あ" * 12, 41)


def test_sections(srv):
    rows = srv.http.get("/api/books/1/sections").json()
    assert [(r["section"], r["start"], r["end"], r["state"]) for r in rows] == [
        (1, 1, 1, "studied"), (2, 2, 3, "studied"), (3, 4, 5, "unstudied"), (4, 6, 6, "unstudied"),
        (5, 7, 7, "back_matter")]
    assert rows[1]["part"] == "Part I" and rows[1]["chapter"] == "Chapter 1"
    assert rows[1]["label"] == "Lighting the lamp" and rows[1]["discussed"] == 5
    assert rows[2]["label"] is None and "idx" not in rows[0]
    assert [r["here"] for r in rows] == [False, True, False, False, False]   # passage 3 is in section 2
    assert srv.http.get("/api/books/3/sections").json() == []                # a paper book
    assert srv.http.get("/api/books/9/sections").status_code == 404


def test_a_sentence_starting_with_book_is_not_a_part(srv):
    raw = "Книга основана на реальных событиях.\n\nГлава 1\n\nТекст первой главы.\n\nГлава 2\n\nТекст."
    assert [c for c, _ in srv.bb.split_book(raw)] == ["Opening", "Глава 1", "Глава 2"]
    assert [c for c, _ in srv.bb.split_book("Книга первая\n\nГлава 1\n\nТекст.")] == ["Книга первая › Глава 1"]


def test_browsing_never_involves_the_model_or_changes_anything(srv):
    prompt = srv.bb.system_prompt()
    before, requests, activity = dump(srv), len(srv.fake.requests), srv.bb._last_activity
    for n in range(1, 8):   # studied and unstudied sections, and back matter
        for part in ("", "/words", "/notes", "/history"):
            assert srv.http.get(f"/api/books/1/passages/{n}{part}").status_code == 200
    srv.http.get("/api/state"), srv.http.get("/api/books"), srv.http.get("/api/history")
    srv.http.get("/api/books/1/sections"), srv.http.get("/api/books/1/sections?all=true")
    search(srv, "lamp")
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


def test_study_book_studies_it_all_then_stops(srv):
    assert state(srv)["book"]["fully_studied"] is False
    r = srv.http.post("/api/study")
    assert r.json() == {"session": 1} and state(srv)["session"] == 1
    wait_for(lambda: state(srv)["session"] is None, 20)   # done with the book: the session ends
    assert [s["state"] for s in srv.bb.sections_data(1)] == ["studied"] * 4 + ["back_matter"]
    assert srv.bb.q("SELECT overview FROM books WHERE id=1")[0][0]   # and its reader's guide
    assert state(srv)["book"]["fully_studied"] is True   # so Study book is disabled
    wait_for(lambda: {"type": "session", "book_id": None} in srv.events)
    assert any(e["type"] == "notice" and e["text"].startswith("Study session done: “") for e in srv.events)
    r = srv.http.post("/api/study")   # nothing left
    assert r.status_code == 409 and "already fully studied" in r.json()["detail"]["text"]


def test_stop_study(srv):
    srv.fake.study_delay = 30
    srv.http.post("/api/study")
    wait_for(lambda: srv.bb.study_busy.is_set())
    about = {"book_id": 1, "section": 3, "chapter": "Chapter 2"}   # what's being studied
    wait_for(lambda: {"type": "study", "studying": True, "about": about} in srv.events)
    assert state(srv)["studying"] and state(srv)["study_about"] == about
    assert srv.http.delete("/api/study").json() == {"session": None}
    assert state(srv)["session"] is None and {"type": "session", "book_id": None} in srv.events
    wait_for(lambda: not srv.bb.study_busy.is_set())   # the section it was on stops too
    assert srv.bb.sections_data(1)[2]["state"] == "unstudied"


def test_typing_stops_study_book(srv):
    srv.fake.study_delay = 30
    srv.http.post("/api/study")
    wait_for(lambda: srv.bb.study_busy.is_set())
    srv.http.post("/api/activity", json={"draft": True})
    assert state(srv)["session"] is None
    wait_for(lambda: not srv.bb.study_busy.is_set())   # the running section was cancelled
    assert any(e["type"] == "notice" and "you started typing" in e["text"] for e in srv.events)


def test_study_book_needs_a_file(srv):
    done(srv, "/books/3/current")   # a paper book
    r = srv.http.post("/api/study")
    assert r.status_code == 409 and "no file" in r.json()["detail"]["text"] and state(srv)["session"] is None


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


def test_remove_book(srv):
    """The Library shows what removing a book deletes, and removes it only when confirmed."""
    r = srv.http.get("/api/books/1/removal").json()
    assert r["title"] == "The Lamp" and r["counts"]["passages"] == 7 and r["counts"]["saved words"] == 2
    assert srv.http.delete("/api/books/1").status_code == 400   # not confirmed
    assert srv.http.get("/api/books/1/removal").status_code == 200
    assert srv.http.delete("/api/books/1?confirmed=true").status_code == 200
    idle(srv)
    st = state(srv)
    assert [b["id"] for b in st["books"]] == [2, 3] and st["book"] is None and st["passage"] is None
    assert not srv.bb.q("SELECT 1 FROM passages WHERE book_id=1 UNION ALL SELECT 1 FROM messages "
                        "WHERE book_id=1 UNION ALL SELECT 1 FROM words WHERE book_id=1")
    assert [e for e in srv.events if e["type"] == "place"][-1]["book_id"] is None
    assert any(e["type"] == "notice" and "Removed “The Lamp”" in e["text"] for e in srv.events)
    assert srv.http.delete("/api/books/1?confirmed=true").status_code == 404
    done(srv, "/books/2/current")   # a book that isn't current: the current one stays
    assert srv.http.delete("/api/books/3?confirmed=true").status_code == 200
    idle(srv)
    assert state(srv)["book"]["id"] == 2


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


def test_deleting_a_word(srv):
    words = srv.http.get("/api/books/1/passages/3/words").json()
    wid = words[0]["id"]
    srv.fake.delay = 1   # a reply in progress doesn't stop it: deleting doesn't involve the model
    post(srv, "/input", text="hello")
    r = srv.http.delete(f"/api/words/{wid}", params={"book_id": 1, "passage": 3})
    assert r.json() == {"deleted": wid} and {"type": "changed"} in srv.events
    assert [w["id"] for w in srv.http.get("/api/books/1/passages/3/words").json()] == [w["id"] for w in words[1:]]
    assert srv.http.delete(f"/api/words/{wid}", params={"book_id": 1, "passage": 3}).status_code == 404
    other = words[1]["id"]
    r = srv.http.delete(f"/api/words/{other}", params={"book_id": 1, "passage": 4})   # not your place
    assert r.status_code == 409 and r.json()["detail"]["code"] == "moved"
    assert len(srv.http.get("/api/books/1/passages/3/words").json()) == 1


def test_notes(srv):
    url = "/api/books/1/passages/3/notes"
    before = srv.http.get(url).json()
    srv.fake.delay = 1   # a reply in progress doesn't stop it: notes don't involve the model
    post(srv, "/input", text="hello")
    r = post(srv, "/notes", text="  Her witness\nis the lamp ")
    nid = r.json()["id"]
    assert {"type": "changed"} in srv.events
    added = srv.http.get(url).json()[-1]
    assert added["id"] == nid and added["text"] == "Her witness\nis the lamp" and len(added["added"]) == 16
    assert post(srv, "/notes", text="  ").status_code == 400
    r = srv.http.post("/api/notes", json={"book_id": 1, "passage": 4, "text": "x"})   # not your place
    assert r.status_code == 409 and r.json()["detail"]["code"] == "moved"
    r = srv.http.delete(f"/api/notes/{nid}", params={"book_id": 1, "passage": 4})
    assert r.status_code == 409
    assert srv.http.delete(f"/api/notes/{nid}", params={"book_id": 1, "passage": 3}).json() == {"deleted": nid}
    assert srv.http.get(url).json() == before
    assert srv.http.delete(f"/api/notes/{nid}", params={"book_id": 1, "passage": 3}).status_code == 404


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


# ---------- Japanese words (japanese_processing.md, section 6) ----------
JA = "トマスは黙って灯台を見上げた。灯台守の娘は猫の手も借りたいほど忙しかった。"


@pytest.fixture
def ja(srv):
    """The current passage (3) in Japanese, with a phrase and two words saved under it."""
    srv.bb.q("UPDATE passages SET text=? WHERE book_id=1 AND idx=2", (JA,))
    srv.bb.q("DELETE FROM words")
    for word, form, kind in (("猫の手も借りたい", "猫の手も借りたい", "phrase"), ("灯台", "灯台", "word"),
                             ("見上げる", "見上げ", "word")):
        srv.bb.q("INSERT INTO words(book_id,passage,word,notes,form,kind) VALUES (1,2,?,'n',?,?)", (word, form, kind))
    return srv


def test_a_japanese_selection_finds_a_phrase_first_then_words(ja):
    before, requests = dump(ja), len(ja.fake.requests)
    assert find(ja, "猫の手も借りたい") == ["猫の手も借りたい"]   # as it is, not split
    assert find(ja, "灯台を見上げた") == ["灯台", "見上げる"]      # by its words, any form
    assert find(ja, "見上げて") == ["見上げる"]
    assert find(ja, "猫の手") == []
    assert dump(ja) == before and len(ja.fake.requests) == requests   # only reads; no model


def test_the_words_of_a_japanese_selection(ja):
    r = ja.http.get("/api/books/1/passages/3/words/split", params={"text": "灯台守の娘"})
    rows = [(p["text"], p["word"], p["reading"], p["minor"], p["joined"]) for p in r.json()]
    assert rows == [("灯台守", "灯台守", "とうだいもり", False, True), ("灯台", "灯台", "とうだい", False, False),
                    ("守", "守", "もり", False, False), ("の", "の", "の", True, False),
                    ("娘", "娘", "むすめ", False, False)]
    r = ja.http.get("/api/books/1/passages/3/words/split", params={"text": "見上げた。"})
    assert [(p["text"], p["word"], p["reading"], p["pos"]) for p in r.json()] == [
        ("見上げ", "見上げる", "みあげる", "verb"), ("た", "た", "た", "auxiliary")]   # no punctuation
    assert ja.http.get("/api/books/1/passages/3/words/split", params={"text": "lamp"}).status_code == 400


def test_saving_checked_japanese_words(ja):
    ja.bb.q("DELETE FROM words")
    end = done(ja, "/words", kind="words", words=[{"word": "見上げる", "form": "見上げ"}, {"word": "灯台守", "form": "灯台守"}])
    assert end["state"] == "done"
    words = {w["word"]: w for w in ja.http.get("/api/books/1/passages/3/words").json()}
    up = words["見上げる"]
    assert (up["form"], up["kind"]) == ("見上げ", "word")
    assert up["notes"].splitlines() == ["(みあげる, verb) to look up at; to raise one's eyes",
                                       "In this passage: Fake context.",
                                       "Other senses: 2. to look up to; to admire; to respect"]
    assert words["灯台守"]["notes"].startswith("(とうだいもり, noun) lighthouse keeper")
    prompts = [r[1]["messages"][-1]["content"] for r in ja.fake.requests if r[0] == "/api/chat"]
    assert len(prompts) == 2 and not any("Conjugate" in p for p in prompts)   # no conjugation
    assert 'appears as "見上げ", in this sentence: トマスは黙って灯台を見上げた。' in prompts[0]
    assert "1. to look up at; to raise one's eyes" in prompts[0] and JA in prompts[0]


def test_saving_a_japanese_phrase(ja):
    ja.bb.q("DELETE FROM words")
    done(ja, "/words", kind="phrase", text="猫の手も借りたい")
    (w,) = ja.http.get("/api/books/1/passages/3/words").json()
    assert (w["word"], w["form"], w["kind"]) == ("猫の手も借りたい", "猫の手も借りたい", "phrase")
    assert w["notes"].splitlines()[0] == "(phrase) extremely busy; wanting even the help of a cat"   # no furigana
    assert post(ja, "/words", kind="words", words=[]).status_code == 400


def test_typed_japanese_words(ja):
    ja.bb.q("DELETE FROM words")
    ja.bb.add_words("見上げた, 猫の手も借りたい")   # (as typed /addwords does)
    rows = [(w["word"], w["form"], w["kind"]) for w in ja.bb.words_data(1, 2)]
    assert rows == [("見上げる", "見上げ", "word"), ("猫の手も借りたい", "猫の手も借りたい", "phrase")]


def test_older_databases_get_the_japanese_columns(tmp_path):
    import sqlite3
    import subprocess
    path = tmp_path / "old.db"
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE words(id INTEGER PRIMARY KEY, book_id INTEGER, passage INTEGER, word TEXT, "
               "notes TEXT, added TEXT)")
    db.execute("INSERT INTO words(book_id,passage,word,notes) VALUES (1,0,'glow','n')")
    db.commit()
    db.close()
    subprocess.run([sys.executable, "-c", "import book_buddy; book_buddy.db.close()"], check=True,
                   cwd=str(Path(__file__).parent.parent), env={**os.environ, "BOOK_BUDDY_DB": str(path)})
    db = sqlite3.connect(path)
    assert db.execute("SELECT word, notes, form, kind FROM words").fetchall() == [("glow", "n", None, None)]


# ---------- the Library: adding books ----------
@pytest.fixture
def library(srv, tmp_path, monkeypatch):
    books = tmp_path / "books"
    books.mkdir()
    (books / "tomoshibi.txt").write_bytes(AOZORA.replace("\n", "\r\n").encode("cp932"))
    (books / "sea.txt").write_text("Chapter 1\n\n" + "The sea was grey and the wind was cold. " * 80, "utf-8")
    (books / "notes.doc").write_text("not a book", "utf-8")
    monkeypatch.setattr(srv.bb, "BOOKS_DIR", books)
    return srv


def imported(s):
    wait_for(lambda: s.http.get("/api/state").json()["importing"] is None, 30)
    idle(s)
    return [e["text"] for e in s.events if e["type"] == "notice"][-1]


def test_the_book_files(library):
    assert library.http.get("/api/books/files").json()["files"] == ["sea.txt", "tomoshibi.txt"]


def test_importing_a_japanese_book(library):
    r = library.http.post("/api/books", json={"title": "灯台守の娘", "file": "tomoshibi.txt"})
    assert r.json() == {"importing": True}
    assert imported(library).startswith("Added “灯台守の娘”:")
    bb, st = library.bb, state(library)
    assert st["book"]["title"] == "灯台守の娘" and not st["book"]["started"]   # current, not started yet
    bid = st["book"]["id"]
    assert bb.book_language(bid) == "Japanese"
    rows = bb.q("SELECT chapter, text FROM passages WHERE book_id=? ORDER BY idx", (bid,))
    assert [c for c, _ in rows][0] == "第一章" and "第二章" in [c for c, _ in rows]
    text = "".join(t for _, t in rows)
    assert "灯台の階段" in text and not any(m in text for m in ("《", "［＃", "底本", "-----", "作者不詳"))
    assert all(len(t) < 1000 for _, t in rows) and len(rows) >= 3
    steps = [e["importing"]["step"] for e in library.events if e["type"] == "import" and e["importing"]]
    assert steps[0] == "reading" and "indexing" in steps and steps[-1] == "saving"


def test_adding_a_paper_book_and_refusals(library):
    done(library, "/books", title="Salt Roads", author="", file=None, start=False)
    assert "Salt Roads" in [b["title"] for b in state(library)["books"]] and state(library)["book"]["id"] == 1
    for body, code in (({"title": "salt roads"}, 409), ({"title": "X", "file": "missing.txt"}, 404),
                       ({"title": "X", "file": "notes.doc"}, 404), ({"title": "X", "file": "../book_buddy.db"}, 404),
                       ({"title": " "}, 400)):
        assert library.http.post("/api/books", json=body).status_code == code, body


def test_an_import_waits_for_a_reply_and_can_be_cancelled(library, monkeypatch):
    library.fake.delay = 1.5
    assert post(library, "/input", text="hi").status_code == 200
    library.http.post("/api/books", json={"title": "Sea", "file": "sea.txt", "start": False})
    assert imported(library).startswith("Added “Sea”")   # saved once the reply was done
    assert state(library)["book"]["id"] == 1 and history(library, 3)[-1] == ("assistant", REPLY)

    def slow(texts, kind, progress=None):
        for i in range(100):
            time.sleep(0.05)
            progress(i, 100)
    monkeypatch.setattr(library.bb, "embed", slow)
    library.http.post("/api/books", json={"title": "Sea again", "file": "sea.txt"})
    wait_for(lambda: (state(library)["importing"] or {}).get("step") == "indexing")
    assert library.http.post("/api/books", json={"title": "Other", "file": "sea.txt"}).status_code == 409
    assert library.http.post("/api/import/cancel").json() == {"stopped": True}
    assert "Stopped importing" in imported(library)
    assert "Sea again" not in [b["title"] for b in state(library)["books"]]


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
