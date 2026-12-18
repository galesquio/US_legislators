"""South Dakota (SD) legislature roster scraper.

South Dakota's site is a Vue.js SPA backed by a JSON API. The API endpoints
were discovered by inspecting the app's network traffic (see the site's menu
and API routes).

Data sources (all official, on ``sdlegislature.gov``):

* Sessions: ``/api/Sessions`` (find the current session id)
* Members: ``/api/SessionMembers/Session/<sessionId>``
* Committees: ``/api/SessionCommittees/Session/<sessionId>``
* Committee membership: ``/api/SessionCommittees/Detail/<sessionCommitteeId>``

Scope notes:

* "FullBody" pseudo-committees ("House of Representatives", "Senate") are
  excluded; only the standing committees are collected.
* Member ``Position`` gives leadership roles (Speaker, Majority Leader, etc.).
* Profile URLs are not exposed by the API and are left empty; email and phone
  are provided.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from ..base import session, utcnow_iso

STATE_ABBR = "SD"
STATE_NAME = "South Dakota"
BASE = "https://sdlegislature.gov"

SESSIONS_URL = f"{BASE}/api/Sessions"
SENATE_EXPECTED = 35
HOUSE_EXPECTED = 70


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


def _current_session_id() -> int:
    sessions = session.json(SESSIONS_URL)
    for s in sessions:
        if s.get("CurrentSession"):
            return s["SessionId"]
    return sessions[0]["SessionId"] if sessions else 174


def _session_label(session_id: int) -> str:
    sessions = session.json(SESSIONS_URL)
    for s in sessions:
        if s.get("SessionId") == session_id:
            return f"{s.get('ShortName', '')} Legislative Session ({s.get('Year', '')})"
    return "Current Legislative Session"


def scrape() -> Dict[str, Any]:
    session_id = _current_session_id()
    session_label = _session_label(session_id)

    members_url = f"{BASE}/api/SessionMembers/Session/{session_id}"
    committees_url = f"{BASE}/api/SessionCommittees/Session/{session_id}"

    members_json = session.json(members_url)
    committees_json = session.json(committees_url)

    members: List[Dict[str, Any]] = []
    for m in members_json:
        chamber = "upper" if m.get("MemberType") == "S" else "lower"
        district = str(m.get("District") or "")
        members.append(
            {
                "id": f"sd-{chamber}-district-{slugify(district) if district else 'at-large'}",
                "name": last_first_to_first_last(m.get("Name", "")),
                "party": normalize_party(m.get("PartyName")),
                "district": district,
                "chamber": chamber,
                "role": m.get("Position") or "Member",
                "email": m.get("EmailState") or None,
                "phone": m.get("CapitolPhone") or None,
                "profile_url": None,
                "committees": [],
                "_sm_id": m.get("SessionMemberId"),
            }
        )

    member_by_sm_id = {m["_sm_id"]: m for m in members if m.get("_sm_id") is not None}

    committees: List[Dict[str, Any]] = []
    for c in committees_json:
        committee = c.get("Committee", {})
        if committee.get("FullBody"):
            continue  # skip full-chamber pseudo-committees
        chamber = "upper" if committee.get("Body") == "S" else "lower"
        sc_id = c["SessionCommitteeId"]

        detail = session.json(f"{BASE}/api/SessionCommittees/Detail/{sc_id}")
        chair_id = vice_chair_id = None
        member_ids: List[int] = []
        for cm in detail.get("CommitteeMembers", []):
            sm_id = cm.get("SessionMemberId")
            cm_type = cm.get("CommitteeMemberType")
            if cm_type == "Chair":
                chair_id = sm_id
            elif cm_type == "Vice-Chair":
                vice_chair_id = sm_id
            if sm_id is not None and sm_id not in member_ids:
                member_ids.append(sm_id)

        names = [member_by_sm_id[i]["name"] for i in member_ids if i in member_by_sm_id]
        chair = member_by_sm_id[chair_id]["name"] if chair_id in member_by_sm_id else None
        vice_chair = member_by_sm_id[vice_chair_id]["name"] if vice_chair_id in member_by_sm_id else None

        committees.append(
            {
                "id": f"sd-{chamber}-{slugify(committee.get('Name', ''))}",
                "name": committee.get("Name", c.get("FullName", "")),
                "chamber": chamber,
                "source_url": f"{BASE}/Session/Committee/{sc_id}",
                "chair": chair,
                "vice_chair": vice_chair,
                "members": names,
                "_member_ids": member_ids,
            }
        )

    # Attach committee names to members (match by SessionMemberId).
    for c in committees:
        for sm_id in c.get("_member_ids", []):
            m = member_by_sm_id.get(sm_id)
            if m is not None and c["name"] not in m["committees"]:
                m["committees"].append(c["name"])
        c.pop("_member_ids", None)

    for m in members:
        m.pop("_sm_id", None)

    senate = [m for m in members if m["chamber"] == "upper"]
    house = [m for m in members if m["chamber"] == "lower"]

    return {
        "state": STATE_ABBR,
        "state_name": STATE_NAME,
        "last_scraped": utcnow_iso(),
        "session": session_label,
        "chambers": {
            "upper": {
                "name": "Senate",
                "source_url": members_url,
                "expected_count": SENATE_EXPECTED,
                "members": senate,
            },
            "lower": {
                "name": "House of Representatives",
                "source_url": members_url,
                "expected_count": HOUSE_EXPECTED,
                "members": house,
            },
        },
        "committees": committees,
    }
