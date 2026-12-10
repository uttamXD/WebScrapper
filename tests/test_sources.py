"""M10 sources (D-013): each recipe extracts its saved page completely and passes validation."""

from pathlib import Path

import pytest

from webscrapper.extract import Page, extract_records
from webscrapper.recipe import load_recipe
from webscrapper.validate import DEFAULTS, thresholds_for, validate

FIXTURES = Path(__file__).parent / "fixtures"
RECIPES = Path(__file__).parent.parent / "recipes"
T = "2026-12-09T08:00:00Z"


def records(name: str, page: str) -> list[dict[str, object]]:
    recipe = load_recipe(RECIPES / f"{name}.yaml")
    html = (FIXTURES / name / page).read_text(encoding="utf-8")
    found = extract_records([Page(recipe.start_urls[0], html, T)], recipe)
    v = validate(found, recipe, thresholds_for(recipe, DEFAULTS), 1)
    assert v.status == "ok", v.reason
    assert len(v.kept) == len(found)
    return [r.fields for r in found]


def test_ntb_trekking_permits() -> None:
    rows = records("ntb-trekking-permits", "trekking-permit.html")
    assert len(rows) == 15  # header row left out
    first = rows[0]
    assert first["region"] == "Upper Mustang"
    assert first["fee"] == "USD 50 or equivalent convertible currency / per person / Day"
    assert isinstance(first["areas"], list) and len(first["areas"]) == 3
    manaslu = next(r for r in rows if r["region"] == "Gorkha Manaslu Area")
    assert "September – November USD 100 per person / week" in str(manaslu["fee"])
    assert rows[-1]["region"] == "Darchula"


def test_ntb_park_entry_fees() -> None:
    rows = records("ntb-park-entry-fees", "park-entry-fees.html")
    assert len(rows) == 20  # header and the four section-title rows left out
    assert rows[0] == {
        "area": "Chitwan National Park",
        "nepali": "NRs. 150 per person per entry",
        "saarc": "NRs. 1,000 per person per entry",
        "foreigner": "NRs. 2,000 per person per entry",
        "child": "Below 10 yrs free",
    }
    assert [r["area"] for r in rows][-2:] == ["Manaslu Conservation Area", "Dhorpatan"]


def test_wikipedia_nepal_trekking_peaks() -> None:
    rows = records("wikipedia-nepal-trekking-peaks", "Trekking_peak.html")
    assert len(rows) == 21  # 15 NMA peaks and 6 low peaks; India's table left out
    assert rows[0] == {
        "name": "Singu Chuli",
        "aka": "Fluted Peak",
        "elevation": "6,501 m (21,330 ft)",
        "grade": "AD ?",
        "himal": "Annapurna",
    }
    names = [r["name"] for r in rows]
    assert "Mera Peak" in names and "Yala Peak" in names and "Stok Kangri" not in names


def test_wikipedia_nepal_mountains() -> None:
    """v1 check 1: a recipe added with no code changes."""
    rows = records("wikipedia-nepal-mountains", "List_of_mountains_in_Nepal.html")
    assert len(rows) == 129
    assert rows[0] == {
        "name": "Mount Everest",
        "metres": "8,848.86",
        "feet": "29,031.7",
        "section": "Khumbu Mahalangur",
        "notes": "Earth's highest from sea level. Also known as Chomolungma (Tibet) and "
        "Sagarm\u0101th\u0101 (Nepal)",
        "coordinates": "27.9881\u00b0N 86.925\u00b0E",
    }
    assert rows[-1]["name"] == "Gokyo Ri"
    assert sum(1 for r in rows if r["notes"] is None) == 23


@pytest.mark.parametrize(
    "name",
    [
        "ntb-trekking-permits",
        "ntb-park-entry-fees",
        "wikipedia-nepal-trekking-peaks",
        "wikipedia-nepal-mountains",
    ],
)
def test_single_page_recipes_fetch_one_page(name: str) -> None:
    recipe = load_recipe(RECIPES / f"{name}.yaml")
    assert recipe.max_pages == 1 and recipe.follow is None and recipe.detail is None
    assert recipe.schedule is None and recipe.rate_limit.per_domain_rps == 0.5
