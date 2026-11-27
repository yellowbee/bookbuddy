"""The FastAPI app: security, start and stop, and serving the built UI."""
import os
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

import book_buddy as bb
from .events import bus
from .jobs import ServerOutput, runner
from .routes import router

DIST = Path(__file__).parent.parent / "web" / "dist"
LOCAL = {"localhost", "127.0.0.1"}
DEV_ORIGIN = "http://localhost:5173"   # Vite, only with BOOK_BUDDY_DEV=1
CSP = ("default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self' data:; "
       "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")


def watch_study(stop):
    """Tell the browser when studying starts and ends (whatever it was last told, here or in /state),
    and when a study session starts or ends (started or stopped here, or done with its book)."""
    session = bb._session_book
    while not stop.wait(0.5):
        if runner.study_changed():   # started, ended, or moved on to the next section
            bus.publish("study", studying=runner.studying(), about=runner.told_about)
        if bb._session_book != session:
            session = bb._session_book
            bus.publish("session", book_id=session)


@asynccontextmanager
async def lifespan(app):
    bb.acquire_lock("the server")   # raises if the terminal version or nightly job is running
    bb.mark_back_matter()
    bb.relabel_in_book_language()
    bb.BOOKS_DIR.mkdir(exist_ok=True)
    bb.ui = ServerOutput()
    stop = threading.Event()
    threading.Thread(target=watch_study, args=(stop,), daemon=True).start()
    threading.Thread(target=runner.check_ollama, daemon=True).start()
    try:
        yield
    finally:
        stop.set()
        job = runner.current
        if job:
            job.token.stop()
        bb.cancel_target()
        bb.release_lock()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.include_router(router)


@app.middleware("http")
async def only_this_pc(request, call_next):
    """There's no login, so refuse anything that doesn't come from our own page: a Host that isn't
    local (DNS rebinding), or a request made by another website's page."""
    host, origin = request.headers.get("host", ""), request.headers.get("origin")
    ours = {f"http://{host}"} | ({DEV_ORIGIN} if os.environ.get("BOOK_BUDDY_DEV") else set())
    if urlsplit(f"//{host}").hostname not in LOCAL:
        return PlainTextResponse("Unknown host.", 403)
    foreign = request.headers.get("sec-fetch-site") == "cross-site" and request.url.path != "/"   # a link is fine
    if foreign or (origin is not None and origin not in ours):
        return PlainTextResponse("Requests from other sites aren't allowed.", 403)
    response = await call_next(request)
    response.headers["Content-Security-Policy"] = CSP
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.api_route("/api/{path:path}", methods=["GET", "POST", "PATCH", "DELETE"])
def unknown(path):
    return JSONResponse({"detail": {"code": "gone", "text": "No such address."}}, 404)


if (DIST / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")


@app.get("/")
def index():
    page = DIST / "index.html"
    if not page.is_file():
        return PlainTextResponse("The UI isn't built yet. In the web folder: npm install, npm run build.", 503)
    return FileResponse(page, headers={"Cache-Control": "no-cache"})
