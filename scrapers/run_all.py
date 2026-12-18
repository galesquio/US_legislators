"""CLI runner for state legislature scrapers.

Usage::

    python scrapers/run_all.py --all
    python scrapers/run_all.py --states me
    python scrapers/run_all.py --states me fl md

Output is written to ``data/states/<abbr>.json`` and the summary manifest
``data/index.json`` is regenerated. Validation and sanity checks run first and
fail loudly; existing good data is never overwritten by broken data.
"""

from __future__ import annotations

import argparse
import importlib
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

# Resolve the repository root (parent of this file's parent).
SCRAPERS_DIR = Path(__file__).resolve().parent
ROOT = SCRAPERS_DIR.parent
DATA_DIR = ROOT / "data"
STATES_DIR = DATA_DIR / "states"

# Import base helpers (scrapers.base) by package path.
sys.path.insert(0, str(ROOT))
from scrapers.base import validate_state, sanity_check  # noqa: E402


def discover_states() -> Dict[str, Any]:
    """Return a mapping of ``{abbr: module}`` for all state scrapers."""
    states_pkg = SCRAPERS_DIR / "states"
    modules: Dict[str, Any] = {}
    for path in sorted(states_pkg.glob("*.py")):
        if path.name.startswith("_"):
            continue
        abbr = path.stem  # e.g. "me"
        modules[abbr] = importlib.import_module(f"scrapers.states.{abbr}")
    return modules


def load_previous(abbr: str) -> Optional[Dict[str, Any]]:
    path = STATES_DIR / f"{abbr}.json"
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None


def _without_timestamp(doc: Dict[str, Any]) -> Dict[str, Any]:
    """Return a copy of ``doc`` with ``last_scraped`` removed.

    Used to detect "real" data changes so that a scrape that only refreshes
    the timestamp does not produce a noisy git commit.
    """
    copy = dict(doc)
    copy.pop("last_scraped", None)
    return copy


def data_changed(new: Dict[str, Any], previous: Optional[Dict[str, Any]]) -> bool:
    """True if the roster/committee data actually differs from ``previous``."""
    if previous is None:
        return True
    return _without_timestamp(new) != _without_timestamp(previous)


def write_state(abbr: str, doc: Dict[str, Any]) -> Path:
    STATES_DIR.mkdir(parents=True, exist_ok=True)
    path = STATES_DIR / f"{abbr}.json"
    path.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def build_index() -> Dict[str, Any]:
    """Build/refresh ``data/index.json`` from all state files on disk."""
    states: List[Dict[str, Any]] = []
    for path in sorted(STATES_DIR.glob("*.json")):
        if path.name == "index.json":
            continue
        abbr = path.stem
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue

        upper = (doc.get("chambers") or {}).get("upper") or {}
        lower = (doc.get("chambers") or {}).get("lower") or {}

        # Count members whose role marks them as not yet seated ("-Elect"),
        # used to flag a post-election transition in the viewer.
        elect_count = 0
        for chamber in (upper, lower):
            for m in chamber.get("members") or []:
                if "elect" in (m.get("role") or "").lower():
                    elect_count += 1

        states.append(
            {
                "state": doc.get("state", abbr.upper()),
                "state_name": doc.get("state_name", ""),
                "upper_count": len(upper.get("members") or []),
                "lower_count": len(lower.get("members") or []),
                "committee_count": len(doc.get("committees") or []),
                "elect_count": elect_count,
                "last_scraped": doc.get("last_scraped"),
                "source_urls": {
                    "upper": upper.get("source_url"),
                    "lower": lower.get("source_url"),
                    "committees": (doc.get("committees") or [{}])[0].get("source_url")
                    if doc.get("committees")
                    else None,
                },
            }
        )

    states.sort(key=lambda s: s["state"])
    return {
        "generated_at": __import__("scrapers.base", fromlist=["utcnow_iso"]).utcnow_iso(),
        "states": states,
    }


def run_state(abbr: str, module: Any, write: bool = True) -> str:
    """Scrape one state, validate, and write.

    Returns ``"changed"`` (data written), ``"unchanged"`` (no data change), or
    ``"failed"`` (validation/sanity error).
    """
    doc = module.scrape()

    problems = validate_state(doc)
    if problems:
        print(f"[{abbr}] FAILED schema validation:")
        for p in problems:
            print(f"    - {p}")
        return "failed"

    previous = load_previous(abbr)
    sanity = sanity_check(doc, previous)
    if sanity:
        print(f"[{abbr}] FAILED sanity checks:")
        for p in sanity:
            print(f"    - {p}")
        return "failed"

    if not data_changed(doc, previous):
        print(f"[{abbr}] no change since last scrape; skipping write")
        return "unchanged"

    if write:
        path = write_state(abbr, doc)
        upper = len(doc["chambers"]["upper"]["members"])
        lower = len(doc["chambers"]["lower"]["members"])
        committees = len(doc["committees"])
        print(
            f"[{abbr}] wrote {path.relative_to(ROOT)} "
            f"(upper={upper}, lower={lower}, committees={committees})"
        )
    return "changed"


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Scrape state legislature rosters.")
    parser.add_argument("--states", nargs="+", metavar="ABBR", help="State(s) to scrape (e.g. me fl)")
    parser.add_argument("--all", action="store_true", help="Scrape every discovered state")
    parser.add_argument("--no-write", action="store_true", help="Validate only, do not write files")
    args = parser.parse_args(argv)

    modules = discover_states()
    if not modules:
        print("No state scrapers found under scrapers/states/.")
        return 1

    if args.all:
        selected = sorted(modules)
    elif args.states:
        selected = []
        for abbr in args.states:
            if abbr.lower() not in modules:
                print(f"Unknown state: {abbr!r}. Available: {', '.join(sorted(modules))}")
                return 1
            selected.append(abbr.lower())
    else:
        print("Specify --all or --states <abbr ...>.")
        parser.print_help()
        return 1

    ok = True
    any_change = False
    for abbr in selected:
        try:
            status = run_state(abbr, modules[abbr], write=not args.no_write)
            if status == "failed":
                ok = False
            elif status == "changed":
                any_change = True
        except Exception as exc:  # noqa: BLE001 - fail loudly but continue others
            print(f"[{abbr}] raised {type(exc).__name__}: {exc}")
            ok = False

    # Regenerate the index manifest only when real data changed; otherwise a
    # scrape that just refreshes timestamps would produce a spurious diff.
    if not args.no_write and ok and any_change:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        index = build_index()
        (DATA_DIR / "index.json").write_text(
            json.dumps(index, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        print(f"Updated data/index.json ({len(index['states'])} states)")

    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
