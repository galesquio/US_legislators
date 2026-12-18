"""Shared helpers for state legislature roster scrapers.

This module provides:

* A polite HTTP session (configurable User-Agent, rate limiting, retries with
  exponential backoff).
* A standard JSON schema and validator for the per-state output.
* Sanity checks that fail loudly rather than silently writing broken data.

The strict source rule for this project: data MUST come from an official
state legislature website (``.gov`` / official state domain). Every state
document and every record carries ``source_url`` and the whole document
carries ``last_scraped`` (ISO 8601 UTC) for full provenance.
"""

from __future__ import annotations

import datetime as _dt
import random
import time
from typing import Any, Dict, List, Optional

import requests

# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------

#: Identify the project clearly and provide a contact so that a site operator
#: who reads their logs can tell this is a well-behaved, legitimate bot.
DEFAULT_USER_AGENT = (
    "state-legislatures-roster/0.1 "
    "(open-source legislature roster collector; contact via GitHub repository)"
)

#: Minimum delay in seconds between requests to the same host.
MIN_DELAY_SECONDS = 1.0
#: Extra random jitter (seconds) added on top of MIN_DELAY_SECONDS.
MAX_JITTER_SECONDS = 1.0


class PoliteSession:
    """A ``requests.Session`` that rate-limits and retries politely."""

    def __init__(
        self,
        user_agent: str = DEFAULT_USER_AGENT,
        min_delay: float = MIN_DELAY_SECONDS,
        jitter: float = MAX_JITTER_SECONDS,
        max_retries: int = 4,
    ) -> None:
        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": user_agent,
                "Accept": "text/html,application/xhtml+xml,application/json,"
                "text/csv,*/*;q=0.8",
                "Accept-Language": "en-US,en;q=0.9",
            }
        )
        self.min_delay = min_delay
        self.jitter = jitter
        self.max_retries = max_retries
        self._last_request: Dict[str, float] = {}

    def _respect_rate_limit(self, host: str) -> None:
        last = self._last_request.get(host)
        if last is not None:
            elapsed = time.monotonic() - last
            wait = self.min_delay + random.uniform(0, self.jitter) - elapsed
            if wait > 0:
                time.sleep(wait)
        self._last_request[host] = time.monotonic()

    def get(self, url: str, **kwargs: Any) -> requests.Response:
        """GET ``url`` with polite rate limiting and exponential backoff."""
        from urllib.parse import urlparse

        host = urlparse(url).netloc
        retries = 0
        while True:
            self._respect_rate_limit(host)
            try:
                resp = self.session.get(url, timeout=30, **kwargs)
            except requests.RequestException:
                resp = None

            if resp is not None and resp.status_code < 500:
                resp.raise_for_status()
                return resp

            retries += 1
            if retries > self.max_retries:
                if resp is not None:
                    resp.raise_for_status()
                raise requests.ConnectionError(
                    f"Could not fetch {url} after {self.max_retries} retries"
                )
            # Exponential backoff with jitter: 1s, 2s, 4s, 8s...
            backoff = (2 ** (retries - 1)) + random.uniform(0, 0.5)
            time.sleep(backoff)

    def text(self, url: str, **kwargs: Any) -> str:
        return self.get(url, **kwargs).text

    def json(self, url: str, **kwargs: Any) -> Any:
        return self.get(url, **kwargs).json()


#: Shared session used by all scrapers unless one opts out.
session = PoliteSession()


def utcnow_iso() -> str:
    """Return the current time as an ISO 8601 UTC timestamp (second precision)."""
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


#: A realistic browser User-Agent used for headless fetching. WAFs such as
#: Sucuri behave differently for custom (non-browser) user agents.
BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)


def fetch_with_browser(
    urls: List[str],
    user_agent: str = BROWSER_USER_AGENT,
    settle_ms: int = 5000,
) -> List[str]:
    """Fetch one or more URLs with a headless browser and return their HTML.

    Used only for sites that challenge plain HTTP clients (e.g. Sucuri
    CloudProxy) or render content client-side. Requires ``playwright`` and a
    browser::

        pip install playwright && playwright install chromium

    A single browser context is reused across URLs so that a JavaScript
    challenge cookie set on the first request carries over to the rest.
    """
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError(
            "Playwright is required for this site. Install it with "
            "`pip install playwright && playwright install chromium`."
        ) from exc

    results: List[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(user_agent=user_agent)
        page = context.new_page()
        for url in urls:
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
            # Give a JavaScript challenge (e.g. Sucuri) time to run and reload.
            page.wait_for_timeout(settle_ms)
            try:
                page.wait_for_load_state("networkidle", timeout=15000)
            except Exception:  # noqa: BLE001 - best effort; content may already be ready
                pass
            results.append(page.content())
        browser.close()
    return results


# ---------------------------------------------------------------------------
# Schema validation
# ---------------------------------------------------------------------------

VALID_PARTIES = {"Republican", "Democrat", "Independent", "Other"}
VALID_CHAMBERS = {"upper", "lower", "joint"}

# Required top-level keys in a state document.
REQUIRED_TOP_LEVEL = {"state", "state_name", "last_scraped", "session", "chambers", "committees"}
# Required keys on every chamber.
REQUIRED_CHAMBER = {"name", "source_url", "expected_count", "members"}
# Required keys on every member record.
REQUIRED_MEMBER = {"id", "name", "party", "district", "chamber"}
# Required keys on every committee record.
REQUIRED_COMMITTEE = {"id", "name", "chamber", "source_url", "members"}


def _require(record: Dict[str, Any], keys: set, where: str) -> None:
    missing = keys - set(record)
    if missing:
        raise ValueError(f"{where} is missing required field(s): {sorted(missing)}")


def validate_state(doc: Dict[str, Any]) -> List[str]:
    """Validate a state document; return a list of problems (empty == valid).

    This fails loudly on structural problems so a broken scrape can never
    overwrite previously good data.
    """
    problems: List[str] = []

    if not isinstance(doc, dict):
        return ["state document is not a JSON object"]

    _require(doc, REQUIRED_TOP_LEVEL, "state document")

    if "chambers" not in doc or not isinstance(doc["chambers"], dict):
        problems.append("'chambers' must be an object")
        return problems

    for chamber_key in ("upper", "lower"):
        chamber = doc["chambers"].get(chamber_key)
        if chamber is None:
            problems.append(f"missing chamber: {chamber_key}")
            continue
        if not isinstance(chamber, dict):
            problems.append(f"chamber '{chamber_key}' must be an object")
            continue
        _require(chamber, REQUIRED_CHAMBER, f"chamber '{chamber_key}'")
        members = chamber.get("members")
        if not isinstance(members, list):
            problems.append(f"chamber '{chamber_key}': 'members' must be a list")
            continue
        for i, m in enumerate(members):
            where = f"chamber '{chamber_key}' member #{i}"
            if not isinstance(m, dict):
                problems.append(f"{where} is not an object")
                continue
            _require(m, REQUIRED_MEMBER, where)
            if m.get("party") not in VALID_PARTIES:
                problems.append(f"{where} has invalid party: {m.get('party')!r}")
            if m.get("chamber") not in ("upper", "lower"):
                problems.append(f"{where} has invalid chamber: {m.get('chamber')!r}")

    committees = doc.get("committees")
    if not isinstance(committees, list):
        problems.append("'committees' must be a list")
    else:
        for i, c in enumerate(committees):
            where = f"committee #{i}"
            if not isinstance(c, dict):
                problems.append(f"{where} is not an object")
                continue
            _require(c, REQUIRED_COMMITTEE, where)
            if c.get("chamber") not in VALID_CHAMBERS:
                problems.append(f"{where} has invalid chamber: {c.get('chamber')!r}")
            if not isinstance(c.get("members"), list):
                problems.append(f"{where}: 'members' must be a list")

    return problems


# ---------------------------------------------------------------------------
# Sanity checks (run against previous data / expected counts)
# ---------------------------------------------------------------------------


def sanity_check(doc: Dict[str, Any], previous: Optional[Dict[str, Any]] = None) -> List[str]:
    """Run fail-loud sanity checks. Returns a list of problems (empty == ok).

    * Every chamber must have at least one member.
    * A chamber's member count may not drop by more than 10% versus either
      ``expected_count`` or the previously saved document.
    """
    problems: List[str] = []
    chambers = doc.get("chambers") or {}

    for key in ("upper", "lower"):
        chamber = chambers.get(key) or {}
        members = chamber.get("members") or []
        count = len(members)
        if count == 0:
            problems.append(f"chamber '{key}' has 0 members")
            continue

        expected = chamber.get("expected_count")
        prev_count = None
        if previous:
            prev_chamber = (previous.get("chambers") or {}).get(key) or {}
            prev_members = prev_chamber.get("members")
            if isinstance(prev_members, list):
                prev_count = len(prev_members)

        baseline = expected or prev_count
        if baseline:
            drop_ratio = (baseline - count) / baseline
            if drop_ratio > 0.10:
                problems.append(
                    f"chamber '{key}' has {count} members, down from {baseline} "
                    f"({drop_ratio:.0%} drop, exceeds 10% threshold)"
                )

    return problems
