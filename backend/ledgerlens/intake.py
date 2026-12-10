"""Bound temporary multipart storage before accepting originals into the workspace."""

from contextlib import aclosing, asynccontextmanager
from threading import BoundedSemaphore

from fastapi import HTTPException, Request
from starlette.formparsers import MultiPartException, MultiPartParser

from .settings import Settings


class _FileLimitedParser(MultiPartParser):
    """Starlette's max_part_size applies to text fields, not uploaded files."""

    def on_part_begin(self) -> None:
        super().on_part_begin()
        self._file_bytes = 0

    def on_part_data(self, data: bytes, start: int, end: int) -> None:
        if self._current_part.file is not None:
            self._file_bytes += end - start
            if self._file_bytes > self.max_part_size:
                # The parent parser closes every open spool on a callback failure.
                raise HTTPException(413, "File size limit exceeded.")
        super().on_part_data(data, start, end)


class UploadIntake:
    def __init__(self, cfg: Settings):
        self.cfg = cfg
        self.slots = BoundedSemaphore(2)

    @asynccontextmanager
    async def form(self, request: Request):
        media_type = request.headers.get("content-type", "").partition(";")[0].strip().lower()
        if media_type != "multipart/form-data":
            raise HTTPException(422, "Send attachments in multipart field files.")
        if not self.slots.acquire(blocking=False):
            raise HTTPException(
                503, "Upload intake is busy. Try again shortly.", headers={"Retry-After": "2"}
            )
        try:
            async with aclosing(request.stream()) as stream:
                parser = _FileLimitedParser(
                    request.headers,
                    stream,
                    max_files=self.cfg.max_files,
                    max_fields=0,
                    max_part_size=self.cfg.max_file,
                )
                try:
                    form = await parser.parse()
                except MultiPartException:
                    raise HTTPException(400, "Invalid multipart form or too many parts.") from None
                try:
                    yield form
                finally:
                    await form.close()
        finally:
            self.slots.release()
