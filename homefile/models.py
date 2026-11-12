from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

LEVELS = ["Very low", "Low", "Moderate", "High", "Very high"]


@dataclass
class Place:
    lat: float
    lon: float
    address: str = ""
    state: str = ""          # two-letter postal code
    state_fips: str = ""
    county: str = ""
    county_fips: str = ""    # 5 digits
    tract: str = ""          # 11 digits
    zip: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Finding:
    """One thing an underwriter would look at, with the evidence and what can be done about it."""
    id: str
    peril: str                     # wildfire | flood | wind | earthquake | heat | history | ...
    title: str
    level: int | None = None       # 0..4 index into LEVELS; None = could not assess
    headline: str = ""             # one-line result, plain language
    detail: str = ""               # why it matters / how insurers use it
    source: str = ""
    status: str = "ok"             # ok | unavailable
    metrics: dict[str, Any] = field(default_factory=dict)
    images: list[dict[str, Any]] = field(default_factory=list)
    provenance: list[dict[str, Any]] = field(default_factory=list)

    @property
    def level_label(self) -> str:
        return LEVELS[self.level] if self.level is not None else "Not assessed"

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["level_label"] = self.level_label
        return d


def level_from(value: float, cuts: list[float]) -> int:
    """Index of the first cut the value is below (cuts ascending, len 4)."""
    for i, c in enumerate(cuts):
        if value < c:
            return i
    return 4
