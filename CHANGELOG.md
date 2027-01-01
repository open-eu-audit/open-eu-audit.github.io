# Changelog — `open-eu-audit`

Every major architectural, data, and EU accounting update is recorded openly here and rendered live on the website at **[`updates.html`](https://vektorerror.github.io/open-eu-audit/updates.html)** (and **[`open-eu-audit.github.io/updates.html`](https://open-eu-audit.github.io/updates.html)**).

---

## v1.4 — Why We Had to Upgrade to GNU AGPLv3 (Code) + CC BY 4.0 (Data & Audits)
*Date: 2027-01-01 · Commit: [`7ace529563`](https://github.com/VektorError/open-eu-audit/commit/7ace529563)*

- **What changed:** Switched from the permissive MIT License to a dual open license across all 7 GitHub repositories — **[GNU AGPLv3](LICENSE)** for all website code, parsers, and Automatic Bouncer scripts, plus **[CC BY 4.0](DATA_LICENSE.md)** for community AI audits and derived datasets.
- **Why it matters:** We were forced to replace MIT specifically to stop closed, gatekept organisations like **Transparence Europe** from taking an open-source public transparency initiative and running it behind closed doors on a private server. Under MIT, anyone could fork our platform, hide it on private infrastructure, and keep their changes closed-source. Under **GNU AGPLv3**, anyone who forks and runs this platform as a website (even on private servers) is legally required to keep their full source code open and link visitors to it — while journalists and citizens can still freely reuse and quote all audit data under **CC BY 4.0** with attribution.

---

## v1.3 — Split Into 6 Modular Public Repositories (Built to Scale Forever)
*Date: 2026-12-31 · Federated Org: https://github.com/open-eu-audit*

- **What changed:** Split the 119,004-grant dataset into **6 dedicated open-source repositories** (`GNU AGPLv3` for code so nobody can take the platform closed-source + `CC BY 4.0` for audit data so journalists can freely cite it) — 1 lightweight website Hub (`open-eu-audit/open-eu-audit.github.io`) plus 5 separate EU fund repositories (`horizon`, `h2020`, `fp7`, `fts`, `kohesio`) — all gzip-compressed (~88% smaller) and wired into one fast unified explorer (`https://open-eu-audit.github.io/`).
- **Why it matters:** Prevents repository size limits and review bottlenecks as multi-AI checks grow, lets citizens and AI agents audit all 5 EU funds in parallel without waiting in line, and lets anyone download or fork a single EU fund (or the entire platform) in one click — with zero private servers and zero gatekeepers.

---

## v1.2 — Round 2 EU Budget Audit: €11.37B Overlap Fix, Kohesio Clarity & €2.018T Budget Guide
*Date: 2026-12-31 · Commit: [`6d9cc5b60c`](https://github.com/VektorError/open-eu-audit/commit/6d9cc5b60c)*

- **What changed:**
  - **Deduplicated & disclosed `FTS 2025` ∩ `HORIZON` overlap:** Our combined "All EU Funds (Everything)" headline now shows **`€453.56B` net** (explicitly deducting the **6,689 rows / €11.37B** of `1.0.11 - Horizon Europe` commitments that appear in both CORDIS and the annual FTS 2025 ledger).
  - **Clarified Kohesio (`2014–2020 ≥€5M`):** Relabeled Kohesio partner entries explicitly as **`Regional Managing Authority (end contractor not listed in bulk Kohesio feed)`** so visitors never mistake a regional government ministry for a private contractor, and noted the 129 national uploads where `project_eu_budget > total_eligible_expenditure_amount`.
  - **Added `EU-R9` & `EU-R10` + €2.018T EU Budget Guide:** Added advisory investigation clues (`EU-R9`) for H2020 purged-host ERC transfers (`GMGalaxies 818085`) and university mergers (`UTRO`, e.g. `ABWET 643071`) without hiding genuine anomalies, plus a transparent breakdown of the full **€2.018 Trillion EU 2021–2027 + NextGenerationEU** budget and its 5 known blind spots (`CAP ~€378B`, `RRF ~€648B+`, Indirect `EIB/UN` conduits, Cascade Funding `FSTP`, and Horizon Lump Sums).
- **Why it matters:** Eliminates cross-portal double-counting, prevents misreading government administrators as private contractors, and equips both journalists and AI agents with honest context on what sits inside vs. outside these 5 official portals.

---

## v1.1 — Official EU Accounting Rules (`EU-R1`–`EU-R8`), Public Rules Page & Automatic Bouncer Guardrails
*Date: 2026-12-31 · Commit: [`99c990f990`](https://github.com/VektorError/open-eu-audit/commit/99c990f990)*

- **What changed:** Audited our own Top 20 anomalies directly against raw European Commission CORDIS and FTS/ABAC exports — catching and fixing real parser bugs and official EU reporting conventions in public:
  - **`EU-R1`:** Fixed FTS multi-tranche summation across distinct Budget References (`Col F`) inside each Legal Commitment (`Col E`).
  - **`EU-R2`:** Blocked `<€100` whole-euro rounding dust and tagged documented FTS `Col V` amendments.
  - **`EU-R3`:** Tagged ABAC unsplit multi-beneficiary joint contracts (e.g., Brussels building leases where `Col R = €0` by design).
  - **`EU-R4`:** Tagged Clean Sky 2 Joint Undertaking `CS2-GAM-*` multi-annual umbrella grants.
  - **`EU-R5`:** Reconciled portable ERC/MSCA host transfers (`endOfParticipation=true`), MSCA Global Fellowship non-EU `associatedPartner` rows, and linked-third-party `ecContribution` matches.
  - **`EU-R6`:** Separated routine `TERMINATED` grants with `€0` math gap from Orange "Suspected Anomalies".
  - **`EU-R7`:** Tagged FTS provisional/framework commitments (`Col Y` Art. 38 sub-€15,000 exclusion).
  - **`EU-R8`:** Tagged legacy FP7 DG ENER/MOVE unsplit exports (all partners €0 in official CSV).
  - Published `eu-accounting-rules.html`, machine-readable `site/data/eu-accounting-rules.json`, and hard **Automatic Bouncer** enforcement (with an override whenever real external primary proof is cited).
- **Why it matters:** Narrowed **15,122** noisy 1st-pass flags down to **171 genuine, verifiable anomalies (€51.43M)** out in the open — demonstrating how transparent open-source verification catches and permanently prevents false alarms.
