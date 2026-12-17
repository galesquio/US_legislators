"""Maine (ME) legislature roster scraper.

Data sources (all official, on ``legislature.maine.gov``):

* **House (151 members)** — machine-readable CSV export::

      https://legislature.maine.gov/house/Home/ExportActiveMembers?format=csv

  Columns: Name, Party, District, County, Seat, Email, Phone, Residence, City,
  Zip, Position, Committees. The ``Committees`` column is pipe-delimited and
  carries role markers like ``(Chair)`` / ``(Ranking)``.

* **Senate (35 members)** — HTML district listing::

      https://legislature.maine.gov/senate/district-listing/9526

  Each line is ``District N - [Senator Name](/DistrictN) (Party-County)``.

* **Committees (19 joint standing committees)** — HTML::

      https://legislature.maine.gov/house/Committees/CommitteeMembersJoint?Legislature=133

  Member cards carry role badges ("Senator", "Chair", "Ranking"), party, and
  a profile link. Maine uses joint standing committees with a Senate chair and
  a House chair; we store the Senate chair in ``chair`` and the House chair in
  ``vice_chair``.

Known data notes:

* House ``profile_url`` values come from the House member directory listing
  page (the CSV export does not include them).
* Senate email/phone are not present on the district listing; they are
  published separately as an ``.xlsx`` email list and are left empty here.
* Tribal (non-voting) House representatives have no numeric district; their
  party is recorded as "Other" and their ``district`` is the tribe's name.
"""

from __future__ import annotations

import csv
import io
import re
from typing import Any, Dict, List, Optional
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from ..base import session, utcnow_iso

STATE_ABBR = "ME"
STATE_NAME = "Maine"
BASE = "https://legislature.maine.gov"

SENATE_URL = f"{BASE}/senate/district-listing/9526"
HOUSE_CSV_URL = f"{BASE}/house/Home/ExportActiveMembers?format=csv"
HOUSE_LIST_URL = f"{BASE}/house/MemberProfiles/List?sort=district"
COMMITTEES_URL = f"{BASE}/house/Committees/CommitteeMembersJoint?Legislature=133"

SESSION = "133rd Legislature (First Regular Session)"
SENATE_EXPECTED = 35
HOUSE_EXPECTED = 151


# ---------------------------------------------------------------------------
# Name / party helpers
# ---------------------------------------------------------------------------


def normalize_party(raw: str) -> str:
    """Map a party label to one of the schema's four allowed values."""
    value = (raw or "").strip()
    mapping = {
        "d": "Democrat",
        "democrat": "Democrat",
        "democratic": "Democrat",
        "r": "Republican",
        "republican": "Republican",
        "i": "Independent",
        "independent": "Independent",
        "t": "Other",  # Tribal representative (non-voting)
        "tribal": "Other",
    }
    return mapping.get(value.lower(), "Other" if value else "Other")


def last_first_to_first_last(name: str) -> str:
    """Convert "Last, First Middle" to "First Middle Last"."""
    name = name.strip()
    if ", " in name:
        last, first = name.split(", ", 1)
        return f"{first} {last}".strip()
    return name


def slugify(text: str) -> str:
    """Lowercase, strip punctuation, join on hyphens."""
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug


# ---------------------------------------------------------------------------
# House
# ---------------------------------------------------------------------------


def _fetch_house_directory() -> Dict[str, Dict[str, str]]:
    """Build ``district -> {"profile_url", "role"}`` from the House listing.

    The CSV export omits profile URLs and under-reports leadership roles, so we
    supplement it with the directory listing page.
    """
    html = session.text(HOUSE_LIST_URL)
    soup = BeautifulSoup(html, "lxml")

    directory: Dict[str, Dict[str, str]] = {}
    for tr in soup.select("table tr"):
        cells = tr.find_all("td")
        if len(cells) < 4:
            continue
        link = tr.find("a", href=re.compile(r"MemberProfiles/Details/"))
        if link is None:
            continue
        href = urljoin(BASE, link["href"])

        # Role label sits in a <small> inside the name cell, e.g. "Majority
        # Leader", "State Representative", "Ex Officio".
        role = "Member"
        small = tr.find("small")
        if small is not None:
            label = small.get_text(strip=True)
            role = "Member" if label in ("State Representative", "Tribal Representative") else label

        # Cells: Photo | Name | Party | District | Residence | Email | Committees | Seat
        district = cells[3].get_text(strip=True)
        if district:
            directory[district] = {"profile_url": href, "role": role}
    return directory


def _parse_house_csv(csv_text: str, directory: Dict[str, Dict[str, str]]) -> List[Dict[str, Any]]:
    reader = csv.DictReader(io.StringIO(csv_text))
    members: List[Dict[str, Any]] = []

    for row in reader:
        name = (row.get("Name") or "").strip()
        if not name:
            continue
        party = normalize_party(row.get("Party"))
        district = (row.get("District") or "").strip()
        entry = directory.get(district, {})
        # Prefer the richer role from the directory; fall back to CSV position.
        role = entry.get("role") or (row.get("Position") or "").strip() or "Member"

        committees: List[str] = []
        raw_committees = (row.get("Committees") or "").strip()
        if raw_committees:
            for part in raw_committees.split("|"):
                # Strip role markers like "(Chair) " / "(Ranking) ".
                cleaned = re.sub(r"^\s*\((Chair|Ranking|Vice Chair)\)\s*", "", part).strip()
                if cleaned:
                    committees.append(cleaned)

        email = (row.get("Email") or "").strip() or None
        phone = (row.get("Phone") or "").strip() or None

        # District key for stable ids; tribal reps have no numeric district.
        district_id = district if district.isdigit() else slugify(district or "at-large")

        members.append(
            {
                "id": f"me-lower-district-{district_id}",
                "name": name,
                "party": party,
                "district": district,
                "chamber": "lower",
                "role": role,
                "email": email,
                "phone": phone,
                "profile_url": entry.get("profile_url"),
                "committees": committees,
            }
        )

    return members


# ---------------------------------------------------------------------------
# Senate
# ---------------------------------------------------------------------------


def _parse_senate(html: str) -> List[Dict[str, Any]]:
    soup = BeautifulSoup(html, "lxml")
    members: List[Dict[str, Any]] = []

    for p in soup.find_all("p"):
        text = p.get_text(" ", strip=True)
        m = re.match(r"District\s+(\d+)\b", text)
        if not m:
            continue
        district = m.group(1)

        link = p.find("a", href=re.compile(r"/District\d+", re.IGNORECASE))
        if link is not None:
            name = re.sub(r"^Senator\s+", "", link.get_text(" ", strip=True)).strip()
            profile_url = urljoin(BASE, link["href"])
        else:
            name = "Vacant"
            profile_url = None

        # Party is the leading letter of the trailing "(Party-County)" text.
        party_match = re.search(r"\(([A-Z])-", text)
        if name.lower().startswith("vacant"):
            party = "Other"
        else:
            party = normalize_party(party_match.group(1)) if party_match else "Other"

        members.append(
            {
                "id": f"me-upper-district-{district}",
                "name": name,
                "party": party,
                "district": district,
                "chamber": "upper",
                "role": "Vacant" if name.lower().startswith("vacant") else "Member",
                "email": None,
                "phone": None,
                "profile_url": profile_url,
                "committees": [],
            }
        )

    return members


# ---------------------------------------------------------------------------
# Committees
# ---------------------------------------------------------------------------


def _parse_committees(html: str) -> List[Dict[str, Any]]:
    soup = BeautifulSoup(html, "lxml")
    committees: List[Dict[str, Any]] = []

    for card in soup.select('div.card[id^="committee-"]'):
        h3 = card.select_one("h3")
        if h3 is None:
            continue
        name = h3.get_text(strip=True)

        member_names: List[str] = []
        chair: Optional[str] = None
        vice_chair: Optional[str] = None
        senate_districts: List[int] = []

        for cell in card.select("div.col-12.col-md-6.col-lg-4"):
            h6 = cell.select_one("h6")
            if h6 is None:
                continue
            member_name = last_first_to_first_last(h6.get_text(strip=True))
            member_names.append(member_name)

            badges = [b.get_text(strip=True) for b in cell.select("span.badge")]
            is_senator = "Senator" in badges
            is_chair = "Chair" in badges

            link = cell.select_one("a[href]")
            href = link.get("href") if link else ""

            if is_chair and is_senator:
                chair = member_name
            elif is_chair and not is_senator:
                vice_chair = member_name

            if is_senator:
                m = re.search(r"/district(\d+)", href, re.IGNORECASE)
                if m:
                    senate_districts.append(int(m.group(1)))

        committees.append(
            {
                "id": f"me-joint-{slugify(name)}",
                "name": name,
                "chamber": "joint",
                "source_url": COMMITTEES_URL,
                "chair": chair,
                "vice_chair": vice_chair,
                "members": member_names,
                # Internal helper, removed before serialization.
                "_senate_districts": senate_districts,
            }
        )

    return committees


def _attach_senate_committees(
    senate: List[Dict[str, Any]], committees: List[Dict[str, Any]]
) -> None:
    """Populate each senator's ``committees`` list using district matching."""
    district_to_committees: Dict[str, List[str]] = {}
    for c in committees:
        for district in c.get("_senate_districts", []):
            district_to_committees.setdefault(str(district), []).append(c["name"])

    for senator in senate:
        senator["committees"] = district_to_committees.get(senator["district"], [])

    # Drop the internal helper field before serializing.
    for c in committees:
        c.pop("_senate_districts", None)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def scrape() -> Dict[str, Any]:
    directory = _fetch_house_directory()
    house = _parse_house_csv(session.text(HOUSE_CSV_URL), directory)

    senate = _parse_senate(session.text(SENATE_URL))

    committees = _parse_committees(session.text(COMMITTEES_URL))
    _attach_senate_committees(senate, committees)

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
                "source_url": HOUSE_CSV_URL,
                "expected_count": HOUSE_EXPECTED,
                "members": house,
            },
        },
        "committees": committees,
    }
