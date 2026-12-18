"""South Carolina (SC) legislature roster scraper.

Data sources (all official, on ``www.scstatehouse.gov``):

* Senate members: ``member.php?chamber=S``
* House members: ``member.php?chamber=H``
* Committees (list + membership): ``committee.php?chamber={S,H}`` and each
  committee's own page under ``/CommitteeInfo/...``.

Each member is keyed by a stable ``code`` query param (e.g.
``member.php?code=0002272727``), which is used to match committee membership.

Scope notes:

* Only the standing committees are collected (15 Senate + 13 House).
* South Carolina committees list a "Chairman" but no separate vice chair.
* Leadership (President, Speaker, etc.) is on a separate "Officers" page and
  is not captured here; roles are left as "Member".
* Email is not published on the member list (phone and office address are).
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from ..base import session, utcnow_iso

STATE_ABBR = "SC"
STATE_NAME = "South Carolina"
BASE = "https://www.scstatehouse.gov"

SENATE_URL = f"{BASE}/member.php?chamber=S"
HOUSE_URL = f"{BASE}/member.php?chamber=H"
SENATE_COMMITTEES_URL = f"{BASE}/committee.php?chamber=S"
HOUSE_COMMITTEES_URL = f"{BASE}/committee.php?chamber=H"

SESSION = "127th General Assembly (2027 Regular Session)"
SENATE_EXPECTED = 46
HOUSE_EXPECTED = 124

_PARTY_MAP = {"R": "Republican", "D": "Democrat", "I": "Independent", "L": "Other"}


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def _member_code(href: Optional[str]) -> Optional[str]:
    m = re.search(r"code=(\d+)", href or "")
    if not m:
        return None
    # Normalize: the member list pads codes to 10 digits but committee pages
    # do not, so compare on the unpadded integer value.
    return str(int(m.group(1)))


# ---------------------------------------------------------------------------
# Members
# ---------------------------------------------------------------------------


def _parse_members(html: str, chamber: str) -> List[Dict[str, Any]]:
    soup = BeautifulSoup(html, "lxml")
    members: List[Dict[str, Any]] = []

    for div in soup.select("div.member"):
        district = ""
        district_a = div.select_one("div.district a")
        if district_a is not None:
            m = re.search(r"District\s+(\d+)", district_a.get_text(strip=True))
            district = m.group(1) if m else ""

        name_a = div.select_one("a.membername")
        if name_a is None:
            continue
        name = re.sub(r"^(Senator|Representative)\s+", "", name_a.get_text(strip=True)).strip()

        party = "Other"
        info = div.select_one("div.info")
        if info is not None:
            pm = re.search(r"\(([RDIL])\)", info.get_text(" ", strip=True))
            if pm:
                party = _PARTY_MAP.get(pm.group(1), "Other")

        phone_div = div.select_one("#phone")
        phone = phone_div.get_text(strip=True) if phone_div is not None else None

        code = _member_code(name_a.get("href"))

        members.append(
            {
                "id": f"sc-{chamber}-district-{slugify(district) if district else 'at-large'}",
                "name": name,
                "party": party,
                "district": district,
                "chamber": chamber,
                "role": "Member",
                "email": None,
                "phone": phone,
                "profile_url": urljoin(BASE, name_a["href"]),
                "committees": [],
                "_code": code,
            }
        )
    return members


# ---------------------------------------------------------------------------
# Committees
# ---------------------------------------------------------------------------


def _committee_list(html: str) -> List[Dict[str, str]]:
    soup = BeautifulSoup(html, "lxml")
    committees: List[Dict[str, str]] = []
    for a in soup.find_all("a", href=lambda h: h and "/CommitteeInfo/" in h):
        name = a.get_text(strip=True)
        if not name:
            continue
        url = urljoin(BASE, a["href"])
        if not any(c["url"] == url for c in committees):
            committees.append({"name": name, "url": url})
    return committees


def _parse_committee_membership(html: str) -> Tuple[Optional[str], Optional[str], List[str]]:
    """Return (chair_code, vice_chair_code, member_codes) for a committee page.

    Handles both the Senate layout (``div[id^="comm_"]`` with simple links) and
    the House layout (``a.memberrowcontent`` with ``Chairman`` / ``1st V.C.`` /
    ``2nd V.C.`` title markers).
    """
    soup = BeautifulSoup(html, "lxml")

    chair_code: Optional[str] = None
    vice_code: Optional[str] = None
    codes: List[str] = []

    for a in soup.find_all("a", href=lambda h: h and "member.php?code=" in h):
        code = _member_code(a["href"])
        if code is None:
            continue
        text = a.get_text(" ", strip=True)
        if "Chairman" in text and chair_code is None:
            chair_code = code
        elif "V.C." in text and vice_code is None:
            vice_code = code
        if code not in codes:
            codes.append(code)

    return chair_code, vice_code, codes


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def scrape() -> Dict[str, Any]:
    senate = _parse_members(session.text(SENATE_URL), "upper")
    house = _parse_members(session.text(HOUSE_URL), "lower")
    members = senate + house
    member_by_code = {m["_code"]: m for m in members if m.get("_code")}

    committees: List[Dict[str, Any]] = []
    for chamber, list_url in (("upper", SENATE_COMMITTEES_URL), ("lower", HOUSE_COMMITTEES_URL)):
        for raw in _committee_list(session.text(list_url)):
            chair_code, vice_code, member_codes = _parse_committee_membership(session.text(raw["url"]))
            chair = member_by_code[chair_code]["name"] if chair_code and chair_code in member_by_code else None
            vice_chair = member_by_code[vice_code]["name"] if vice_code and vice_code in member_by_code else None
            names = [member_by_code[c]["name"] for c in member_codes if c in member_by_code]
            committees.append(
                {
                    "id": f"sc-{chamber}-{slugify(raw['name'])}",
                    "name": raw["name"],
                    "chamber": chamber,
                    "source_url": raw["url"],
                    "chair": chair,
                    "vice_chair": vice_chair,
                    "members": names,
                }
            )

    for c in committees:
        for name in c["members"]:
            for m in members:
                if m["name"] == name and c["name"] not in m["committees"]:
                    m["committees"].append(c["name"])

    for m in members:
        m.pop("_code", None)

    return {
        "state": STATE_ABBR,
        "state_name": STATE_NAME,
        "last_scraped": utcnow_iso(),
        "session": SESSION,
        "chambers": {
            "upper": {
                "name": "Senate",
                "source_url": SENATE_URL,
                "expected_count": SENATE_EXPECTED,
                "members": senate,
            },
            "lower": {
                "name": "House of Representatives",
                "source_url": HOUSE_URL,
                "expected_count": HOUSE_EXPECTED,
                "members": house,
            },
        },
        "committees": committees,
    }
