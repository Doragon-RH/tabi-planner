import asyncio
from collections.abc import Iterable
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient
from starlette.types import Message, Receive, Scope, Send

from app.core.config import Settings
from app.core.http_limits import HostedRequestLimits
from app.main import create_app


def scope(
    headers: Iterable[tuple[bytes, bytes]] = (),
    path: str = "/protected",
    method: str = "POST",
) -> Scope:
    return {"type": "http", "method": method, "path": path, "headers": list(headers)}


def message(body: bytes, more: bool = False) -> Message:
    return {"type": "http.request", "body": body, "more_body": more}


async def request(
    app: HostedRequestLimits, incoming: list[Message], request_scope: Scope
) -> list[Message]:
    receive = AsyncMock(side_effect=incoming)
    sent: list[Message] = []

    async def send(value: Message) -> None:
        sent.append(value)

    await app(request_scope, receive, send)
    return sent


def test_oversized_declared_and_chunked_bodies_do_not_reach_app() -> None:
    async def verify() -> None:
        downstream = AsyncMock()
        app = HostedRequestLimits(downstream, max_body_bytes=5)
        declared = await request(app, [], scope([(b"content-length", b"6")]))
        assert declared[0]["status"] == 413
        streamed = await request(app, [message(b"123", True), message(b"456")], scope())
        assert streamed[0]["status"] == 413
        downstream.assert_not_called()
        assert app.active == 0

    asyncio.run(verify())


def test_invalid_length_and_disconnect_never_reach_app() -> None:
    async def verify() -> None:
        downstream = AsyncMock()
        app = HostedRequestLimits(downstream)
        for headers in (
            [(b"content-length", b"-1")],
            [(b"content-length", b"1"), (b"content-length", b"1")],
            [(b"content-length", b"2")],
        ):
            sent = await request(app, [message(b"x")], scope(headers))
            assert sent[0]["status"] == 400
        disconnected = await request(app, [{"type": "http.disconnect"}], scope())
        assert disconnected == []
        downstream.assert_not_called()
        assert app.active == 0

    asyncio.run(verify())


def test_valid_chunked_request_replayed_and_slot_released() -> None:
    async def verify() -> None:
        async def downstream(
            request_scope: Scope, receive: Receive, send: Send
        ) -> None:
            assert await receive() == message(b"12345")
            assert await receive() == {"type": "http.disconnect"}
            await send({"type": "http.response.start", "status": 204, "headers": []})
            await send({"type": "http.response.body", "body": b""})

        app = HostedRequestLimits(downstream, max_body_bytes=5)
        sent = await request(
            app,
            [message(b"123", True), message(b"45"), {"type": "http.disconnect"}],
            scope(),
        )
        assert sent[0]["status"] == 204
        assert app.active == 0

    asyncio.run(verify())


def test_slow_body_is_bounded_and_releases_slot() -> None:
    async def verify() -> None:
        app = HostedRequestLimits(AsyncMock(), body_timeout=0.01)
        sent: list[Message] = []

        async def receive() -> Message:
            await asyncio.Event().wait()
            raise AssertionError("unreachable")

        async def send(value: Message) -> None:
            sent.append(value)

        await app(scope(), receive, send)
        assert sent[0]["status"] == 408
        assert app.active == 0

    asyncio.run(verify())


def test_concurrency_backpressure_does_not_block_health() -> None:
    async def verify() -> None:
        entered = asyncio.Event()
        release = asyncio.Event()

        async def downstream(request_scope: Scope, receive: Receive, send: Send) -> None:
            if request_scope["path"] != "/health":
                entered.set()
                await release.wait()
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b""})

        app = HostedRequestLimits(downstream, max_active=1)
        first = asyncio.create_task(request(app, [message(b"")], scope()))
        await entered.wait()
        try:
            rejected = await request(app, [], scope())
            assert rejected[0]["status"] == 503
            assert (b"retry-after", b"1") in rejected[0]["headers"]
            healthy = await request(app, [], scope(path="/health", method="GET"))
            assert healthy[0]["status"] == 200
        finally:
            release.set()
        assert (await first)[0]["status"] == 200
        assert app.active == 0

    asyncio.run(verify())


def test_hosted_body_rejection_has_cors_and_local_is_unchanged() -> None:
    origin = "https://preview.example.test"
    oversized = b"x" * (2 * 1024 * 1024 + 1)
    with TestClient(create_app(Settings("preview", (origin,)))) as client:
        result = client.post(
            "/api/v1/trips",
            content=oversized,
            headers={"Origin": origin, "Content-Type": "application/json"},
        )
        assert result.status_code == 413
        assert result.headers["access-control-allow-origin"] == origin
    with TestClient(create_app(Settings("local", (origin,)))) as client:
        result = client.post("/api/v1/trips", content=oversized)
        assert result.status_code != 413
