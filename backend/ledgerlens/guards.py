"""HTTP boundaries for private responses, bounded uploads and same-origin writes."""

import os
from urllib.parse import urlsplit

from fastapi import FastAPI
from starlette.datastructures import MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import Message, Receive, Scope, Send


class PrivateWorkspaceAPI(FastAPI):
    """Set the cache policy outside the complete API stack, including its error handler."""

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await super().__call__(scope, receive, send)
            return

        async def send_private(message: Message) -> None:
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)["Cache-Control"] = "private, no-store"
            await send(message)

        await super().__call__(scope, receive, send_private)


class RequestGuards:
    def __init__(self, app, max_bytes):
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = {k.lower(): v for k, v in scope.get("headers", [])}

        async def deny(code, msg):
            await JSONResponse({"detail": msg}, status_code=code)(scope, receive, send)

        if scope.get("method") not in {"GET", "HEAD", "OPTIONS"}:
            origin = headers.get(b"origin")
            if origin:
                try:
                    parsed = urlsplit(origin.decode("ascii"))
                    source = origin.decode("ascii")
                    same_host = parsed.netloc.lower() == headers.get(b"host", b"").decode("ascii").lower()
                    # Next's loopback development proxy may replace Host. Only allow the exact configured origin.
                    match = (same_host or source == os.getenv("LEDGERLENS_ORIGIN")) and parsed.scheme in (
                        "https",
                        "http",
                    )
                except (UnicodeError, ValueError):
                    match = False
                if not match:
                    return await deny(403, "Cross-origin changes are disabled.")
            if headers.get(b"sec-fetch-site") == b"cross-site":
                return await deny(403, "Cross-site changes are disabled.")
            try:
                length = int(headers[b"content-length"])
                if not 0 <= length <= self.max_bytes:
                    return await deny(413, "Request exceeds the upload limit.")
            except KeyError:
                pass
            except ValueError:
                return await deny(400, "Invalid length.")
        size = 0

        async def limited():
            nonlocal size
            msg = await receive()
            if msg["type"] == "http.request":
                size += len(msg.get("body", b""))
                if size > self.max_bytes:
                    from starlette.exceptions import HTTPException

                    raise HTTPException(413, "Request exceeds the upload limit.")
            return msg

        await self.app(scope, limited, send)
