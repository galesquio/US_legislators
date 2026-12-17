"""Maryland (MD) legislature roster scraper.

Data sources (all official, on ``mgaleg.maryland.gov``):

* **Senate (47 members)** — HTML::

      https://mgaleg.maryland.gov/mgawebsite/Members/Index/senate

* **House of Delegates (141 members)** — HTML::

      https://mgaleg.maryland.gov/mgawebsite/Members/Index/house

* **Committees** — Maryland uses *separate* Senate and House standing
  committees (no joint committees). Committee names, chairs, and vice chairs
  are listed on the committee index pages; full membership lives on each
  committee's detail page::

      https://mgaleg.maryland.gov/mgawebsite/Committees/Index/senate
      https://mgaleg.maryland.gov/mgawebsite/Committees/Index/house
      https://mgaleg.maryland.gov/mgawebsite/Committees/Details?cmte=<code>

Scope notes:

* Only the **standing** committees are collected (6 Senate, 8 House). The
  "Select" (Senate county delegations), "Special" (House study groups), and
  "Delegation" (House county delegations) committees are administrative and
  are intentionally excluded.
* Member email/phone are not present on the index pages (only on individual
  member detail pages), so they are left empty here.
* Member names are stored in "First Last" order (the site lists "Last, First");
  suffixes like "Jr." are preserved.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, unquote, urljoin, urlparse

from bs4 import BeautifulSoup

from ..base import session, utcnow_iso

STATE_ABBR = "MD"
STATE_NAME = "Maryland"
BASE = "https://mgaleg.maryland.gov"

SENATE_URL = f"{BASE}/mgawebsite/Members/Index/senate"
HOUSE_URL = f"{BASE}/mgawebsite/Members/Index/house"
SENATE_COMMITTEES_URL = f"{BASE}/mgawebsite/Committees/Index/senate"
HOUSE_COMMITTEES_URL = f"{BASE}/mgawebsite/Committees/Index/house"

SESSION = "2027 Regular Session"
SENATE_EXPECTED = 47
HOUSE_EXPECTED = 141

_NAME_SUFFIXES = {"jr", "jr.", "sr", "sr.", "ii", "iii", "iv", "v"}


def last_first_to_first_last(name: str) -> str:
    """Convert "Smith, William C., Jr." to "William C. Smith Jr."."""
    parts = [p.strip() for p in name.split(",")]
    if len(parts) == 1:
        return name.strip()
    last = parts[0]
    rest = parts[1:]
    if rest and rest[-1].lower().rstrip(".") in _NAME_SUFFIXES:
        suffix = rest[-1]
        first = " ".join(p for p in rest[:-1] if p)
        return f"{first} {last} {suffix}".strip()
    return f"{' '.join(p for p in rest if p)} {last}".strip()


def normalize_party(raw: Optional[str]) -> str:
    value = (raw or "").strip().lower()
    mapping = {
        "d": "Democrat",
        "democrat": "Democrat",
        "democratic": "Democrat",
        "r": "Republican",
        "republican": "Republican",
        "i": "Independent",
        "independent": "Independent",
        "unaffiliated": "Independent",
    }
    return mapping.get(value, "Other")


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def profile_id(href: Optional[str]) -> Optional[str]:
    """Extract the member profile id from a ``Details/<id>`` URL."""
    m = re.search(r"Members/Details/([^/?#]+)", href or "")
    return unquote(m.group(1)) if m else None


# ---------------------------------------------------------------------------
# Members
# ---------------------------------------------------------------------------


def _parse_members(html: str, chamber: str) -> List[Dict[str, Any]]:
    soup = BeautifulSoup(html, "lxml")
    seen: Dict[str, Dict[str, Any]] = {}

    for grp in soup.select("div.member-index-group"):
        # The visible name link is the one without an <img> (each card has a
        # photo link plus a text link).
        name_link = next(
            (
                a
                for a in grp.find_all("a", href=re.compile(r"Members/Details/"))
                if a.find("img") is None and a.get_text(strip=True)
            ),
            None,
        )
        if name_link is None:
            continue

        raw_name = name_link.get_text(strip=True)
        name = last_first_to_first_last(raw_name)
        pid = profile_id(name_link["href"])

        # Leadership role (only present on leadership cards).
        role_span = grp.find("span", class_="bold-text")
        role = role_span.get_text(strip=True) if role_span else None

        parent_text = name_link.parent.get_text(" ", strip=True)
        district_match = re.search(r"District\s+(\S+)", parent_text)
        district = district_match.group(1) if district_match else ""
        party_match = re.search(
            r"\b(Democrat|Republican|Independent|Unaffiliated|Green|Libertarian)\b",
            parent_text,
        )
        party = normalize_party(party_match.group(1)) if party_match else "Other"

        member = {
            "id": f"md-{chamber}-district-{slugify(district) if district else 'at-large'}",
            "name": name,
            "party": party,
            "district": district,
            "chamber": chamber,
            "role": role or "Member",
            "email": None,
            "phone": None,
            "profile_url": urljoin(BASE, name_link["href"]),
            "committees": [],
            "_profile_id": pid,
        }

        # Leadership members also appear in the plain member list; keep the
        # leadership role when merging.
        if pid in seen:
            if member["role"] != "Member":
                seen[pid]["role"] = member["role"]
        else:
            seen[pid] = member

    return list(seen.values())


# ---------------------------------------------------------------------------
# Committees
# ---------------------------------------------------------------------------


def _parse_standing_committees(html: str, chamber: str) -> List[Dict[str, Any]]:
    soup = BeautifulSoup(html, "lxml")
    heading = soup.find("h3", string=lambda t: t and t.strip() == "Standing")
    if heading is None:
        return []
    table = heading.find_next("table")
    if table is None:
        return []

    committees: List[Dict[str, Any]] = []
    for tr in table.find_all("tr"):
        cells = tr.find_all("td")
        if len(cells) < 3:
            continue
        cmte_link = cells[0].find("a", href=re.compile(r"Committees/Details"))
        if cmte_link is None:
            continue
        name = cmte_link.get_text(strip=True)
        code = parse_qs(urlparse(cmte_link["href"]).query).get("cmte", [""])[0]

        chair_link = cells[1].find("a", href=re.compile(r"Members/Details"))
        vice_link = cells[2].find("a", href=re.compile(r"Members/Details"))
        chair = last_first_to_first_last(chair_link.get_text(strip=True)) if chair_link else None
        vice_chair = last_first_to_first_last(vice_link.get_text(strip=True)) if vice_link else None

        committees.append(
            {
                "id": f"md-{chamber}-{slugify(code)}",
                "name": name,
                "chamber": chamber,
                "source_url": urljoin(BASE, cmte_link["href"]),
                "chair": chair,
                "vice_chair": vice_chair,
                "members": [],
                "_code": code,
            }
        )
    return committees


def _fetch_membership_ids(committee_url: str) -> List[str]:
    """Return the deduplicated member profile ids for one committee."""
    soup = BeautifulSoup(session.text(committee_url), "lxml")
    div = soup.find(id="divMembership")
    if div is None:
        return []

    ids: List[str] = []
    for a in div.find_all("a", href=re.compile(r"Members/Details/")):
        pid = profile_id(a["href"])
        if pid and pid not in ids:
            ids.append(pid)
    return ids


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def scrape() -> Dict[str, Any]:
    senate = _parse_members(session.text(SENATE_URL), "upper")
    house = _parse_members(session.text(HOUSE_URL), "lower")
    members = senate + house
    member_by_id = {m["_profile_id"]: m for m in members if m.get("_profile_id")}

    committees = _parse_standing_committees(session.text(SENATE_COMMITTEES_URL), "upper")
    committees += _parse_standing_committees(session.text(HOUSE_COMMITTEES_URL), "lower")

    for committee in committees:
        member_ids = _fetch_membership_ids(committee["source_url"])
        committee["members"] = [
            member_by_id[i]["name"] for i in member_ids if i in member_by_id
        ]
        for i in member_ids:
            member = member_by_id.get(i)
            if member is not None:
                member["committees"].append(committee["name"])

    # Drop internal helper fields before serializing.
    for m in members:
        m.pop("_profile_id", None)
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
                "source_url": SENATE_URL,
                "expected_count": SENATE_EXPECTED,
                "members": senate,
            },
            "lower": {
                "name": "House of Delegates",
                "source_url": HOUSE_URL,
                "expected_count": HOUSE_EXPECTED,
                "members": house,
            },
        },
        "committees": committees,
    }
