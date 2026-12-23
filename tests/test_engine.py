"""What the copied engine can do that the original can't."""
import os
import re
import signal
import sqlite3
import subprocess
import sys
import threading
import time

import pytest

from conftest import ROOT


@pytest.fixture
def ui(bb):
    """An output object that records what it's told, like the server's will."""
    class Recorder(bb.Output):
        def __init__(self):
            self.log, self.answer, self.typed = [], False, ("", False)

        def result(self, text, kind="", **data):
            self.log.append(("result", kind, text, data))

        def error(self, text):
            self.log.append(("error", text))

        def passages(self, items):
            self.log.append(("passages", [p["idx"] for p in items]))

        def word(self, event, **data):
            self.log.append(("word", event, data))

        def confirm(self, question):
            return self.answer

        def wait_for_study(self, what):
            self.log.append(("wait", what))
            return self.typed

    bb.ui = Recorder()
    return bb.ui


def dump(bb):
    return list(bb.db.iterdump())


def stop_when(token, condition, box):
    """Stop the job from another thread once condition() holds, as the server will."""
    def run():
        end = time.time() + 10
        while not condition() and time.time() < end:
            time.sleep(0.02)
        time.sleep(0.2)
        box["at"] = time.time()
        token.stop()
    threading.Thread(target=run, daemon=True).start()


# ---------- stopping ----------
def test_stop_before_the_first_word(bb, fake):
    fake.delay = 30   # the model is "reading the prompt"
    before, token, box = dump(bb), bb.CancelToken(), {}
    stop_when(token, lambda: fake.requests, box)
    with bb.cancellable(token), pytest.raises(bb.Stopped) as e:
        bb.chat("hello", on_token=lambda t: None)
    assert time.time() - box["at"] < 2
    assert e.value.partial == "" and dump(bb) == before   # the message is gone again
    assert fake.disconnected.wait(2)   # Ollama sees the connection close, and stops
    assert not bb._chat_busy


def test_stop_in_the_middle_of_a_reply(bb, fake):
    fake.hang_after = 3
    token, box, seen = bb.CancelToken(), {}, []
    stop_when(token, lambda: len(seen) == 3, box)
    with bb.cancellable(token), pytest.raises(bb.Stopped) as e:
        bb.chat("hello", on_token=seen.append)
    assert time.time() - box["at"] < 2
    assert e.value.partial == "Reply to a"
    assert fake.disconnected.wait(2)
    last = bb.history_data(1, 2)[-2:]
    assert [(m["role"], m["text"]) for m in last] == [
        ("user", "hello"), ("assistant", "Reply to a\n\n(stopped)")]


def test_stop_without_streaming(bb, fake):
    fake.delay = 30
    before, token, box = dump(bb), bb.CancelToken(), {}
    stop_when(token, lambda: fake.requests, box)
    with bb.cancellable(token), pytest.raises(bb.Stopped):
        bb.chat("hello")
    assert time.time() - box["at"] < 2 and dump(bb) == before


def test_stop_while_a_tool_is_using_the_model(bb, fake):
    """Stopping isn't reported to the model as a failed tool; what tools did already stays done."""
    fake.study_delay = 30
    token, box, tools = bb.CancelToken(), {}, []
    stop_when(token, lambda: any("study notes in English" in r[1]["messages"][-1]["content"]
                                 for r in fake.requests), box)
    with bb.cancellable(token), pytest.raises(bb.Stopped):
        bb.chat('TOOL section_notes {"section": 3}', on_token=lambda t: None,
                on_tool=lambda *a: tools.append(a))
    assert time.time() - box["at"] < 2
    assert tools == [] and len(fake.requests) == 2


def test_stop_explaining_words(bb, fake, ui):
    fake.delay = 30
    token, box = bb.CancelToken(), {}
    stop_when(token, lambda: fake.requests, box)
    with bb.cancellable(token):
        bb.add_words("glow, shine")
    assert time.time() - box["at"] < 2
    assert [x[1] for x in ui.log] == ["saving", "explaining", "stopped", "done"]
    assert [(w["word"], w["notes"]) for w in bb.words_data(1, 2)][-2:] == [("glow", None), ("shine", None)]
    assert not bb._chat_busy


def test_stopped_already(bb, fake):
    token = bb.CancelToken()
    token.stop()
    with bb.cancellable(token), pytest.raises(bb.Stopped):
        bb.ask("hello")
    assert fake.requests == []


def test_a_token_only_affects_its_own_thread(bb, fake):
    token = bb.CancelToken()
    token.stop()
    got = []
    with bb.cancellable(token):
        t = threading.Thread(target=lambda: got.append(bb.ask("hello")))
        t.start()
        t.join()
    assert got and bb.ask("hello") == got[0]   # nor later requests of this one


def test_a_failing_model_is_not_a_stop(bb, fake):
    fake.fail = True
    with bb.cancellable(bb.CancelToken()), pytest.raises(Exception, match="fake failure"):
        bb.chat("hello", on_token=lambda t: None)


def test_cancellable_requests_are_the_same_requests(bb, fake):
    for stream in (False, True):
        kw = {"on_token": lambda t: None} if stream else {}
        fake.requests.clear()
        bb.now = lambda: "2026-01-01 00:00"
        msgs = [{"role": "user", "content": "hi"}]
        bb.run_model(list(msgs), **kw)
        with bb.cancellable(bb.CancelToken()):
            bb.run_model(list(msgs), **kw)
        assert fake.requests[0] == fake.requests[1]


# ---------- tools, output, commands ----------
def test_on_tool(bb, fake, ui):
    calls = []
    bb.chat('TOOL go_to {"passage": 2}', on_tool=lambda *a: calls.append(a))
    assert calls == [("go_to", {"passage": 2}, "Moved to passage 2 in #1 'The Lamp'.")]


def test_importing_the_engine_prints_nothing_and_takes_no_lock(tmp_path):
    env = {**os.environ, "BOOK_BUDDY_DB": str(tmp_path / "x.db")}
    p = subprocess.run([sys.executable, "-c", "import book_buddy"], cwd=ROOT, env=env, capture_output=True)
    assert (p.returncode, p.stdout, p.stderr) == (0, b"", b"")
    assert (tmp_path / "x.db").exists() and not (tmp_path / "x.lock").exists()


def test_nothing_is_printed_with_another_output(bb, fake, ui, capsys):
    bb.study_now = lambda *a, **k: None   # (no background thread in this test)
    for line in ("/books", "/words", "/words x", "/nope", "/books 2", "/addwords glow", "/findwords glow",
                 "/history", "/next", "/sections", "/lang", "/nightly", "/help", "/study 3", "hello"):
        bb.handle_input(line)
    assert capsys.readouterr().out == ""
    kinds = [x[1] for x in ui.log if x[0] == "result"]
    assert kinds == ["books", "words", "history", "sections", "language", "help", "study"]
    assert ("passages", [3]) in ui.log
    assert [x[1] for x in ui.log if x[0] == "word"] == ["saving", "explaining", "explained", "done", "found"]


def test_next_with_and_without_discussing(bb, fake, ui):
    bb.study_now = lambda *a, **k: None
    bb.next_passages(2, discuss=False)
    assert ui.log == [("passages", [3, 4])] and fake.requests == []
    assert bb.current_passage(1) == 4
    bb.next_passages()
    body = fake.requests[0][1]
    assert body["messages"][-1]["content"] == ("(I just read the passage above: passage 6 of 'The Lamp', "
                                               "Part II › Chapter 3. Start the discussion about it, in English.)")
    assert bb.shown_message("user", body["messages"][-1]["content"]) == "(read the next passage)"
    assert "read_next" not in [t["function"]["name"] for t in body["tools"]]


def test_next_waits_for_study_and_skips_the_opener_if_you_typed(bb, fake, ui):
    bb.start_study = lambda: None
    ui.typed = ("hi", True)
    assert bb.run_command("/next").typed == "hi"
    assert ui.log[-1][0] == "wait" and fake.requests == []


def test_next_without_a_current_book(bb, fake, ui):
    bb.set_setting("current_book", "")
    bb.run_command("/next")
    assert ui.log[0][0] == "error" and "No current book" in ui.log[0][1]


def test_remove_asks(bb, ui):
    for ui.answer, kept in ((False, True), (None, True), (True, False)):
        bb.run_command("/remove 3")
        assert bool(bb.q("SELECT 1 FROM books WHERE id=3")) == kept


def test_every_command_has_a_handler(bb):
    assert bb.COMMANDS == {*bb.PLAIN_COMMANDS, *bb.ARGUMENT_COMMANDS, "/quit", "/exit"}


# ---------- data ----------
def test_data(bb):
    books = bb.books_data()
    assert [b["id"] for b in books] == [1, 2, 3] and books[0]["current"] and books[0]["studied"] == 2
    secs = bb.sections_data(1)
    assert [s["state"] for s in secs] == ["studied", "studied", "unstudied", "unstudied", "back_matter"]
    assert [s["here"] for s in secs] == [False, False, True, False, False]
    assert secs[1]["part"] == "Part I" and secs[1]["discussed"] == 5
    p = bb.passage_data(1, 2)
    assert (p["section"], p["total"]) == (1, 7) and "\n\n" in p["text"]
    assert bb.passage_data(1, 99) is None and bb.passage_data(9, 0) is None
    assert bb.sections_data(3) == [] and bb.chapters_data(3) == []
    assert [m["text"] for m in bb.history_data(1, 2)][2] == "(read the next passage)"
    assert bb.history_data(1, 2)[-1]["proactive"]
    assert bb.tasks_data()[0]["goal"] == "a chapter"
    assert bb.book_counts(1)["passages"] == 7


def test_hidden_labels_are_left_out_of_the_data(bb):
    bb.SPOILER_SAFE = True
    bb.q("UPDATE sections SET notes='N', label='Twist' WHERE book_id=1 AND idx=3")
    assert bb.sections_data(1)[3]["state"] == "hidden" and bb.sections_data(1)[3]["label"] is None
    assert bb.sections_data(1, show_ahead=True)[3]["label"] == "Twist"


def test_looking_at_data_changes_nothing_and_never_calls_the_model(bb, fake):
    before, prompt = dump(bb), bb.system_prompt()
    before = dump(bb)   # (the prompt itself may record the book's language)
    for bid in (1, 2, 3):
        bb.sections_data(bid), bb.chapters_data(bid), bb.book_counts(bid)
        for idx in range(8):
            bb.passage_data(bid, idx), bb.words_data(bid, idx), bb.notes_data(bid, idx), bb.history_data(bid, idx)
    bb.books_data(), bb.tasks_data()
    assert dump(bb) == before and fake.requests == []
    assert bb.system_prompt().replace(bb.now(), "") == prompt.replace(bb.now(), "")


def test_deleting_only_from_the_passage_given(bb):
    assert bb.delete_word(1, 3, 1) is None and bb.delete_note(1, 3, 1) is None
    assert bb.delete_message(1, 3, 3) is None and bb.delete_message(2, 2, 3) is None
    assert bb.delete_word(1, 2, 1)["word"] == "lit"
    assert bb.delete_note(1, 2, 1)["text"] == "My note"
    assert bb.delete_message(1, 2, 3)["role"] == "user"


def test_new_ids_dont_come_from_another_thread(bb):
    """Adding books and tasks from many threads: each is told its own id."""
    got = {}

    def add(i):
        got[i] = bb.add_book(f"Book {i}")

    threads = [threading.Thread(target=add, args=(i,)) for i in range(30)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    for i, text in got.items():
        bid = bb.q("SELECT id FROM books WHERE title=?", (f"Book {i}",))[0][0]
        assert text.startswith(f"Added #{bid} ")


# ---------- one process at a time ----------
TAKE = ("import book_buddy as b, sys, time\n"
        "try: b.acquire_lock('the other one')\n"
        "except b.AlreadyRunning as e: sys.exit(str(e))\n"
        "print('got it', flush=True)\n")


def take(db, more=""):
    return subprocess.Popen([sys.executable, "-c", TAKE + more], cwd=ROOT, text=True,
                            env={**os.environ, "BOOK_BUDDY_DB": str(db)},
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def test_lock(bb, tmp_path):
    bb.acquire_lock("the server")
    bb.acquire_lock("the server")   # again in the same process: fine
    out, err = take(bb.DB_PATH).communicate(timeout=30)
    assert out == "" and "already running (the server, process" in err
    out, _ = take(tmp_path / "another.db").communicate(timeout=30)
    assert out == "got it\n"        # a different database isn't affected
    bb.release_lock()
    out, _ = take(bb.DB_PATH).communicate(timeout=30)
    assert out == "got it\n"


def test_lock_is_freed_after_a_crash(bb):
    p = take(bb.DB_PATH, "time.sleep(60)")
    assert p.stdout.readline() == "got it\n"
    with pytest.raises(bb.AlreadyRunning, match="the other one") as e:
        bb.acquire_lock("the server")
    # (p may only be a virtual environment's launcher; kill the process that holds the lock)
    os.kill(int(re.search(r"process (\d+)", str(e.value))[1]), signal.SIGTERM)
    p.wait(10)
    bb.acquire_lock("the server")
    bb.release_lock()


@pytest.mark.parametrize("args", [[], ["nightly"]])
def test_terminal_and_nightly_refuse_to_start_twice(bb, args):
    bb.acquire_lock("the server")
    try:
        p = subprocess.run([sys.executable, "book_buddy.py", *args], cwd=ROOT, text=True, capture_output=True,
                           env={**os.environ, "BOOK_BUDDY_DB": str(bb.DB_PATH)}, timeout=30,
                           stdin=subprocess.DEVNULL)
    finally:
        bb.release_lock()
    assert p.returncode == 1 and p.stdout == "" and "already running (the server" in p.stderr
    assert "Traceback" not in p.stderr


def test_the_database_setting(bb):
    bb.q("INSERT INTO books(title) VALUES ('Only in the test database')")
    db = sqlite3.connect(os.environ["BOOK_BUDDY_DB"])
    assert db.execute("SELECT COUNT(*) FROM books WHERE title LIKE 'Only in%'").fetchone() == (1,)
    db.close()


# ---------- the current passage (decisions 1 and 7) ----------
def place(bb, n, bid=1):
    """How often passage n (0-based) is in the prompt."""
    return bb.system_prompt().count(bb.passage_data(bid, n)["text"])


def test_the_current_passage_is_in_the_prompt_exactly_once(bb, ui):
    bb.study_now = lambda *a, **k: None
    assert place(bb, 2) == 1
    for move in (lambda: bb.run_command("/jump 4"), lambda: bb.go_to(passage=1), lambda: bb.go_to(passage=7),
                 lambda: bb.go_to(chapter="Chapter 1"), lambda: bb.go_to(passage=4), bb.read_next,
                 lambda: bb.read_next(2)):
        move()
        assert place(bb, bb.current_passage(1)) == 1


def test_next_follows_the_current_passage(bb, ui):
    bb.study_now = lambda *a, **k: None
    bb.run_command("/jump 3")
    assert ui.log[0] == ("passages", [3])   # shown
    bb.next_passages(discuss=False)
    assert ui.log[-1] == ("passages", [4])
    bb.go_to(passage=7)   # the last one
    bb.next_passages(discuss=False)
    assert ui.log[-1][1] == "end" and bb.current_passage(1) == 6


def test_next_starts_a_new_book_at_its_first_passage(bb, ui):
    bb.study_now = lambda *a, **k: None
    bb.run_command("/switch 2")
    bb.next_passages(2, discuss=False)
    assert ui.log[-1] == ("passages", [0, 1])
    assert bb.next_passage(2) == 2


def test_messages_without_a_passage(bb):
    bb.set_setting("current_book", 3)
    bb.save_message("user", "about the paper book")
    bb.set_setting("current_book", "")
    bb.save_message("user", "about nothing yet")
    assert [m["text"] for m in bb.history_data(3, None)] == ["about the paper book"]
    assert [m["text"] for m in bb.history_data(None, None)] == ["about nothing yet"]


def test_cancelling_a_study_that_is_just_about_to_start(bb, fake, ui):
    """The target is picked, but its request hasn't begun: the cancel must not get lost."""
    picked, cancelled, real = threading.Event(), threading.Event(), bb.next_step

    def next_step():
        pick = real()
        if pick and pick[2]:
            picked.set()
            cancelled.wait(5)
        return pick

    bb.next_step = next_step
    fake.study_delay = 30
    bb.study_now(1, 2, protect=True)
    assert picked.wait(5)
    bb.cancel_target()
    cancelled.set()
    assert bb._target_done.wait(3)
    time.sleep(0.3)
    assert not bb.study_busy.is_set() and fake.requests == []
    bb.next_step, fake.study_delay = real, 0
    bb.study_now(1, 2, protect=True)   # and studying it later works
    assert bb._target_done.wait(5) and bb.sections_data(1)[2]["state"] == "studied"


@pytest.mark.parametrize("delay", [0, 0.001, 0.003, 0.01, 0.03, 0.1])
def test_stopping_at_any_moment(bb, fake, delay):
    """Also while the connection is being made, when closing it wouldn't do anything."""
    fake.delay = 20
    for _ in range(5):
        token = bb.CancelToken()
        threading.Timer(delay, token.stop).start()
        t = time.time()
        with bb.cancellable(token), pytest.raises(bb.Stopped):
            bb.ask("hello")
        assert time.time() - t < 3


@pytest.mark.parametrize("delay", [0, 0.001, 0.003, 0.01, 0.03, 0.1])
def test_cancelling_study_at_any_moment(bb, fake, ui, delay):
    fake.study_delay = 20
    for _ in range(5):
        bb.study_now(1, 2, protect=True)
        time.sleep(delay)
        bb.cancel_target()
        end = time.time() + 3
        time.sleep(0.15)
        while bb.study_busy.is_set():
            assert time.time() < end
            time.sleep(0.02)


def test_japanese_pdf_lines_become_paragraphs(bb):
    """A Japanese PDF's printed lines are joined back into paragraphs (see japanese_pdf_text)."""
    pages = [["\ufeff容疑者Ｘの献身"],
             ["\u3000午前七時三十五分、石神はいつものようにアパートを出た。三月に入ったとはいえ、ま",
              "だ風はかなり冷たい。",
              "「訊かれたんです、篠崎駅に行くには、どう行けば一番早",
              "いかなって」",
              "\u3000しかし、自転車の持ち主が間違いなく証言することがある。それ は、盗まれた場所だ。",
              "7"]]
    text = bb.japanese_pdf_text(pages, {1: "１章"}, set(), 40)
    assert text.split("\n") == [
        "容疑者Ｘの献身", bb.HEADING + "１章",
        "午前七時三十五分、石神はいつものようにアパートを出た。三月に入ったとはいえ、まだ風はかなり冷たい。",
        "「訊かれたんです、篠崎駅に行くには、どう行けば一番早いかなって」",
        "しかし、自転車の持ち主が間違いなく証言することがある。それは、盗まれた場所だ。"]
    parts = bb.split_book(text)
    assert [c for c, _ in parts] == ["１章"]   # the title page alone isn't a passage


def test_page_numbers_go_and_scene_numbers_stay(bb):
    """Page numbers go up with the page ("第 12 页" here); a scene number (１, ２) stays (drop_page_numbers)."""
    pages = [["白夜行", "本文", "１", "本文", f"第 {i + 1} 页"] for i in range(6)]
    pages[3][-2] = "４"   # a scene number just above the page number
    cleaned, numbered = bb.drop_page_numbers(pages)
    assert numbered and cleaned[0] == ["白夜行", "本文", "１", "本文"] and cleaned[3][-1] == "４"
    few = [["本文", "１"], ["本文", "２"]]   # too few pages to tell
    assert bb.drop_page_numbers(few) == (few, False)


def test_an_aozora_pdf_keeps_its_headings(bb):
    """An Aozora text printed to PDF: headings between ［＃…］ notes stay on their own lines, and a
    章 holds the numbered scenes after it. A sentence starting "１、" isn't a heading."""
    first = "　近鉄布施駅を出て、線路脇を西に向かって歩きだした。十月だというのにひどく蒸し暑い。" * 6
    pages = [["白夜行", "-" * 30, "【テキスト中に現れる記号について】", "-" * 30,
              "［＃ここから３字下げ］", "第　一　章", "［＃ここで字下げ終わり］",
              "［＃ここから７字下げ］", "１", "［＃ここで字下げ終わり］", first,
              "　１、１と回した後、迷いつつも０の穴に人差し指を入れた。その時だっ", "た。",
              "［＃ここから７字下げ］", "２", "［＃ここで字下げ終わり］", first,
              "　あとがき", first]]
    import japanese
    text = japanese.clean_aozora(bb.japanese_pdf_text(pages, {}, set(), 40, numbered=True), bb.HEADING, bb.CH_SEP)
    parts = bb.split_book(text)
    assert list(dict.fromkeys(c for c, _ in parts)) == ["第一章 › １", "第一章 › ２", "あとがき"]
    assert "１、１と回した後" in "".join(t for _, t in parts) and "記号" not in parts[0][1]


def test_a_chapter_title_right_after_its_number(bb):
    """"第一章性風俗の現在", with no space, is a heading, shown as "第一章 性風俗の現在". A line that
    starts by mentioning a chapter ("第一章での試算では…") isn't."""
    body = "　性風俗店に勤務している風俗嬢は売春婦なのか。" * 8
    raw = "\n".join(["第一章性風俗の現在", body, "第一章での試算では、店舗数を推計した", body,
                     "第二章ビジネスとしてのデリヘル経営", body])
    parts = bb.split_book(raw)
    assert list(dict.fromkeys(c for c, _ in parts)) == ["第一章 性風俗の現在", "第二章 ビジネスとしてのデリヘル経営"]
    assert "第一章での試算では" in "".join(t for _, t in parts)
