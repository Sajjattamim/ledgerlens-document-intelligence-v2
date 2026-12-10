"""Read only the fixed, verified offline training release after browser administrator authentication."""

import hashlib
import os
import stat
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from .integrations import admins
from .sessions import PRIVATE

NAME = "ledgerlens-training-v1.zip"
PREFIX = "/api/v1/evaluation/training"
MAX_BYTES = 2 * 1024 * 1024


class Splits(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    train: int = Field(gt=0)
    validation: int = Field(gt=0)
    test: int = Field(gt=0)


class Catalog(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    sha256: str = Field(pattern="^[0-9a-f]{64}$")
    bytes: int = Field(gt=0, le=MAX_BYTES)
    splits: Splits


class PackageInfo(Catalog):
    package: Literal["ledgerlens-training-v1.zip"] = NAME
    model_trained: Literal[False] = False
    dataset: Literal["synthetic-role-selection-v1"] = "synthetic-role-selection-v1"
    download_url: Literal["/api/v1/evaluation/training/download"] = "/api/v1/evaluation/training/download"


def _read(parent: int, name: str, maximum: int) -> bytes:
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
    with os.fdopen(fd, "rb") as stream:
        st = os.fstat(stream.fileno())
        if not stat.S_ISREG(st.st_mode) or not 0 < st.st_size <= maximum:
            raise ValueError("Invalid training asset")
        data = stream.read(maximum + 1)
        if len(data) != st.st_size:
            raise ValueError("Training asset changed")
        return data


def verified_package() -> tuple[PackageInfo, bytes]:
    # The build owns this directory, not the upload workspace. Neither paths nor filenames come from the request.
    folder = Path(os.environ.get("LEDGERLENS_REPORT", "reports/evaluation.json")).parent / "training"
    try:
        fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            catalog = Catalog.model_validate_json(_read(fd, "catalog.json", 4096))
            archive = _read(fd, NAME, MAX_BYTES)
        finally:
            os.close(fd)
        if len(archive) != catalog.bytes or hashlib.sha256(archive).hexdigest() != catalog.sha256:
            raise ValueError("Training package mismatch")
    except (OSError, ValueError):
        raise HTTPException(503, "Verified training package unavailable.", headers=PRIVATE) from None
    return PackageInfo(**catalog.model_dump()), archive


def training_router(auth) -> APIRouter:
    router = APIRouter(prefix=PREFIX)

    def administrator(request: Request, who: str = Depends(auth.actor)) -> None:
        if not getattr(request.state, "csrf", None) or who not in admins():
            raise HTTPException(
                403, "A designated administrator browser session is required.", headers=PRIVATE
            )

    @router.get("", response_model=PackageInfo, dependencies=[Depends(administrator)])
    def metadata(response: Response) -> PackageInfo:
        response.headers.update(PRIVATE)
        return verified_package()[0]

    @router.get(
        "/download",
        response_class=Response,
        dependencies=[Depends(administrator)],
        responses={200: {"content": {"application/zip": {"schema": {"type": "string", "format": "binary"}}}}},
    )
    def download() -> Response:
        _, archive = verified_package()
        return Response(
            archive,
            media_type="application/zip",
            headers={**PRIVATE, "Content-Disposition": f'attachment; filename="{NAME}"'},
        )

    return router
