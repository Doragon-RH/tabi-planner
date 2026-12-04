"""Bound hosted HTTP request work before authentication and JSON parsing."""

from asyncio import timeout

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

MAX_BODY_BYTES = 2 * 1024 * 1024
MAX_ACTIVE_REQUESTS = 16
BODY_TIMEOUT_SECONDS = 10.0


class HostedRequestLimits:
    """Process-local backpressure, not a distributed user or IP quota."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        max_body_bytes: int = MAX_BODY_BYTES,
        max_active: int = MAX_ACTIVE_REQUESTS,
        body_timeout: float = BODY_TIMEOUT_SECONDS,
    ) -> None:
        if max_body_bytes < 1 or max_active < 1 or not 0 < body_timeout <= 60:
            raise ValueError("Invalid HTTP resource limits")
        self.app = app
        self.max_body_bytes = max_body_bytes
        self.max_active = max_active
        self.body_timeout = body_timeout
        self.active = 0

    async def reject(
        self, scope: Scope, receive: Receive, send: Send, status: int, detail: str
    ) -> None:
        headers = {"Retry-After": "1"} if status == 503 else None
        await JSONResponse({"detail": detail}, status_code=status, headers=headers)(
            scope, receive, send
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or (
            scope["path"] == "/health" and scope["method"] in {"GET", "HEAD"}
        ):
            # Keep inexpensive liveness separate from application request capacity.
            await self.app(scope, receive, send)
            return
        # There is no await between checking and reserving a slot on the ASGI event loop.
        if self.active >= self.max_active:
            await self.reject(scope, receive, send, 503, "API temporarily busy")
            return
        self.active += 1
        try:
            await self.bounded_request(scope, receive, send)
        finally:
            self.active -= 1

    async def bounded_request(self, scope: Scope, receive: Receive, send: Send) -> None:
        lengths = [value for name, value in scope["headers"] if name.lower() == b"content-length"]
        declared: int | None = None
        if lengths:
            value = lengths[0]
            if len(lengths) != 1 or not value.isdigit() or len(value) > 20:
                await self.reject(scope, receive, send, 400, "Invalid request length")
                return
            declared = int(value)
            if declared > self.max_body_bytes:
                await self.reject(scope, receive, send, 413, "Request body too large")
                return
        body = bytearray()
        try:
            async with timeout(self.body_timeout):
                while True:
                    message = await receive()
                    if message["type"] == "http.disconnect":
                        return
                    if message["type"] != "http.request":
                        await self.reject(scope, receive, send, 400, "Invalid request body")
                        return
                    chunk = message.get("body", b"")
                    if len(chunk) > self.max_body_bytes - len(body):
                        await self.reject(scope, receive, send, 413, "Request body too large")
                        return
                    body.extend(chunk)
                    if not message.get("more_body", False):
                        break
        except TimeoutError:
            await self.reject(scope, receive, send, 408, "Request body timed out")
            return
        if declared is not None and declared != len(body):
            await self.reject(scope, receive, send, 400, "Invalid request length")
            return

        raw = bytes(body)
        del body
        delivered = False

        async def replay() -> Message:
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": raw, "more_body": False}
            return await receive()

        await self.app(scope, replay, send)
