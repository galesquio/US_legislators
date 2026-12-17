"""Pytest schema validation for per-state JSON output."""

from __future__ import annotations

import json
from pathlib import Path

from scrapers.base import validate_state, sanity_check

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
STATES_DIR = DATA_DIR / "states"


def _state_files():
    return sorted(STATES_DIR.glob("*.json"))


def test_at_least_one_state_file():
    files = _state_files()
    assert files, "no state files found under data/states/"


def test_every_state_passes_schema():
    for path in _state_files():
        doc = json.loads(path.read_text(encoding="utf-8"))
        problems = validate_state(doc)
        assert not problems, f"{path.name}: {problems}"


def test_every_state_passes_sanity():
    for path in _state_files():
        doc = json.loads(path.read_text(encoding="utf-8"))
        problems = sanity_check(doc)
        assert not problems, f"{path.name}: {problems}"


def test_index_manifest_matches_state_files():
    index_path = DATA_DIR / "index.json"
    if not index_path.exists():
        return
    index = json.loads(index_path.read_text(encoding="utf-8"))
    listed = {s["state"].lower() for s in index.get("states", [])}
    on_disk = {p.stem for p in _state_files()}
    assert listed == on_disk, f"index lists {listed} but disk has {on_disk}"
