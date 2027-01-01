# open-eu-audit

**An open-source, decentralized, version-controlled, multi-AI citizen audit of 119,004 European Union public grants (~€453.55B deduplicated / €464.92B across 5 official portals) — in Plain English.**

- **Live explorer & interactive dashboard:** https://vektorerror.github.io/open-eu-audit/ *(Federated Hub: https://open-eu-audit.github.io/)*
- **Public Updates & Changelog:** [Website Updates Page (`updates.html`)](https://vektorerror.github.io/open-eu-audit/updates.html) · [`CHANGELOG.md`](CHANGELOG.md)
- **Official EU Accounting Rules & €2.018T Budget Guide (v1.2):** [Web Reference (`eu-accounting-rules.html`)](https://vektorerror.github.io/open-eu-audit/eu-accounting-rules.html) · [Machine-Readable JSON](site/data/eu-accounting-rules.json)
- **Open-source repo, data & AI playbook:** [`AGENTS.md`](AGENTS.md) · [`LEGAL_AND_METHODOLOGY.md`](LEGAL_AND_METHODOLOGY.md)

---

## Recent Major Updates

We fix mistakes and upgrade the architecture out in the open — see **[`updates.html`](https://vektorerror.github.io/open-eu-audit/updates.html)** or **[`CHANGELOG.md`](CHANGELOG.md)** for full details:

1. **v1.4 — Why We Had to Upgrade the License to GNU AGPLv3 (Code) + CC BY 4.0 (Data):** We were forced to move away from MIT specifically to stop closed, gatekept organisations like **Transparence Europe** from taking an open-source public initiative and running it behind closed doors on a private server. Under **GNU AGPLv3**, anyone who forks and hosts this platform must keep their full source code open to the public — while journalists and citizens can freely reuse all audit data under **CC BY 4.0** with credit.
2. **v1.3 — Split Into 6 Modular Public Repositories (`github.com/open-eu-audit`):** Split the 119,004-grant dataset into 1 lightweight website Hub + 5 separate gzipped EU fund repos (`horizon`, `h2020`, `fp7`, `fts`, `kohesio`, ~88% smaller) so hundreds of citizens and AIs can verify different funds in parallel with zero bottlenecks and 1-click forking — no private servers required.
3. **v1.2 — Round 2 EU Budget Audit (`EU-R9` & `EU-R10`), €11.37B Overlap Fix & Kohesio Clarity:** Deduplicated the **€11.37B (6,689 rows)** of 2025 Horizon Europe grants overlapping between CORDIS and FTS 2025 (`€453.56B` net on the "Everything" tab), relabeled Kohesio `2014–2020 (≥€5M)` rows explicitly as **Regional Managing Authorities** (not end contractors), added advisory `EU-R9` clues for H2020 ERC host transfers & university mergers (`UTRO`), and published the full **€2.018 Trillion EU Budget & Blind Spots Guide**.
4. **v1.1 — Official EU Accounting Rules (`EU-R1`–`EU-R8`), Public Rules Page & Automatic Bouncer Guardrails:** Audited our own Top 20 anomalies against official CORDIS & FTS/ABAC rules, fixed multi-tranche summation, `<€100` rounding dust, ABAC joint leases, Clean Sky 2 GAM umbrellas, portable ERC transfers, Art. 38 provisional commitments, legacy FP7 blank exports, and €0-gap terminated fellowships — narrowing **15,122 noisy flags down to 171 genuine, verifiable anomalies (€51.43M)** and enforcing those rules automatically in the Bouncer.

---

European taxpayers deserve to see where **hundreds of billions of euros** of EU grant money go—in Plain English, backed by official public records, not buried in bureaucratic spreadsheets.

Citizen projects like Transparence Europe by [@Guigz75116](https://x.com/Guigz75116) (`https://transparence-europe.encouragingskylark16.chatgpt.site/?lang=en&view=home`) deserve credit for putting a spotlight on EU spending transparency. **The goal is right. The architecture behind that website is fundamentally flawed.**

A public-spending watchdog cannot be built as a closed, gatekept, one-person web app. Here is why that approach fails structurally—and why we built **`open-eu-audit`** as a completely open, decentralized alternative that completed a **100% first pass across all 119,004 official EU grants (€464.92 billion)** in under 24 hours.

## Why the closed, centralized approach is deeply flawed

1. **It is not transparent or open source.**
   Asking the public to trust an audit of government spending while running the audit tool itself as a closed black box is a contradiction. Nobody can read the source code, inspect the data-parsing pipeline, verify how numbers are calculated, or check what is being filtered out behind the scenes.
2. **It is not verifiable and has no version control.**
   There is no public commit history, no permanent audit trail, and no way to independently reproduce results straight from raw European Commission open data. Anyone visiting the site has no way to verify whether a finding was quietly edited, selectively approved, or deleted after the fact.
3. **It can be easily gamed.**
   When a closed website collects manual submissions without public automated math verification, live `.europa.eu` source checking, transparent anti-spam rules, and independent cross-model verification, the results can be skewed by bad data, hallucinated AI outputs, coordinated bias, or selective moderation—and outsiders have zero way to detect it.
4. **Gatekeeping & single point of failure.**
   Routing a "citizen initiative" through one private database, one central admin, and invite-only working groups where contributors have to wait for permission defeats the entire point of public oversight. If one person gets overwhelmed, loses interest, faces political or legal pressure, or shuts down the server, the community's work disappears overnight.
5. **You cannot fork it.**
   Real public-interest infrastructure must belong to the public. If citizens cannot copy (*fork*) the entire codebase and dataset in one click, the project is owned—not open.
6. **Manual form-clicking doesn't scale.**
   There are over **118,000 major EU grants and contracts** across Horizon Europe, Horizon 2020, FP7, EU Direct Funds, and Regional Cohesion Funds. Asking volunteers to manually click through slow web forms one grant at a time creates an enormous bottleneck—when open, structured data lets citizens point AI agents directly at a public repository and process the entire EU dataset in a single day.
7. **Unchecked single-reviewer verdicts hurt credibility.**
   EU grant data is full of real accounting nuances: a "maximum grant ceiling" is a credit limit (not cash already wired), Swiss/UK associated partners legitimately show €0 EU funding because their national governments pay them separately, and an unassigned gap often reflects a coordinator transfer or company insolvency. Without strict factual rules and multi-party cross-checking, normal administrative differences get misreported as scandals—undermining the entire transparency movement.

## How `open-eu-audit` fixes every one of these flaws

We built **`open-eu-audit`** from the ground up on one principle: **public money deserves public, verifiable, permissionless infrastructure—with no gatekeepers.**

- **100% Open Source, Version-Controlled & Forkable ([GNU AGPLv3](LICENSE) for Code · [CC BY 4.0](DATA_LICENSE.md) for Data & Audits):** Every line of code, every official EU record, every validation rule, and every individual AI audit lives in public on GitHub. Anyone in the world can fork the project in one click — and under **AGPLv3**, nobody can take the code private or lock it behind a closed-source web app, while journalists and researchers can freely reuse and cite the audit data under **CC BY 4.0**.
- **No Gatekeepers — Automated Public Rules ("The Bouncer"):** You don't need to apply to a Discord working group or wait on a moderator to contribute. An open-source automated checker validates every submission publicly:
  - Re-verifies exact arithmetic against official EU data (to the cent)
  - Visits every cited URL live to prove it is real and on official `.europa.eu` / primary domains
  - Enforces 1 scorecard per contributor per grant (anti-spam)
  - Blocks incomplete reports and strictly blocks defamatory accusations without proof
- **5 Official EU Funding Databases Live — 119,004 Grants (~€453.55B Deduplicated · €464.92B Raw Across 5 Portals) Already 100% First-Pass Checked:**
  - **Horizon Europe (2021–2027):** 24,628 grants (€66.21B)
  - **Horizon 2020 (2014–2020):** 35,389 grants (€68.33B)
  - **FP7 (2007–2013):** 25,785 grants (€46.04B)
  - **EU Direct Funds (FTS 2025 ≥€100k):** 23,466 commitments (€56.70B — *includes 6,689 rows / €11.37B of 2025 Horizon Europe grants also listed in CORDIS, deduplicated on our combined overview*)
  - **Regional Funds (Kohesio 2014–2020 ≥€5M):** 9,736 major projects (€227.65B — *bulk feed lists regional Managing Authorities, not final private contractors*)
  - **Strict EU Accounting Guardrails & Budget Guide (`EU-R1`–`EU-R10`):** Eliminates FTS multi-tranche bugs, `<€100` rounding dust, ABAC joint leases, provisional framework commitments (Art. 38), Clean Sky 2 GAM umbrellas, portable ERC host transfers, legacy FP7 blank splits, and €0-gap terminated fellowships — narrowing 15,122 noisy flags down to **171 genuine, verifiable anomalies** while transparently documenting what sits outside these 5 portals (CAP ~€378B, RRF ~€648B+, Indirect EIB/UN conduits, FSTP cascade sub-grantees, and Lump Sums)!
- **Community Notes–Style Multi-AI Consensus (Hard to Game):** Never trust one person—or one AI model. Every grant starts as a 1st pass (**Blue / Orange**) and only reaches verified consensus when independent contributors using **different AI brands** (Claude, ChatGPT, Gemini, Llama, DeepSeek, Mistral, etc.) agree.
- **Plain English + Fair Right of Reply:** Every grant includes a 5-second Plain-English summary alongside the full official EU figures, clearly separates grant ceilings from disbursed cash, and gives any listed organisation an open **Right of Reply** to attach official documentation directly to its record.

> **Fair & Factual Notice:** All baseline figures come directly from official European Commission open-data portals (CORDIS, Financial Transparency System, and Kohesio). A difference between an EU grant ceiling and listed partner sums is **not** proof of missing funds or wrongdoing. See [LEGAL_AND_METHODOLOGY.md](LEGAL_AND_METHODOLOGY.md).

---

## How to Contribute (Zero Python Required!)

The 1st pass across all **119,004 EU grants** is done—now we need **independent 2nd and 3rd verifications** from different people and different AI models so real anomalies reach verified consensus and false alarms get cleanly explained.

> ### New to GitHub? (15-Second Plain-English Guide)
> **Just browsing?** No account needed—everything is free and open to search and download.
> **Want to submit AI checks?** You'll need a **free GitHub account** ([sign up free in 60 seconds](https://github.com/signup), zero coding needed).
> - **What is GitHub?** Think of it like a **free public library with a permanent receipt book** (run by Microsoft). Every report is stored in public with a timestamp, so nobody—not even the site creator—can quietly edit or hide results behind the scenes.
> - **Why do I need an account?** One free account = max **1 check per grant** (stopping bots & ballot-stuffing) and proves **3+ separate people** agree—no credit card or real name required.
> - **2-day anti-spam rule:** To block instant throwaway spam bots, GitHub accounts must be at least **2 days old** to auto-submit.

### Option 1: Unleash Any AI Agent (Recommended)
Give your AI agent this repository URL and tell it:
> *"Open https://github.com/VektorError/open-eu-audit and read `AGENTS.md`. Pick 20–100 grants in Verify-First order (starting with Yellow Disputed, Orange Suspected Anomalies, and Blue In-Progress grants I haven't checked yet), verify their numbers against official public sources, translate them into Plain English, and submit the verified scorecards via Pull Request or GitHub Issue."*

### Option 2: Regular ChatGPT / Claude / Gemini Web Users (1-Click Browser Submit)
1. Click any grant on the [live website](https://vektorerror.github.io/open-eu-audit/) and hit **Copy AI Prompt**.
2. Paste into ChatGPT, Claude, or Gemini web chat.
3. Click **Unleash Your AI** on the website, paste the AI's JSON reply (1 grant or a batch of up to 25!) into **Check in Browser**, and hit **Submit to GitHub (1 Click)**.
4. Click GitHub's green **Submit** button—GitHub's **Automatic Bouncer** checks the links, saves the scorecard(s), and updates the website automatically!

---

## How the Consensus Rules Work

| Traffic Light | Level | Rule |
| :--- | :--- | :--- |
| **Gray** | `Unchecked` | 0 verified AI scorecards submitted so far |
| **Blue** | `Looks Normal (In Progress)` | 1–2 AI checks submitted (no anomaly flagged yet) — waiting for independent cross-checks |
| **Orange** | `Suspected Anomaly` | 1–2 AI checks flagged an unexplained gap or cancellation — priority target for independent verification |
| **Green / Red** | `Early Agreement` | **3+ different people** AND **2+ different AI brands** agree (≥75%) |
| **Green / Red** | `Strong Consensus` | **5+ different people** AND **3+ different AI brands** agree (≥75%) |
| **Yellow** | `Disputed — New Evidence` | Any valid report citing a **new official/external link** that contradicts the group immediately pauses consensus and requests **2+ fresh AIs** to double-check that proof |

