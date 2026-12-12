from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator


class BasketQueryRequest(BaseModel):
    search: str = ""
    market: str | None = None
    issuer: str | None = None
    category: str | None = None
    bond_type: str | None = None
    coverage_filter: Literal["approx", "missing_wind"] | None = None
    tenor_date: str | None = None
    tenor_min: float | None = None
    tenor_max: float | None = None
    exclude_ids: list[str] = Field(default_factory=list, max_length=200)
    ids: list[str] = Field(default_factory=list, max_length=200)
    sort_metric: str = "face"
    sort_start: str = "0001-01-01"
    sort_end: str = "9999-12-31"
    sort_dir: Literal["asc", "desc"] = "desc"
    page: int = Field(1, ge=1)
    page_size: int = Field(50, ge=1, le=200)


class SelectionRequest(BaseModel):
    ids: list[str] = Field(default_factory=list, max_length=100)
    start: str = "0001-01-01"
    end: str = "9999-12-31"
    warmupDays: int = Field(0, ge=0, le=366)
    family: str | None = None
    details: bool = False

    @field_validator("start", "end")
    @classmethod
    def valid_date(cls, value):
        from datetime import date
        if value not in ("0001-01-01", "9999-12-31"):
            date.fromisoformat(value)
        return value
