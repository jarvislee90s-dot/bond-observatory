from __future__ import annotations

from sqlite3 import Connection

from fastapi import APIRouter, Depends, Query, Request

from backend.app.dependencies import database
from backend.app.schemas import BasketQueryRequest, SelectionRequest
from backend.app.services.observatory_query import (
    get_meta, get_selection, get_trades_page, list_issuers, query_basket,
)


router = APIRouter(prefix="/api/observatory")


class BasketRequest(BasketQueryRequest):
    """Basket query accepting both range spellings.

    The picker sends ``sort_start``/``sort_end``; the dataset browser and older
    callers send ``start``/``end``.  Overriding the sort range to ``None`` here
    lets the service distinguish "omitted" from the open-ended default, so an
    explicit ``start`` is never shadowed by ``sort_start``'s default.
    """

    sort_start: str | None = None
    sort_end: str | None = None
    start: str | None = None
    end: str | None = None


class SelectionPayload(SelectionRequest):
    """Selection accepting ``sort_start``/``sort_end`` as range aliases."""

    sort_start: str | None = None
    sort_end: str | None = None


@router.get("/meta")
def meta(request: Request, connection: Connection = Depends(database)):
    if request.app.state.meta_cache is None:
        request.app.state.meta_cache = get_meta(connection)
    return request.app.state.meta_cache


@router.get("/issuers")
def issuers(q: str = "", limit: int = Query(30, ge=1, le=100), connection: Connection = Depends(database)):
    return list_issuers(connection, q, limit)


@router.post("/basket/query")
def basket(payload: BasketRequest, request: Request, connection: Connection = Depends(database)):
    facets = request.app.state.meta_cache["facets"] if request.app.state.meta_cache else None
    return query_basket(connection, payload.model_dump(), facets)


@router.post("/selection")
def selection(payload: SelectionPayload, connection: Connection = Depends(database)):
    params = payload.model_dump()
    start = params.get("sort_start") or params.get("start") or "0001-01-01"
    end = params.get("sort_end") or params.get("end") or "9999-12-31"
    if start > end:
        from fastapi import HTTPException
        raise HTTPException(400, "start must not be after end")
    return get_selection(connection, params)


@router.get("/trades")
def trades(
    bond_code: str,
    start: str = "0001-01-01",
    end: str = "9999-12-31",
    page: int = Query(1, ge=1),
    page_size: int = Query(100, ge=1, le=500),
    connection: Connection = Depends(database),
):
    return get_trades_page(connection, bond_code, start, end, page, page_size)
