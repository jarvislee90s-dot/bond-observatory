from __future__ import annotations

import secrets
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from backend.app.services.observatory_query import invalidate_basket_cache
from backend.app.services.package_io import (
    SIZE_LIMITS, PackageError, PackageTooLargeError, _cache, commit_package,
    export_package, preview_package,
)


router = APIRouter(prefix="/api/packages")


class ExportRequest(BaseModel):
    format: Literal["sqlite", "xlsx"]
    bond_codes: list[str] | None = Field(default=None, max_length=50000)
    include_public: bool = True
    tables: list[str] | None = Field(default=None, max_length=20)
    chinese_headers: bool = False
    include_dictionary: bool = False


class CommitRequest(BaseModel):
    preview_token: str = Field(min_length=64, max_length=64)


def _unlink(path: Path):
    path.unlink(missing_ok=True)


@router.post("/export")
def export(payload: ExportRequest, request: Request):
    suffix = payload.format
    output = _cache(request.app.state.db_path) / f"export-{secrets.token_hex(16)}.{suffix}"
    try:
        export_package(
            request.app.state.db_path,
            payload.format,
            payload.bond_codes,
            payload.include_public,
            output,
            tables=payload.tables,
            chinese_headers=payload.chinese_headers,
            include_dictionary=payload.include_dictionary,
        )
    except PackageError as exc:
        raise HTTPException(400, str(exc)) from exc
    return FileResponse(output, filename=f"bond-observatory-package.{suffix}", background=BackgroundTask(_unlink, output))


@router.post("/preview")
async def preview(request: Request, file: UploadFile = File(...), restore_backup: bool = False):
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in (".sqlite", ".xlsx"):
        raise HTTPException(400, "Only .sqlite and .xlsx packages are supported")
    fmt = suffix[1:]
    cache = _cache(request.app.state.db_path)
    upload = cache / f"upload-{secrets.token_hex(16)}{suffix}"
    try:
        with upload.open("xb") as stream:
            while chunk := await file.read(1024 * 1024):
                if stream.tell() + len(chunk) > SIZE_LIMITS[fmt]:
                    raise PackageTooLargeError(f"{fmt} package exceeds its size limit")
                stream.write(chunk)
        # ``restore_backup`` must be passed explicitly (query parameter); it is
        # only for restoring the built-in golden sample into an empty database
        # and is never inferred from the package contents.
        result = preview_package(request.app.state.db_path, upload, fmt, restore_backup=restore_backup)
        return result
    except PackageTooLargeError as exc:
        raise HTTPException(413, str(exc)) from exc
    except PackageError as exc:
        raise HTTPException(400, str(exc)) from exc
    finally:
        await file.close()
        upload.unlink(missing_ok=True)


@router.post("/commit")
def commit(payload: CommitRequest, request: Request):
    try:
        result = commit_package(request.app.state.db_path, payload.preview_token)
        # A commit writes rows the basket aggregate was built from; drop both
        # the metadata snapshot and every cached range aggregate.
        request.app.state.meta_cache = None
        invalidate_basket_cache()
        return result
    except PackageError as exc:
        raise HTTPException(400, str(exc)) from exc
