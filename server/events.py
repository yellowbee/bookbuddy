"""Live events: anything the engine's threads publish goes to every open tab."""
import asyncio
import json
import threading

KEEP_ALIVE_SEC = 15
QUEUE_SIZE = 2000   # a tab this far behind is dropped; it reconnects and reloads the state


class Bus:
    def __init__(self):
        self._lock = threading.Lock()
        self._tabs = []   # (event loop, queue)

    def publish(self, type, **data):
        """Send an event to every tab. Can be called from any thread."""
        text = json.dumps({"type": type, **data}, ensure_ascii=False)
        with self._lock:   # (so all tabs get events in the order they were published)
            for loop, queue in self._tabs:
                try:
                    loop.call_soon_threadsafe(self._put, queue, text)
                except RuntimeError:
                    pass   # the server is shutting down

    @staticmethod
    def _put(queue, text):
        if queue.qsize() < QUEUE_SIZE:
            queue.put_nowait(text)
        elif queue.qsize() == QUEUE_SIZE:
            queue.put_nowait(None)   # too far behind

    async def stream(self):
        """The event stream of one tab, as server-sent events."""
        tab = (asyncio.get_running_loop(), asyncio.Queue())
        with self._lock:
            self._tabs.append(tab)
        try:
            yield 'data: {"type": "hello"}\n\n'   # (re)connected: the tab loads the state now
            while True:
                try:
                    text = await asyncio.wait_for(tab[1].get(), KEEP_ALIVE_SEC)
                except TimeoutError:
                    yield ": still here\n\n"
                    continue
                if text is None:
                    return
                yield f"data: {text}\n\n"
        finally:
            with self._lock:
                self._tabs.remove(tab)


bus = Bus()
