"""The food styles (states) and their parts (north, south, coastal ...). One list, in public/data/regions.json."""

import json
import re
from pathlib import Path

import pytest

from backend import regions
from tests.helpers import gemini_ok

DATA = json.loads(regions.DATA_FILE.read_text(encoding="utf-8"))
PARTS = [(state, part) for state, parts in DATA["subRegions"].items() for part in parts]
I18N = Path(__file__).resolve().parent.parent / "public" / "js" / "i18n"


def test_every_state_with_parts_is_a_known_state():
    assert set(DATA["subRegions"]) <= set(DATA["states"])


def test_the_big_diverse_states_ask_for_a_part():
    for state in ("Karnataka", "Maharashtra", "Andhra Pradesh", "Tamil Nadu", "Kerala", "Gujarat", "West Bengal"):
        assert len(regions.sub_regions_of(state)) >= 2, state


def test_part_ids_are_unique_across_states():
    """The id is the key of the translated label (region.<id>), so two states cannot share one."""
    ids = [part["id"] for _, part in PARTS]
    assert len(ids) == len(set(ids))


@pytest.mark.parametrize("state,part", PARTS, ids=[p["id"] for _, p in PARTS])
def test_every_part_has_what_the_prompts_need(state, part):
    assert part["label"] and part["dishes"] and part["nonVegDishes"]
    assert len(part["breakfasts"]) >= 5 and len(set(part["breakfasts"])) == len(part["breakfasts"])
    assert all(isinstance(b, str) and b.strip() and "?" not in b for b in part["breakfasts"])
    assert regions.find_sub_region(state, part["id"]) == part


@pytest.mark.parametrize("language", ["en", "hi", "kn"])
def test_every_part_has_a_label_in_every_language(language):
    text = (I18N / f"{language}.js").read_text(encoding="utf-8")
    for _, part in PARTS:
        assert re.search(rf'"region\.{re.escape(part["id"])}": "[^"]+"', text), (language, part["id"])


def test_describe_region_names_the_part():
    assert regions.describe_region("Kerala", "kl-south") == "South Kerala (Travancore)"
    assert regions.describe_region("Kerala", "nonsense") == "Kerala"  # an unknown part falls back to the state


BASE = {"state": "Kerala", "region": "kl-central", "diet": "nonveg", "start": 0, "avoid": [], "tail": []}


def test_a_new_part_reaches_the_menu_prompt(client, sent):
    sent.reply = gemini_ok({"days": []})
    client.post("/api/week", json=BASE)
    assert "Central Kerala (Kottayam, Kochi)" in sent.prompt
    assert "Kuttanad duck roast" in sent.prompt  # its own non-veg dishes, for a non-veg person
    assert "appam with vegetable stew" in sent.prompt  # and its breakfast ideas


def test_a_part_of_another_state_is_refused(client, sent):
    res = client.post("/api/week", json={**BASE, "region": "north"})  # "north" is Karnataka's
    assert res.status_code == 400 and sent.calls == []


def test_a_state_with_parts_needs_one(client, sent):
    res = client.post("/api/week", json={**BASE, "region": None})
    assert res.status_code == 400 and sent.calls == []
