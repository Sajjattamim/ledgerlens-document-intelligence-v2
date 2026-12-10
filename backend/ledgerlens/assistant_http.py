"""Small JSON-only HTTP boundary. Do not echo bad chat, proposals or tokens in validation errors."""

import json

from fastapi import HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute

from .sessions import PRIVATE

LIMIT = 16 * 1024


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate property")
    return obj


class PrivateRoute(APIRoute):
    def get_route_handler(self):
        handle = super().get_route_handler()

        async def bounded(request: Request):
            if request.method == "POST":
                if (
                    request.headers.get("content-type", "").partition(";")[0].strip().lower()
                    != "application/json"
                ):
                    raise HTTPException(415, "Expected a JSON object.", headers=PRIVATE)
                data = bytearray()
                async for chunk in request.stream():
                    if len(data) + len(chunk) > LIMIT:
                        raise HTTPException(413, "Assistant request is too large.", headers=PRIVATE)
                    data.extend(chunk)
                try:
                    if not isinstance(json.loads(data.decode("utf-8"), object_pairs_hook=_unique), dict):
                        raise TypeError
                except (TypeError, ValueError, RecursionError):
                    raise HTTPException(422, "Invalid assistant request.", headers=PRIVATE) from None

                # Replay only the already bounded body to FastAPI's normal schema/dependency machinery.
                async def receive():
                    return {"type": "http.request", "body": bytes(data), "more_body": False}

                request = Request(request.scope, receive)
            try:
                return await handle(request)
            except RequestValidationError:
                raise HTTPException(
                    422, "Invalid assistant request. Check the fields and limits.", headers=PRIVATE
                ) from None

        return bounded
