"""
SSE (Server-Sent Events) infrastructure for real-time push notifications.

Replaces frontend polling with event-driven updates via Redis pub/sub fan-out.
Each backend mutation publishes a lightweight signal to Redis; the SSEConnectionManager
subscribes to sse:* channels and fans out to connected clients.

Usage:
    # In mutation endpoints (fire-and-forget):
    from app.core.sse import sse_publish
    await sse_publish("etiquetas:changed", {"hint": "reload"})

    # In main.py lifespan:
    from app.core.sse import SSEConnectionManager, set_redis
    set_redis(redis_client)
    manager = SSEConnectionManager(redis_client, max_connections=100)
    await manager.start()
"""

from __future__ import annotations

import asyncio
import signal
import threading
from collections import OrderedDict
from datetime import UTC, datetime
from typing import Any, Callable
from uuid import uuid4

import redis
from pydantic import BaseModel, ConfigDict
from redis.asyncio import Redis

from app.core.config import settings
from app.core.logging import get_logger

logger = get_logger(__name__)


# ── SSE Event Model ─────────────────────────────────────────────


class SSEEvent(BaseModel):
    """Pydantic model for SSE event payload (the `data` field in SSE protocol)."""

    channel: str
    data: dict[str, Any]
    timestamp: str

    model_config = ConfigDict(frozen=True)

    @classmethod
    def create(cls, channel: str, data: dict[str, Any] | None = None) -> SSEEvent:
        return cls(
            channel=channel,
            data=data or {},
            timestamp=datetime.now(UTC).isoformat(),
        )


# ── Redis reference + publish utility ────────────────────────────

_redis: Redis | None = None
_event_loop: asyncio.AbstractEventLoop | None = None


def set_redis(redis_client: Redis, loop: asyncio.AbstractEventLoop | None = None) -> None:
    """Called from main.py lifespan to inject the Redis connection and event loop."""
    global _redis, _event_loop
    _redis = redis_client
    _event_loop = loop


def canal_de_usuario(channel: str, usuario_id: int) -> str:
    """The per-user variant of a channel: only that user's connections are registered on it (`routers.sse`)."""
    return f"{channel}#u{usuario_id}"


def _canal_redis(channel: str, usuario_id: int | None) -> str:
    return f"sse:{canal_de_usuario(channel, usuario_id) if usuario_id is not None else channel}"


async def sse_publish(channel: str, data: dict[str, Any] | None = None, *, usuario_id: int | None = None) -> None:
    """
    Publish an SSE notification event to Redis pub/sub.

    Fire-and-forget: if Redis is unavailable or no subscribers exist,
    the event is silently dropped.  This is intentional — SSE is best-effort
    and MUST NEVER block the primary mutation.

    Args:
        channel: Channel name (e.g., "etiquetas:changed", "alertas:updated")
        data: Optional dict payload (e.g., {"hint": "reload"}, {"count": 5})
        usuario_id: Only that user's connections get it (a per-user channel); the browser still sees `channel`.
    """
    if _redis is None:
        logger.warning("sse_publish called but Redis not initialized (channel=%s)", channel)
        return

    event = SSEEvent.create(channel=channel, data=data)
    redis_channel = _canal_redis(channel, usuario_id)

    try:
        await _redis.publish(redis_channel, event.model_dump_json())
    except Exception:
        logger.exception("Failed to publish SSE event (channel=%s)", channel)
        # Swallow — SSE is best-effort, never block the mutation


def sse_publish_bg(channel: str, data: dict[str, Any] | None = None, *, usuario_id: int | None = None) -> None:
    """
    Synchronous wrapper for sse_publish — for use from sync (def) endpoints.

    Uses asyncio.run_coroutine_threadsafe to schedule the publish on the main
    event loop from the threadpool where sync endpoints run.
    """
    if _event_loop is None or _event_loop.is_closed():
        logger.warning("sse_publish_bg: no event loop available (channel=%s)", channel)
        return

    try:
        asyncio.run_coroutine_threadsafe(sse_publish(channel, data, usuario_id=usuario_id), _event_loop)
    except RuntimeError:
        logger.warning("sse_publish_bg: event loop closed (channel=%s)", channel)


_sync_client: redis.Redis | None = None


def _get_sync_client() -> redis.Redis:
    global _sync_client
    if _sync_client is None:
        _sync_client = redis.Redis.from_url(settings.REDIS_URL, socket_connect_timeout=0.25, socket_timeout=0.25)
    return _sync_client


def _set_sync_client_for_tests(client: redis.Redis | None) -> None:
    """Test seam: swap in a fake client, or None to reset."""
    global _sync_client
    _sync_client = client


def sse_publish_any_process(channel: str, data: dict[str, Any] | None = None, *, usuario_id: int | None = None) -> None:
    """
    Publish from sync code that may run outside the API process.

    In the API process (`set_redis` gave it the event loop) this is `sse_publish_bg`. Elsewhere (the
    `app.workers.run` processes, a script) there is no loop, so it publishes the same event straight to
    the same Redis channel with a short, bounded synchronous call, as ml-webhook does for
    `free-shipping:count`. Best-effort: ANY error is logged and swallowed, since it runs from
    `after_commit` hooks, where nothing may propagate.
    """
    try:
        if _event_loop is not None and not _event_loop.is_closed():
            if usuario_id is None:  # the broadcast call stays exactly as before for every other channel
                sse_publish_bg(channel, data)
            else:
                sse_publish_bg(channel, data, usuario_id=usuario_id)
            return
        event = SSEEvent.create(channel=channel, data=data)
        _get_sync_client().publish(_canal_redis(channel, usuario_id), event.model_dump_json())
    except Exception as exc:  # noqa: BLE001 - best-effort signal, never fails the caller
        logger.warning("SSE sync publish failed (channel=%s): %s", channel, exc)


RESUBSCRIBE_BASE_SECONDS = 1.0
RESUBSCRIBE_CAP_SECONDS = 30.0


# ── Connection Manager ───────────────────────────────────────────


class _ClientConnection:
    """Internal: tracks a single SSE client's subscribed channels and event queue."""

    __slots__ = ("channels", "queue")

    def __init__(self, channels: set[str], queue: asyncio.Queue) -> None:
        self.channels = channels
        self.queue = queue


class SSEConnectionManager:
    """
    Manages active SSE client connections and Redis pub/sub fan-out.

    Lifecycle:
    - Created in main.py lifespan startup
    - start() launches the Redis subscriber background task
    - stop() cancels the subscriber and cleans up all connections
    - register()/unregister() called per SSE endpoint request

    Thread safety: all methods are async and run on the same event loop.
    """

    def __init__(self, redis: Redis, max_connections: int = 100) -> None:
        self._redis = redis
        self._max_connections = max_connections
        # OrderedDict for LRU eviction: oldest connections evicted first
        self._connections: OrderedDict[str, _ClientConnection] = OrderedDict()
        self._subscriber_task: asyncio.Task | None = None
        self._event_id: int = 0  # Monotonic event ID counter
        self.closing = False  # the API is stopping: no new stream
        self._undo_sigterm: Callable[[], None] = lambda: None

    async def start(self) -> None:
        """Start the Redis subscriber background task, and end the streams as soon as the process is told to stop."""
        self._subscriber_task = asyncio.create_task(self._redis_subscriber())
        self._undo_sigterm = close_streams_on_sigterm(self, asyncio.get_running_loop())
        logger.info("SSE connection manager started (max_connections=%d)", self._max_connections)

    async def stop(self) -> None:
        """Stop subscriber and close all connections."""
        self._undo_sigterm()
        if self._subscriber_task:
            self._subscriber_task.cancel()
            try:
                await self._subscriber_task
            except asyncio.CancelledError:
                pass
        self.close_streams()
        self._connections.clear()
        logger.info("SSE connection manager stopped")

    def close_streams(self) -> None:
        """End every open stream now and accept no more: the API is stopping."""
        self.closing = True
        self._end_streams()

    def _end_streams(self) -> None:
        for conn in list(self._connections.values()):
            self._end_stream(conn)

    @staticmethod
    def _end_stream(conn: _ClientConnection) -> None:
        if conn.queue.full():  # the end must fit; the client catches up when it reconnects
            conn.queue.get_nowait()
        conn.queue.put_nowait(None)

    def register(self, channels: list[str]) -> tuple[str, asyncio.Queue]:
        """
        Register a new SSE client connection.

        Returns:
            (client_id, queue) — caller reads from queue to yield SSE events.

        At capacity, the oldest connection is evicted (LRU).
        """
        while len(self._connections) >= self._max_connections:
            oldest_id, oldest_conn = self._connections.popitem(last=False)
            self._end_stream(oldest_conn)
            logger.warning(
                "SSE: evicted oldest connection %s (capacity=%d)",
                oldest_id,
                self._max_connections,
            )

        client_id = str(uuid4())
        queue: asyncio.Queue = asyncio.Queue(maxsize=64)
        self._connections[client_id] = _ClientConnection(
            channels=set(channels),
            queue=queue,
        )
        return client_id, queue

    def unregister(self, client_id: str) -> None:
        """Remove a client connection (called on disconnect)."""
        self._connections.pop(client_id, None)

    @property
    def active_connections(self) -> int:
        return len(self._connections)

    def _next_event_id(self) -> int:
        self._event_id += 1
        return self._event_id

    def _repartir(self, channel: str, raw_data: str) -> None:
        """Fan out to the clients registered on exactly this channel. A per-user channel (`canal_de_usuario`) reaches
        only that user's connections; the SSE `event` line names the plain channel the browser listens to."""
        event_id = self._next_event_id()
        nombre = channel.split("#", 1)[0]
        for client_id, conn in list(self._connections.items()):
            if channel in conn.channels:
                sse_payload = f"id: {event_id}\nevent: {nombre}\ndata: {raw_data}\n\n"
                try:
                    conn.queue.put_nowait(sse_payload)
                except asyncio.QueueFull:
                    # It fell too far behind: end its stream, so it reconnects and catches up instead of going on
                    # with events missing.
                    logger.warning("SSE: queue full for client %s, closing its stream", client_id)
                    self._connections.pop(client_id, None)
                    self._end_stream(conn)

    async def _redis_subscriber(self) -> None:
        """Background task: subscribe to sse:* channels and fan out to clients. A lost subscription is taken again
        (1 s, then up to 30 s between tries), and then the open streams are ended: their clients reconnect and ask
        for what was published meanwhile, instead of staying connected to a stream that says nothing."""
        lost = False
        delay = RESUBSCRIBE_BASE_SECONDS
        while True:
            pubsub = self._redis.pubsub()
            try:
                await pubsub.psubscribe("sse:*")
                logger.info("SSE: Redis subscriber started (pattern=sse:*)")
                if lost:
                    self._end_streams()
                lost, delay = False, RESUBSCRIBE_BASE_SECONDS
                async for message in pubsub.listen():
                    if message["type"] == "pmessage":
                        self._on_message(message)
            except asyncio.CancelledError:
                return
            except Exception as exc:  # noqa: BLE001 - whatever broke it, the subscription is taken again
                logger.warning("SSE: Redis subscription lost (%s), retrying in %.0f s", type(exc).__name__, delay)
            finally:
                try:
                    await pubsub.punsubscribe("sse:*")
                    await pubsub.aclose()
                except Exception:
                    pass
            lost = True
            await asyncio.sleep(delay)
            delay = min(delay * 2, RESUBSCRIBE_CAP_SECONDS)

    def _on_message(self, message: dict[str, Any]) -> None:
        redis_channel: str | bytes = message["channel"]
        if isinstance(redis_channel, bytes):
            redis_channel = redis_channel.decode()
        raw_data = message["data"]
        if isinstance(raw_data, bytes):
            raw_data = raw_data.decode()
        # "sse:etiquetas:changed" → "etiquetas:changed"
        self._repartir(redis_channel.removeprefix("sse:"), raw_data)


def close_streams_on_sigterm(manager: SSEConnectionManager, loop: asyncio.AbstractEventLoop) -> Callable[[], None]:
    """End the open streams as soon as the process is told to stop. uvicorn waits for every connection to finish
    BEFORE it runs the lifespan's shutdown, so `manager.stop()` there comes too late: each deploy hung 90 s until
    systemd killed the API (diagnosis 23/12). uvicorn installed its SIGTERM/SIGINT handlers before the lifespan starts;
    they still run, after ours. Outside the main thread (tests) nothing is installed. Returns the undo."""
    if threading.current_thread() is not threading.main_thread():
        return lambda: None
    previous: dict[int, Any] = {}

    def handler(signum: int, frame: Any) -> None:
        loop.call_soon_threadsafe(manager.close_streams)
        if callable(previous[signum]):
            previous[signum](signum, frame)
        elif previous[signum] == signal.SIG_DFL:  # nobody else handles it: it still has to stop the process
            signal.signal(signum, signal.SIG_DFL)
            signal.raise_signal(signum)

    for signum in (signal.SIGTERM, signal.SIGINT):
        previous[signum] = signal.getsignal(signum)
        signal.signal(signum, handler)

    def undo() -> None:
        for signum, anterior in previous.items():
            if signal.getsignal(signum) is handler:
                signal.signal(signum, anterior)

    return undo
