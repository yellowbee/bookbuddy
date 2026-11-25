"""Run the server:  uv run python -m server   (then open http://localhost:8377)"""
import os
import sys

import uvicorn

import book_buddy as bb

PORT = int(os.environ.get("BOOK_BUDDY_PORT", "8377"))

if __name__ == "__main__":
    try:
        bb.acquire_lock("the server")
    except bb.AlreadyRunning as e:
        sys.exit(str(e))
    print(f"Book Buddy: http://localhost:{PORT}   (Ctrl+C stops it)", flush=True)
    # One worker: the engine keeps its state in memory. This PC only: there's no login.
    uvicorn.run("server.main:app", host="127.0.0.1", port=PORT, workers=1, log_level="warning",
                timeout_graceful_shutdown=2)   # (open event streams would keep it from stopping)
