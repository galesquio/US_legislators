"""Template for adding a new state scraper.

Copy this file to ``<abbr>.py`` (for example ``md.py``) and edit it. The only
thing you MUST implement is :func:`scrape`, which returns a fully-formed state
document matching the schema in :mod:`scrapers.base`.

Steps to add a state:

1. Inspect the state's official ``.gov`` legislature site carefully. Find the
   most structured source for each chamber (HTML table, CSV/JSON export, or an
   API). Prefer machine-readable exports over scraping HTML when available.
2. Fill in ``STATE_ABBR``, ``STATE_NAME``, and the three ``*_URL`` constants.
3. Implement ``scrape_upper`` and ``scrape_lower`` returning lists of member
   dicts, and ``scrape_committees`` returning a list of committee dicts.
4. Run ``python scrapers/run_all.py --states <abbr>`` and verify the JSON in
   ``data/states/<abbr>.json``.

See ``me.py`` (Maine) for a complete working example that reads a CSV export
and two HTML pages.
"""

from __future__ import annotations

from typing import Any, Dict, List

from ..base import session, utcnow_iso

#: Two-letter state abbreviation, uppercase (used in filenames and ids).
STATE_ABBR = "XX"
#: Human-readable state name.
STATE_NAME = "Template State"

# Official source URLs (``.gov`` or official state domain only).
SENATE_URL = "https://example.gov/senate"
HOUSE_URL = "https://example.gov/house"
COMMITTEES_URL = "https://example.gov/committees"


def scrape_upper() -> List[Dict[str, Any]]:
    """Return the upper-chamber members as a list of member dicts."""
    # Example member dict (see schema in base.py):
    return [
        {
            "id": f"{STATE_ABBR.lower()}-upper-district-1",
            "name": "Full Name",
            "party": "Democrat",
            "district": "1",
            "chamber": "upper",
            "role": "Member",
            "email": None,
            "phone": None,
            "profile_url": "https://example.gov/senators/1",
            "committees": ["Example Committee"],
        }
    ]


def scrape_lower() -> List[Dict[str, Any]]:
    """Return the lower-chamber members as a list of member dicts."""
    return []


def scrape_committees() -> List[Dict[str, Any]]:
    """Return the committees as a list of committee dicts."""
    return []


def scrape() -> Dict[str, Any]:
    """Build and return the full state document."""
    upper = scrape_upper()
    lower = scrape_lower()
    committees = scrape_committees()

    return {
        "state": STATE_ABBR,
        "state_name": STATE_NAME,
        "last_scraped": utcnow_iso(),
        "session": "REPLACE ME",  # e.g. "2027 Regular Session"
        "chambers": {
            "upper": {
                "name": "Senate",
                "source_url": SENATE_URL,
                "expected_count": 0,
                "members": upper,
            },
            "lower": {
                "name": "House of Representatives",
                "source_url": HOUSE_URL,
                "expected_count": 0,
                "members": lower,
            },
        },
        "committees": committees,
    }
