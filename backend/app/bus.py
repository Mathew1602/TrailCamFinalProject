"""Tiny thread-safe publish/subscribe used to send live updates to open web pages (SSE)."""
import queue
import threading

_lock = threading.Lock()
_subscribers: set[queue.Queue] = set()


def subscribe(maxsize=100) -> queue.Queue:
    q = queue.Queue(maxsize=maxsize)
    with _lock:
        _subscribers.add(q)
    return q


def unsubscribe(q: queue.Queue):
    with _lock:
        _subscribers.discard(q)


def publish(message: dict):
    """Send a message to every subscriber; slow subscribers drop their oldest message."""
    with _lock:
        subs = list(_subscribers)
    for q in subs:
        try:
            q.put_nowait(message)
        except queue.Full:
            try:
                q.get_nowait()
                q.put_nowait(message)
            except (queue.Empty, queue.Full):
                pass


def subscriber_count() -> int:
    with _lock:
        return len(_subscribers)
