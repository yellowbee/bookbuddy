"""A stand-in for Ollama: fixed answers, and a record of every request it got."""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class FakeOllama:
    def __init__(self):
        self.requests = []       # (path, body) of every request
        self.delay = 0.0         # seconds before the first byte of a chat reply
        self.study_delay = 0.0   # the same, for studying a section
        self.word_delay = 0.0    # seconds between the words of a reply
        self.hang_after = None   # stream this many words, then stall
        self.fail = False        # answer chats with an error
        self.disconnected = threading.Event()   # a client hung up on us
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):   # /api/version
                fake.send(self, {"version": "fake"})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fake.requests.append((self.path, body))
                try:
                    fake.answer(self, body)
                except OSError:
                    fake.disconnected.set()

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def wait(self, handler, seconds):
        """Wait like a busy model would, noticing if the client hangs up."""
        handler.connection.settimeout(0.05)
        end = time.time() + seconds
        while time.time() < end:
            try:
                if handler.connection.recv(1) == b"":
                    raise ConnectionError
            except TimeoutError:
                pass
        handler.connection.settimeout(None)

    def answer(self, h, body):
        if h.path == "/api/embed":
            texts = body["input"] if isinstance(body["input"], list) else [body["input"]]
            return self.send(h, {"embeddings": [[float(len(t)), float(t.count("a")), 1.0] for t in texts]})
        if self.fail:
            return self.send(h, {"error": "fake failure"}, 500)
        studying = "study notes in English" in (body["messages"][-1].get("content") or "")
        delay = self.study_delay if studying else self.delay
        if delay:
            self.wait(h, delay)
        text, calls = self.reply(body)
        if not body.get("stream"):
            return self.send(h, self.chunk(text, calls, True))
        h.send_response(200)
        h.send_header("Content-Type", "application/x-ndjson")
        h.end_headers()
        words = text.split(" ") if text else []
        for i, w in enumerate(words):
            if self.hang_after is not None and i == self.hang_after:
                self.wait(h, 60)
            if self.word_delay:
                time.sleep(self.word_delay)
            h.wfile.write((json.dumps(self.chunk(w if i == 0 else " " + w)) + "\n").encode())
            h.wfile.flush()
        h.wfile.write((json.dumps(self.chunk("", calls, True)) + "\n").encode())

    @staticmethod
    def chunk(text, calls=None, done=False):
        message = {"role": "assistant", "content": text}
        if calls:
            message["tool_calls"] = calls
        return {"model": "fake", "created_at": "2026-01-01T00:00:00Z", "message": message, "done": done}

    @staticmethod
    def send(h, data, status=200):
        raw = json.dumps(data).encode()
        h.send_response(status)
        h.send_header("Content-Type", "application/json")
        h.send_header("Content-Length", str(len(raw)))
        h.end_headers()
        h.wfile.write(raw)

    @staticmethod
    def reply(body):
        last = body["messages"][-1]
        content = last.get("content") or ""
        wants = (body.get("format") or {}).get("required")
        if wants:
            fill = {"notes": "Fake notes.", "label": "Fake label", "summary": "Fake summary.",
                    "open_questions": ["Why?"], "next_up": "Go on.", "book_memory": "Fake memory.",
                    "reader_profile": "Fake profile.", "language": "English",
                    "dictionary_form": "word", "part_of_speech": "verb", "is_verb": True,
                    "explanation": "Fake explanation.", "sense": 1, "in_passage": "Fake context.",
                    "meaning": "Fake meaning."}
            return json.dumps({k: fill[k] for k in wants}), None
        # "TOOL name {json}" in the user's message makes the model call that tool
        if last["role"] == "user" and content.startswith("TOOL "):
            _, name, args = content.split(" ", 2)
            return "", [{"function": {"name": name, "arguments": json.loads(args)}}]
        if content.startswith("Conjugate the"):
            return "Past: faked\nParticiple: faked", None
        return f"Reply to a {last['role']} message.\n\nSecond paragraph, about it.", None
