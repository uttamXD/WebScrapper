"""Recipe model and loader: one YAML file in recipes/ describes one source."""

from pathlib import Path
from typing import Literal, Self
from urllib.parse import urlparse

import yaml
from apscheduler.triggers.cron import CronTrigger  # type: ignore[import-untyped]
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

# Pages fetched per run, list and detail pages together (T-005, T-026): `max_pages` in a
# recipe, this default when it is left out, never more than the ceiling.
DEFAULT_MAX_PAGES = 5
MAX_PAGES_CEILING = 50


class RecipeError(Exception):
    """A recipe file is missing, unreadable or invalid. The message names the file."""


# Metadata column names in exports; a field may not reuse one (CSV has one header row).
RESERVED_FIELD_NAMES = frozenset(
    {"id", "run_id", "source", "topic", "source_url", "fetched_at", "content_hash"}
)


class _Strict(BaseModel):
    # Unknown keys are errors, so a typo such as "folow" is reported instead of ignored.
    model_config = ConfigDict(extra="forbid")


class Selector(_Strict):
    css: str = Field(min_length=1)


class FieldSpec(_Strict):
    css: str = Field(min_length=1)
    get: Literal["text", "href", "datetime", "attr"] = "text"
    # The attribute `get: attr` reads, e.g. title or data-lat (T-033).
    attr: str | None = Field(default=None, min_length=1)
    # Keep every match, in page order, as a list (empty when nothing matches) (T-027).
    all: bool = False

    @model_validator(mode="after")
    def _attr_only_with_get_attr(self) -> Self:
        if self.get == "attr" and self.attr is None:
            raise ValueError("get: attr needs attr: <name>, e.g. attr: title")
        if self.get != "attr" and self.attr is not None:
            raise ValueError(f"attr: is only read with get: attr (this field has get: {self.get})")
        return self


class RateLimit(_Strict):
    per_domain_rps: float = Field(default=0.5, gt=0)


class ValidateSpec(_Strict):
    """Per-source override of the global degraded-run thresholds (D-007); unset means global."""

    min_fill_rate: float | None = Field(default=None, ge=0, le=1)
    min_records: int | None = Field(default=None, ge=0)


class Recipe(_Strict):
    name: str = Field(pattern=r"^[a-z0-9][a-z0-9-]*$")
    topic: str = Field(min_length=1)
    start_urls: list[str] = Field(min_length=1)
    render: Literal["static", "browser"] = "static"
    follow: Selector | None = None
    # Links on each list page to the items' own pages; when set, records come only from
    # those pages (T-026).
    detail: Selector | None = None
    item: Selector
    fields: dict[str, FieldSpec] = Field(min_length=1)
    require: list[str] = []
    schedule: str | None = None
    max_pages: int = Field(default=DEFAULT_MAX_PAGES, ge=1, le=MAX_PAGES_CEILING)
    rate_limit: RateLimit = Field(default_factory=RateLimit)
    # Written `validate:` in YAML; the attribute has another name because BaseModel has a
    # validate() method.
    validation: ValidateSpec | None = Field(default=None, alias="validate")

    @field_validator("start_urls")
    @classmethod
    def _http_urls(cls, urls: list[str]) -> list[str]:
        for url in urls:
            parts = urlparse(url)
            if parts.scheme not in ("http", "https") or not parts.netloc:
                raise ValueError(f"not an http(s) URL: {url!r}")
        return urls

    @field_validator("schedule")
    @classmethod
    def _cron(cls, schedule: str | None) -> str | None:
        if schedule is not None:
            try:
                CronTrigger.from_crontab(schedule)
            except ValueError as e:
                raise ValueError(
                    f"not a 5-field cron expression such as '0 6 * * *' ({e})"
                ) from None
        return schedule

    @field_validator("fields")
    @classmethod
    def _no_reserved_names(cls, fields: dict[str, FieldSpec]) -> dict[str, FieldSpec]:
        clash = sorted(RESERVED_FIELD_NAMES & fields.keys())
        if clash:
            raise ValueError(f"field names are reserved for metadata: {', '.join(clash)}")
        return fields

    @model_validator(mode="after")
    def _require_known_fields(self) -> Self:
        unknown = [name for name in self.require if name not in self.fields]
        if unknown:
            raise ValueError(f"require lists fields that are not defined: {', '.join(unknown)}")
        return self


def _describe(err: ValidationError) -> str:
    lines = []
    for e in err.errors():
        where = ".".join(str(part) for part in e["loc"])
        msg = e["msg"].removeprefix("Value error, ")
        lines.append(f"  {where}: {msg}" if where else f"  {msg}")
    return "\n".join(lines)


def load_recipe(path: Path) -> Recipe:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except OSError as e:
        raise RecipeError(f"{path}: cannot read file: {e}") from e
    except yaml.YAMLError as e:
        raise RecipeError(f"{path}: not valid YAML:\n{e}") from e
    if not isinstance(data, dict):
        raise RecipeError(f"{path}: the top level must be a mapping of keys such as name, fields")
    try:
        return Recipe.model_validate(data)
    except ValidationError as e:
        raise RecipeError(f"{path}: invalid recipe:\n{_describe(e)}") from e


def load_recipes(directory: Path) -> list[tuple[Path, Recipe]]:
    """Load every *.yaml file in a directory, as (path, recipe) pairs sorted by recipe name."""
    recipes: dict[str, tuple[Path, Recipe]] = {}
    for path in sorted(directory.glob("*.yaml")):
        recipe = load_recipe(path)
        if recipe.name in recipes:
            raise RecipeError(f"{path}: duplicate recipe name '{recipe.name}'")
        recipes[recipe.name] = (path, recipe)
    return [recipes[name] for name in sorted(recipes)]
