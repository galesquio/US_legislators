"""Oklahoma (OK) legislature roster scraper.

Oklahoma's data lives on two separate official ``.gov`` domains:

* **House of Representatives (101 members)** — ``www.okhouse.gov``, a Next.js
  site. The data is embedded as JSON in the page's ``__NEXT_DATA__`` script
  tag (no JavaScript execution needed — a plain HTTP request suffices).

* **Senate (48 members)** — ``oksenate.gov``, a Drupal site protected by
  **Sucuri CloudProxy**, which challenges plain HTTP clients. The Senate pages
  are fetched with a headless browser (Playwright), which executes the Sucuri
  challenge automatically.

Data sources:

* House members: ``www.okhouse.gov/representatives`` (``__NEXT_DATA__``)
* House committees: ``www.okhouse.gov/committees`` (``__NEXT_DATA__``)
* Senate members: ``oksenate.gov/senators`` (Playwright + HTML)
* Senate committees: ``oksenate.gov/committees-list`` + per-committee pages
  (Playwright + HTML)

Scope notes:

* Only non-subcommittee committees are collected (Oklahoma has many
  subcommittees nested under the standing committees).
* Member email/phone are not present on the list pages and are left empty.
* Senate leadership roles are not published on the senators list page; they
  are left as "Member" (the House does publish leadership roles).
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from ..base import session, utcnow_iso, fetch_with_browser

STATE_ABBR = "OK"
STATE_NAME = "Oklahoma"
HOUSE_BASE = "https://www.okhouse.gov"
SENATE_BASE = "https://oksenate.gov"

HOUSE_MEMBERS_URL = f"{HOUSE_BASE}/representatives"
HOUSE_COMMITTEES_URL = f"{HOUSE_BASE}/committees"
SENATE_MEMBERS_URL = f"{SENATE_BASE}/senators"
SENATE_COMMITTEES_URL = f"{SENATE_BASE}/committees-list"

SESSION = "2027 Regular Session"
SENATE_EXPECTED = 48
HOUSE_EXPECTED = 101


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def normalize_party(raw: Optional[str]) -> str:
    value = (raw or "").strip().lower()
    mapping = {
        "republican": "Republican",
        "democrat": "Democrat",
        "independent": "Independent",
        "r": "Republican",
        "d": "Democrat",
    }
    return mapping.get(value, "Other")


def _next_data(html: str) -> Optional[Dict[str, Any]]:
    """Extract the Next.js ``__NEXT_DATA__`` JSON from a page."""
    m = re.search(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', html, re.S)
    return json.loads(m.group(1)) if m else None


# ---------------------------------------------------------------------------
# House (plain HTTP + __NEXT_DATA__)
# ---------------------------------------------------------------------------


def _house_page_props(path: str) -> Dict[str, Any]:
    data = _next_data(session.text(f"{HOUSE_BASE}{path}"))
    return data["props"]["pageProps"]


def _parse_house_members() -> List[Dict[str, Any]]:
    pp = _house_page_props("/representatives")
    members: List[Dict[str, Any]] = []
    for m in pp["members"]["legislatureMembers"]:
        a = m["attributes"]
        name = " ".join(x for x in (a.get("firstName"), a.get("lastName")) if x)
        if a.get("suffix"):
            name += f" {a['suffix']}"

        party = normalize_party(
            a.get("party", {}).get("data", {}).get("attributes", {}).get("name")
        )
        district = str(a.get("district", {}).get("data", {}).get("attributes", {}).get("number", "") or "")

        leadership = a.get("leaderships", {}).get("data", []) or []
        role = "Member"
        if leadership:
            role = leadership[0]["attributes"]["labelRole"]["data"]["attributes"]["name"]
        elif "Elect" in (a.get("title") or ""):
            role = "Member-Elect"

        slug = a.get("slug", "")
        members.append(
            {
                "id": f"ok-lower-district-{slugify(district) if district else 'at-large'}",
                "name": name,
                "party": party,
                "district": district,
                "chamber": "lower",
                "role": role,
                "email": None,
                "phone": None,
                "profile_url": f"{HOUSE_BASE}/representatives/{slug}",
                "committees": [],
                "_id": str(m["id"]),
            }
        )
    return members


def _parse_house_committees(member_by_id: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    pp = _house_page_props("/committees")
    committees: List[Dict[str, Any]] = []

    for c in pp["committeeList"]:
        a = c["attributes"]

        name = a["name"]
        # Include subcommittees, but note the parent committee in the name so
        # they are clearly grouped.
        parent = a.get("parentCommittee", {}).get("data")
        if parent:
            parent_name = parent.get("attributes", {}).get("name", "")
            if parent_name and parent_name not in name:
                name = f"{parent_name} — {name}"

        label = a.get("labelCommittee", {}).get("data", {}).get("attributes", {}).get("name", "")
        chamber = "joint" if label in ("Joint Committee", "Conference Committee", "Task Force") else "lower"

        member_ids = [m["id"] for m in a.get("members", {}).get("data", [])]
        names = [member_by_id[i]["name"] for i in member_ids if i in member_by_id]

        leadership = a.get("leadership", []) or []
        chair = vice_chair = None
        if leadership:
            md = leadership[0].get("member", {}).get("data")
            if md and md["id"] in member_by_id:
                chair = member_by_id[md["id"]]["name"]
        if len(leadership) > 1:
            md = leadership[1].get("member", {}).get("data")
            if md and md["id"] in member_by_id:
                vice_chair = member_by_id[md["id"]]["name"]

        committees.append(
            {
                "id": f"ok-{chamber}-{slugify(a.get('slug', name))}",
                "name": name,
                "chamber": chamber,
                "source_url": HOUSE_COMMITTEES_URL,
                "chair": chair,
                "vice_chair": vice_chair,
                "members": names,
            }
        )
    return committees


# ---------------------------------------------------------------------------
# Senate (Playwright)
# ---------------------------------------------------------------------------


def _parse_senate_members(html: str) -> List[Dict[str, Any]]:
    soup = BeautifulSoup(html, "lxml")
    members: List[Dict[str, Any]] = []

    for item in soup.select("div.sSen__item"):
        link = item.select_one("a.sSen__sLink")
        if link is None:
            continue
        href = link.get("href", "")

        name_span = item.select_one("span.sSen__sName")
        name = name_span.get_text(" ", strip=True) if name_span else link.get_text(" ", strip=True)

        district = ""
        dis = item.select_one("span.sSen__sDis")
        if dis is not None:
            m = re.search(r"District\s+(\d+)", dis.get_text(strip=True))
            district = m.group(1) if m else ""

        party = "Other"
        mask = item.select_one("span.sSen__sMaskText")
        if mask is not None:
            party = normalize_party(mask.get_text(strip=True))

        members.append(
            {
                "id": f"ok-upper-district-{slugify(district) if district else 'at-large'}",
                "name": name,
                "party": party,
                "district": district,
                "chamber": "upper",
                "role": "Member",
                "email": None,
                "phone": None,
                "profile_url": urljoin(SENATE_BASE, href),
                "committees": [],
            }
        )
    return members


def _senator_name(a: Any) -> str:
    """Extract a senator's name from a committee-page link (two formats)."""
    name_span = a.select_one(".senators__name")
    if name_span is not None:
        return name_span.get_text(" ", strip=True)
    text = a.get_text(" ", strip=True)
    m = re.search(r"District\s+\d+\s+(.*)$", text)
    return m.group(1).strip() if m else text.strip()


def _parse_senate_committee(html: str) -> Tuple[Optional[str], Optional[str], List[str]]:
    """Return (chair, vice_chair, members) from a Senate committee page."""
    soup = BeautifulSoup(html, "lxml")

    chair = vice_chair = None
    for item in soup.select("span.senators__item"):
        name_span = item.select_one(".senators__name")
        pos = item.select_one(".senators__position")
        if name_span is None or pos is None:
            continue
        nm = name_span.get_text(" ", strip=True)
        pos_text = pos.get_text(strip=True)
        if "Vice" in pos_text:
            vice_chair = nm
        elif "Chair" in pos_text:
            chair = nm

    names: List[str] = []
    for a in soup.find_all("a", href=re.compile(r"/senators/")):
        nm = _senator_name(a)
        if nm and nm not in names:
            names.append(nm)

    return chair, vice_chair, names


def _parse_senate_committees() -> List[Dict[str, Any]]:
    # Fetch the committee list page, then each committee detail page, reusing
    # one browser context so the Sucuri cookie carries across requests.
    list_html = fetch_with_browser([SENATE_COMMITTEES_URL])[0]
    soup = BeautifulSoup(list_html, "lxml")

    raw: List[Dict[str, str]] = []
    seen: set = set()
    for a in soup.find_all("a", href=re.compile(r"/committees/[\w-]+")):
        href = a["href"]
        slug = href.rstrip("/").split("/")[-1]
        if slug in seen:
            continue
        seen.add(slug)
        name = re.sub(r"\s*view now\s*$", "", a.get_text(" ", strip=True), flags=re.IGNORECASE).strip()
        if not name:
            continue
        raw.append({"name": name, "slug": slug, "url": urljoin(SENATE_BASE, href)})

    detail_htmls = fetch_with_browser([c["url"] for c in raw])

    committees: List[Dict[str, Any]] = []
    for c, html in zip(raw, detail_htmls):
        chair, vice_chair, members = _parse_senate_committee(html)
        committees.append(
            {
                "id": f"ok-upper-{slugify(c['slug'])}",
                "name": c["name"],
                "chamber": "upper",
                "source_url": c["url"],
                "chair": chair,
                "vice_chair": vice_chair,
                "members": members,
            }
        )
    return committees


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def scrape() -> Dict[str, Any]:
    house = _parse_house_members()
    member_by_id = {m["_id"]: m for m in house if m.get("_id")}

    house_committees = _parse_house_committees(member_by_id)

    # Senate (Playwright for Sucuri-protected site).
    senate_html = fetch_with_browser([SENATE_MEMBERS_URL])[0]
    senate = _parse_senate_members(senate_html)

    senate_committees = _parse_senate_committees()

    # Attach committee names to members (House + Senate).
    for c in house_committees + senate_committees:
        for name in c["members"]:
            for m in house + senate:
                if m["name"] == name and c["name"] not in m["committees"]:
                    m["committees"].append(c["name"])

    for m in house:
        m.pop("_id", None)

    return {
        "state": STATE_ABBR,
        "state_name": STATE_NAME,
        "last_scraped": utcnow_iso(),
        "session": SESSION,
        "chambers": {
            "upper": {
                "name": "Senate",
                "source_url": SENATE_MEMBERS_URL,
                "expected_count": SENATE_EXPECTED,
                "members": senate,
            },
            "lower": {
                "name": "House of Representatives",
                "source_url": HOUSE_MEMBERS_URL,
                "expected_count": HOUSE_EXPECTED,
                "members": house,
            },
        },
        "committees": house_committees + senate_committees,
    }
