"""Provider abstraction (OpenBB-style Provider + TET) shared by every data source.

A provider is *pure*: it reads and transforms, it never writes SQLite. The import engine
owns persistence, so a paused/aborted run can never leave a half-written table.

TET order is fixed and enforced by :meth:`BaseProvider.fetch`:
``transform_query`` → ``extract_raw`` → ``transform_data``.
"""
from __future__ import annotations

import math
from abc import ABC, abstractmethod
from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict, Field, field_validator


# The nine business tables plus the read-only calendar slot. Naming them explicitly (instead
# of one generic `rows` list) is what makes source/table mix-ups visible in review.
BATCH_SLOTS = (
    "bonds",
    "dm_valuations",
    "dm_trades",
    "dm_exchange_daily",
    "wind_interbank_daily",
    "historical_outstanding",
    "curve_registry",
    "benchmark_curves",
    "market_calendar",
)


def _assert_finite(value: Any, path: str = "batch") -> None:
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"{path} contains a non-finite number: {value!r}")
    elif isinstance(value, dict):
        for key, item in value.items():
            _assert_finite(item, f"{path}.{key}")
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _assert_finite(item, f"{path}[{index}]")


class NormalizedBatch(BaseModel):
    """Standardised rows, one slot per business table."""

    model_config = ConfigDict(extra="forbid", validate_assignment=False)

    bonds: list[dict] = Field(default_factory=list)
    dm_valuations: list[dict] = Field(default_factory=list)
    dm_trades: list[dict] = Field(default_factory=list)
    dm_exchange_daily: list[dict] = Field(default_factory=list)
    wind_interbank_daily: list[dict] = Field(default_factory=list)
    historical_outstanding: list[dict] = Field(default_factory=list)
    curve_registry: list[dict] = Field(default_factory=list)
    benchmark_curves: list[dict] = Field(default_factory=list)
    market_calendar: list[dict] = Field(default_factory=list)
    #: Non-row source evidence produced alongside the rows (e.g. which valuation dates
    #: the source confirmed empty vs. failed extraction).  Never written to SQLite.
    valuation_evidence: dict | None = None

    @field_validator(*BATCH_SLOTS)
    @classmethod
    def _finite(cls, rows: list[dict], info):
        _assert_finite(rows, info.field_name)
        return rows

    def is_empty(self) -> bool:
        return not any(getattr(self, slot) for slot in BATCH_SLOTS)

    def row_count(self) -> int:
        return sum(len(getattr(self, slot)) for slot in BATCH_SLOTS)


class ProviderHealth(BaseModel):
    available: bool
    driver: str
    detail: str = ""
    checked_at: str = ""


class BaseProvider(ABC):
    """Template method for one external source."""

    name: ClassVar[str]

    @abstractmethod
    def check_health(self) -> ProviderHealth:
        """Report availability without starting a collection run."""

    @abstractmethod
    def transform_query(self, params: dict) -> dict:
        """Normalise codes, clip the window and split it into source requests."""

    @abstractmethod
    def extract_raw(self, query: dict) -> Any:
        """Read the external channel only; must not write SQLite or temp files."""

    @abstractmethod
    def transform_data(self, raw: Any, query: dict) -> NormalizedBatch:
        """Map fields, deduplicate and convert units into a NormalizedBatch."""

    def fetch(self, params: dict) -> NormalizedBatch:
        query = self.transform_query(params)
        raw = self.extract_raw(query)
        return self.transform_data(raw, query)


class ProviderRegistry:
    """Name-keyed provider directory; duplicate names are rejected."""

    def __init__(self) -> None:
        self._providers: dict[str, BaseProvider] = {}

    def register(self, provider: BaseProvider) -> BaseProvider:
        if provider.name in self._providers:
            raise ValueError(f"provider already registered: {provider.name}")
        self._providers[provider.name] = provider
        return provider

    def get(self, name: str) -> BaseProvider | None:
        return self._providers.get(name)

    def names(self) -> list[str]:
        return sorted(self._providers)

    def health_report(self) -> dict[str, dict]:
        report: dict[str, dict] = {}
        for name, provider in self._providers.items():
            try:
                report[name] = provider.check_health().model_dump()
            except Exception as exc:  # a broken driver must not break the whole report
                report[name] = ProviderHealth(
                    available=False, driver="none", detail=f"{type(exc).__name__}: {exc}"
                ).model_dump()
        return report
