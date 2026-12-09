"""Check a run's records against its recipe and decide whether the run is ok or degraded (M6).

Fill rate (T-018): of all records the run extracted (duplicates included, before any are
dropped), the share of (record, recipe field) cells holding a non-empty value (an empty list
counts as empty). None for a run with no records.

A run is degraded (D-007, D-018) when any of these holds:
- a record misses a `require` field: it is dropped (not saved) and the run is degraded
- the fill rate is under min_fill_rate
- fewer than min_records records are kept
"""

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal

from webscrapper.extract import Record, Value
from webscrapper.recipe import Recipe

DEFAULT_MIN_FILL_RATE = 0.8
DEFAULT_MIN_RECORDS = 1


@dataclass(frozen=True)
class Thresholds:
    min_fill_rate: float = DEFAULT_MIN_FILL_RATE
    min_records: int = DEFAULT_MIN_RECORDS


DEFAULTS = Thresholds()


def global_thresholds(env: Mapping[str, str] = os.environ) -> Thresholds:
    """Read WEBSCRAPPER_MIN_FILL_RATE (0 to 1) and WEBSCRAPPER_MIN_RECORDS (0 or more).

    Unset or blank means the default. A bad value raises ValueError naming the variable.
    """
    rate_text = env.get("WEBSCRAPPER_MIN_FILL_RATE", "").strip()
    records_text = env.get("WEBSCRAPPER_MIN_RECORDS", "").strip()
    rate, records = DEFAULT_MIN_FILL_RATE, DEFAULT_MIN_RECORDS
    if rate_text:
        try:
            rate = float(rate_text)
        except ValueError:
            rate = -1
        if not 0 <= rate <= 1:
            raise ValueError(
                f"WEBSCRAPPER_MIN_FILL_RATE must be a number from 0 to 1, such as 0.8,"
                f" not {rate_text!r}"
            )
    if records_text:
        if not records_text.isdigit():
            raise ValueError(
                f"WEBSCRAPPER_MIN_RECORDS must be a whole number, 0 or more, not {records_text!r}"
            )
        records = int(records_text)
    return Thresholds(min_fill_rate=rate, min_records=records)


def thresholds_for(recipe: Recipe, base: Thresholds) -> Thresholds:
    """The global thresholds, with any value the recipe's `validate:` block sets instead."""
    spec = recipe.validation
    if spec is None:
        return base
    return Thresholds(
        min_fill_rate=base.min_fill_rate if spec.min_fill_rate is None else spec.min_fill_rate,
        min_records=base.min_records if spec.min_records is None else spec.min_records,
    )


def _empty(value: Value) -> bool:
    """None, "" and, for a field with `all: true`, an empty list (T-027)."""
    return value is None or value == "" or value == []


def fill_rate(records: list[Record], field_names: list[str]) -> float | None:
    cells = len(records) * len(field_names)
    if cells == 0:
        return None
    filled = sum(1 for r in records for name in field_names if not _empty(r.fields.get(name)))
    return filled / cells


@dataclass
class Validation:
    status: Literal["ok", "degraded"]
    fill_rate: float | None
    kept: list[Record]
    dropped: int
    reasons: list[str] = field(default_factory=list)

    @property
    def reason(self) -> str:
        return "; ".join(self.reasons)


def _percent(value: float, minimum: float) -> str:
    """Whole percent, or one decimal when rounding would make value look equal to minimum."""
    shown = f"{value:.0%}"
    return f"{value:.1%}" if shown == f"{minimum:.0%}" else shown


def validate(
    records: list[Record], recipe: Recipe, thresholds: Thresholds, pages: int
) -> Validation:
    """Drop records missing a required field and judge the run against the thresholds."""
    names = list(recipe.fields)
    rate = fill_rate(records, names)
    reasons: list[str] = []

    if not records:
        if thresholds.min_records > 0:
            reasons.append(
                f"no records: item selector '{recipe.item.css}' matched nothing"
                f" on {pages} page{'s' if pages != 1 else ''}"
            )
        status: Literal["ok", "degraded"] = "degraded" if reasons else "ok"
        return Validation(status, None, [], 0, reasons)

    kept = [r for r in records if not any(_empty(r.fields.get(n)) for n in recipe.require)]
    dropped = len(records) - len(kept)
    if dropped:
        missing = {n: sum(1 for r in records if _empty(r.fields.get(n))) for n in recipe.require}
        detail = ", ".join(f"{n}: {c}" for n, c in missing.items() if c)
        reasons.append(
            f"{dropped} of {len(records)} records dropped for missing a required field ({detail})"
        )

    if rate is not None and rate < thresholds.min_fill_rate:
        empties = {n: sum(1 for r in records if _empty(r.fields.get(n))) for n in names}
        detail = ", ".join(f"{n} {c} of {len(records)}" for n, c in empties.items() if c)
        reasons.append(
            f"fill rate {_percent(rate, thresholds.min_fill_rate)} is under the minimum"
            f" {thresholds.min_fill_rate:.0%} (empty: {detail})"
        )

    if len(kept) < thresholds.min_records:
        reasons.append(f"only {len(kept)} records kept, minimum {thresholds.min_records}")

    return Validation("degraded" if reasons else "ok", rate, kept, dropped, reasons)
