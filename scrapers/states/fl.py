"""Florida (FL) legislature roster scraper.

Florida's data lives on two official sites:

* **Senate (40)** — ``flsenate.gov`` (clean HTML tables).
* **House (120)** — ``flhouse.gov`` (a JS SPA; rendered via Playwright).

The 2026 midterm elected the 2026-2028 legislature, which is already seated on
both sites (the House shows "2026 - 2028 (Speaker Garrison)").

Data sources:

* Senate members: ``flsenate.gov/Senators/`` (HTML table)
* House members: ``flhouse.gov/representatives`` (Playwright)
* Senate committees: ``flsenate.gov/Committees/`` + per-committee pages
* House committees: ``flhouse.gov`` committees pages (Playwright)
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from ..base import session, utcnow_iso, fetch_with_browser

STATE_ABBR = "FL"
STATE_NAME = "Florida"
SENATE_BASE = "https://www.flsenate.gov"
HOUSE_BASE = "https://www.flhouse.gov"

SENATE_MEMBERS_URL = f"{SENATE_BASE}/Senators/"
HOUSE_MEMBERS_URL = f"{HOUSE_BASE}/representatives"
SENATE_COMMITTEES_URL = f"{SENATE_BASE}/Committees/"

SESSION = "2026-2028 Term (2027 Regular Session)"
SENATE_EXPECTED = 40
HOUSE_EXPECTED = 120


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def normalize_party(raw: Optional[str]) -> str:
    value = (raw or "").strip().lower()
    return {
        "republican": "Republican",
        "democrat": "Democrat",
        "democratic": "Democrat",
        "independent": "Independent",
    }.get(value, "Other")


def last_first_to_first_last(name: str) -> str:
    parts = [p.strip() for p in name.split(",")]
    if len(parts) == 1:
        return name.strip()
    return f"{' '.join(parts[1:])} {parts[0]}".strip()


# ---------------------------------------------------------------------------
# Senate (plain HTML)
# ---------------------------------------------------------------------------


def _scrape_senate_members() -> List[Dict[str, Any]]:
    soup = BeautifulSoup(session.text(SENATE_MEMBERS_URL), "lxml")
    members: List[Dict[str, Any]] = []

    table = soup.find("table")
    if table is None:
        return members
    for tr in table.find_all("tr"):
        name_cell = tr.find("th")
        if name_cell is None:
            continue
        link = name_cell.find("a", href=lambda h: h and "/Senators/" in h)
        if link is None:
            continue
        name = last_first_to_first_last(link.get_text(strip=True))
        cells = tr.find_all("td")
        district = cells[0].get_text(strip=True) if len(cells) > 0 else ""
        party = normalize_party(cells[1].get_text(strip=True)) if len(cells) > 1 else "Other"
        members.append(
            {
                "id": f"fl-upper-district-{slugify(district) if district else 'at-large'}",
                "name": name,
                "party": party,
                "district": district,
                "chamber": "upper",
                "role": "Member",
                "email": None,
                "phone": None,
                "profile_url": urljoin(SENATE_BASE, link["href"]),
                "committees": [],
            }
        )
    return members


# ---------------------------------------------------------------------------
# House (Playwright)
# ---------------------------------------------------------------------------


def _scrape_house_members() -> List[Dict[str, Any]]:
    html = fetch_with_browser([HOUSE_MEMBERS_URL])[0]
    soup = BeautifulSoup(html, "lxml")
    members: List[Dict[str, Any]] = []

    for box in soup.select("div.team-box"):
        link = box.find("a", href=lambda h: h and "MemberId=" in h)
        if link is None:
            continue
        h5 = box.find("h5")
        if h5 is None:
            continue
        name = last_first_to_first_last(h5.get_text(strip=True))

        district = ""
        party = "Other"
        p_text = box.get_text(" ", strip=True)
        dm = re.search(r"District:\s*(\d+)", p_text)
        if dm:
            district = dm.group(1)
        pm = re.search(r"\b(Republican|Democrat|Independent)\b", p_text)
        if pm:
            party = normalize_party(pm.group(1))

        members.append(
            {
                "id": f"fl-lower-district-{slugify(district) if district else 'at-large'}",
                "name": name,
                "party": party,
                "district": district,
                "chamber": "lower",
                "role": "Member",
                "email": None,
                "phone": None,
                "profile_url": urljoin(HOUSE_BASE, link["href"]),
                "committees": [],
            }
        )
    return members


# ---------------------------------------------------------------------------
# Committees
# ---------------------------------------------------------------------------


def _scrape_senate_committees() -> List[Dict[str, Any]]:
    soup = BeautifulSoup(session.text(SENATE_COMMITTEES_URL), "lxml")
    committees: List[Dict[str, Any]] = []

    for a in soup.find_all("a", href=lambda h: h and "/Committees/Show/" in h):
        name = a.get_text(strip=True)
        if not name:
            continue
        url = urljoin(SENATE_BASE, a["href"])
        if any(c["source_url"] == url for c in committees):
            continue

        page = BeautifulSoup(session.text(url), "lxml")
        members_div = page.select_one("div#members")
        if members_div is None:
            continue

        names = [n.get_text(strip=True) for n in members_div.select("name")]

        chair = vice_chair = None
        chair_dt = members_div.find("dt", string=lambda t: t and "Chair" in t and "Vice" not in t)
        vice_dt = members_div.find("dt", string=lambda t: t and "Vice Chair" in t)
        if chair_dt is not None:
            n = chair_dt.find_next("name")
            chair = n.get_text(strip=True) if n else None
        if vice_dt is not None:
            n = vice_dt.find_next("name")
            vice_chair = n.get_text(strip=True) if n else None

        committees.append(
            {
                "id": f"fl-upper-{slugify(name)}",
                "name": name,
                "chamber": "upper",
                "source_url": url,
                "chair": chair,
                "vice_chair": vice_chair,
                "members": names,
            }
        )
    return committees


def _scrape_house_committees() -> List[Dict[str, Any]]:
    list_url = f"{HOUSE_BASE}/Sections/Committees/committees.aspx"
    list_html = fetch_with_browser([list_url], settle_ms=5000)[0]
    list_soup = BeautifulSoup(list_html, "lxml")
    raw: List[Dict[str, str]] = []
    for a in list_soup.find_all("a", href=lambda h: h and "CommitteeId=" in h):
        name = a.get_text(strip=True)
        if not name:
            continue
        url = urljoin(list_url, a["href"])
        if not any(c["url"] == url for c in raw):
            raw.append({"name": name, "url": url})

    detail_htmls = fetch_with_browser([c["url"] for c in raw], settle_ms=5000)

    committees: List[Dict[str, Any]] = []
    for c, html in zip(raw, detail_htmls):
        soup = BeautifulSoup(html, "lxml")
        text = soup.get_text(" ", strip=True)
        # Match "Last, First [Party]" (the comma excludes section headers and
        # page boilerplate). Suffixes like "Jr." / "III" are allowed.
        name_re = r"([A-Z][A-Za-z.'\"\-]+(?:\s+(?:Jr\.|Sr\.|II|III|IV))?,\s*[A-Z][A-Za-z.'\" ]+?)\s+\[([RD])\]"
        entries = re.findall(name_re, text)
        names: List[str] = []
        for raw_name, _party in entries:
            nm = last_first_to_first_last(raw_name)
            if nm and nm not in names:
                names.append(nm)

        chair = names[0] if names else None
        vice_chair = names[1] if "Vice Chair" in text and len(names) > 1 else None

        committees.append(
            {
                "id": f"fl-lower-{slugify(c['name'])}",
                "name": c["name"],
                "chamber": "lower",
                "source_url": c["url"],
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
    senate = _scrape_senate_members()
    house = _scrape_house_members()
    members = senate + house

    committees = _scrape_senate_committees() + _scrape_house_committees()

    # Attach committee names to members by name.
    for c in committees:
        for nm in c["members"]:
            for m in members:
                if m["name"] == nm and c["name"] not in m["committees"]:
                    m["committees"].append(c["name"])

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
        "committees": committees,
    }
