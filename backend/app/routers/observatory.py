from __future__ import annotations

from sqlite3 import Connection

from fastapi import APIRouter, Depends, Query, Request

from backend.app.dependencies import database
from backend.app.schemas import BasketQueryRequest, SelectionRequest
from backend.app.services.observatory_query import (
    get_meta, get_selection, get_trades_page, list_issuers, query_basket,
)


router = APIRouter(prefix="/api/observatory")


@router.get("/meta")
def meta(request: Request, connection: Connection = Depends(database)):
    if request.app.state.meta_cache is None:
        request.app.state.meta_cache = get_meta(connection)
    return request.app.state.meta_cache


@router.get("/issuers")
def issuers(q: str = "", limit: int = Query(30, ge=1, le=100), connection: Connection = Depends(database)):
    return list_issuers(connection, q, limit)


@router.post("/basket/query")
def basket(payload: BasketQueryRequest, request: Request, connection: Connection = Depends(database)):
    facets = request.app.state.meta_cache["facets"] if request.app.state.meta_cache else None
    return query_basket(connection, payload.model_dump(), facets)


@router.post("/selection")
def selection(payload: SelectionRequest, connection: Connection = Depends(database)):
    if payload.start > payload.end:
        from fastapi import HTTPException
        raise HTTPException(400, "start must not be after end")
    return get_selection(connection, payload.model_dump())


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
