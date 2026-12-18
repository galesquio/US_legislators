"""North Dakota (ND) legislature roster scraper.

North Dakota publishes a clean, no-auth JSON API (see the "API Documentation"
link on ndlegis.gov). No HTML scraping or Playwright is required.

Data sources:

* Members: ``https://ndlegis.gov/api/assembly/70-2027/data/members.json``
* Committees: ``https://ndlegis.gov/api/assembly/70-2027/data/committees.json``
* Leadership roles (not in the members API): the HTML page
  ``https://ndlegis.gov/assembly/70-2027/regular/members/leadership``

Scope notes:

* Only Standing and Procedural committees are collected (25 + 12). The 39
  "Interim" study committees are between-session and excluded.
* Member email/phone are not in the API and are left empty.
* Party values in the API are "Democratic"/"Republican" (normalized to
  "Democrat"/"Republican").
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from bs4 import BeautifulSoup

from ..base import session, utcnow_iso

STATE_ABBR = "ND"
STATE_NAME = "North Dakota"
BASE = "https://ndlegis.gov"

MEMBERS_API = f"{BASE}/api/assembly/70-2027/data/members.json"
COMMITTEES_API = f"{BASE}/api/assembly/70-2027/data/committees.json"
LEADERSHIP_URL = f"{BASE}/assembly/70-2027/regular/members/leadership"

SESSION = "70th Legislative Assembly (2027 Regular Session)"
SENATE_EXPECTED = 47
HOUSE_EXPECTED = 94


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def normalize_party(raw: Optional[str]) -> str:
    value = (raw or "").strip().lower()
    mapping = {
        "democratic": "Democrat",
        "democrat": "Democrat",
        "republican": "Republican",
        "independent": "Independent",
    }
    return mapping.get(value, "Other")


def last_first_to_first_last(name: str) -> str:
    parts = [p.strip() for p in name.split(",")]
    if len(parts) == 1:
        return name.strip()
    return f"{' '.join(parts[1:])} {parts[0]}".strip()


def _clean_committee_member_name(name: str) -> str:
    """Convert "Sen. Paulson, Bob" to "Bob Paulson"."""
    name = re.sub(r"^(Sen\.|Rep\.)\s+", "", name).strip()
    return last_first_to_first_last(name)


# ---------------------------------------------------------------------------
# Members
# ---------------------------------------------------------------------------


def _scrape_members() -> List[Dict[str, Any]]:
    data = session.json(MEMBERS_API)
    members: List[Dict[str, Any]] = []
    for m in data["members"]:
        if not m.get("active", True):
            continue
        chamber = "upper" if m["chamber"] == "Senate" else "lower"
        district = str(m.get("district") or "")
        members.append(
            {
                "id": f"nd-{chamber}-district-{slugify(district) if district else 'at-large'}",
                "name": last_first_to_first_last(m["name"]),
                "party": normalize_party(m.get("party")),
                "district": district,
                "chamber": chamber,
                "role": "Member",
                "email": None,
                "phone": None,
                "profile_url": m.get("url"),
                "committees": [],
            }
        )
    return members


def _scrape_leadership() -> Dict[str, str]:
    """Return a mapping of member name -> leadership role."""
    soup = BeautifulSoup(session.text(LEADERSHIP_URL), "lxml")
    leadership: Dict[str, str] = {}
    for li in soup.select("li.member-item"):
        name_div = li.select_one(".member-name")
        pos_div = li.select_one(".member-position .field__item")
        if name_div is not None and pos_div is not None:
            name = name_div.get_text(" ", strip=True)
            leadership[name] = pos_div.get_text(strip=True)
    return leadership


# ---------------------------------------------------------------------------
# Committees
# ---------------------------------------------------------------------------


def _scrape_committees() -> List[Dict[str, Any]]:
    data = session.json(COMMITTEES_API)
    committees: List[Dict[str, Any]] = []
    for c in data["committees"]:
        # Skip between-session "Interim" study committees.
        if c.get("type") == "Interim":
            continue

        chamber = "upper" if c.get("chamber") == "Senate" else "lower"

        chair = vice_chair = None
        names: List[str] = []
        for m in c.get("members", []):
            nm = _clean_committee_member_name(m["name"])
            if m.get("is_chair"):
                chair = nm
            if m.get("is_vice_chair"):
                vice_chair = nm
            if nm not in names:
                names.append(nm)

        committees.append(
            {
                "id": f"nd-{chamber}-{slugify(c.get('abbreviation') or c['name'])}",
                "name": c["name"],
                "chamber": chamber,
                "source_url": c.get("url") or COMMITTEES_API,
                "chair": chair,
                "vice_chair": vice_chair,
                "members": names,
            }
        )
    return committees


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def scrape() -> Dict[str, Any]:
    members = _scrape_members()

    leadership = _scrape_leadership()
    for m in members:
        if m["name"] in leadership:
            m["role"] = leadership[m["name"]]

    committees = _scrape_committees()
    for c in committees:
        for name in c["members"]:
            for m in members:
                if m["name"] == name and c["name"] not in m["committees"]:
                    m["committees"].append(c["name"])

    senate = [m for m in members if m["chamber"] == "upper"]
    house = [m for m in members if m["chamber"] == "lower"]

    return {
        "state": STATE_ABBR,
        "state_name": STATE_NAME,
        "last_scraped": utcnow_iso(),
        "session": SESSION,
        "chambers": {
            "upper": {
                "name": "Senate",
                "source_url": MEMBERS_API,
                "expected_count": SENATE_EXPECTED,
                "members": senate,
            },
            "lower": {
                "name": "House of Representatives",
                "source_url": MEMBERS_API,
                "expected_count": HOUSE_EXPECTED,
                "members": house,
            },
        },
        "committees": committees,
    }
