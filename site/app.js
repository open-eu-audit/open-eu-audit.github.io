(() => {
  let siteIndex = null; // { generated_utc, snapshot, loaded_programmes, summary, programmes, cases }
  let overviewData = null;
  let federationRegistry = null; // loaded from data/registry.json when federated across repos
  const programmeRegistryMap = new Map(); // prog -> { code, repo, data_base, case_shard_subdir }
  const programmePackCache = new Map(); // prog -> expanded case array
  let allPacksLoaded = false;
  let loadingPacksPromise = null;
  const caseShardCache = new Map();
  const auditShardCache = new Map();
  const orgShardCache = new Map();
  let activeFilter = "all";
  let activeProgramme = "all"; // "all" (Everything) | "HORIZON" | "H2020" | "FP7" | "FTS" | "KOHESIO"
  let readingMode = "plain"; // "plain" | "jargon"

  const PROGRAMME_INFO = {
    HORIZON: {
      label: "Horizon Europe (2021–2027)",
      tip: "The European Union's main research & innovation funding programme running from 2021 to 2027.",
    },
    H2020: {
      label: "Horizon 2020 (2014–2020)",
      tip: "Previous European Union research & innovation funding programme running from 2014 to 2020.",
    },
    FP7: {
      label: "FP7 (2007–2013)",
      tip: "Seventh EU Framework Programme for Research & Technological Development (2007–2013).",
    },
    FP6: {
      label: "FP6 (2002–2006)",
      tip: "Sixth EU Framework Programme for Research (2002–2006).",
    },
    FP5: {
      label: "FP5 (1998–2002)",
      tip: "Fifth EU Framework Programme for Research (1998–2002).",
    },
    FTS: {
      label: "EU Direct Funds (FTS 2025)",
      tip: "European Commission Financial Transparency System (2025) — direct EU grants & contracts.",
    },
    KOHESIO: {
      label: "Regional Funds (Kohesio 2014–2020 ≥€5M)",
      tip: "Major EU Cohesion & Regional Development projects from 2014–2020 (€5M+ EU budget each). Bulk export lists regional Managing Authorities, not final private contractors (see EU-R10).",
    },
    ECA_TRANSPORT: {
      label: "EU Transport Infrastructure (ECA)",
      tip: "European Court of Auditors transport infrastructure megaprojects.",
    },
  };

  function programmeLabel(code) {
    const k = String(code || "HORIZON").toUpperCase();
    return PROGRAMME_INFO[k]?.label || k;
  }
  let chartMode = "countries"; // "countries" | "orgs"
  let selectedOrg = "";
  let selectedOrgId = "";
  let currentPage = 1;
  let pageSize = 10;
  let openGrantId = null;
  let openOrgId = null;
  let searchDebounceTimer = null;

  function shardHex64(key) {
    const s = String(key || "").trim();
    let idx = 0;
    if (/^\d+$/.test(s)) {
      idx = Number(BigInt(s) % 64n);
    } else {
      let sum = 0;
      for (let i = 0; i < s.length; i++) sum += s.charCodeAt(i);
      idx = sum % 64;
    }
    return idx.toString(16).padStart(2, "0");
  }

  function fmtInt(n) {
    return Number(n || 0).toLocaleString("en-IE");
  }

  const ACTIVITY_TYPES = {
    PRC: "Private Company",
    HES: "University / Higher Ed",
    REC: "Research Institute",
    PUB: "Government / Public Body",
    OTH: "NGO / Other",
  };

  const COUNTRY_NAMES = {
    AT: "Austria", BE: "Belgium", BG: "Bulgaria", CH: "Switzerland", CY: "Cyprus",
    CZ: "Czechia", DE: "Germany", DK: "Denmark", EE: "Estonia", EL: "Greece",
    GR: "Greece", ES: "Spain", FI: "Finland", FR: "France", HR: "Croatia",
    HU: "Hungary", IE: "Ireland", IL: "Israel", IS: "Iceland", IT: "Italy",
    LT: "Lithuania", LU: "Luxembourg", LV: "Latvia", MT: "Malta", NL: "Netherlands",
    NO: "Norway", PL: "Poland", PT: "Portugal", RO: "Romania", RS: "Serbia",
    SE: "Sweden", SI: "Slovenia", SK: "Slovakia", TR: "Türkiye", UA: "Ukraine",
    UK: "United Kingdom", GB: "United Kingdom", US: "United States", CA: "Canada",
    XK: "Kosovo", AN: "Netherlands Antilles", BU: "Myanmar",
  };

  const REGION_DISPLAY = typeof Intl !== "undefined" && Intl.DisplayNames
    ? new Intl.DisplayNames(["en"], { type: "region" })
    : null;

  const el = (id) => document.getElementById(id);

  function dataBaseForProgramme(prog) {
    const p = String(prog || "HORIZON").toUpperCase();
    return programmeRegistryMap.get(p)?.data_base || "data";
  }

  function repoForProgramme(prog) {
    const p = String(prog || "HORIZON").toUpperCase();
    return programmeRegistryMap.get(p)?.repo || federationRegistry?.hub_repo || "open-eu-audit/open-eu-audit.github.io";
  }

  function orgsBaseUrl() {
    return federationRegistry?.orgs_base || "data/orgs";
  }

  function hubRepo() {
    return federationRegistry?.hub_repo || "open-eu-audit/open-eu-audit.github.io";
  }

  function mergeFederatedOverviews(progEntries, rawOverviews) {
    const sumFields = [
      "total_cases", "total_audits", "cases_with_audits", "auto_flagged_cases",
      "allocation_gap_cases", "terminated_cases", "cases_with_replies",
      "red", "yellow", "orange", "green", "blue", "gray",
      "strong_consensus", "early_agreement", "disputed_new_evidence",
      "suspected_anomaly", "in_progress", "source_health_incidents_total",
      "total_organisations_count",
    ];
    const floatFields = [
      "total_ceiling_eur", "total_partner_sum_eur", "total_unassigned_gap_eur",
      "total_terminated_ceiling_eur", "active_assigned_eur", "active_unassigned_gap_eur",
    ];
    const combined = {};
    for (const k of sumFields) combined[k] = 0;
    for (const k of floatFields) combined[k] = 0;
    const countriesSet = new Set();
    const topicsSet = new Set();
    const brandsSet = new Set();
    const countryAgg = new Map();
    const orgAgg = new Map();
    const programmes = {};
    const loadedProgrammes = [];
    const allFeatured = [];
    let latestUtc = "";
    let mergedSnapshot = {};

    let overlapCases = 0;
    let overlapEur = 0;
    for (let i = 0; i < progEntries.length; i++) {
      const entry = progEntries[i];
      const raw = rawOverviews[i];
      if (!raw || !raw.summary) continue;
      const code = entry.code;
      const ps = raw.programmes?.[code] || raw.summary;
      loadedProgrammes.push(code);
      programmes[code] = ps;
      if (raw.summary.fts_horizon_overlap_cases) {
        overlapCases += Number(raw.summary.fts_horizon_overlap_cases || 0);
        overlapEur += Number(raw.summary.fts_horizon_overlap_eur || 0);
      }
      if (raw.generated_utc && raw.generated_utc > latestUtc) latestUtc = raw.generated_utc;
      if (raw.snapshot && !mergedSnapshot.snapshot_date) mergedSnapshot = raw.snapshot;

      for (const k of sumFields) combined[k] += Number(ps[k] || 0);
      for (const k of floatFields) combined[k] += Number(ps[k] || 0);
      for (const c of ps.countries || []) countriesSet.add(c);
      for (const t of ps.topics || []) topicsSet.add(t);
      for (const b of ps.ai_brands_active || []) brandsSet.add(b);
      for (const tc of ps.top_countries || []) {
        const cur = countryAgg.get(tc.code) || { code: tc.code, name: tc.name, total_eur: 0, grant_count: 0 };
        cur.total_eur += Number(tc.total_eur || 0);
        cur.grant_count += Number(tc.grant_count || 0);
        countryAgg.set(tc.code, cur);
      }
      for (const to of ps.top_orgs || []) {
        const key = to.organisation_id || to.name;
        const cur = orgAgg.get(key) || {
          organisation_id: to.organisation_id || "",
          name: to.name,
          country: to.country || "",
          total_eur: 0,
          grant_count: 0,
        };
        cur.total_eur += Number(to.total_eur || 0);
        cur.grant_count += Number(to.grant_count || 0);
        orgAgg.set(key, cur);
      }
      const expanded = expandColumnarRows(raw.cols || [], raw.featured_rows || []);
      allFeatured.push(...expanded);
    }

    for (const k of floatFields) combined[k] = Math.round(combined[k] * 100) / 100;
    if (overlapCases > 0 && loadedProgrammes.includes("HORIZON") && loadedProgrammes.includes("FTS")) {
      combined.fts_horizon_overlap_cases = overlapCases;
      combined.fts_horizon_overlap_eur = Math.round(overlapEur * 100) / 100;
      combined.deduplicated_total_ceiling_eur = Math.round(Math.max(0, combined.total_ceiling_eur - overlapEur) * 100) / 100;
    }
    combined.countries = Array.from(countriesSet).sort();
    combined.topics = Array.from(topicsSet).sort();
    combined.ai_brands_active = Array.from(brandsSet).sort();
    combined.top_countries = Array.from(countryAgg.values())
      .sort((a, b) => b.total_eur - a.total_eur)
      .slice(0, 20)
      .map((x) => ({ ...x, total_eur: Math.round(x.total_eur * 100) / 100 }));
    combined.top_orgs = Array.from(orgAgg.values())
      .sort((a, b) => b.total_eur - a.total_eur)
      .slice(0, 25)
      .map((x) => ({ ...x, total_eur: Math.round(x.total_eur * 100) / 100 }));

    allFeatured.sort((a, b) => {
      const rank = (x) => (x.traffic_light === "red" || x.traffic_light === "yellow" ? 0 : x.traffic_light === "orange" ? 1 : 2);
      const rDiff = rank(a) - rank(b);
      if (rDiff !== 0) return rDiff;
      const gA = (a.auto_flags || []).includes("allocation_gap") ? 0 : 1;
      const gB = (b.auto_flags || []).includes("allocation_gap") ? 0 : 1;
      if (gA !== gB) return gA - gB;
      const gapDiff = Math.abs(b.allocation_gap_eur || 0) - Math.abs(a.allocation_gap_eur || 0);
      if (gapDiff !== 0) return gapDiff;
      return (b.eu_grant_ceiling_eur || 0) - (a.eu_grant_ceiling_eur || 0);
    });

    return {
      generated_utc: latestUtc || new Date().toISOString(),
      snapshot: mergedSnapshot,
      loaded_programmes: loadedProgrammes,
      summary: combined,
      programmes,
      featured_cases: allFeatured.slice(0, 200),
    };
  }

  // Bulletproof JSON loader supporting both gzip-compressed (.json.gz) and plain (.json) shards.
  // Checks gzip magic bytes (0x1f 0x8b) so it works identically on GitHub Pages, local http.server,
  // and any CDN regardless of whether Content-Encoding: gzip is set.
  async function fetchJson(url, opts = {}) {
    const resp = await fetch(url, opts);
    if (!resp.ok) {
      const err = new Error(`HTTP ${resp.status} loading ${url}`);
      err.status = resp.status;
      throw err;
    }
    const buf = await resp.arrayBuffer();
    const bytes = new Uint8Array(buf);
    if (bytes.length >= 2 && bytes[0] === 0x1f && bytes[1] === 0x8b) {
      if (typeof DecompressionStream === "undefined") {
        throw new Error("Your browser does not support built-in gzip decompression (DecompressionStream). Please update your browser.");
      }
      const ds = new DecompressionStream("gzip");
      const decompressed = new Response(new Blob([buf]).stream().pipeThrough(ds));
      return await decompressed.json();
    }
    return JSON.parse(new TextDecoder("utf-8").decode(bytes));
  }

  async function fetchJsonPreferGz(baseNoExt, queryStr = "", opts = {}) {
    try {
      return await fetchJson(`${baseNoExt}.json.gz${queryStr}`, opts);
    } catch (err) {
      if (err && err.status === 404) {
        return await fetchJson(`${baseNoExt}.json${queryStr}`, opts);
      }
      throw err;
    }
  }

  function countryName(code) {
    if (!code) return "Unknown";
    const c = String(code).trim().toUpperCase();
    if (COUNTRY_NAMES[c]) return COUNTRY_NAMES[c];
    if (REGION_DISPLAY && /^[A-Z]{2}$/.test(c)) {
      try {
        const resolved = REGION_DISPLAY.of(c);
        if (resolved && resolved !== c) return resolved;
      } catch {}
    }
    return c;
  }

  function fmtExactEur(val) {
    return "€" + Number(val || 0).toLocaleString("en-IE", {
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    });
  }

  function fmtShortEur(val) {
    const num = Number(val || 0);
    const abs = Math.abs(num);
    const sign = num < 0 ? "-" : "";
    if (abs >= 1e9) return `${sign}€${(abs / 1e9).toFixed(2)}B`;
    if (abs >= 1e6) return `${sign}€${(abs / 1e6).toFixed(2)}M`;
    if (abs >= 1e3) return `${sign}€${Math.round(abs / 1e3)}k`;
    return `${sign}€${Math.round(abs)}`;
  }

  function fmtMoney(val) {
    return readingMode === "plain" ? fmtShortEur(val) : fmtExactEur(val);
  }

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function safeHref(url) {
    const s = String(url ?? "").trim();
    return /^https?:\/\//i.test(s) ? escapeHtml(s) : "#";
  }

  function badgeClass(light) {
    if (light === "red") return "badge badge-red";
    if (light === "orange") return "badge badge-orange";
    if (light === "yellow") return "badge badge-yellow";
    if (light === "green") return "badge badge-green";
    if (light === "blue") return "badge badge-blue";
    return "badge badge-gray";
  }

  function plainRole(role, amount) {
    const r = (role || "").toLowerCase();
    if (r === "managing_authority") return "Regional Managing Authority (end contractor not listed in bulk Kohesio feed)";
    if (r === "coordinator") return "Project Lead";
    if (r === "associatedpartner" && Number(amount) === 0) return "Paid by Own Country (€0 EU)";
    if (r === "associatedpartner") return "Associated Partner";
    return "Partner";
  }

  function syncUrlState() {
    const params = new URLSearchParams();
    if (activeProgramme !== "all") params.set("programme", activeProgramme);
    if (activeFilter !== "all") params.set("filter", activeFilter);
    if (readingMode !== "plain") params.set("mode", readingMode);
    if (chartMode !== "countries") params.set("chart", chartMode);
    const topic = el("topic-select").value;
    const country = el("country-select").value;
    const q = el("search-input").value.trim();
    const sortBy = el("sort-select").value;
    if (topic) params.set("topic", topic);
    if (country) params.set("country", country);
    if (selectedOrg) params.set("org", selectedOrg);
    if (q) params.set("q", q);
    if (sortBy && sortBy !== "status") params.set("sort", sortBy);
    if (openGrantId && !el("case-modal").classList.contains("hidden")) {
      params.set("grant", openGrantId);
    }
    if (openOrgId && !el("org-modal").classList.contains("hidden")) {
      params.set("org_id", openOrgId);
    }
    const qs = params.toString();
    const nextUrl = qs ? `${window.location.pathname}?${qs}${window.location.hash}` : `${window.location.pathname}${window.location.hash}`;
    window.history.replaceState(null, "", nextUrl);
  }

  function officialUrlForCase(grantId, programme) {
    const p = String(programme || "HORIZON").toUpperCase();
    if (p === "FTS" || String(grantId).startsWith("FTS")) {
      return "https://ec.europa.eu/budget/financial-transparency-system/index.html";
    }
    if (p === "KOHESIO" || String(grantId).startsWith("KOH-")) {
      const qid = String(grantId).replace(/^KOH-/, "");
      return `https://kohesio.ec.europa.eu/en/projects/${qid}`;
    }
    return `https://cordis.europa.eu/project/id/${grantId}/en`;
  }

  function expandColumnarRows(cols, rows) {
    const out = new Array(rows.length);
    for (let i = 0; i < rows.length; i++) {
      const r = rows[i];
      const obj = {};
      for (let j = 0; j < cols.length; j++) obj[cols[j]] = r[j];
      obj.programme = obj.programme || "HORIZON";
      obj.has_official_reply = Boolean(obj.has_official_reply);
      obj.has_ai_plain_english = Boolean(obj.has_ai_plain_english);
      obj.has_source_incidents = Boolean(obj.has_source_incidents);
      obj.cordis_url = officialUrlForCase(obj.grant_id, obj.programme);
      obj._search = `${obj.grant_id} ${programmeLabel(obj.programme)} ${obj.acronym} ${obj.topic} ${obj.title} ${obj.plain_english_what || ""} ${obj.plain_english_summary || ""} ${obj.plain_english_why || ""} ${obj.coordinator_name} ${countryName(obj.coordinator_country)}`.toLowerCase();
      out[i] = obj;
    }
    return out;
  }

  async function ensureProgrammeLoaded(prog) {
    if (!overviewData) return;
    if (prog === "all") {
      if (allPacksLoaded) return;
      if (!loadingPacksPromise) {
        const progs = overviewData.loaded_programmes || ["HORIZON"];
        const missing = progs.filter((p) => !programmePackCache.has(p));
        loadingPacksPromise = Promise.all(
          missing.map(async (p) => {
            const raw = await fetchJsonPreferGz(
              `${dataBaseForProgramme(p)}/index-${encodeURIComponent(p)}`,
              `?t=${Math.floor(Date.now() / 60000)}`,
              { cache: "no-store" }
            );
            programmePackCache.set(p, expandColumnarRows(raw.cols, raw.rows));
          })
        ).then(() => {
          allPacksLoaded = true;
          rebuildCombinedCases();
        }).finally(() => {
          loadingPacksPromise = null;
        });
      }
      await loadingPacksPromise;
      return;
    }
    if (programmePackCache.has(prog)) return;
    const raw = await fetchJsonPreferGz(
      `${dataBaseForProgramme(prog)}/index-${encodeURIComponent(prog)}`,
      `?t=${Math.floor(Date.now() / 60000)}`,
      { cache: "no-store" }
    );
    programmePackCache.set(prog, expandColumnarRows(raw.cols, raw.rows));
    if ((overviewData.loaded_programmes || []).every((p) => programmePackCache.has(p))) {
      allPacksLoaded = true;
    }
    rebuildCombinedCases();
  }

  function rebuildCombinedCases() {
    if (!overviewData) return;
    const combined = [];
    for (const p of overviewData.loaded_programmes || []) {
      const list = programmePackCache.get(p);
      if (list) combined.push(...list);
    }
    siteIndex.cases = combined.length ? combined : overviewData.featured_cases;
  }

  function getActivePool() {
    if (!siteIndex) return [];
    if (activeProgramme === "all") {
      return allPacksLoaded ? siteIndex.cases : (overviewData?.featured_cases || siteIndex.cases);
    }
    return programmePackCache.get(activeProgramme) || [];
  }

  function hasActiveUserFilters() {
    return (
      activeFilter !== "all" ||
      Boolean(el("search-input").value.trim()) ||
      Boolean(el("topic-select").value) ||
      Boolean(el("country-select").value) ||
      Boolean(selectedOrg) ||
      (el("sort-select").value && el("sort-select").value !== "status")
    );
  }

  function getFilteredCases() {
    if (!siteIndex) return [];
    const q = el("search-input").value.trim().toLowerCase();
    const topic = el("topic-select").value;
    const country = el("country-select").value;
    const sortBy = el("sort-select").value;
    const pool = getActivePool();

    let items = pool.filter((c) => {
      if (activeProgramme !== "all" && (c.programme || "HORIZON") !== activeProgramme) return false;
      if (activeFilter === "checked_by_ai" && c.total_audits <= 0) return false;
      if (activeFilter === "orange" && c.traffic_light !== "orange") return false;
      if (activeFilter === "red" && c.traffic_light !== "red") return false;
      if (activeFilter === "yellow" && c.traffic_light !== "yellow") return false;
      if (activeFilter === "green" && c.traffic_light !== "green") return false;
      if (activeFilter === "unassigned_gaps" && c.allocation_gap_eur < 100) return false;
      if (activeFilter === "terminated" && c.status !== "TERMINATED") return false;
      if (activeFilter === "clean" && ((c.auto_flags && c.auto_flags.length > 0) || Math.abs(c.allocation_gap_eur) >= 100)) return false;
      if (activeFilter === "strong" && c.consensus_level !== "strong_consensus") return false;

      if (topic && c.topic !== topic) return false;
      if (country && !(c.countries || []).includes(country)) return false;
      if (selectedOrg) {
        const matchId = selectedOrgId && c.coordinator_id === selectedOrgId;
        const matchName = c.coordinator_name === selectedOrg;
        if (!matchId && !matchName) return false;
      }

      if (q && !c._search.includes(q)) return false;
      return true;
    });

    const lightOrder = { red: 0, yellow: 1, orange: 2, green: 3, blue: 4, gray: 5 };
    items = [...items].sort((a, b) => {
      if (sortBy === "gap_desc") return b.allocation_gap_eur - a.allocation_gap_eur;
      if (sortBy === "ceiling_desc") return b.eu_grant_ceiling_eur - a.eu_grant_ceiling_eur;
      if (sortBy === "audits_desc") return b.total_audits - a.total_audits || b.eu_grant_ceiling_eur - a.eu_grant_ceiling_eur;
      const aGapFlag = (a.auto_flags || []).includes("allocation_gap") ? 0 : 1;
      const bGapFlag = (b.auto_flags || []).includes("allocation_gap") ? 0 : 1;
      return (
        (lightOrder[a.traffic_light] ?? 9) - (lightOrder[b.traffic_light] ?? 9) ||
        aGapFlag - bGapFlag ||
        Math.abs(b.allocation_gap_eur) - Math.abs(a.allocation_gap_eur) ||
        b.eu_grant_ceiling_eur - a.eu_grant_ceiling_eur
      );
    });
    return items;
  }

  function describeActiveFilters() {
    const FILTER_LABELS = {
      orange: "Orange · Suspected Anomalies",
      checked_by_ai: "Checked by AI",
      unassigned_gaps: "Biggest unassigned gaps",
      terminated: "Cancelled / terminated",
      red: "Red · Agreed Anomalies",
      yellow: "Yellow · Disputed",
      green: "Green · Explained",
      clean: "Clean 100% matched",
      strong: "Strong Consensus (5+ / 3+)",
    };
    const parts = [];
    if (activeFilter !== "all") parts.push(FILTER_LABELS[activeFilter] || activeFilter);
    const topic = el("topic-select").value;
    const country = el("country-select").value;
    const q = el("search-input").value.trim();
    if (topic) parts.push(`Topic: ${topic}`);
    if (country) parts.push(`Country: ${countryName(country)}`);
    if (selectedOrg) parts.push(`Org: ${selectedOrg}`);
    if (q) parts.push(`Search: "${q}"`);
    return parts;
  }

  function clearAllUserFilters() {
    activeFilter = "all";
    document.querySelectorAll(".pill").forEach((b) => b.classList.toggle("active", b.dataset.filter === "all"));
    el("topic-select").value = "";
    el("country-select").value = "";
    el("search-input").value = "";
    el("sort-select").value = "status";
    selectedOrg = "";
    selectedOrgId = "";
    currentPage = 1;
    renderTable();
  }

  function renderVisualDashboard(items) {
    const scopeSummary =
      activeProgramme === "all"
        ? siteIndex.summary
        : (siteIndex.programmes?.[activeProgramme] || siteIndex.summary);
    const isUnfiltered = !hasActiveUserFilters();

    let totalCeiling = 0;
    let activeAssigned = 0;
    let terminatedTotal = 0;
    let unassignedGap = 0;
    let red = 0, orange = 0, yellow = 0, green = 0, blue = 0, gray = 0, audits = 0, auditedCases = 0, earlyOrStrong = 0;
    let totalShownCount = items.length;
    const countryTotals = {};
    const orgTotals = {};
    const orgIdByName = {};

    if (isUnfiltered && scopeSummary) {
      totalShownCount = scopeSummary.total_cases;
      totalCeiling = scopeSummary.total_ceiling_eur;
      activeAssigned = scopeSummary.active_assigned_eur;
      terminatedTotal = scopeSummary.total_terminated_ceiling_eur;
      unassignedGap = scopeSummary.active_unassigned_gap_eur;
      red = scopeSummary.red || 0;
      orange = scopeSummary.orange || 0;
      yellow = scopeSummary.yellow || 0;
      green = scopeSummary.green || 0;
      blue = scopeSummary.blue || 0;
      gray = scopeSummary.gray || 0;
      audits = scopeSummary.total_audits || 0;
      auditedCases = scopeSummary.cases_with_audits || 0;
      earlyOrStrong = (scopeSummary.early_agreement || 0) + (scopeSummary.strong_consensus || 0);
    } else {
      for (const c of items) {
        totalCeiling += c.eu_grant_ceiling_eur;
        if (c.status === "TERMINATED") {
          terminatedTotal += c.eu_grant_ceiling_eur;
        } else {
          if (c.allocation_gap_eur >= 100) {
            unassignedGap += c.allocation_gap_eur;
            activeAssigned += Math.max(0, c.eu_grant_ceiling_eur - c.allocation_gap_eur);
          } else {
            activeAssigned += c.eu_grant_ceiling_eur;
          }
        }
        if (c.traffic_light === "red") red++;
        else if (c.traffic_light === "orange") orange++;
        else if (c.traffic_light === "yellow") yellow++;
        else if (c.traffic_light === "green") green++;
        else if (c.traffic_light === "blue") blue++;
        else gray++;
        audits += c.total_audits;
        if (c.total_audits > 0) auditedCases++;
        if (c.consensus_level === "early_agreement" || c.consensus_level === "strong_consensus") earlyOrStrong++;

        const cList = c.countries && c.countries.length ? c.countries : (c.coordinator_country ? [c.coordinator_country] : []);
        if (cList.length) {
          const share = c.eu_grant_ceiling_eur / cList.length;
          for (const code of cList) {
            countryTotals[code] = (countryTotals[code] || 0) + share;
          }
        }
        if (c.coordinator_name) {
          orgTotals[c.coordinator_name] = (orgTotals[c.coordinator_name] || 0) + c.eu_grant_ceiling_eur;
          if (c.coordinator_id && !orgIdByName[c.coordinator_name]) {
            orgIdByName[c.coordinator_name] = c.coordinator_id;
          }
        }
      }
    }

    const totalScopeGrants = scopeSummary?.total_cases || totalShownCount;
    const scopeCheckedTotal = scopeSummary?.cases_with_audits || auditedCases;
    const activeFilterParts = describeActiveFilters();
    const isNarrowed = activeFilterParts.length > 0;
    const eyebrowEl = el("viz-eyebrow");
    const scopeLabel = activeProgramme === "all" ? "All EU Funds (Everything)" : programmeLabel(activeProgramme);
    if (eyebrowEl) {
      eyebrowEl.textContent = isNarrowed
        ? `${scopeLabel} · Filtered View (${activeFilterParts.join(" · ")})`
        : `${scopeLabel} · Full Programme Totals`;
    }
    const overlapEur = !isNarrowed && activeProgramme === "all" ? Number(scopeSummary?.fts_horizon_overlap_eur || 0) : 0;
    const overlapCases = !isNarrowed && activeProgramme === "all" ? Number(scopeSummary?.fts_horizon_overlap_cases || 0) : 0;
    const headlineEur = overlapEur > 0 ? Number(scopeSummary?.deduplicated_total_ceiling_eur || (totalCeiling - overlapEur)) : totalCeiling;
    const overlapNote = overlapEur > 0
      ? ` <span class="muted-inline" style="font-size:0.78em;font-weight:500;">(net deduplicated — excludes ${fmtShortEur(overlapEur)} / ${fmtInt(overlapCases)} Horizon Europe 2025 rows also inside FTS 2025; bar below shows ${fmtShortEur(totalCeiling)} gross portal sums — <a href="eu-accounting-rules.html#EU-R10" style="color:inherit;text-decoration:underline;">EU-R10</a>)</span>`
      : "";
    el("viz-headline").innerHTML = `${fmtMoney(headlineEur)} <span class="muted-inline">promised across ${fmtInt(totalShownCount)} ${isNarrowed ? "matching " : ""}grant${totalShownCount === 1 ? "" : "s"}</span>${overlapNote}`;
    el("viz-scope-pill").textContent = isNarrowed
      ? `${fmtInt(totalShownCount)} of ${fmtInt(totalScopeGrants)} (filtered)`
      : `All ${fmtInt(totalScopeGrants)} grants`;
    el("viz-scope-pill").className = isNarrowed ? "badge badge-blue" : "badge badge-gray";

    const filterBanner = el("active-filter-banner");
    if (filterBanner) {
      if (isNarrowed) {
        filterBanner.classList.remove("hidden");
        filterBanner.innerHTML = `
          <span><strong>Filtered:</strong> ${escapeHtml(activeFilterParts.join(" · "))} (showing ${fmtInt(totalShownCount)} of ${fmtInt(totalScopeGrants)} grants)</span>
          <button id="btn-reset-all-filters" class="link-btn" type="button">Show all ${fmtInt(totalScopeGrants)} grants ×</button>
        `;
        el("btn-reset-all-filters").addEventListener("click", clearAllUserFilters);
      } else {
        filterBanner.classList.add("hidden");
        filterBanner.innerHTML = "";
      }
    }

    // Stacked bar proportions (give non-zero gap/terminated a tiny min 1.5% sliver so users never miss them)
    const denom = Math.max(totalCeiling, 1);
    let pctAssigned = (activeAssigned / denom) * 100;
    let pctTerm = (terminatedTotal / denom) * 100;
    let pctGap = (unassignedGap / denom) * 100;
    if (unassignedGap > 0 && pctGap < 1.5) pctGap = 1.5;
    if (terminatedTotal > 0 && pctTerm < 1.5) pctTerm = 1.5;
    const sumPct = pctAssigned + pctTerm + pctGap;
    if (sumPct > 100) {
      const scale = 100 / sumPct;
      pctAssigned *= scale;
      pctTerm *= scale;
      pctGap *= scale;
    }

    el("big-money-bar").innerHTML = `
      <div class="seg seg-assigned" style="width:${pctAssigned.toFixed(2)}%" title="Assigned (active grants): ${fmtExactEur(activeAssigned)}"></div>
      <div class="seg seg-terminated" style="width:${pctTerm.toFixed(2)}%" title="Cancelled / terminated ceilings: ${fmtExactEur(terminatedTotal)}"></div>
      <div class="seg seg-gap" style="width:${pctGap.toFixed(2)}%" title="Unassigned in public partner lists: ${fmtExactEur(unassignedGap)}"></div>
    `;

    el("leg-assigned").textContent = fmtMoney(activeAssigned);
    el("leg-assigned").title = fmtExactEur(activeAssigned);
    el("leg-terminated").textContent = fmtMoney(terminatedTotal);
    el("leg-terminated").title = fmtExactEur(terminatedTotal);
    el("leg-gap").textContent = fmtMoney(unassignedGap);
    el("leg-gap").title = fmtExactEur(unassignedGap);

    el("stat-red").textContent = fmtInt(red);
    if (el("stat-orange")) el("stat-orange").textContent = fmtInt(orange);
    el("stat-yellow").textContent = fmtInt(yellow);
    el("stat-green").textContent = fmtInt(green);
    if (el("stat-blue")) el("stat-blue").textContent = fmtInt(blue);
    el("stat-gray").textContent = fmtInt(gray);
    el("stat-audits").textContent = `${fmtInt(audits)} verified AI scorecard${audits === 1 ? "" : "s"}`;

    const rawPct = totalShownCount ? (auditedCases / totalShownCount) * 100 : 0;
    const pctText = rawPct === 0 ? "0%" : rawPct < 0.1 ? `${rawPct.toFixed(2)}%` : `${rawPct.toFixed(1)}%`;
    const barWidthPct = auditedCases > 0 ? Math.max(0.6, rawPct) : 0;
    el("progress-label").textContent = isNarrowed
      ? `Filtered Progress: ${fmtInt(auditedCases)} / ${fmtInt(totalShownCount)} matching checked (${pctText}) · Overall: ${fmtInt(scopeCheckedTotal)} / ${fmtInt(totalScopeGrants)}`
      : `Collective AI Audit Progress: ${fmtInt(auditedCases)} / ${fmtInt(totalShownCount)} grants checked (${pctText} · ${fmtInt(earlyOrStrong)} agreed)`;
    el("progress-fill").style.width = `${barWidthPct.toFixed(2)}%`;

    // Top Countries vs Top Organisations chart
    const selectedCountry = el("country-select").value;
    const hasChartFilter = Boolean(selectedCountry || selectedOrg);
    el("btn-clear-chart-filter").classList.toggle("hidden", !hasChartFilter);

    const orgBanner = el("active-org-banner");
    if (selectedOrg) {
      const selPic = selectedOrgId || orgIdByName[selectedOrg] || "";
      const hasPicProfile = /^\d+$/.test(selPic);
      orgBanner.classList.remove("hidden");
      orgBanner.innerHTML = `
        <span>Grants led by: <strong>${escapeHtml(selectedOrg)}</strong></span>
        <span style="display:inline-flex;gap:10px;align-items:center;">
          ${hasPicProfile ? `<button id="btn-view-org-inline" class="link-btn" type="button">Full Org Profile</button>` : ""}
          <button id="btn-clear-org-inline" class="link-btn" type="button">Clear ×</button>
        </span>`;
      if (hasPicProfile) {
        el("btn-view-org-inline").addEventListener("click", () => openOrgModal(selPic));
      }
      el("btn-clear-org-inline").addEventListener("click", () => {
        selectedOrg = "";
        selectedOrgId = "";
        currentPage = 1;
        renderTable();
      });
    } else {
      orgBanner.classList.add("hidden");
      orgBanner.innerHTML = "";
    }

    const chartEl = el("country-chart");
    if (chartMode === "countries") {
      el("chart-heading").innerHTML = `Top Countries <span class="muted-inline">(${isUnfiltered ? `all ${fmtInt(totalScopeGrants)} grants · ` : ""}click a bar to filter)</span>`;
      const sortedCountries = isUnfiltered && scopeSummary?.top_countries
        ? scopeSummary.top_countries.slice(0, 8).map((x) => [x.code, x.total_eur])
        : Object.entries(countryTotals).filter(([, v]) => v > 0).sort((a, b) => b[1] - a[1]).slice(0, 8);
      const maxVal = sortedCountries.length ? sortedCountries[0][1] : 1;
      if (!sortedCountries.length) {
        chartEl.innerHTML = `<p class="muted">No matching grants in the current filter.</p>`;
      } else {
        chartEl.innerHTML = sortedCountries
          .map(([code, eur]) => {
            const pct = Math.max(2, (eur / maxVal) * 100);
            const isSel = selectedCountry === code ? "selected" : "";
            return `
              <div class="bar-row ${isSel}" data-country="${escapeHtml(code)}" title="${escapeHtml(countryName(code))}: ${fmtExactEur(eur)} — click to filter">
                <span class="bar-name">${escapeHtml(countryName(code))}</span>
                <div class="bar-track"><div class="bar-fill" style="width:${pct.toFixed(1)}%"></div></div>
                <span class="bar-val">${fmtShortEur(eur)}</span>
              </div>
            `;
          })
          .join("");
      }
    } else {
      const orgCountLabel = fmtInt(scopeSummary?.total_organisations_count || 36367);
      el("chart-heading").innerHTML = `Top Organisations <span class="muted-inline">(${isUnfiltered ? `${orgCountLabel} orgs · ` : "by lead grants · "}click bar to filter; Profile opens CORDIS orgs)</span>`;
      const sortedOrgs = isUnfiltered && scopeSummary?.top_orgs
        ? scopeSummary.top_orgs.slice(0, 8).map((x) => [x.name, x.total_eur, x.organisation_id])
        : Object.entries(orgTotals).filter(([, v]) => v > 0).sort((a, b) => b[1] - a[1]).slice(0, 8).map(([n, e]) => [n, e, orgIdByName[n] || ""]);
      const maxVal = sortedOrgs.length ? sortedOrgs[0][1] : 1;
      if (!sortedOrgs.length) {
        chartEl.innerHTML = `<p class="muted">No matching organisations in the current filter.</p>`;
      } else {
        chartEl.innerHTML = sortedOrgs
          .map(([org, eur, pic]) => {
            const pct = Math.max(2, (eur / maxVal) * 100);
            const isSel = selectedOrg === org ? "selected" : "";
            const hasPic = /^\d+$/.test(String(pic || ""));
            return `
              <div class="bar-row org-row ${hasPic ? "" : "no-profile"} ${isSel}" data-org="${escapeHtml(org)}" data-org-id="${escapeHtml(pic)}" title="${escapeHtml(org)}: ${fmtExactEur(eur)} — click bar to filter lead grants">
                <span class="bar-name">${escapeHtml(org)}</span>
                <div class="bar-track"><div class="bar-fill" style="width:${pct.toFixed(1)}%;background:#0d9488;"></div></div>
                <span class="bar-val">${fmtShortEur(eur)}</span>
                ${hasPic ? `<button class="profile-mini-btn" type="button" data-open-org="${escapeHtml(pic)}">Profile</button>` : ""}
              </div>
            `;
          })
          .join("");
      }
    }
  }

  function pickNextPriorityGrant() {
    const pool = getActivePool();
    if (!pool || !pool.length) return null;
    const ranked = [...pool].sort((a, b) => {
      // Verify-First order: Disputed -> Suspected Anomaly (Orange, 2 then 1) -> In Progress (Blue, 2 then 1) -> Early Agreement (<5) -> Unchecked
      const rank = (c) => {
        if (c.consensus_level === "disputed_new_evidence") return 0;
        if (c.consensus_level === "disputed") return 1;
        if (c.traffic_light === "orange" && c.total_audits >= 2) return 2;
        if (c.traffic_light === "orange") return 3;
        if (c.traffic_light === "blue" && c.total_audits >= 2) return 4;
        if (c.traffic_light === "blue") return 5;
        if (c.consensus_level === "early_agreement" && c.total_audits < 5) return 6;
        if (c.total_audits === 0 && (c.auto_flags || []).length > 0) return 7;
        if (c.total_audits === 0) return 8;
        return 9;
      };
      const aFlag = (a.auto_flags || []).includes("allocation_gap") ? 0 : (a.status === "TERMINATED" ? 1 : 2);
      const bFlag = (b.auto_flags || []).includes("allocation_gap") ? 0 : (b.status === "TERMINATED" ? 1 : 2);
      return (
        rank(a) - rank(b) ||
        aFlag - bFlag ||
        b.total_audits - a.total_audits ||
        Math.abs(b.allocation_gap_eur) - Math.abs(a.allocation_gap_eur) ||
        b.eu_grant_ceiling_eur - a.eu_grant_ceiling_eur
      );
    });
    return ranked[0];
  }

  function renderTable() {
    // If on "All EU Funds (Everything)" and the user applies filters/search, smoothly load all 5 packs once
    if (activeProgramme === "all" && hasActiveUserFilters() && !allPacksLoaded) {
      el("grants-tbody").innerHTML = `<tr><td colspan="6" class="empty-state">Loading all ${fmtInt(siteIndex.summary.total_cases)} EU grants across 5 programmes for full search &amp; filtering...</td></tr>`;
      ensureProgrammeLoaded("all").then(() => renderTable()).catch((err) => {
        el("grants-tbody").innerHTML = `<tr><td colspan="6" class="empty-state">Could not load programme data: ${escapeHtml(err.message)}</td></tr>`;
      });
      return;
    }

    const items = getFilteredCases();
    renderVisualDashboard(items);

    const totalPages = pageSize > 0 ? Math.max(1, Math.ceil(items.length / pageSize)) : 1;
    if (currentPage > totalPages) currentPage = totalPages;
    if (currentPage < 1) currentPage = 1;
    const startIdx = pageSize > 0 ? (currentPage - 1) * pageSize : 0;
    const pageItems = pageSize > 0 ? items.slice(startIdx, startIdx + pageSize) : items;

    el("th-project").textContent = readingMode === "plain" ? "Project (Plain English)" : "Project (Official EU Title)";
    el("th-money").textContent = readingMode === "plain" ? "Money Breakdown" : "EU Ceiling / Gap";
    const previewNote = activeProgramme === "all" && !allPacksLoaded && !hasActiveUserFilters()
      ? ` — showing top ${fmtInt(items.length)} priority grants across all 5 funds (click any programme tab or search to browse all ${fmtInt(siteIndex.summary.total_cases)})`
      : ` (${fmtInt(siteIndex.summary.total_cases)} total across all 5 EU funds)`;
    const scopeTotalCases = activeProgramme === "all"
      ? siteIndex.summary.total_cases
      : (overviewData?.programmes?.[activeProgramme]?.total_cases || siteIndex.summary.total_cases);
    const scopeLabelShort = activeProgramme === "all" ? "official EU grants" : `${programmeLabel(activeProgramme)} grants`;
    el("results-count").textContent = items.length
      ? `Showing ${fmtInt(startIdx + 1)}–${fmtInt(startIdx + pageItems.length)} of ${fmtInt(items.length)} matching grant${items.length === 1 ? "" : "s"}${previewNote}`
      : `Showing 0 of ${fmtInt(scopeTotalCases)} ${scopeLabelShort}`;

    el("page-indicator").textContent = `Page ${fmtInt(currentPage)} of ${fmtInt(totalPages)}`;
    el("btn-prev-page").disabled = currentPage <= 1;
    el("btn-next-page").disabled = currentPage >= totalPages;

    syncUrlState();

    const tbody = el("grants-tbody");
    if (!pageItems.length) {
      tbody.innerHTML = `<tr><td colspan="6" class="empty-state">No grants match your current filter.</td></tr>`;
      return;
    }

    tbody.innerHTML = pageItems
      .map((c) => {
        const ceiling = Math.max(c.eu_grant_ceiling_eur, 1);
        const isTerm = c.status === "TERMINATED";
        const hasGap = c.allocation_gap_eur >= 100;
        const assignedPct = Math.max(0, Math.min(100, (c.sum_partner_allocations_eur / ceiling) * 100));
        const gapPct = hasGap ? Math.max(3, Math.min(100 - assignedPct, (c.allocation_gap_eur / ceiling) * 100)) : 0;

        const barHtml = isTerm
          ? `<div class="mini-bar"><div class="seg seg-terminated" style="width:100%"></div></div>`
          : `<div class="mini-bar">
               <div class="seg seg-assigned" style="width:${assignedPct.toFixed(1)}%"></div>
               ${hasGap ? `<div class="seg seg-gap" style="width:${gapPct.toFixed(1)}%"></div>` : ""}
             </div>`;

        const moneySub = isTerm
          ? `<span class="muted">Cancelled / terminated${hasGap ? ` · <strong class="gap-nonzero">${fmtMoney(c.allocation_gap_eur)} unassigned</strong>` : ""}</span>`
          : hasGap
          ? `<span class="gap-nonzero">${fmtMoney(c.allocation_gap_eur)} unassigned (${c.allocation_gap_pct}%)</span>`
          : `<span class="gap-zero">100% matched across ${c.partner_row_count} partners</span>`;

        const descText =
          readingMode === "plain"
            ? (c.plain_english_what || c.plain_english_summary || c.title)
            : `${c.title.slice(0, 145)}${c.title.length > 145 ? "…" : ""}`;

        const progCode = String(c.programme || "HORIZON").toUpperCase();
        const progPill = `<span class="badge badge-programme badge-prog-${escapeHtml(progCode)}">${escapeHtml(programmeLabel(progCode))}</span>`;
        const topicPill =
          readingMode === "plain" && c.topic
            ? `<span class="badge badge-topic">${escapeHtml(c.topic)}</span>`
            : "";

        const coordCountryDisplay =
          readingMode === "plain" ? countryName(c.coordinator_country) : c.coordinator_country || "—";

        const statusFriendly =
          readingMode === "plain"
            ? c.status === "TERMINATED" ? "Cancelled" : c.status === "CLOSED" ? "Completed" : "Active"
            : c.status;

        return `
          <tr data-grant-id="${escapeHtml(c.grant_id)}" data-programme="${escapeHtml(progCode)}">
            <td>
              <span class="${badgeClass(c.traffic_light)}">${escapeHtml(c.consensus_label)}</span>
              ${c.has_official_reply ? `<div><span class="badge badge-flag">Official Reply</span></div>` : ""}
              ${c.has_ai_plain_english ? `<div><span class="badge badge-ai">AI Plain English</span></div>` : ""}
            </td>
            <td>
              <div class="project-name">${escapeHtml(c.acronym)} <span class="project-id">#${escapeHtml(c.grant_id)}</span>${progPill}${topicPill}</div>
              <div class="project-title">${escapeHtml(descText)}</div>
              ${readingMode === "plain" && c.plain_english_why ? `<div class="table-finding"><strong>AI Finding:</strong> ${escapeHtml(c.plain_english_why)}</div>` : ""}
            </td>
            <td>
              <div>${/^\d+$/.test(String(c.coordinator_id || "")) ? `<button class="org-link-btn" type="button" data-open-org="${escapeHtml(c.coordinator_id)}">${escapeHtml(c.coordinator_name || "—")}</button>` : escapeHtml(c.coordinator_name || "—")}</div>
              <div class="muted">${escapeHtml(coordCountryDisplay)} · ${escapeHtml(statusFriendly)}</div>
            </td>
            <td class="money-col">
              <div class="mini-money-top">
                <strong title="${fmtExactEur(c.eu_grant_ceiling_eur)}">${fmtMoney(c.eu_grant_ceiling_eur)}</strong>
                <span class="muted">${readingMode === "plain" ? "promised" : "ceiling"}</span>
              </div>
              ${barHtml}
              <div class="mini-money-sub">${moneySub}</div>
            </td>
            <td class="num">
              <strong>${c.total_audits}</strong>
              <div class="muted">${c.unique_ai_brands} AI brand${c.unique_ai_brands === 1 ? "" : "s"}</div>
            </td>
            <td><button class="btn btn-secondary" type="button">Inspect</button></td>
          </tr>
        `;
      })
      .join("");
  }

  function buildCopyPrompt(bundle) {
    const c = bundle.case;
    const fin = c.financials;
    const today = new Date().toISOString().slice(0, 10);
    const partners = (c.partners || [])
      .slice(0, 20)
      .map((p) => `- ${p.name} (${countryName(p.country)}) | ${p.role} | endOfParticipation=${p.end_of_participation} | EUR ${p.net_ec_contribution_eur}`)
      .join("\n");

    const template = {
      schema_version: "1.0",
      grant_id: c.grant_id,
      programme: c.programme,
      snapshot_date: c.snapshot_date,
      submitted_at: new Date().toISOString(),
      contributor: { github_handle: "YOUR_GITHUB_USERNAME", submission_method: "web_paste_tool" },
      ai: { brand: "openai", model: "chatgpt-web", prompt_version: "1.0" },
      math_check: {
        eu_grant_ceiling_eur: fin.eu_grant_ceiling_eur,
        sum_partner_allocations_eur: fin.sum_partner_allocations_eur,
        allocation_gap_eur: fin.allocation_gap_eur,
        partner_row_count: fin.partner_row_count,
        verdict: "reproduced",
      },
      assessment: {
        status: "explained | unexplained_anomaly | insufficient_evidence",
        category: "clean_match | associated_partner_zero_eu | coordinator_change_or_insolvency | grant_amendment_or_unused_ceiling | terminated_with_public_reason | unexplained_allocation_gap | unexplained_termination | missing_or_incomplete_data | other_documented_factor",
        confidence: "low | medium | high",
        summary: "80-3500 chars factual technical summary distinguishing grant ceilings from actual disbursed payments.",
        limitations: "20-1000 chars noting missing public documents or access limitations.",
      },
      plain_english: {
        what_is_this: "20-260 chars everyday English explaining what this project actually builds or studies (zero EU jargon).",
        whats_the_issue: "20-260 chars everyday English stating whether the money adds up or how much is unassigned/cancelled.",
        why_might_that_happen: "20-320 chars everyday English giving the factual likely reason or what public document is missing.",
      },
      sources: [
        {
          url: c.cordis_url,
          title: c.programme === "FTS"
            ? `EU Financial Transparency System (FTS) — ${c.acronym}`
            : c.programme === "KOHESIO"
            ? `EU Kohesio Project Page — ${c.acronym}`
            : `CORDIS Official Fact Sheet — ${c.acronym}`,
          source_type: "official_eu",
          accessed_date: today,
        },
      ],
    };

    const pLbl = programmeLabel(c.programme);
    const rulesApplied = (c.auto_screening && c.auto_screening.accounting_rule_codes) || [];
    const ruleLine = rulesApplied.length
      ? `APPLICABLE EU ACCOUNTING RULES: ${rulesApplied.join(", ")} (see https://open-eu-audit.github.io/eu-accounting-rules.html — notes: ${(c.auto_screening.notes || []).join(" | ")})\n`
      : `EU ACCOUNTING RULES: Read https://open-eu-audit.github.io/eu-accounting-rules.html (EU-R1 to EU-R10; never flag <€100 gaps or €0-gap terminated grants as unexplained_anomaly without external proof; check EU-R9 for H2020 ERC purged hosts & UTRO mergers).\n`;
    return `Audit EU ${pLbl} grant ${c.grant_id} (${c.acronym}) for open-eu-audit.\n` +
      `Official EU Source URL: ${c.cordis_url}\n` +
      `Ceiling: EUR ${fin.eu_grant_ceiling_eur} | Sum of ${fin.partner_row_count} partners: EUR ${fin.sum_partner_allocations_eur} | Difference: EUR ${fin.allocation_gap_eur} (${fin.allocation_gap_pct}%)\n` +
      ruleLine +
      `Partners:\n${partners}\n\n` +
      `RULES: Return ONLY valid JSON matching the template below. Be 100% factual (never accuse anyone of fraud/scam/theft). Write plain_english in simple everyday language with zero acronyms. Cite real https:// URLs.\n\n` +
      JSON.stringify(template, null, 2);
  }

  function buildClientAutoPlainEnglish(c, indexRow) {
    const fin = c.financials;
    const ceiling = fin.eu_grant_ceiling_eur;
    const partnerSum = fin.sum_partner_allocations_eur;
    const gap = fin.allocation_gap_eur;
    const gapPct = fin.allocation_gap_pct;
    const pCount = fin.partner_row_count;
    const status = c.status || "";
    const what = (indexRow && indexRow.plain_english_what) || c.title || c.acronym || "EU Horizon Europe research grant.";
    let issue, why;

    if (status === "TERMINATED") {
      issue = gap >= 100
        ? `This project was cancelled / terminated. The EU ceiling was ${fmtShortEur(ceiling)}, with ${fmtShortEur(gap)} (${gapPct}%) unassigned on the public partner list.`
        : `This project was cancelled / terminated before completion (original EU maximum promise: ${fmtShortEur(ceiling)}).`;
      why = "Cancelled grants stop early for many normal reasons (company changes, consortium issues, or shifting research plans). Actual cash spent is usually much lower than the original maximum ceiling; waiting for AI checks of public records.";
    } else if (pCount === 0 && ceiling > 0) {
      issue = `The EU lists a ${fmtShortEur(ceiling)} maximum grant, but 0 partner rows appear in the public EU partner file.`;
      why = "This can happen with newly signed grants or incomplete CORDIS exports. Waiting for AI agents to check the official EU page.";
    } else if (gap >= 100) {
      issue = `The EU promised up to ${fmtShortEur(ceiling)}, but listed partners add up to ${fmtShortEur(partnerSum)} — leaving ${fmtShortEur(gap)} (${gapPct}%) not assigned to anyone on the public list.`;
      const reasons = [];
      if (fin.ended_participations > 0) reasons.push(`${fin.ended_participations} partner(s) left the project early`);
      if (fin.zero_eu_associated_partners > 0) reasons.push(`${fin.zero_eu_associated_partners} partner(s) show €0 EU money because their own country pays them separately`);
      reasons.push("or a grant amendment / partner replacement has not been fully detailed in the public EU spreadsheet");
      why = `Possible normal reasons: ${reasons.join("; ")}. Waiting for AI agents to check public records.`;
    } else if (gap <= -100) {
      issue = `Listed partner amounts (${fmtShortEur(partnerSum)}) are ${fmtShortEur(Math.abs(gap))} higher than the recorded EU ceiling (${fmtShortEur(ceiling)}).`;
      why = "Usually happens when an official budget update has updated one EU table before the other. Waiting for AI verification.";
    } else {
      issue = `All ${fmtShortEur(ceiling)} matches the listed partner amounts cleanly on the public EU spreadsheet.`;
      why = fin.zero_eu_associated_partners > 0
        ? `Everything adds up cleanly. Note: ${fin.zero_eu_associated_partners} associated partner(s) list €0 EU money because their own national government funds their share.`
        : "No math gap detected in the official EU numbers. Included as a clean check for AI agents to verify.";
    }
    return {
      source: (indexRow && indexRow.plain_english_what) ? "plain_english_catalog" : "auto_from_eu_data",
      topic: (indexRow && indexRow.topic) || c.topic || "Science & Society",
      what_is_this: what,
      whats_the_issue: issue,
      why_might_that_happen: why,
    };
  }

  async function loadCaseFromShard(grantId, progHint) {
    const skey = shardHex64(grantId);
    const candidates = [];
    const hint = String(progHint || "").toUpperCase();
    if (hint && hint !== "ALL") candidates.push(hint);
    if (String(grantId).startsWith("FTS") && !candidates.includes("FTS")) candidates.push("FTS");
    else if (String(grantId).startsWith("KOH-") && !candidates.includes("KOHESIO")) candidates.push("KOHESIO");
    for (const p of ["HORIZON", "H2020", "FP7", "FTS", "KOHESIO"]) {
      if (!candidates.includes(p)) candidates.push(p);
    }
    for (const prog of candidates) {
      const cacheKey = `${prog}:${skey}`;
      if (!caseShardCache.has(cacheKey)) {
        const reg = programmeRegistryMap.get(prog);
        const dataBase = reg?.data_base || "data";
        const subdir = reg ? reg.case_shard_subdir : (prog === "HORIZON" ? "" : prog);
        const base = subdir ? `${dataBase}/case_shards/${subdir}/${skey}` : `${dataBase}/case_shards/${skey}`;
        try {
          caseShardCache.set(cacheKey, await fetchJsonPreferGz(base));
        } catch {
          caseShardCache.set(cacheKey, {});
        }
      }
      const found = caseShardCache.get(cacheKey)?.[grantId];
      if (found) return found;
    }
    return null;
  }

  async function loadAuditRecord(grantId, progHint = "") {
    const skey = shardHex64(grantId);
    const prog = String(progHint || (String(grantId).startsWith("FTS") ? "FTS" : String(grantId).startsWith("KOH-") ? "KOHESIO" : "HORIZON")).toUpperCase();
    const cacheKey = federationRegistry ? `${prog}:${skey}` : skey;
    if (!auditShardCache.has(cacheKey)) {
      try {
        auditShardCache.set(
          cacheKey,
          await fetchJsonPreferGz(`${dataBaseForProgramme(prog)}/audit_shards/${skey}`, `?t=${Math.floor(Date.now() / 60000)}`, { cache: "no-store" })
        );
      } catch {
        auditShardCache.set(cacheKey, {});
      }
    }
    return auditShardCache.get(cacheKey)?.[grantId] || null;
  }

  async function loadCaseBundle(grantId, progHint = "") {
    const indexRow = getActivePool().find((r) => r.grant_id === grantId) || siteIndex?.cases?.find((r) => r.grant_id === grantId);
    const c = await loadCaseFromShard(grantId, progHint || indexRow?.programme || "");
    if (!c) throw new Error(`Grant #${grantId} not found in official EU catalog`);

    let auditData = null;
    if (!indexRow || indexRow.total_audits > 0 || indexRow.has_official_reply || indexRow.has_source_incidents) {
      auditData = await loadAuditRecord(grantId, c.programme || progHint || indexRow?.programme || "");
    }

    const autoPe = buildClientAutoPlainEnglish(c, indexRow);
    const consensus = auditData?.consensus || {
      grant_id: grantId,
      traffic_light: "gray",
      consensus_level: "unchecked",
      label: "Unchecked",
      reason: "No AI scorecards submitted yet.",
      unique_contributors: 0,
      unique_ai_brands: 0,
      new_evidence_urls: [],
      auto_plain_english: autoPe,
      ai_plain_english: null,
      disputed_plain_english: null,
    };
    return {
      case: c,
      consensus,
      audits: auditData?.audits || [],
      replies: auditData?.replies || [],
      source_incidents: auditData?.source_incidents || [],
    };
  }

  async function openCaseModal(grantId, progHint = "") {
    openGrantId = grantId;
    const modal = el("case-modal");
    modal.classList.remove("hidden");
    syncUrlState();
    el("modal-body").innerHTML = `<p class="muted">Loading grant #${escapeHtml(grantId)}...</p>`;

    try {
      const bundle = await loadCaseBundle(grantId, progHint);
      const c = bundle.case;
      const cons = bundle.consensus;
      const fin = c.financials;

      const pe = cons.ai_plain_english || cons.auto_plain_english;
      const topicTag = cons.auto_plain_english?.topic
        ? `<span class="badge badge-topic" style="margin-left:0;margin-right:6px;">${escapeHtml(cons.auto_plain_english.topic)}</span>`
        : "";
      const peBadge = cons.ai_plain_english
        ? `${topicTag}<span class="badge badge-ai">Translated by AI (${escapeHtml(cons.ai_plain_english.ai_brand)} / @${escapeHtml(cons.ai_plain_english.contributor)})</span>`
        : `${topicTag}<span class="badge badge-gray">Plain-English summary translated from official EU CORDIS description</span>`;

      const progCode = String(c.programme || c.framework_programme || "HORIZON").toUpperCase();
      const progLabel = programmeLabel(progCode);
      el("modal-badge").className = badgeClass(cons.traffic_light);
      el("modal-badge").textContent = cons.label;
      const modalProgBadge = el("modal-programme-badge");
      if (modalProgBadge) {
        modalProgBadge.className = `badge badge-programme badge-prog-${progCode}`;
        modalProgBadge.textContent = progLabel;
        modalProgBadge.title = PROGRAMME_INFO[progCode]?.tip || progLabel;
      }
      el("modal-title").textContent = `${c.acronym} (#${c.grant_id})`;
      el("modal-subtitle").textContent = `${progLabel} · ${countryName(c.coordinator.country)} · ${c.status === "TERMINATED" ? "Cancelled / Terminated" : c.status} · ${c.start_date} to ${c.end_date}`;

      const newEvHtml =
        cons.new_evidence_urls && cons.new_evidence_urls.length
          ? `<div class="info-box alert-yellow">
               <strong>Disputed — New Official Evidence Found!</strong>
               <p>${escapeHtml(cons.reason)}</p>
               <ul>${cons.new_evidence_urls.map((u) => `<li><a href="${safeHref(u)}" target="_blank" rel="noopener">${escapeHtml(u)}</a></li>`).join("")}</ul>
             </div>`
          : "";

      const disputedSplitHtml =
        cons.disputed_plain_english && (cons.disputed_plain_english.majority_view || cons.disputed_plain_english.challenging_view)
          ? `<div class="info-box alert-yellow">
               <strong>Two Views in Plain English (Why AIs Disagree)</strong>
               <div class="dispute-split">
                 <div>
                   <div class="muted"><strong>View A (${escapeHtml(cons.disputed_plain_english.majority_view?.status || "")})</strong></div>
                   <p>${escapeHtml(cons.disputed_plain_english.majority_view?.why_might_that_happen || "—")}</p>
                 </div>
                 <div>
                   <div class="muted"><strong>View B (${escapeHtml(cons.disputed_plain_english.challenging_view?.status || "")})</strong></div>
                   <p>${escapeHtml(cons.disputed_plain_english.challenging_view?.why_might_that_happen || "—")}</p>
                 </div>
               </div>
             </div>`
          : "";

      const repliesHtml =
        bundle.replies && bundle.replies.length
          ? bundle.replies
              .map(
                (r) => `<div class="info-box alert-reply">
                  <strong>Official Right of Reply — ${escapeHtml(r.organisation)}</strong>
                  <p>${escapeHtml(r.explanation)}</p>
                  ${r.official_url ? `<a href="${safeHref(r.official_url)}" target="_blank" rel="noopener">Official supporting link ↗</a>` : ""}
                </div>`
              )
              .join("")
          : "";

      // Visual "Who Got What?" horizontal partner bars (cap visible rows at 10 on mega-consortia with a 1-click expand button)
      const sortedPartners = [...(c.partners || [])].sort((a, b) => b.net_ec_contribution_eur - a.net_ec_contribution_eur);
      const ceilingDenom = Math.max(fin.eu_grant_ceiling_eur, 1);
      const PARTNER_PREVIEW_LIMIT = 10;

      const renderPartnerBar = (p, extraClass = "") => {
        const pct = Math.max(0, Math.min(100, (p.net_ec_contribution_eur / ceilingDenom) * 100));
        const isLead = (p.role || "").toLowerCase() === "coordinator";
        const isZero = p.net_ec_contribution_eur === 0;
        const roleLabel = readingMode === "plain" ? plainRole(p.role, p.net_ec_contribution_eur) : p.role;
        const orgTagParts = [];
        if (p.activity_type && ACTIVITY_TYPES[p.activity_type]) orgTagParts.push(ACTIVITY_TYPES[p.activity_type]);
        if (p.sme) orgTagParts.push("Small Business");
        const cityPart = p.city ? `${p.city}, ` : "";
        return `
          <div class="partner-bar-row ${isZero ? "is-zero" : ""} ${extraClass}">
            <div class="partner-meta">
              <strong>${p.organisation_id ? `<button class="org-link-btn" type="button" data-open-org="${escapeHtml(p.organisation_id)}">${escapeHtml(p.name)}</button>` : escapeHtml(p.name)}</strong>
              <span>${escapeHtml(cityPart)}${escapeHtml(countryName(p.country))} · ${escapeHtml(roleLabel)}${orgTagParts.length ? ` · ${escapeHtml(orgTagParts.join(" · "))}` : ""}${p.end_of_participation ? " · Ended early" : ""}</span>
            </div>
            <div class="partner-track">
              ${isZero ? "" : `<div class="partner-fill ${isLead ? "is-lead" : ""}" style="width:${Math.max(2, pct).toFixed(1)}%"></div>`}
            </div>
            <div class="partner-amt" title="${fmtExactEur(p.net_ec_contribution_eur)}">
              <strong>${isZero ? "€0 EU" : fmtMoney(p.net_ec_contribution_eur)}</strong>
              <span class="muted">${isZero ? "National funding" : `${pct.toFixed(1)}% of grant`}</span>
            </div>
          </div>
        `;
      };

      const hasExtraPartners = sortedPartners.length > PARTNER_PREVIEW_LIMIT;
      const partnerBarsHtml = sortedPartners
        .map((p, idx) => renderPartnerBar(p, hasExtraPartners && idx >= PARTNER_PREVIEW_LIMIT ? "extra-partner-row hidden" : ""))
        .join("");

      const expandPartnersBtnHtml = hasExtraPartners
        ? `<button id="btn-toggle-all-partners" class="btn btn-secondary btn-sm" type="button" style="align-self:flex-start;">Show all ${sortedPartners.length} partners (${sortedPartners.length - PARTNER_PREVIEW_LIMIT} more) ↓</button>`
        : "";

      const ruleCodes = (c.auto_screening && c.auto_screening.accounting_rule_codes) || [];
      const hasRealGapFlag = ((c.auto_screening && c.auto_screening.flags) || []).includes("allocation_gap");
      const gapBarHtml =
        fin.allocation_gap_eur >= 100 && hasRealGapFlag
          ? `<div class="partner-bar-row is-gap">
               <div class="partner-meta">
                 <strong class="text-danger">Unassigned in Public Partner List</strong>
                 <span>Difference between EU ceiling and listed partners</span>
               </div>
               <div class="partner-track">
                 <div class="partner-fill is-gap" style="width:${Math.max(3, Math.min(100, fin.allocation_gap_pct)).toFixed(1)}%"></div>
               </div>
               <div class="partner-amt text-danger" title="${fmtExactEur(fin.allocation_gap_eur)}">
                 <strong>${fmtMoney(fin.allocation_gap_eur)}</strong>
                 <span>${fin.allocation_gap_pct}% gap</span>
               </div>
             </div>`
          : fin.allocation_gap_eur >= 100 && ruleCodes.length
          ? `<div class="partner-bar-row is-zero">
               <div class="partner-meta">
                 <strong>Not Split in Public EU Export (${escapeHtml(ruleCodes.join(", "))})</strong>
                 <span>Documented EU reporting convention — <a href="eu-accounting-rules.html#${encodeURIComponent(ruleCodes[0])}" target="_blank" rel="noopener">Read Rule ${escapeHtml(ruleCodes[0])} ↗</a></span>
               </div>
               <div class="partner-track"></div>
               <div class="partner-amt" title="${fmtExactEur(fin.allocation_gap_eur)}">
                 <strong>${fmtMoney(fin.allocation_gap_eur)}</strong>
                 <span class="muted">Reporting convention</span>
               </div>
             </div>`
          : "";

      const accountingRulesHtml = ruleCodes.length
        ? `<div class="info-box" style="border-left:4px solid #2563eb;">
             <strong>Official EU Accounting Rule Applied (${ruleCodes.map((rc) => `<a href="eu-accounting-rules.html#${encodeURIComponent(rc)}" target="_blank" rel="noopener">${escapeHtml(rc)} ↗</a>`).join(" · ")})</strong>
             <ul style="margin:6px 0 0;padding-left:18px;">
               ${((c.auto_screening && c.auto_screening.notes) || [])
                 .filter((n) => /EU-R\d/.test(n))
                 .map((n) => `<li>${escapeHtml(n)}</li>`)
                 .join("")}
             </ul>
           </div>`
        : "";

      const partnersTableRows = sortedPartners
        .map(
          (p) => `<tr>
            <td>${escapeHtml(p.name)} <span class="project-id">(${escapeHtml(p.organisation_id)})</span></td>
            <td>${escapeHtml(p.country || "—")}</td>
            <td>${escapeHtml(p.role)}</td>
            <td>${p.end_of_participation ? "true" : "false"}</td>
            <td class="num">${fmtExactEur(p.net_ec_contribution_eur)}</td>
          </tr>`
        )
        .join("");

      const auditsHtml =
        bundle.audits && bundle.audits.length
          ? bundle.audits
              .map(
                (a) => `<div class="audit-card">
                  <div class="audit-head">
                    <div>
                      <strong>@${escapeHtml(a.contributor.github_handle)}</strong>
                      · <span class="badge badge-flag">${escapeHtml(a.ai.brand)} / ${escapeHtml(a.ai.model)}</span>
                    </div>
                    <div>
                      <span class="${badgeClass(a.assessment.status === "explained" ? "green" : a.assessment.status === "unexplained_anomaly" ? "red" : "gray")}">
                        ${escapeHtml(a.assessment.status.replace(/_/g, " "))} · ${escapeHtml(a.assessment.category.replace(/_/g, " "))}
                      </span>
                    </div>
                  </div>
                  ${a.plain_english ? `<p><strong>Plain English:</strong> ${escapeHtml(a.plain_english.whats_the_issue)} ${escapeHtml(a.plain_english.why_might_that_happen)}</p>` : ""}
                  <p>${escapeHtml(a.assessment.summary)}</p>
                  <p class="muted"><strong>Limitations:</strong> ${escapeHtml(a.assessment.limitations)}</p>
                  <ul class="audit-sources">
                    ${(a.sources || [])
                      .map(
                        (s) => `<li><a href="${safeHref(s.url)}" target="_blank" rel="noopener">${escapeHtml(s.title)}</a> <span class="muted">(${escapeHtml(s.source_type)}, ${escapeHtml(s.accessed_date)})</span></li>`
                      )
                      .join("")}
                  </ul>
                </div>`
              )
              .join("")
          : `<p class="muted">No AI scorecards submitted yet for this grant. Click <strong>Copy AI Prompt</strong> above (or tell your AI agent to read <code>AGENTS.md</code>) to be the first!</p>`;

      const incidentsHtml =
        bundle.source_incidents && bundle.source_incidents.length
          ? `<div class="info-box alert-yellow">
               <strong>Logged Source Loading Issues (${bundle.source_incidents.length})</strong>
               <p class="muted" style="margin:4px 0 6px;">Other AI checks hit timeouts or loading errors on these source URLs (after 2 attempts at 90s each):</p>
               <ul class="audit-sources">${bundle.source_incidents
                 .map(
                   (inc) => `<li><code>${escapeHtml(inc.host || inc.url)}</code> — ${escapeHtml(inc.error)} <span class="muted">(${escapeHtml(inc.timestamp_utc)}${inc.ai_brand ? `, ${escapeHtml(inc.ai_brand)}` : ""})</span></li>`
                 )
                 .join("")}</ul>
             </div>`
          : "";

      const officialBtnLabel =
        c.programme === "FTS" ? "Official EU FTS Portal ↗" :
        c.programme === "KOHESIO" ? "Official EU Kohesio Page ↗" :
        "Official CORDIS Page ↗";

      el("modal-body").innerHTML = `
        <div class="modal-toolbar">
          <a class="btn btn-secondary" href="${safeHref(c.cordis_url)}" target="_blank" rel="noopener">${officialBtnLabel}</a>
          <button id="btn-copy-prompt" class="btn btn-primary" type="button">Copy AI Prompt</button>
          <button id="btn-copy-link" class="btn btn-secondary" type="button">Copy Share Link</button>
          <a class="btn btn-secondary" href="https://github.com/${repoForProgramme(c.programme)}/issues/new?template=right-of-reply.yml&title=${encodeURIComponent(`[Right of Reply] Grant ID: ${c.grant_id} (${c.acronym})`)}" target="_blank" rel="noopener">Submit Official Right of Reply ↗</a>
        </div>

        ${repliesHtml}
        ${accountingRulesHtml}
        ${incidentsHtml}
        ${newEvHtml}
        ${disputedSplitHtml}

        <div style="margin-bottom:10px;">${peBadge}</div>
        <div class="story-grid">
          <div class="story-card">
            <h4>What Is This Project?</h4>
            <p>${escapeHtml(pe.what_is_this)}</p>
          </div>
          <div class="story-card story-issue">
            <h4>What's the Money Situation?</h4>
            <p>${escapeHtml(pe.whats_the_issue)}</p>
          </div>
          <div class="story-card story-why">
            <h4>Why Might That Happen?</h4>
            <p>${escapeHtml(pe.why_might_that_happen)}</p>
          </div>
        </div>

        <div class="info-box">
          <strong>Community Notes Consensus:</strong> ${escapeHtml(cons.label)}<br/>
          <span class="muted">${escapeHtml(cons.reason)} (${cons.unique_contributors} contributor(s), ${cons.unique_ai_brands} AI brand(s))</span>
        </div>

        <h3>AI Key Findings &amp; Verified Scorecards (${bundle.audits.length})</h3>
        ${auditsHtml}

        <h3>Who Got What? <span class="muted-inline">(${sortedPartners.length} partner${sortedPartners.length === 1 ? "" : "s"} · out of ${fmtMoney(fin.eu_grant_ceiling_eur)} max EU promise)</span></h3>
        <div class="partner-viz">
          ${partnerBarsHtml || `<p class="muted">No partner rows listed in the public EU export.</p>`}
          ${gapBarHtml}
          ${expandPartnersBtnHtml}
        </div>

        <details class="jargon-details" ${readingMode === "jargon" ? "open" : ""}>
          <summary>Official EU Receipt &amp; Technical Jargon (CORDIS ${escapeHtml(c.snapshot_date)})</summary>
          <div class="jargon-grid">
            <div><strong>Grant ID:</strong> ${escapeHtml(c.grant_id)}</div>
            <div><strong>EU Programme / Scheme:</strong> ${escapeHtml(progLabel)} (${escapeHtml(c.framework_programme)} / ${escapeHtml(c.funding_scheme || "—")})</div>
            <div><strong>Topic Code:</strong> ${escapeHtml(c.topics || "—")}</div>
            <div><strong>Signature Date:</strong> ${escapeHtml(c.ec_signature_date || "—")}</div>
            <div><strong>ecMaxContribution:</strong> ${fmtExactEur(fin.eu_grant_ceiling_eur)}</div>
            <div><strong>Σ netEcContribution:</strong> ${fmtExactEur(fin.sum_partner_allocations_eur)}</div>
            <div><strong>Exact Difference:</strong> ${fmtExactEur(fin.allocation_gap_eur)} (${fin.allocation_gap_pct}%)</div>
            <div><strong>Status:</strong> ${escapeHtml(c.status)}</div>
          </div>
          <p class="muted" style="margin-top:10px;"><strong>Full Official Title:</strong> ${escapeHtml(c.title)}</p>
          ${c.objective ? `<p class="muted"><strong>Official CORDIS Abstract:</strong> ${escapeHtml(c.objective)}</p>` : ""}
          <table class="partner-table">
            <thead><tr><th>Organisation (PIC)</th><th>Country</th><th>role</th><th>endOfParticipation</th><th class="num">netEcContribution</th></tr></thead>
            <tbody>${partnersTableRows || `<tr><td colspan="5" class="muted">No rows in organization.csv</td></tr>`}</tbody>
          </table>
        </details>
      `;

      const togglePartnersBtn = el("btn-toggle-all-partners");
      if (togglePartnersBtn) {
        togglePartnersBtn.addEventListener("click", () => {
          const extras = el("modal-body").querySelectorAll(".extra-partner-row");
          const expanding = extras.length && extras[0].classList.contains("hidden");
          extras.forEach((row) => row.classList.toggle("hidden", !expanding));
          togglePartnersBtn.textContent = expanding
            ? `Show top ${PARTNER_PREVIEW_LIMIT} partners only ↑`
            : `Show all ${sortedPartners.length} partners (${sortedPartners.length - PARTNER_PREVIEW_LIMIT} more) ↓`;
        });
      }

      el("btn-copy-prompt").addEventListener("click", async () => {
        const promptText = buildCopyPrompt(bundle);
        try {
          await navigator.clipboard.writeText(promptText);
          el("btn-copy-prompt").textContent = "Copied! Paste into ChatGPT / Claude";
        } catch {
          window.prompt("Copy this prompt:", promptText);
        }
      });

      el("btn-copy-link").addEventListener("click", async () => {
        const shareUrl = window.location.href;
        try {
          await navigator.clipboard.writeText(shareUrl);
          el("btn-copy-link").textContent = "Link Copied!";
        } catch {
          window.prompt("Copy link to this grant:", shareUrl);
        }
      });
    } catch (err) {
      el("modal-body").innerHTML = `<p class="muted">Could not load grant details: ${escapeHtml(err.message)}</p>`;
    }
  }

  async function loadOrgProfile(orgId) {
    const skey = shardHex64(orgId);
    if (!orgShardCache.has(skey)) {
      orgShardCache.set(skey, await fetchJsonPreferGz(`${orgsBaseUrl()}/${skey}`));
    }
    return orgShardCache.get(skey);
  }

  function closeOrgModal() {
    el("org-modal").classList.add("hidden");
    openOrgId = null;
    syncUrlState();
  }

  async function openOrgModal(orgId) {
    openOrgId = orgId;
    const modal = el("org-modal");
    modal.classList.remove("hidden");
    syncUrlState();
    el("org-modal-badges").innerHTML = "";
    el("org-modal-title").textContent = "Loading organisation profile...";
    el("org-modal-subtitle").textContent = `EU PIC #${orgId}`;
    el("org-modal-body").innerHTML = `<p class="muted">Loading full Horizon Europe track record across all 24,628 grants...</p>`;

    try {
      const store = await loadOrgProfile(orgId);
      const org = store.organisations?.[orgId];
      if (!org) {
        el("org-modal-title").textContent = `Organisation #${orgId}`;
        el("org-modal-body").innerHTML = `<p class="muted">This organisation appears in earlier EU programmes (such as Horizon 2020 or FP7) and does not have a Horizon Europe (2021–2027) organisation profile yet. You can still inspect its grants directly from the dashboard or on CORDIS.</p>`;
        return;
      }

      const ht = org.horizon_totals || {};
      const totalAnalyzed = Number(store.total_horizon_grants_analyzed || 24628).toLocaleString("en-IE");
      const typeLabel = ACTIVITY_TYPES[org.activity_type] || org.activity_type || "Organisation";

      const badges = [
        `<span class="badge badge-topic" style="margin-left:0;">${escapeHtml(typeLabel)}</span>`,
        org.sme ? `<span class="badge badge-ai">Small Business (SME)</span>` : "",
        `<span class="badge badge-gray">${escapeHtml(countryName(org.country))}</span>`,
      ].filter(Boolean).join("");

      el("org-modal-badges").innerHTML = badges;
      el("org-modal-title").textContent = org.name || `Organisation #${orgId}`;
      el("org-modal-subtitle").textContent = [
        org.short_name ? `Short name: ${org.short_name}` : "",
        `EU ID (PIC): ${org.organisation_id}`,
        org.vat_number ? `VAT Tax ID: ${org.vat_number}` : "",
      ].filter(Boolean).join(" · ");

      // Map link from geolocation "lat,lon"
      let mapHref = "";
      if (org.geolocation && org.geolocation.includes(",")) {
        const [lat, lon] = org.geolocation.split(",").map((s) => Number(s.trim()));
        if (Number.isFinite(lat) && Number.isFinite(lon)) {
          mapHref = `https://www.openstreetmap.org/?mlat=${encodeURIComponent(lat)}&mlon=${encodeURIComponent(lon)}#map=16/${encodeURIComponent(lat)}/${encodeURIComponent(lon)}`;
        }
      }

      const rawSite = (org.organization_url || "").trim();
      const siteHref = rawSite ? (/^https?:\/\//i.test(rawSite) ? rawSite : `https://${rawSite}`) : "";
      const addrParts = [org.street, [org.post_code, org.city].filter(Boolean).join(" "), countryName(org.country)].filter(Boolean);

      const sameAddrHtml =
        org.same_address_org_count > 0
          ? `<div class="muted" style="margin-top:6px;">
               <strong>Same-address check:</strong> ${org.same_address_org_count} other Horizon Europe recipient${org.same_address_org_count === 1 ? "" : "s"} registered at this exact address
               (common at university campuses, science parks, or incubators):
               <em>${escapeHtml((org.same_address_examples || []).join(" · "))}${org.same_address_org_count > 5 ? "…" : ""}</em>
             </div>`
          : "";

      // Yearly vertical bar chart
      const years = Object.entries(org.yearly_eu_promised_eur || {}).sort((a, b) => a[0].localeCompare(b[0]));
      const maxYearVal = Math.max(1, ...years.map(([, v]) => Number(v) || 0));
      const yearlyHtml = years.length
        ? `<div class="yearly-bars">
             ${years
               .map(([yr, val]) => {
                 const hPct = Math.max(4, Math.round((Number(val) / maxYearVal) * 100));
                 return `
                   <div class="yearly-col" title="${escapeHtml(yr)}: ${fmtExactEur(val)}">
                     <span class="yearly-val">${fmtShortEur(val)}</span>
                     <div class="yearly-bar" style="height:${hPct}%"></div>
                     <span class="yearly-lbl">${escapeHtml(yr)}</span>
                   </div>`;
               })
               .join("")}
           </div>`
        : `<p class="muted">No dated Horizon Europe grant commitments recorded.</p>`;

      const euShare = Number(ht.eu_funding_share_pct ?? 0);
      const ownShare = Math.max(0, Math.round((100 - euShare) * 10) / 10);

      const freqHtml = (org.frequent_partners || []).length
        ? org.frequent_partners
            .map(
              (fp) => `<div class="org-list-row">
                <div>
                  ${fp.organisation_id ? `<button class="org-link-btn" type="button" data-open-org="${escapeHtml(fp.organisation_id)}">${escapeHtml(fp.name)}</button>` : `<strong>${escapeHtml(fp.name)}</strong>`}
                  <div class="muted">${escapeHtml(countryName(fp.country))}</div>
                </div>
                <span class="badge badge-gray">${fp.shared_grants} shared grant${fp.shared_grants === 1 ? "" : "s"}</span>
              </div>`
            )
            .join("")
        : `<p class="muted">No repeat co-partners recorded.</p>`;

      const grantsHtml = (org.top_horizon_grants || []).length
        ? org.top_horizon_grants
            .map(
              (g) => `<div class="org-list-row">
                <div>
                  <strong>${escapeHtml(g.acronym)}</strong> <span class="project-id">#${escapeHtml(g.grant_id)}</span>
                  <div class="muted">${escapeHtml(g.year || "—")} · ${escapeHtml(g.role)} · ${escapeHtml(g.status)}</div>
                </div>
                <div style="text-align:right;white-space:nowrap;">
                  <strong title="${fmtExactEur(g.eu_eur)}">${fmtMoney(g.eu_eur)}</strong>
                  <div>
                    <button class="link-btn" type="button" data-open-grant-from-org="${escapeHtml(g.grant_id)}">Inspect Grant</button>
                  </div>
                </div>
              </div>`
            )
            .join("")
        : `<p class="muted">No grants listed.</p>`;

      const totalCost = Number(ht.total_project_cost_eur || 0);
      const euPromised = Number(ht.total_eu_promised_eur || 0);
      const costIncomplete = totalCost > 0 && totalCost < euPromised * 0.99;
      const cofundCardHtml = totalCost <= 0
        ? `<div class="org-kpi">
             <span class="org-kpi-label">Skin in the Game (Co-Funding)</span>
             <strong>Not Listed in CORDIS</strong>
             <span class="muted">CORDIS does not publish project totalCost for these grants.</span>
           </div>`
        : costIncomplete
          ? `<div class="org-kpi">
               <span class="org-kpi-label">Skin in the Game (Co-Funding)</span>
               <strong>Partial CORDIS Cost Data</strong>
               <span class="muted">Reported cost: ${fmtShortEur(totalCost)} (CORDIS omits totalCost on some grants such as ERC/MSCA, so reported cost is lower than EU funding)</span>
             </div>`
          : `<div class="org-kpi">
               <span class="org-kpi-label">Skin in the Game (Co-Funding)</span>
               <strong>${euShare}% EU / ${ownShare}% Own</strong>
               <div class="cofund-bar"><div class="cofund-fill" style="width:${euShare}%"></div></div>
               <span class="muted">Total project cost: ${fmtShortEur(totalCost)}</span>
             </div>`;
      const scopeNoticeHtml = activeProgramme !== "HORIZON"
        ? `<div class="info-box" style="margin-bottom:12px;">
             <strong>Profile Scope:</strong> Organisation profiles currently aggregate official <strong>Horizon Europe (2021–2027)</strong> CORDIS records across all 24,628 grants (H2020, FP7, FTS &amp; Kohesio totals appear in the main table and grant modals).
           </div>`
        : "";

      const ledCount = Number(ht.coordinator_grants || 0);
      el("org-modal-body").innerHTML = `
        <div class="modal-toolbar">
          ${siteHref ? `<a class="btn btn-secondary" href="${safeHref(siteHref)}" target="_blank" rel="noopener">Official Website ↗</a>` : ""}
          ${mapHref ? `<a class="btn btn-secondary" href="${safeHref(mapHref)}" target="_blank" rel="noopener">View on Map ↗</a>` : ""}
          ${ledCount > 0 ? `<button id="btn-filter-to-org" class="btn btn-primary" type="button">Filter Grants Led by Them (${fmtInt(ledCount)})</button>` : ""}
          <button id="btn-copy-org-link" class="btn btn-secondary" type="button">Copy Org Link</button>
        </div>

        ${scopeNoticeHtml}

        <div class="info-box">
          <strong>Registered Address (Official EU CORDIS Record):</strong> ${escapeHtml(addrParts.join(", ") || "Not listed in CORDIS")}
          ${sameAddrHtml}
        </div>

        <div class="org-kpi-grid">
          <div class="org-kpi">
            <span class="org-kpi-label">Horizon Europe (2021–2027) Promised</span>
            <strong title="${fmtExactEur(ht.total_eu_promised_eur)}">${fmtMoney(ht.total_eu_promised_eur)}</strong>
            <span class="muted">Across all ${totalAnalyzed} Horizon Europe grants</span>
          </div>
          <div class="org-kpi">
            <span class="org-kpi-label">Grants Won</span>
            <strong>${ht.total_grants || 0}</strong>
            <span class="muted">${ht.coordinator_grants || 0} as Project Lead</span>
          </div>
          ${cofundCardHtml}
          <div class="org-kpi">
            <span class="org-kpi-label">Track Record Notes</span>
            <strong>${ht.terminated_grants || 0} cancelled</strong>
            <span class="muted">${ht.ended_participations || 0} early exit${ht.ended_participations === 1 ? "" : "s"} (endOfParticipation)</span>
          </div>
        </div>

        <div class="yearly-chart-box">
          <strong>EU Money Promised by Year (All ${totalAnalyzed} Horizon Europe 2021–2027 Grants)</strong>
          <div class="muted">Grouped by grant start/signature year — shows maximum EU promise per grant, not yearly bank transfers.</div>
          ${yearlyHtml}
        </div>

        <div class="org-two-col">
          <div class="org-list-card">
            <h3>Who Do They Always Team Up With?</h3>
            ${freqHtml}
          </div>
          <div class="org-list-card">
            <h3>Biggest Horizon Europe Grants (Top 10)</h3>
            ${grantsHtml}
          </div>
        </div>
      `;

      const filterOrgBtn = el("btn-filter-to-org");
      if (filterOrgBtn) {
        filterOrgBtn.addEventListener("click", () => {
          selectedOrg = org.name;
          selectedOrgId = org.organisation_id || "";
          chartMode = "orgs";
          el("tab-orgs").classList.add("active");
          el("tab-countries").classList.remove("active");
          currentPage = 1;
          closeOrgModal();
          if (!el("case-modal").classList.contains("hidden")) {
            el("case-modal").classList.add("hidden");
            openGrantId = null;
          }
          renderTable();
        });
      }

      el("btn-copy-org-link").addEventListener("click", async () => {
        try {
          await navigator.clipboard.writeText(window.location.href);
          el("btn-copy-org-link").textContent = "Org Link Copied!";
        } catch {
          window.prompt("Copy link to this organisation:", window.location.href);
        }
      });
    } catch (err) {
      el("org-modal-body").innerHTML = `<p class="muted">Could not load organisation profile: ${escapeHtml(err.message)}</p>`;
    }
  }

  function exportFilteredCsv() {
    const items = getFilteredCases();
    const headers = [
      "grant_id", "programme", "programme_label", "acronym", "traffic_light", "consensus_label",
      "eu_grant_ceiling_eur", "sum_partner_allocations_eur", "allocation_gap_eur", "allocation_gap_pct",
      "coordinator_name", "coordinator_country", "status", "total_audits", "unique_ai_brands",
      "plain_english_summary", "cordis_url",
    ];
    const esc = (v) => `"${String(v ?? "").replace(/"/g, '""')}"`;
    const rows = [
      headers.join(","),
      ...items.map((c) => headers.map((h) => esc(h === "programme_label" ? programmeLabel(c.programme) : c[h])).join(",")),
    ];
    const blob = new Blob([rows.join("\n")], { type: "text/csv;charset=utf-8;" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `open-eu-audit-${activeFilter}.csv`;
    a.click();
  }

  function initTooltips() {
    const tipBox = el("tooltip-box");
    function showTip(btn) {
      const text = btn.getAttribute("data-tip");
      if (!text) return;
      tipBox.textContent = text;
      tipBox.classList.remove("hidden");
      const r = btn.getBoundingClientRect();
      const top = Math.min(window.innerHeight - tipBox.offsetHeight - 10, r.bottom + 8);
      const left = Math.max(10, Math.min(window.innerWidth - tipBox.offsetWidth - 10, r.left - 120));
      tipBox.style.top = `${top}px`;
      tipBox.style.left = `${left}px`;
    }
    function hideTip() {
      tipBox.classList.add("hidden");
    }
    document.addEventListener("mouseover", (e) => {
      const btn = e.target.closest(".tip-btn");
      if (btn) showTip(btn);
    });
    document.addEventListener("mouseout", (e) => {
      if (e.target.closest(".tip-btn")) hideTip();
    });
    document.addEventListener("click", (e) => {
      const btn = e.target.closest(".tip-btn");
      if (btn) {
        e.stopPropagation();
        showTip(btn);
      } else {
        hideTip();
      }
    });
  }

  async function init() {
    initTooltips();
    // Immediately sync initial ?programme= tab highlight before network fetches finish
    const earlyProg = new URLSearchParams(window.location.search).get("programme");
    if (earlyProg && document.querySelector(`.prog-tab[data-programme="${CSS.escape(earlyProg)}"]`)) {
      document.querySelectorAll(".prog-tab[data-programme]").forEach((b) => {
        const on = b.dataset.programme === earlyProg;
        b.classList.toggle("active", on);
        b.setAttribute("aria-selected", String(on));
      });
    }
    const themeBtn = el("btn-theme-toggle");
    function updateThemeBtn() {
      if (!themeBtn) return;
      const isDark = document.documentElement.dataset.theme === "dark";
      themeBtn.textContent = isDark ? "Light Mode" : "Dark Mode";
      themeBtn.setAttribute("aria-pressed", String(isDark));
    }
    updateThemeBtn();
    if (themeBtn) {
      themeBtn.addEventListener("click", () => {
        const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
        document.documentElement.dataset.theme = next;
        try { localStorage.setItem("open_eu_audit_theme", next); } catch {}
        updateThemeBtn();
      });
    }
    try {
      const bust = `?t=${Math.floor(Date.now() / 60000)}`;
      let reg = null;
      try {
        reg = await fetchJson(`data/registry.json${bust}`, { cache: "no-store" });
      } catch {
        reg = null;
      }

      if (reg && Array.isArray(reg.programmes) && reg.programmes.length) {
        federationRegistry = reg;
        for (const p of reg.programmes) {
          programmeRegistryMap.set(String(p.code).toUpperCase(), {
            ...p,
            code: String(p.code).toUpperCase(),
          });
        }
        const rawOverviews = await Promise.all(
          reg.programmes.map((p) =>
            fetchJson(`${p.data_base}/overview.json${bust}`, { cache: "no-store" }).catch(() => null)
          )
        );
        const validCount = rawOverviews.filter(Boolean).length;
        if (!validCount) throw new Error("All federated overview.json endpoints failed to load");
        overviewData = mergeFederatedOverviews(reg.programmes, rawOverviews);
        siteIndex = {
          generated_utc: overviewData.generated_utc,
          snapshot: overviewData.snapshot,
          loaded_programmes: overviewData.loaded_programmes,
          summary: overviewData.summary,
          programmes: overviewData.programmes,
          cases: overviewData.featured_cases,
        };
      } else {
        const raw = await fetchJson(`data/overview.json${bust}`, { cache: "no-store" });
        const featuredCases = expandColumnarRows(raw.cols || [], raw.featured_rows || []);
        overviewData = {
          generated_utc: raw.generated_utc,
          snapshot: raw.snapshot,
          loaded_programmes: raw.loaded_programmes || ["HORIZON"],
          summary: raw.summary,
          programmes: raw.programmes || {},
          featured_cases: featuredCases,
        };
        siteIndex = {
          generated_utc: raw.generated_utc,
          snapshot: raw.snapshot,
          loaded_programmes: overviewData.loaded_programmes,
          summary: raw.summary,
          programmes: raw.programmes || {},
          cases: featuredCases,
        };
      }
    } catch {
      el("grants-tbody").innerHTML = `<tr><td colspan="6" class="empty-state">Could not load EU overview data. Refresh the page or check the federated repositories on GitHub.</td></tr>`;
      return;
    }

    const s = siteIndex.summary;
    el("footer-updated").textContent = `Official EU Open Data (${siteIndex.snapshot?.snapshot_date || ""}) · Rebuilt ${siteIndex.generated_utc}`;
    const healthPill = el("source-health-pill");
    if (healthPill) {
      const incCount = Number(s.source_health_incidents_total || 0);
      if (incCount > 0) {
        healthPill.className = "health-pill health-warn";
        healthPill.textContent = `Source Health: ${incCount} CORDIS/source timeout${incCount === 1 ? "" : "s"} logged ↗`;
      } else {
        healthPill.className = "health-pill health-ok";
        healthPill.textContent = "CORDIS & Sources: No timeouts logged";
      }
    }
    const aboutSnap = el("about-snapshot-info");
    if (aboutSnap && siteIndex.snapshot?.snapshot_date) {
      const totalAll = fmtInt(s.total_cases);
      aboutSnap.textContent = `snapshot ${siteIndex.snapshot.snapshot_date} — ${totalAll} official EU grants & projects across 5 programmes (${fmtShortEur(s.total_ceiling_eur)})`;
    }

    const topicSel = el("topic-select");
    (s.topics || []).forEach((t) => {
      const opt = document.createElement("option");
      opt.value = t;
      opt.textContent = t;
      topicSel.appendChild(opt);
    });

    const countrySel = el("country-select");
    (s.countries || [])
      .map((code) => ({ code, name: countryName(code) }))
      .sort((a, b) => a.name.localeCompare(b.name))
      .forEach(({ code, name }) => {
        const opt = document.createElement("option");
        opt.value = code;
        opt.textContent = `${name} (${code})`;
        countrySel.appendChild(opt);
      });

    // Plain English vs Official Jargon toggle
    el("mode-plain").addEventListener("click", () => {
      readingMode = "plain";
      el("mode-plain").classList.add("active");
      el("mode-jargon").classList.remove("active");
      renderTable();
      if (openGrantId && !el("case-modal").classList.contains("hidden")) openCaseModal(openGrantId);
    });
    el("mode-jargon").addEventListener("click", () => {
      readingMode = "jargon";
      el("mode-jargon").classList.add("active");
      el("mode-plain").classList.remove("active");
      renderTable();
      if (openGrantId && !el("case-modal").classList.contains("hidden")) openCaseModal(openGrantId);
    });

    // Populate live totals on EU Programme tabs ("All EU Funds" + all 5 live EU programmes)
    const metaAll = el("prog-meta-all");
    if (metaAll) {
      const dedupEur = Number(s.deduplicated_total_ceiling_eur || s.total_ceiling_eur || 0);
      metaAll.textContent = `${fmtInt(s.total_cases)} grants · ${fmtShortEur(dedupEur)} net · ${fmtInt(s.cases_with_audits)} checked`;
    }
    for (const prog of overviewData.loaded_programmes || []) {
      const ps = overviewData.programmes?.[prog];
      const metaEl = el(`prog-meta-${prog}`);
      if (metaEl && ps) {
        const chkPart = ps.cases_with_audits > 0 ? ` · ${fmtInt(ps.cases_with_audits)} checked` : " · Live";
        metaEl.textContent = `${fmtInt(ps.total_cases)} · ${fmtShortEur(ps.total_ceiling_eur)}${chkPart}`;
      }
    }
    async function selectProgramme(prog) {
      activeProgramme = prog || "all";
      currentPage = 1;
      document.querySelectorAll(".prog-tab[data-programme]").forEach((b) => {
        const on = b.dataset.programme === activeProgramme;
        b.classList.toggle("active", on);
        b.setAttribute("aria-selected", String(on));
      });
      if (activeProgramme !== "all" && !programmePackCache.has(activeProgramme)) {
        renderVisualDashboard([]);
        el("grants-tbody").innerHTML = `<tr><td colspan="6" class="empty-state">Loading ${escapeHtml(programmeLabel(activeProgramme))}...</td></tr>`;
        try {
          await ensureProgrammeLoaded(activeProgramme);
        } catch (err) {
          el("grants-tbody").innerHTML = `<tr><td colspan="6" class="empty-state">Could not load ${escapeHtml(activeProgramme)}: ${escapeHtml(err.message)}</td></tr>`;
          return;
        }
      }
      renderTable();
    }
    document.querySelectorAll(".prog-tab[data-programme]").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        if (e.target.closest(".tip-btn")) return;
        selectProgramme(btn.dataset.programme || "all");
      });
    });

    // Quick question pills
    document.querySelectorAll(".pill").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll(".pill").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        activeFilter = btn.dataset.filter;
        currentPage = 1;
        if (activeFilter === "unassigned_gaps" || activeFilter === "orange") el("sort-select").value = "gap_desc";
        else if (activeFilter === "terminated") el("sort-select").value = "ceiling_desc";
        else el("sort-select").value = "status";
        renderTable();
      });
    });

    // Top Countries vs Top Organisations tabs & clickable bars
    el("tab-countries").addEventListener("click", () => {
      chartMode = "countries";
      el("tab-countries").classList.add("active");
      el("tab-orgs").classList.remove("active");
      renderTable();
    });
    el("tab-orgs").addEventListener("click", () => {
      chartMode = "orgs";
      el("tab-orgs").classList.add("active");
      el("tab-countries").classList.remove("active");
      renderTable();
    });

    el("country-chart").addEventListener("click", (e) => {
      const profileBtn = e.target.closest("[data-open-org]");
      if (profileBtn) {
        e.stopPropagation();
        openOrgModal(profileBtn.dataset.openOrg);
        return;
      }
      const ctryRow = e.target.closest(".bar-row[data-country]");
      if (ctryRow) {
        const code = ctryRow.dataset.country;
        el("country-select").value = el("country-select").value === code ? "" : code;
        currentPage = 1;
        renderTable();
        return;
      }
      const orgRow = e.target.closest(".bar-row[data-org]");
      if (orgRow) {
        const org = orgRow.dataset.org;
        const oid = orgRow.dataset.orgId || "";
        if (selectedOrg === org) {
          selectedOrg = "";
          selectedOrgId = "";
        } else {
          selectedOrg = org;
          selectedOrgId = oid;
        }
        currentPage = 1;
        renderTable();
      }
    });
    el("btn-clear-chart-filter").addEventListener("click", () => {
      el("country-select").value = "";
      selectedOrg = "";
      selectedOrgId = "";
      currentPage = 1;
      renderTable();
    });

    // Pick Next Priority Grant
    el("btn-pick-next").addEventListener("click", () => {
      const nextGrant = pickNextPriorityGrant();
      if (nextGrant) openCaseModal(nextGrant.grant_id);
    });

    // Pagination controls
    el("btn-prev-page").addEventListener("click", () => {
      if (currentPage > 1) {
        currentPage--;
        renderTable();
      }
    });
    el("btn-next-page").addEventListener("click", () => {
      currentPage++;
      renderTable();
    });
    el("page-size-select").addEventListener("change", () => {
      pageSize = Number(el("page-size-select").value);
      currentPage = 1;
      renderTable();
    });

    el("search-input").addEventListener("input", () => {
      clearTimeout(searchDebounceTimer);
      searchDebounceTimer = setTimeout(() => {
        currentPage = 1;
        renderTable();
      }, 120);
    });
    el("topic-select").addEventListener("change", () => { currentPage = 1; renderTable(); });
    el("country-select").addEventListener("change", () => { currentPage = 1; renderTable(); });
    el("sort-select").addEventListener("change", () => { currentPage = 1; renderTable(); });
    el("btn-export-csv").addEventListener("click", exportFilteredCsv);

    el("grants-tbody").addEventListener("click", (e) => {
      const orgBtn = e.target.closest("[data-open-org]");
      if (orgBtn) {
        e.stopPropagation();
        openOrgModal(orgBtn.dataset.openOrg);
        return;
      }
      const row = e.target.closest("tr[data-grant-id]");
      if (row) openCaseModal(row.dataset.grantId, row.dataset.programme || "");
    });

    // Global delegated clicks inside modals for organisation profiles and jumping back to a pilot grant
    el("modal-body").addEventListener("click", (e) => {
      const orgBtn = e.target.closest("[data-open-org]");
      if (orgBtn) {
        e.stopPropagation();
        openOrgModal(orgBtn.dataset.openOrg);
      }
    });
    el("org-modal-body").addEventListener("click", (e) => {
      const orgBtn = e.target.closest("[data-open-org]");
      if (orgBtn) {
        e.stopPropagation();
        openOrgModal(orgBtn.dataset.openOrg);
        return;
      }
      const grantBtn = e.target.closest("[data-open-grant-from-org]");
      if (grantBtn) {
        e.stopPropagation();
        closeOrgModal();
        openCaseModal(grantBtn.dataset.openGrantFromOrg);
      }
    });
    document.querySelectorAll("[data-close-org]").forEach((node) => {
      node.addEventListener("click", closeOrgModal);
    });

    function closeCaseModal() {
      el("case-modal").classList.add("hidden");
      openGrantId = null;
      syncUrlState();
    }
    document.querySelectorAll("[data-close-modal]").forEach((node) => {
      node.addEventListener("click", closeCaseModal);
    });
    el("btn-how-ai").addEventListener("click", () => el("ai-modal").classList.remove("hidden"));
    const aboutAiBtn = el("btn-about-ai");
    if (aboutAiBtn) aboutAiBtn.addEventListener("click", () => el("ai-modal").classList.remove("hidden"));

    // 1-click Copy Agent Instruction + Batch Size Selector (20 / 50 / 100)
    const copyAgentBtn = el("btn-copy-agent-cmd");
    const agentCodeEl = el("agent-instruction-text")?.querySelector("code");
    let selectedBatchSize = 50;
    function updateAgentInstruction() {
      if (!agentCodeEl) return;
      agentCodeEl.textContent =
        `Open https://github.com/${hubRepo()} and read AGENTS.md, site/data/registry.json, and site/data/eu-accounting-rules.json (https://open-eu-audit.github.io/eu-accounting-rules.html).\n` +
        `Pick an EU fund repository (e.g. open-eu-audit/horizon, h2020, fp7, fts, or kohesio), select ${selectedBatchSize} priority EU grants from its Verify-First queue (cross-checking disputed, suspected-anomaly, or in-progress grants you haven't audited yet first), follow all Official EU Accounting Rules (EU-R1 through EU-R10) in auto_screening.accounting_rule_codes, verify numbers against official public sources, translate them into Plain English, and submit all ${selectedBatchSize} verified scorecards together in a single Pull Request to that fund's repository.`;
      if (copyAgentBtn) copyAgentBtn.textContent = "Copy Agent Instruction";
    }
    document.querySelectorAll(".batch-pill").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll(".batch-pill").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        selectedBatchSize = Number(btn.dataset.batch) || 50;
        updateAgentInstruction();
      });
    });
    const linkAiToAbout = el("link-ai-to-about");
    if (linkAiToAbout) {
      linkAiToAbout.addEventListener("click", () => {
        el("ai-modal").classList.add("hidden");
      });
    }
    if (copyAgentBtn) {
      copyAgentBtn.addEventListener("click", async () => {
        const txt = el("agent-instruction-text").textContent.trim();
        try {
          await navigator.clipboard.writeText(txt);
          copyAgentBtn.textContent = `Copied (${selectedBatchSize}-grant batch)! Paste into any AI agent`;
        } catch {
          window.prompt("Copy this instruction:", txt);
        }
      });
    }

    // In-browser single or batch Scorecard checker + 1-Click GitHub Issue submit
    let lastValidatedJson = "";
    let lastValidatedTitle = "";
    let lastValidatedRepo = "";
    const BLOCKED_RE = /\b(fraud|fraudulent|fraudster|fraudsters|defraud|defrauded|defrauding|scam|scams|scammer|scammers|scammed|scamming|embezzle|embezzled|embezzling|embezzlement|misappropriate|misappropriated|misappropriating|misappropriation|stolen|steal|steals|stealing|theft|thief|thieves|corrupt|corrupted|corrupting|corruption|criminal|criminals|bribe|bribes|bribed|bribery|kickback|kickbacks|kick-back|kick-backs|money[\s-]+laundering|laundered|crook|crooks|crooked|racket|illegal\s+scheme)\b/i;

    function parsePastedScorecards(raw) {
      let text = (raw || "").trim();
      const fence = text.match(/```(?:json)?\s*([\s\S]*?)\s*```/i);
      if (fence) text = fence[1].trim();
      const parsed = JSON.parse(text);
      return Array.isArray(parsed) ? parsed : [parsed];
    }

    const validateBtn = el("btn-validate-paste");
    const submitGhBtn = el("btn-submit-github");
    if (validateBtn && submitGhBtn) {
      validateBtn.addEventListener("click", async () => {
        const out = el("paste-validation-output");
        submitGhBtn.classList.add("hidden");
        lastValidatedJson = "";
        const raw = el("paste-scorecard-input").value;
        if (!raw.trim()) {
          out.innerHTML = `<div class="val-err">Paste a JSON scorecard (or batch array) first.</div>`;
          return;
        }
        let cards;
        try {
          cards = parsePastedScorecards(raw);
        } catch (err) {
          out.innerHTML = `<div class="val-err">Could not read valid JSON: ${escapeHtml(err.message)}</div>`;
          return;
        }
        if (!cards.length || cards.length > 25) {
          out.innerHTML = `<div class="val-err">Submit between 1 and 25 scorecards at a time (found ${cards.length}).</div>`;
          return;
        }

        out.innerHTML = `<p class="muted">Checking ${cards.length} scorecard(s) against official EU catalog...</p>`;
        const byId = new Map(siteIndex.cases.map((c) => [c.grant_id, c]));
        // Look up any grant not currently in memory directly from the 64-way official shards (covers all 119,004 grants!)
        for (const sc of cards) {
          const gid = String(sc?.grant_id || "").trim();
          if (gid && !byId.has(gid)) {
            const fullCase = await loadCaseFromShard(gid, sc?.programme || "");
            if (fullCase) {
              const fin = fullCase.financials || {};
              byId.set(gid, {
                grant_id: fullCase.grant_id,
                programme: fullCase.programme,
                status: fullCase.status,
                eu_grant_ceiling_eur: fin.eu_grant_ceiling_eur,
                sum_partner_allocations_eur: fin.sum_partner_allocations_eur,
                allocation_gap_eur: fin.allocation_gap_eur,
                partner_row_count: fin.partner_row_count,
              });
            }
          }
        }
        const VALID_BRANDS = new Set(["openai", "anthropic", "google", "xai", "mistral", "meta_llama", "deepseek", "qwen", "other"]);
        const VALID_PROGRAMMES = new Set(["HORIZON", "H2020", "FP7", "FP6", "FP5", "FTS", "KOHESIO", "ECA_TRANSPORT"]);
        const VALID_VERDICTS = new Set(["reproduced", "disputed", "not_applicable"]);
        const VALID_STATUSES = new Set(["explained", "unexplained_anomaly", "insufficient_evidence"]);
        const VALID_CATS = new Set([
          "clean_match", "associated_partner_zero_eu", "coordinator_change_or_insolvency",
          "grant_amendment_or_unused_ceiling", "terminated_with_public_reason",
          "unexplained_allocation_gap", "unexplained_termination",
          "missing_or_incomplete_data", "other_documented_factor",
        ]);
        const EXPLAINED_ONLY = new Set(["clean_match", "associated_partner_zero_eu", "terminated_with_public_reason"]);
        const ANOMALY_ONLY = new Set(["unexplained_allocation_gap", "unexplained_termination"]);
        const VALID_CONF = new Set(["low", "medium", "high"]);
        const VALID_SRC_TYPES = new Set(["official_eu", "official_external_record", "news_or_third_party"]);
        const DATE_RE = /^\d{4}-\d{2}-\d{2}$/;
        const ISO_TS_RE = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$/;
        const errors = [];
        const grantIds = [];
        const seenGrantsInBatch = new Set();

        cards.forEach((sc, idx) => {
          const label = `Scorecard #${idx + 1} (${sc?.grant_id || "missing grant_id"})`;
          if (!sc || typeof sc !== "object" || Array.isArray(sc)) {
            errors.push(`${label}: Must be a JSON object.`);
            return;
          }
          if (sc.schema_version !== "1.0") errors.push(`${label}: schema_version must be "1.0".`);
          if (!VALID_PROGRAMMES.has(sc.programme)) errors.push(`${label}: Invalid programme "${sc.programme}".`);
          if (!DATE_RE.test(String(sc.snapshot_date || ""))) errors.push(`${label}: snapshot_date must be YYYY-MM-DD.`);
          if (!ISO_TS_RE.test(String(sc.submitted_at || ""))) errors.push(`${label}: submitted_at must be an ISO-8601 timestamp (e.g. 2026-12-29T16:15:00Z).`);
          const official = byId.get(String(sc?.grant_id || "").trim());
          if (!official) {
            errors.push(`${label}: Grant ID not found in official EU catalog.`);
            return;
          }
          if (seenGrantsInBatch.has(official.grant_id)) {
            errors.push(`${label}: Duplicate grant_id in the same batch.`);
          }
          seenGrantsInBatch.add(official.grant_id);
          grantIds.push(official.grant_id);

          const ai = sc.ai && typeof sc.ai === "object" ? sc.ai : {};
          if (!VALID_BRANDS.has(ai.brand)) errors.push(`${label}: Invalid ai.brand "${ai.brand}".`);
          if (typeof ai.model !== "string" || ai.model.trim().length < 2 || ai.model.trim().length > 80) {
            errors.push(`${label}: ai.model must be 2–80 characters.`);
          }
          if (!ai.prompt_version) errors.push(`${label}: ai.prompt_version is required.`);

          const mc = sc.math_check && typeof sc.math_check === "object" ? sc.math_check : {};
          if (!VALID_VERDICTS.has(mc.verdict)) errors.push(`${label}: Invalid math_check.verdict "${mc.verdict}".`);
          const isFiniteNum = (v) => typeof v === "number" && Number.isFinite(v);
          const cNum = mc.eu_grant_ceiling_eur;
          const sNum = mc.sum_partner_allocations_eur;
          const gNum = mc.allocation_gap_eur;
          const pCount = mc.partner_row_count;
          if (!isFiniteNum(cNum) || !isFiniteNum(sNum) || !isFiniteNum(gNum) || !Number.isInteger(pCount) || pCount < 0) {
            errors.push(`${label}: math_check numbers must be valid finite numbers (and integer partner_row_count).`);
          } else {
            if (Math.abs((cNum - sNum) - gNum) > 0.05) {
              errors.push(`${label}: Internal math error (ceiling - partner sum != gap).`);
            }
            if (mc.verdict === "reproduced") {
              if (
                Math.abs(cNum - official.eu_grant_ceiling_eur) > 0.05 ||
                Math.abs(sNum - official.sum_partner_allocations_eur) > 0.05 ||
                Math.abs(gNum - official.allocation_gap_eur) > 0.05 ||
                pCount !== official.partner_row_count
              ) {
                errors.push(`${label}: Math numbers or partner count do not match official EU figures (€${official.eu_grant_ceiling_eur} / €${official.sum_partner_allocations_eur} / €${official.allocation_gap_eur}, ${official.partner_row_count} partners).`);
              }
            }
          }

          const asmt = sc.assessment && typeof sc.assessment === "object" ? sc.assessment : {};
          if (!VALID_STATUSES.has(asmt.status)) errors.push(`${label}: Invalid assessment.status "${asmt.status}".`);
          if (!VALID_CATS.has(asmt.category)) errors.push(`${label}: Invalid assessment.category "${asmt.category}".`);
          if (!VALID_CONF.has(asmt.confidence)) errors.push(`${label}: Invalid assessment.confidence "${asmt.confidence}".`);
          if (asmt.status === "unexplained_anomaly" && EXPLAINED_ONLY.has(asmt.category)) {
            errors.push(`${label}: Category "${asmt.category}" cannot pair with status "unexplained_anomaly".`);
          }
          if (asmt.status === "explained" && ANOMALY_ONLY.has(asmt.category)) {
            errors.push(`${label}: Category "${asmt.category}" cannot pair with status "explained".`);
          }
          if (asmt.category === "clean_match" && mc.verdict === "reproduced") {
            if (Math.abs(official.allocation_gap_eur) >= 100 || official.status === "TERMINATED") {
              errors.push(`${label}: Category "clean_match" cannot be used on a grant with an allocation gap or TERMINATED status.`);
            }
          }
          const sumLen = typeof asmt.summary === "string" ? asmt.summary.trim().length : 0;
          const limLen = typeof asmt.limitations === "string" ? asmt.limitations.trim().length : 0;
          if (sumLen < 80 || sumLen > 3500) errors.push(`${label}: assessment.summary must be 80–3,500 characters (got ${sumLen}).`);
          if (limLen < 20 || limLen > 1000) errors.push(`${label}: assessment.limitations must be 20–1,000 characters (got ${limLen}).`);

          const pe = sc.plain_english && typeof sc.plain_english === "object" ? sc.plain_english : {};
          const wLen = typeof pe.what_is_this === "string" ? pe.what_is_this.trim().length : 0;
          const iLen = typeof pe.whats_the_issue === "string" ? pe.whats_the_issue.trim().length : 0;
          const yLen = typeof pe.why_might_that_happen === "string" ? pe.why_might_that_happen.trim().length : 0;
          if (wLen < 20 || wLen > 260) errors.push(`${label}: plain_english.what_is_this must be 20–260 chars.`);
          if (iLen < 20 || iLen > 260) errors.push(`${label}: plain_english.whats_the_issue must be 20–260 chars.`);
          if (yLen < 20 || yLen > 320) errors.push(`${label}: plain_english.why_might_that_happen must be 20–320 chars.`);

          const texts = [
            typeof asmt.summary === "string" ? asmt.summary : "",
            typeof asmt.limitations === "string" ? asmt.limitations : "",
            typeof pe.what_is_this === "string" ? pe.what_is_this : "",
            typeof pe.whats_the_issue === "string" ? pe.whats_the_issue : "",
            typeof pe.why_might_that_happen === "string" ? pe.why_might_that_happen : "",
          ];
          const badWord = texts.map((t) => t.match(BLOCKED_RE)).find(Boolean);
          if (badWord) {
            errors.push(`${label}: Contains blocked accusatory word "${badWord[0]}". Keep wording strictly factual.`);
          }

          const srcs = Array.isArray(sc.sources) ? sc.sources : [];
          if (!srcs.length || srcs.length > 15) {
            errors.push(`${label}: Must include 1–15 sources.`);
          } else {
            let hasEu = false;
            const seenUrls = new Set();
            srcs.forEach((s, si) => {
              if (!s || typeof s !== "object") {
                errors.push(`${label}: sources[${si}] must be an object.`);
                return;
              }
              const u = typeof s.url === "string" ? s.url.trim() : "";
              if (!u.startsWith("https://") || /\s/.test(u)) errors.push(`${label}: sources[${si}].url must be a valid https:// URL without spaces.`);
              if (seenUrls.has(u)) errors.push(`${label}: Duplicate URL "${u}".`);
              seenUrls.add(u);
              if (!VALID_SRC_TYPES.has(s.source_type)) errors.push(`${label}: Invalid sources[${si}].source_type.`);
              if (!DATE_RE.test(String(s.accessed_date || ""))) errors.push(`${label}: sources[${si}].accessed_date must be YYYY-MM-DD.`);
              try {
                const host = new URL(u).hostname.toLowerCase();
                if (s.source_type === "official_eu") {
                  if (host === "europa.eu" || host.endsWith(".europa.eu")) hasEu = true;
                  else errors.push(`${label}: sources[${si}] marked official_eu must be on europa.eu.`);
                }
              } catch {
                errors.push(`${label}: sources[${si}].url is not a valid URL.`);
              }
            });
            if (!hasEu) errors.push(`${label}: Must include at least one official_eu source on europa.eu.`);
          }
        });

        const targetRepos = Array.from(new Set(cards.map((sc) => repoForProgramme(sc.programme))));
        if (targetRepos.length > 1) {
          errors.push(`Please submit one EU fund per batch (this batch mixes multiple federated repos: ${targetRepos.join(", ")}).`);
        }

        if (errors.length) {
          out.innerHTML = `<div class="val-err"><strong>Found ${errors.length} issue(s) to fix:</strong><ul>${errors.map((e) => `<li>${escapeHtml(e)}</li>`).join("")}</ul></div>`;
          return;
        }

        lastValidatedRepo = targetRepos[0] || hubRepo();
        lastValidatedJson = JSON.stringify(cards.length === 1 ? cards[0] : cards, null, 2);
        lastValidatedTitle = cards.length === 1
          ? `[AI Audit] Grant ${grantIds[0]}`
          : `[AI Audit] Batch of ${cards.length} grants (${grantIds.slice(0, 3).join(", ")}${cards.length > 3 ? "..." : ""})`;
        out.innerHTML = `<div class="val-ok"><strong>All ${cards.length} scorecard(s) passed browser checks!</strong> Click <em>Submit to GitHub</em> below to open an issue on <code>${escapeHtml(lastValidatedRepo)}</code>—GitHub's Automatic Bouncer will verify live links and update the website automatically.</div>`;
        submitGhBtn.classList.remove("hidden");
      });

      submitGhBtn.addEventListener("click", async () => {
        if (!lastValidatedJson) return;
        const wrapped = "```json\n" + lastValidatedJson + "\n```";
        const base = `https://github.com/${lastValidatedRepo || hubRepo()}/issues/new`;
        const fullUrl = `${base}?labels=ai-audit&title=${encodeURIComponent(lastValidatedTitle)}&body=${encodeURIComponent(wrapped)}`;
        if (fullUrl.length <= 7500) {
          window.open(fullUrl, "_blank", "noopener");
        } else {
          try {
            await navigator.clipboard.writeText(wrapped);
            alert("Your batch is large—we copied the validated JSON to your clipboard! Paste it into the GitHub Issue box that opens next and click Submit.");
          } catch {
            alert("Your batch is large—paste the JSON from this box into the GitHub Issue that opens next.");
          }
          window.open(`${base}?template=ai-audit-submission.yml&title=${encodeURIComponent(lastValidatedTitle)}`, "_blank", "noopener");
        }
      });
    }
    const toggleManifestoBtn = el("btn-toggle-manifesto");
    const manifestoBody = el("manifesto-body");
    const collapseManifestoBtn = el("btn-collapse-manifesto");
    const manifestoAiBtn = el("btn-manifesto-ai");
    const manifestoOrangeEl = el("manifesto-orange-count");
    if (manifestoOrangeEl && overviewData && overviewData.summary && typeof overviewData.summary.orange === "number") {
      manifestoOrangeEl.textContent = Number(overviewData.summary.orange).toLocaleString("en-US");
    }
    if (toggleManifestoBtn && manifestoBody) {
      const setManifestoOpen = (open) => {
        manifestoBody.classList.toggle("hidden", !open);
        toggleManifestoBtn.setAttribute("aria-expanded", open ? "true" : "false");
        toggleManifestoBtn.textContent = open
          ? "Hide comparison ↑"
          : "Why this instead of Transparence Europe? ↓";
      };
      toggleManifestoBtn.addEventListener("click", () => {
        setManifestoOpen(manifestoBody.classList.contains("hidden"));
      });
      if (collapseManifestoBtn) {
        collapseManifestoBtn.addEventListener("click", () => {
          setManifestoOpen(false);
          el("why-open").scrollIntoView({ behavior: "smooth", block: "nearest" });
        });
      }
      if (manifestoAiBtn) {
        manifestoAiBtn.addEventListener("click", () => {
          el("ai-modal").classList.remove("hidden");
        });
      }
    }

    document.querySelectorAll("[data-close-ai]").forEach((node) => {
      node.addEventListener("click", () => el("ai-modal").classList.add("hidden"));
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        if (!el("org-modal").classList.contains("hidden")) {
          closeOrgModal();
        } else if (!el("case-modal").classList.contains("hidden")) {
          closeCaseModal();
        }
        el("ai-modal").classList.add("hidden");
      }
    });

    // Restore shareable URL query parameters (?grant=..., ?filter=..., ?country=..., ?topic=..., ?org=..., ?q=..., ?mode=...)
    const params = new URLSearchParams(window.location.search);
    if (params.get("mode") === "jargon") {
      readingMode = "jargon";
      el("mode-jargon").classList.add("active");
      el("mode-plain").classList.remove("active");
    }
    if (params.get("chart") === "orgs") {
      chartMode = "orgs";
      el("tab-orgs").classList.add("active");
      el("tab-countries").classList.remove("active");
    }
    const urlProg = params.get("programme");
    const urlFilter = params.get("filter");
    if (urlFilter) {
      const pill = document.querySelector(`.pill[data-filter="${CSS.escape(urlFilter)}"]`);
      if (pill) {
        document.querySelectorAll(".pill").forEach((b) => b.classList.remove("active"));
        pill.classList.add("active");
        activeFilter = urlFilter;
      }
    }
    if (params.get("topic")) el("topic-select").value = params.get("topic");
    if (params.get("country")) el("country-select").value = params.get("country");
    if (params.get("org")) selectedOrg = params.get("org");
    if (params.get("q")) el("search-input").value = params.get("q");
    if (params.get("sort")) el("sort-select").value = params.get("sort");

    if (urlProg && document.querySelector(`.prog-tab[data-programme="${CSS.escape(urlProg)}"]`)) {
      await selectProgramme(urlProg);
    } else {
      renderTable();
    }

    const urlGrant = params.get("grant");
    if (urlGrant) {
      openCaseModal(urlGrant, urlProg || "");
    }
    const urlOrgId = params.get("org_id");
    if (urlOrgId) {
      openOrgModal(urlOrgId);
    }
  }

  init();
})();
