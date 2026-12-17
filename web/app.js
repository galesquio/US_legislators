/* State Legislature Rosters — static viewer (vanilla JS, no build step).

   Reads data/index.json and data/states/<abbr>.json. Paths resolve for both
   local development (served from the repo root, e.g. `python -m http.server`)
   and GitHub Pages (where the site and data/ are deployed together).
*/

const DATA_CANDIDATES = ["data", "../data"];

let index = null;      // data/index.json contents
let currentDoc = null; // currently loaded state document
let currentAbbr = null;

// --- Data loading ----------------------------------------------------------

async function loadJSON(candidates) {
  let lastErr = null;
  for (const url of candidates) {
    try {
      const res = await fetch(url, { cache: "no-store" });
      if (res.ok) return await res.json();
    } catch (err) {
      lastErr = err;
    }
  }
  throw lastErr || new Error("Failed to load " + candidates.join(" or "));
}

function stateCandidates(abbr) {
  return DATA_CANDIDATES.map((base) => `${base}/states/${abbr}.json`);
}

function indexCandidates() {
  return DATA_CANDIDATES.map((base) => `${base}/index.json`);
}

// --- Rendering helpers -----------------------------------------------------

function el(tag, attrs = {}, children = []) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") node.className = v;
    else if (k === "text") node.textContent = v;
    else if (k === "href") node.setAttribute("href", v);
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v);
  }
  for (const child of [].concat(children)) {
    if (child == null) continue;
    node.appendChild(typeof child === "string" ? document.createTextNode(child) : child);
  }
  return node;
}

function partyBadge(party) {
  return el("span", { class: `party ${party || "Other"}`, text: party || "Other" });
}

function extLink(href, label) {
  if (!href) return null;
  return el("a", {
    href,
    text: label || href,
    target: "_blank",
    rel: "noopener noreferrer",
  });
}

function formatDate(iso) {
  if (!iso) return "unknown";
  const d = new Date(iso);
  return isNaN(d) ? iso : d.toLocaleString();
}

// --- Dashboard -------------------------------------------------------------

function renderDashboard() {
  document.getElementById("dashboard").hidden = false;
  document.getElementById("detail").hidden = true;
  document.getElementById("back-btn").hidden = true;

  const meta = document.getElementById("dashboard-meta");
  const list = document.getElementById("state-list");
  const empty = document.getElementById("empty-state");
  list.textContent = "";
  meta.textContent = "";

  const states = (index && index.states) || [];
  if (!states.length) {
    empty.hidden = false;
    return;
  }
  empty.hidden = true;
  meta.textContent = `${states.length} state${states.length === 1 ? "" : "s"} · manifest generated ${formatDate(index.generated_at)}`;

  for (const s of states) {
    const card = el("div", { class: "state-card" }, [
      el("h3", { text: s.state_name }),
      el("div", { class: "counts" }, [
        el("span", {}, ["Upper ", el("b", { text: s.upper_count })]),
        el("span", {}, ["Lower ", el("b", { text: s.lower_count })]),
        el("span", {}, ["Cmte ", el("b", { text: s.committee_count })]),
      ]),
      el("div", { class: "verified", text: `Last verified: ${formatDate(s.last_scraped)}` }),
    ]);
    card.addEventListener("click", () => showState(s.state.toLowerCase()));
    list.appendChild(card);
  }
}

// --- State detail ----------------------------------------------------------

function normalizeName(s) {
  return (s || "").toLowerCase();
}

function renderMemberCard(m) {
  const committees = (m.committees || [])
    .map((c) => el("span", { class: "chip", text: c }));
  return el("div", { class: "member-card" }, [
    el("h4", {}, [m.name, " ", partyBadge(m.party)]),
    el("div", { class: "line", text: `District ${m.district || "—"}` + (m.role && m.role !== "Member" ? ` · ${m.role}` : "") }),
    m.email ? el("div", { class: "line" }, [extLink(`mailto:${m.email}`, m.email)]) : null,
    m.phone ? el("div", { class: "line", text: `📞 ${m.phone}` }) : null,
    m.profile_url ? el("div", { class: "line" }, [extLink(m.profile_url, "Official profile")]) : null,
    committees.length ? el("div", { class: "committees" }, committees) : null,
  ]);
}

function renderCommitteeCard(c) {
  const members = (c.members || []);
  return el("div", { class: "committee-card" }, [
    el("h4", { text: c.name }),
    el("div", { class: "chair" }, [
      c.chair ? `Chair: ${c.chair}` : null,
      c.chair && c.vice_chair ? " · " : null,
      c.vice_chair ? `Vice chair: ${c.vice_chair}` : null,
    ]),
    el("div", { class: "members-list", text: `${members.length} member${members.length === 1 ? "" : "s"}: ${members.join(", ")}` }),
    c.source_url ? el("div", { class: "line" }, [extLink(c.source_url, "Source")]) : null,
  ]);
}

function renderChamber(key) {
  const chamber = currentDoc.chambers[key];
  if (!chamber) return;
  const panel = document.getElementById(`tab-${key}`);
  panel.textContent = "";

  const expected = chamber.expected_count;
  const actual = (chamber.members || []).length;
  const note = el("div", { class: "count-note", text: `${actual} members` + (expected ? ` (expected ${expected})` : "") });
  panel.appendChild(note);

  const grid = el("div", { class: "card-grid" });
  for (const m of chamber.members) grid.appendChild(renderMemberCard(m));
  panel.appendChild(grid);
  panel.appendChild(el("div", { class: "muted", style: "margin-top:10px" }, [
    "Source: ", extLink(chamber.source_url, chamber.source_url),
  ]));
}

function renderCommittees() {
  const panel = document.getElementById("tab-committees");
  panel.textContent = "";
  const committees = currentDoc.committees || [];
  panel.appendChild(el("div", { class: "count-note", text: `${committees.length} committees` }));
  const grid = el("div", { class: "card-grid" });
  for (const c of committees) grid.appendChild(renderCommitteeCard(c));
  panel.appendChild(grid);
}

function renderDetail() {
  const doc = currentDoc;
  document.getElementById("dashboard").hidden = true;
  document.getElementById("detail").hidden = false;
  document.getElementById("back-btn").hidden = false;

  document.getElementById("detail-title").textContent = doc.state_name;
  document.getElementById("detail-meta").textContent =
    `${doc.session} · last scraped ${formatDate(doc.last_scraped)}`;

  const links = document.getElementById("detail-links");
  links.textContent = "";
  const upperSrc = (doc.chambers.upper || {}).source_url;
  const lowerSrc = (doc.chambers.lower || {}).source_url;
  const cmteSrc = (doc.committees || [])[0]?.source_url;
  [["Senate", upperSrc], ["House", lowerSrc], ["Committees", cmteSrc]].forEach(([label, url]) => {
    if (url) links.appendChild(extLink(url, `${label} source`));
  });

  renderChamber("upper");
  renderChamber("lower");
  renderCommittees();
  applyFilters();
  switchTab("upper");
}

// --- Search / filter -------------------------------------------------------

function currentTab() {
  return document.querySelector(".tab.active")?.dataset.tab || "upper";
}

function applyFilters() {
  const query = normalizeName(document.getElementById("search").value);
  const party = document.getElementById("party-filter").value;
  const tab = currentTab();

  let cards;
  if (tab === "committees") {
    cards = document.querySelectorAll("#tab-committees .committee-card");
  } else {
    const panel = document.getElementById(`tab-${tab}`);
    cards = panel.querySelectorAll(".member-card");
  }

  for (const card of cards) {
    const text = normalizeName(card.textContent);
    const isParty = tab === "committees" || !party || card.querySelector(".party")?.textContent === party;
    const matchesQuery = !query || text.includes(query);
    card.style.display = matchesQuery && isParty ? "" : "none";
  }
}

function switchTab(tab) {
  document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t.dataset.tab === tab));
  document.querySelectorAll(".tab-panel").forEach((p) => (p.hidden = p.id !== `tab-${tab}`));
  applyFilters();
}

// --- Routing ---------------------------------------------------------------

function showState(abbr) {
  if (!abbr) return renderDashboard();
  loadJSON(stateCandidates(abbr))
    .then((doc) => {
      currentDoc = doc;
      currentAbbr = abbr;
      location.hash = abbr;
      renderDetail();
    })
    .catch((err) => {
      console.error(err);
      alert(`Could not load data for "${abbr}".`);
    });
}

function handleRoute() {
  const abbr = location.hash.replace(/^#\/?/, "").toLowerCase();
  if (abbr && index) showState(abbr);
  else renderDashboard();
}

// --- Init ------------------------------------------------------------------

document.getElementById("back-btn").addEventListener("click", () => {
  location.hash = "";
  renderDashboard();
});

document.querySelectorAll(".tab").forEach((tab) =>
  tab.addEventListener("click", () => switchTab(tab.dataset.tab))
);

document.getElementById("search").addEventListener("input", applyFilters);
document.getElementById("party-filter").addEventListener("change", applyFilters);
window.addEventListener("hashchange", handleRoute);

loadJSON(indexCandidates())
  .then((data) => {
    index = data;
    handleRoute();
  })
  .catch((err) => {
    console.error(err);
    document.getElementById("empty-state").hidden = false;
    document.getElementById("empty-state").textContent =
      "Could not load data/index.json. Run the scraper and serve the repo root (e.g. `python -m http.server`).";
  });
