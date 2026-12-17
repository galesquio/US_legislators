"""Arkansas (AR) legislature roster scraper.

Data sources (all official, on ``www.arkleg.state.ar.us``):

* **All legislators** — one HTML list (Senate + House together)::

      https://www.arkleg.state.ar.us/Legislators/List

  Each row has title (Representative/Senator, with "-Elect" during the
  post-election transition), name, chamber, district, seniority, and email.

* **Party** is only published on each member's detail page (as "(R)" / "(D)"
  in the page title), so we fetch one detail page per member.

* **Committees** — Arkansas has Senate, House, and Joint committees::

      https://www.arkleg.state.ar.us/Committees/List?type=Senate
      https://www.arkleg.state.ar.us/Committees/List?type=House
      https://www.arkleg.state.ar.us/Committees/List?type=Joint

  Only the top-level (standing) committees are collected; subcommittees are
  nested under each committee and are excluded.

Transition notes (96th General Assembly, 2027 session convenes Jan 11, 2027):

* The roster includes members-elect ("Representative-Elect" / "Senator-Elect")
  alongside seated members; both are captured.
* Members moving House -> Senate appear in both chambers; they are kept in the
  Senate and dropped from the House.
* Members marked "(Resigned)" are excluded.
* A few members-elect have "District 0" (post-redistricting, not yet assigned);
  the district is recorded as-is.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, unquote, urljoin, urlparse

from bs4 import BeautifulSoup

from ..base import session, utcnow_iso

STATE_ABBR = "AR"
STATE_NAME = "Arkansas"
BASE = "https://www.arkleg.state.ar.us"

LIST_URL = f"{BASE}/Legislators/List"
SENATE_COMMITTEES_URL = f"{BASE}/Committees/List?type=Senate"
HOUSE_COMMITTEES_URL = f"{BASE}/Committees/List?type=House"
JOINT_COMMITTEES_URL = f"{BASE}/Committees/List?type=Joint"

SESSION = "96th General Assembly (2027 Regular Session)"
SENATE_EXPECTED = 35
HOUSE_EXPECTED = 100

_PARTY_MAP = {"R": "Republican", "D": "Democrat", "I": "Independent", "L": "Other"}


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def member_id(href: Optional[str]) -> Optional[str]:
    """Extract the ``member`` query param from a ``Legislators/Detail`` URL."""
    m = re.search(r"member=([^&]+)", href or "")
    return unquote(m.group(1)) if m else None


# ---------------------------------------------------------------------------
# Members
# ---------------------------------------------------------------------------


def _field(row: Any, label: str) -> str:
    """Read a labelled field (Chamber/District/Seniority) from a member row."""
    span = row.find("span", class_="screenreader", string=lambda t: t and label in t)
    if span is None:
        return ""
    parent_text = span.parent.get_text(strip=True)
    return parent_text.replace(span.get_text(strip=True), "").replace(":", "").strip()


def _parse_members(html: str) -> List[Dict[str, Any]]:
    soup = BeautifulSoup(html, "lxml")
    members: List[Dict[str, Any]] = []

    for row in soup.select("div.row.tableRow, div.row.tableRowAlt"):
        name_link = row.find("a", href=lambda h: h and "Legislators/Detail" in h)
        if name_link is None:
            continue
        name = name_link.get_text(" ", strip=True)

        chamber_field = _field(row, "Chamber")
        district = _field(row, "District")

        # The first grid cell holds the title ("Representative",
        # "Senator", or the "-Elect" variants) plus an optional "(Resigned)".
        first_cell = row.find("div", role="gridcell")
        title = first_cell.get_text(" ", strip=True) if first_cell else ""
        if "(Resigned)" in title:
            continue
        role = "Member-Elect" if "Elect" in title else "Member"

        email = None
        email_link = row.find("a", href=lambda h: h and h.startswith("mailto:"))
        if email_link is not None:
            email = email_link["href"][len("mailto:"):].strip() or None

        chamber = "upper" if "Senate" in chamber_field else "lower"
        mid = member_id(name_link["href"])

        members.append(
            {
                "id": f"ar-{chamber}-district-{slugify(district) if district else 'at-large'}",
                "name": name,
                "party": "Other",  # filled in from the detail page
                "district": district,
                "chamber": chamber,
                "role": role,
                "email": email,
                "phone": None,
                "profile_url": urljoin(BASE, name_link["href"]),
                "committees": [],
                "_member_id": mid,
                "_party": None,
            }
        )

    return members


def _dedup_members(members: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Drop House entries for people who are also listed in the Senate
    (members moving House -> Senate during the transition)."""
    senate_names = {m["name"] for m in members if m["chamber"] == "upper"}
    return [m for m in members if not (m["chamber"] == "lower" and m["name"] in senate_names)]


def _fetch_party(profile_url: str) -> Optional[str]:
    """Return the party letter from a member detail page title, e.g. "R"."""
    soup = BeautifulSoup(session.text(profile_url), "lxml")
    title = soup.title.get_text() if soup.title else ""
    m = re.search(r"\(([RDIL])\)", title)
    return m.group(1) if m else None


# ---------------------------------------------------------------------------
# Committees
# ---------------------------------------------------------------------------


def _clean_committee_name(name: str) -> str:
    name = re.sub(r"\s*-\s*(SENATE|HOUSE|JOINT)\s*$", "", name, flags=re.IGNORECASE).strip()
    return name.title()


def _parse_committee_list(html: str, chamber: str) -> List[Dict[str, Any]]:
    soup = BeautifulSoup(html, "lxml")
    committees: List[Dict[str, Any]] = []

    for a in soup.select('div.committeeLinks p > a[href*="Committees/Detail"]'):
        raw_name = a.get_text(strip=True)
        if "COMMITTEE OF THE WHOLE" in raw_name.upper():
            continue
        code = parse_qs(urlparse(a["href"]).query).get("code", [""])[0]
        committees.append(
            {
                "id": f"ar-{chamber}-{slugify(code)}",
                "name": _clean_committee_name(raw_name),
                "chamber": chamber,
                "source_url": urljoin(BASE, a["href"]),
                "chair": None,
                "vice_chair": None,
                "members": [],
                "_code": code,
            }
        )

    return committees


def _fetch_membership(committee_url: str) -> List[str]:
    """Return the member ids on a committee's roster, in order (chair first)."""
    soup = BeautifulSoup(session.text(committee_url), "lxml")
    grid = soup.find("div", id="tableDataWrapper")
    if grid is None:
        return []
    ids: List[str] = []
    for row in grid.select("div.row.tableRow, div.row.tableRowAlt"):
        link = row.find("a", href=lambda h: h and "Legislators/Detail" in h)
        if link is None:
            continue
        mid = member_id(link["href"])
        if mid and mid not in ids:
            ids.append(mid)
    return ids


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def scrape() -> Dict[str, Any]:
    members = _dedup_members(_parse_members(session.text(LIST_URL)))

    member_by_id = {m["_member_id"]: m for m in members if m.get("_member_id")}

    # Fetch party from each member's detail page.
    for m in members:
        party_letter = _fetch_party(m["profile_url"])
        m["party"] = _PARTY_MAP.get(party_letter or "", "Other")

    # Committees: Senate + House + Joint standing committees.
    committees = _parse_committee_list(session.text(SENATE_COMMITTEES_URL), "upper")
    committees += _parse_committee_list(session.text(HOUSE_COMMITTEES_URL), "lower")
    committees += _parse_committee_list(session.text(JOINT_COMMITTEES_URL), "joint")

    for c in committees:
        member_ids = _fetch_membership(c["source_url"])
        names: List[str] = []
        chair: Optional[str] = None
        vice_chair: Optional[str] = None
        for i, mid in enumerate(member_ids):
            m = member_by_id.get(mid)
            if m is None:
                continue
            names.append(m["name"])
            if i == 0:
                chair = m["name"]
            elif i == 1:
                vice_chair = m["name"]
            m["committees"].append(c["name"])
        c["members"] = names
        c["chair"] = chair
        c["vice_chair"] = vice_chair

    # Split back into upper/lower and drop internal helper fields.
    senate = [m for m in members if m["chamber"] == "upper"]
    house = [m for m in members if m["chamber"] == "lower"]
    for m in members:
        m.pop("_member_id", None)
        m.pop("_party", None)
    for c in committees:
        c.pop("_code", None)

    return {
        "state": STATE_ABBR,
        "state_name": STATE_NAME,
        "last_scraped": utcnow_iso(),
        "session": SESSION,
        "chambers": {
            "upper": {
                "name": "Senate",
                "source_url": LIST_URL,
                "expected_count": SENATE_EXPECTED,
                "members": senate,
            },
            "lower": {
                "name": "House of Representatives",
                "source_url": LIST_URL,
                "expected_count": HOUSE_EXPECTED,
                "members": house,
            },
        },
        "committees": committees,
    }
