from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Body, File, HTTPException, Request, UploadFile

from backend.app.services.workspace_store import (
    MAX_IMPORT_BYTES,
    WorkspaceCorruptError,
    WorkspaceNotFoundError,
    WorkspaceStoreError,
    create_workspace,
    delete_workspace,
    import_workspace_json,
    list_workspaces,
    update_workspace,
)


router = APIRouter(prefix="/api/workspaces")


def _data_dir(request: Request) -> Path:
    return Path(request.app.state.db_path).parent


@router.get("")
def get_workspaces(request: Request):
    try:
        return {"items": list_workspaces(_data_dir(request))}
    except WorkspaceCorruptError as exc:
        raise HTTPException(500, detail=str(exc)) from exc
    except WorkspaceStoreError as exc:
        raise HTTPException(500, detail=str(exc)) from exc


@router.post("")
def post_workspace(request: Request, payload: dict[str, Any] = Body(...)):
    try:
        return create_workspace(_data_dir(request), payload)
    except WorkspaceCorruptError as exc:
        raise HTTPException(500, detail=str(exc)) from exc
    except WorkspaceStoreError as exc:
        raise HTTPException(400, detail=str(exc)) from exc


@router.put("/{workspace_id}")
def put_workspace(workspace_id: str, request: Request, patch: dict[str, Any] = Body(...)):
    try:
        return update_workspace(_data_dir(request), workspace_id, patch)
    except WorkspaceNotFoundError as exc:
        raise HTTPException(404, detail=str(exc)) from exc
    except WorkspaceCorruptError as exc:
        raise HTTPException(500, detail=str(exc)) from exc
    except WorkspaceStoreError as exc:
        raise HTTPException(400, detail=str(exc)) from exc


@router.delete("/{workspace_id}")
def remove_workspace(workspace_id: str, request: Request):
    try:
        delete_workspace(_data_dir(request), workspace_id)
        return {"deleted": True, "id": workspace_id}
    except WorkspaceNotFoundError as exc:
        raise HTTPException(404, detail=str(exc)) from exc
    except WorkspaceCorruptError as exc:
        raise HTTPException(500, detail=str(exc)) from exc
    except WorkspaceStoreError as exc:
        raise HTTPException(500, detail=str(exc)) from exc


@router.post("/import")
async def import_workspace(request: Request, file: UploadFile = File(...)):
    chunks: list[bytes] = []
    total = 0
    try:
        while chunk := await file.read(64 * 1024):
            total += len(chunk)
            if total > MAX_IMPORT_BYTES:
                raise HTTPException(413, detail=f"导入文件超过大小上限 ({MAX_IMPORT_BYTES} bytes)")
            chunks.append(chunk)
        return import_workspace_json(_data_dir(request), b"".join(chunks))
    except WorkspaceCorruptError as exc:
        raise HTTPException(500, detail=str(exc)) from exc
    except WorkspaceStoreError as exc:
        raise HTTPException(400, detail=str(exc)) from exc
    finally:
        await file.close()
