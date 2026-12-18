# State Legislature Rosters

An open-source project that scrapes official U.S. state legislature rosters
(upper house, lower house, and committees), validates them, stores the data as
standardized JSON, and displays it in a static web viewer hosted on GitHub
Pages.

## Strict source rule

- Data comes **only** from official state legislature websites (`.gov` /
  official state domains).
- **No** third-party aggregators (no Open States, Ballotpedia, Plural, etc.).
- Every state file and every record carries `source_url`, and every file
  carries `last_scraped` (ISO 8601 UTC) for full provenance.

## Repository layout

```
scrapers/
  base.py              # HTTP helpers, retries, rate limiting, schema validator
  run_all.py           # CLI runner (--states me,fl  |  --all)
  states/
    me.py              # Maine scraper (working example)
    _template.py       # copy-and-edit template for new states
data/
  index.json           # summary manifest of all scraped states
  states/me.json       # standardized per-state output
tests/test_schema.py   # pytest validation for the JSON output
web/                   # static GitHub Pages site (vanilla HTML/CSS/JS)
  index.html  app.js  styles.css
.github/workflows/
  scrape.yml           # scheduled scraping + validate + commit-on-diff
  deploy-pages.yml     # deploy web/ + data/ to GitHub Pages
```

## Quick start (local)

```bash
# 1. Install dependencies
pip install -r requirements.txt

# 2. Install the headless browser (needed for Sucuri/JS-protected states)
python -m playwright install chromium

# 3. Scrape a state
python scrapers/run_all.py --states ok

# 4. Validate
python -m pytest tests/ -q

# 5. View the site locally (serve the repo root)
python -m http.server 8000
# open http://localhost:8000/web/
```

## Adding a new state

Copy `scrapers/states/_template.py` to `scrapers/states/<abbr>.py`, inspect the
state's official site, and fill in the three scrape functions. The template
walks through it step by step.

## Data schema

Each `data/states/<abbr>.json` follows this shape:

```jsonc
{
  "state": "ME",
  "state_name": "Maine",
  "last_scraped": "2026-12-17T13:58:20Z",
  "session": "133rd Legislature (First Regular Session)",
  "chambers": {
    "upper": { "name": "Senate", "source_url": "...", "expected_count": 35,
               "members": [ /* {id, name, party, district, chamber, role,
                                email?, phone?, profile_url?, committees[]} */ ] },
    "lower": { "name": "House of Representatives", "source_url": "...",
               "expected_count": 151, "members": [] }
  },
  "committees": [
    { "id", "name", "chamber": "joint", "source_url", "chair", "vice_chair",
      "members": ["..."] }
  ]
}
```

Parties are normalized to `Democrat`, `Republican`, `Independent`, or `Other`.

## Validation and safety

- **Fail loudly, never overwrite good data with broken data.** The runner
  validates schema and runs sanity checks before writing.
- A chamber with 0 members fails.
- A chamber whose member count drops >10% versus `expected_count` or the
  previous saved file fails.
- Commits only happen when *real* data changed — a scrape that only refreshes
  `last_scraped` produces no commit, keeping git history clean.

## Maine data notes

Maine's data comes from three official endpoints on `legislature.maine.gov`:

| Data | Source |
|------|--------|
| House (151) | `house/Home/ExportActiveMembers?format=csv` (CSV export) |
| Senate (35) | `senate/district-listing/9526` (HTML) |
| Committees (19 joint) | `house/Committees/CommitteeMembersJoint?Legislature=133` (HTML) |

Known nuances:

- House `profile_url` values come from the member directory listing (the CSV
  export omits them); leadership roles are also supplemented from there.
- Maine uses **joint standing committees** with a Senate chair and a House
  chair; we store the Senate chair in `chair` and the House chair in
  `vice_chair`.
- The Speaker (Ryan D. Fecteau) is labeled "Ex Officio" in the member
  directory (the Speaker serves ex officio on committees); the leadership page
  identifies him as Speaker.
- Senate email/phone are published separately as an `.xlsx` and are left empty
  here. House email/phone come from the CSV.
- Tribal (non-voting) House representatives have no numeric district; they are
  recorded with party "Other" and a descriptive district when present.

## Maryland data notes

Maryland's data comes from official pages on `mgaleg.maryland.gov`:

| Data | Source |
|------|--------|
| Senate (47) | `mgawebsite/Members/Index/senate` (HTML) |
| House of Delegates (141) | `mgawebsite/Members/Index/house` (HTML) |
| Committees (14 standing) | `mgawebsite/Committees/Index/{senate,house}` + per-committee detail pages |

Known nuances:

- Maryland has **separate** Senate and House standing committees (no joint
  committees). Only the 6 Senate + 8 House standing committees are collected;
  the "Select", "Special", and county "Delegation" committees are
  administrative and excluded.
- Full committee membership is fetched from each committee's detail page.
- Member email/phone are not on the index pages and are left empty.
- A minority of House members are not on any standing committee (they serve on
  county delegations instead).

## Arkansas data notes

Arkansas's data comes from official pages on `www.arkleg.state.ar.us`:

| Data | Source |
|------|--------|
| Members (Senate + House) | `Legislators/List` (HTML, one combined list) |
| Party / detail | per-member `Legislators/Detail?member=…` pages |
| Committees (Senate/House/Joint) | `Committees/List?type=…` + per-committee detail pages |

Known nuances:

- Party is only published on each member's detail page, so the scraper fetches
  one detail page per member.
- **Post-election transition** (96th General Assembly, session convenes Jan 11,
  2027): the roster includes members-elect alongside seated members. Elects are
  marked with `role: "Member-Elect"`. Members moving House → Senate are kept in
  the Senate and dropped from the House; resigned members are excluded.
- A few members-elect have `district: "0"` (post-redistricting, not yet
  assigned).
- Only top-level (standing) committees are collected; subcommittees are
  excluded. Some committees have no members yet (assignments pending).

## Oklahoma data notes

Oklahoma's data lives on two separate official `.gov` domains:

| Data | Source |
|------|--------|
| House (101) | `www.okhouse.gov/representatives` (Next.js, data in `__NEXT_DATA__` JSON) |
| House committees | `www.okhouse.gov/committees` (same JSON approach) |
| Senate (48) | `oksenate.gov/senators` (Drupal, **Sucuri CloudProxy-protected**) |
| Senate committees | `oksenate.gov/committees-list` + per-committee pages |

Known nuances:

- The Senate site is protected by Sucuri CloudProxy, which challenges plain
  HTTP clients. The Senate pages are fetched with a **headless browser
  (Playwright)**, which executes the challenge automatically. This is the
  project's optional Playwright path (see `scrapers/base.py`).
- The House is a Next.js app whose data is embedded as JSON in the page's
  `__NEXT_DATA__` script tag, so it needs no JavaScript execution.
- Subcommittees are included (prefixed with their parent committee name).
- Senate leadership roles are not published on the senators list page (left as
  "Member"); the House does publish leadership roles.
- Member email/phone are not on the list pages and are left empty.
- A handful of members have no committee assignment (transition period).

## North Dakota data notes

North Dakota publishes a clean, no-auth JSON API (linked from the site footer
under "API Documentation"). No HTML scraping or Playwright is required.

| Data | Source |
|------|--------|
| Members (141) | `api/assembly/70-2027/data/members.json` |
| Committees (76) | `api/assembly/70-2027/data/committees.json` |
| Leadership roles | `assembly/70-2027/regular/members/leadership` (HTML) |

Known nuances:

- Only Standing (25) and Procedural (12) committees are collected; the 39
  "Interim" study committees (between-session) are excluded.
- Leadership roles are not in the members API, so they are read from the
  leadership HTML page.
- Member email/phone are not in the API and are left empty.

## South Carolina data notes

South Carolina's data is on `www.scstatehouse.gov` (classic PHP pages).

| Data | Source |
|------|--------|
| Members (46 S + 124 H) | `member.php?chamber=S` / `chamber=H` |
| Committees (15 S + 13 H) | `committee.php?chamber=…` + each `/CommitteeInfo/…` page |

Known nuances:

- Members are matched to committee membership by a stable `code` query param
  (the member list pads it to 10 digits, committee pages do not — the scraper
  normalizes it).
- South Carolina committees have a "Chairman" (and some House committees have
  "1st V.C." / "2nd V.C."); the first vice chair is recorded as `vice_chair`.
- Leadership (President, Speaker, etc.) is on a separate "Officers" page and is
  not captured; roles are left as "Member".
- Email is not published on the member list (phone and office address are).

## South Dakota data notes

South Dakota's site is a Vue.js SPA backed by a JSON API (endpoints were
discovered from the app's network traffic; the members CSV at
`/api/SessionMembers/<id>.csv` is also available).

| Data | Source |
|------|--------|
| Members (35 S + 70 H) | `api/SessionMembers/Session/<sessionId>` |
| Committees (32) | `api/SessionCommittees/Session/<sessionId>` + `/Detail/<id>` |
| Sessions | `api/Sessions` (current session id resolved automatically) |

Known nuances:

- Leadership roles come from each member's `Position` field (Speaker, President
  Pro Tempore, Majority/Minority leaders, whips, assistants).
- Committee membership is matched by `SessionMemberId` (names can differ by
  middle initial).
- "FullBody" pseudo-committees ("House of Representatives", "Senate") are
  excluded.
- Profile URLs are not exposed by the API and are left empty; email and phone
  are provided.

## Florida data notes

Florida's data lives on two official sites (the 2026-2028 legislature is
already seated — the House shows "2026 - 2028 (Speaker Garrison)"):

| Data | Source |
|------|--------|
| Senate (40) | `flsenate.gov/Senators/` (HTML table) |
| House (120) | `flhouse.gov/representatives` (JS SPA, Playwright) |
| Committees | `flsenate.gov/Committees/` + `flhouse.gov` committees (Playwright) |

Known nuances:

- The House is a JS SPA (Playwright renders it); the Senate is plain HTML.
- House committee links are relative to the committee list page (resolved with
  `urljoin` against the list URL).
- Two members have "No Party Affiliation" / "Vacant" (recorded as "Other").

## Automation

`scrape.yml` runs weekly on Sundays (06:00 UTC) and daily during the
post-election transition months (Nov/Dec/Jan). It validates output and commits
only on real data changes. You can also run it on demand from the Actions tab.

## Enabling GitHub Pages

1. Push this repo to GitHub.
2. Go to **Settings → Pages**.
3. Under **Build and deployment**, set **Source** to **GitHub Actions**.
4. The `deploy-pages.yml` workflow assembles `web/` + `data/` and deploys them.
