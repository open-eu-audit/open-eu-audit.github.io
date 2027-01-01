#!/usr/bin/env python3
"""
Multi-Programme Community Notes Tiered Consensus & Fast Sharded Site Builder for open-eu-audit.

Covers ALL loaded official European Commission open datasets:
  - HORIZON : Horizon Europe (2021-2027)    [site/data/case_shards/00..3f.json]
  - H2020   : Horizon 2020 (2014-2020)      [site/data/case_shards/H2020/00..3f.json]
  - FP7     : FP7 (2007-2013)               [site/data/case_shards/FP7/00..3f.json]
  - FTS     : EU Direct Funds (FTS 2025)    [site/data/case_shards/FTS/00..3f.json]
  - KOHESIO : Regional Funds (Kohesio >=5M) [site/data/case_shards/KOHESIO/00..3f.json]

Outputs:
  - site/data/overview.json            (~30 KB combined "All EU Funds" totals + per-programme stats)
  - site/data/index-<PROG>.json        (compact columnar index pack per programme)
  - site/data/audit_shards/00..3f.json (64-way sharded audit bundles — replaces 24k+ small files!)
  - data/site-index.json               (top-500 AI agent priority queue across all programmes)
  - site/sitemap.xml                   (SEO sitemap)

Zero external dependencies (Python 3 standard library only).
"""

from __future__ import annotations

import gzip
import json
import os
import shutil
import sys
import time
import urllib.parse
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT_DIR = (
    Path(os.environ["OPEN_EU_AUDIT_ROOT"]).resolve()
    if os.environ.get("OPEN_EU_AUDIT_ROOT")
    else Path(__file__).resolve().parent.parent
)
CASES_DIR = ROOT_DIR / "data" / "cases"
SNAPSHOTS_DIR = ROOT_DIR / "data" / "snapshots"
PLAIN_ENGLISH_CATALOG_PATH = ROOT_DIR / "data" / "plain_english_catalog.json"
SOURCE_HEALTH_LOG_PATH = ROOT_DIR / "data" / "source_health_log.json"
SITE_DATA_DIR = ROOT_DIR / "site" / "data"
CASE_SHARDS_DIR = SITE_DATA_DIR / "case_shards"
SITE_AUDITS_DIR = SITE_DATA_DIR / "audits"
SITE_AUDIT_SHARDS_DIR = SITE_DATA_DIR / "audit_shards"

PROGRAMME_ORDER = ("HORIZON", "H2020", "FP7", "FTS", "KOHESIO")
EXTRA_PROGRAMME_DIRS = ("H2020", "FP7", "FTS", "KOHESIO")
NUM_AUDIT_SHARDS = 64

COUNTRY_NAMES = {
    "AT": "Austria", "BE": "Belgium", "BG": "Bulgaria", "CH": "Switzerland", "CY": "Cyprus",
    "CZ": "Czechia", "DE": "Germany", "DK": "Denmark", "EE": "Estonia", "EL": "Greece",
    "GR": "Greece", "ES": "Spain", "FI": "Finland", "FR": "France", "HR": "Croatia",
    "HU": "Hungary", "IE": "Ireland", "IL": "Israel", "IS": "Iceland", "IT": "Italy",
    "LT": "Lithuania", "LU": "Luxembourg", "LV": "Latvia", "MT": "Malta", "NL": "Netherlands",
    "NO": "Norway", "PL": "Poland", "PT": "Portugal", "RO": "Romania", "RS": "Serbia",
    "SE": "Sweden", "SI": "Slovenia", "SK": "Slovakia", "TR": "Türkiye", "UA": "Ukraine",
    "UK": "United Kingdom", "GB": "United Kingdom", "US": "United States", "CA": "Canada",
    "EU": "Cross-Border EU",
}

SITE_COLS = [
    "grant_id",
    "programme",
    "acronym",
    "title",
    "topic",
    "status",
    "coordinator_name",
    "coordinator_id",
    "coordinator_country",
    "countries",
    "eu_grant_ceiling_eur",
    "sum_partner_allocations_eur",
    "allocation_gap_eur",
    "allocation_gap_pct",
    "partner_row_count",
    "zero_eu_associated_partners",
    "auto_flags",
    "traffic_light",
    "consensus_level",
    "consensus_label",
    "total_audits",
    "unique_contributors",
    "unique_ai_brands",
    "top_category",
    "needs_fresh_verification",
    "has_official_reply",
    "has_ai_plain_english",
    "plain_english_what",
    "plain_english_summary",
    "plain_english_why",
    "has_source_incidents",
]


def shard_hex(key: str, num_shards: int = NUM_AUDIT_SHARDS) -> str:
    s = str(key or "").strip()
    idx = int(s) % num_shards if s.isdigit() else sum(ord(ch) for ch in s) % num_shards
    return f"{idx:02x}"


def load_source_incidents_by_grant() -> dict[str, list[dict[str, Any]]]:
    by_grant: dict[str, list[dict[str, Any]]] = defaultdict(list)
    if SOURCE_HEALTH_LOG_PATH.exists():
        try:
            data = json.loads(SOURCE_HEALTH_LOG_PATH.read_text(encoding="utf-8"))
            for item in data.get("incidents", []):
                gid = str(item.get("grant_id", "")).strip()
                if gid:
                    by_grant[gid].append(item)
        except Exception:
            pass
    return by_grant


def load_plain_english_catalog() -> dict[str, dict[str, str]]:
    if PLAIN_ENGLISH_CATALOG_PATH.exists():
        try:
            return json.loads(PLAIN_ENGLISH_CATALOG_PATH.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def fmt_short_eur(amount: float) -> str:
    abs_val = abs(amount)
    sign = "-" if amount < 0 else ""
    if abs_val >= 1_000_000_000:
        return f"{sign}€{abs_val / 1_000_000_000:.2f}B"
    if abs_val >= 1_000_000:
        return f"{sign}€{abs_val / 1_000_000:.2f}M"
    if abs_val >= 1_000:
        return f"{sign}€{abs_val / 1_000:.0f}k"
    return f"{sign}€{abs_val:,.0f}"


def country_name(code: str) -> str:
    return COUNTRY_NAMES.get((code or "").upper(), code or "Unknown")


def build_auto_plain_english(case_data: dict[str, Any], catalog: dict[str, dict[str, str]] | None = None) -> dict[str, str]:
    fin = case_data["financials"]
    ceiling = fin["eu_grant_ceiling_eur"]
    partner_sum = fin["sum_partner_allocations_eur"]
    gap = fin["allocation_gap_eur"]
    gap_pct = fin["allocation_gap_pct"]
    p_count = fin["partner_row_count"]
    coord_name = case_data["coordinator"].get("name") or "an EU coordinator"
    coord_ctry = country_name(case_data["coordinator"].get("country", ""))
    ctry_count = len(case_data.get("countries", []))
    status = case_data.get("status", "")
    auto_scr = case_data.get("auto_screening") or {}
    rule_codes = set(auto_scr.get("accounting_rule_codes") or [])
    cat_entry = (catalog or {}).get(case_data["grant_id"], {})
    topic = cat_entry.get("topic") or case_data.get("topic") or "Science & Society"
    what_text = cat_entry.get("what_is_this") or case_data.get("title") or case_data.get("acronym") or "EU funded project."

    who = (
        f"Up to {fmt_short_eur(ceiling)} promised across {p_count} organisation(s) in {ctry_count} country/countries, led by {coord_name} ({coord_ctry})."
        if p_count > 0
        else f"Up to {fmt_short_eur(ceiling)} promised, but no individual partner amounts are listed in the public EU export."
    )

    if "EU-R4" in rule_codes:
        issue = f"Clean Sky 2 Joint Undertaking multi-annual umbrella grant ({fmt_short_eur(ceiling)} ceiling); CORDIS's flat partner CSV lists {fmt_short_eur(partner_sum)}."
        why = "Official EU accounting rule EU-R4: Clean Sky 2 GAM umbrella grants span multiple biennial phases and linked third parties whose full split is not exported in flat CORDIS CSVs."
    elif "EU-R3" in rule_codes:
        issue = f"Joint multi-beneficiary EU contract ({fmt_short_eur(ceiling)} total) published without individual euro splits per co-beneficiary."
        why = "Official EU accounting rule EU-R3: For joint contracts (e.g., building leases), the EU ABAC system publishes €0 per co-beneficiary by design and records the total on the commitment."
    elif "EU-R7" in rule_codes:
        issue = f"Provisional / framework EU commitment ({fmt_short_eur(ceiling)} total) with {fmt_short_eur(partner_sum)} listed across published payees to date."
        why = "Official EU accounting rule EU-R7: FTS Column Y explicitly states only actual payments published to date appear; payees below €15,000 or subsequent payments are excluded under EU Financial Regulation Art. 38."
    elif "EU-R8" in rule_codes:
        issue = f"Legacy EU grant ({fmt_short_eur(ceiling)} ceiling) listing {p_count} consortium partner(s) without per-partner EUR figures."
        why = "Official EU accounting rule EU-R8: Legacy FP7 exports (notably DG ENER and DG MOVE) omit individual partner euro splits in the public CORDIS CSV."
    elif "EU-R2" in rule_codes and abs(gap) >= 100:
        issue = f"EU direct commitment ({fmt_short_eur(ceiling)} after recorded Column V amendment); original beneficiary rows total {fmt_short_eur(partner_sum)}."
        why = "Official EU accounting rule EU-R2: The difference matches a formal EU FTS Column V budget reduction/amendment recorded in the same spreadsheet."
    elif status == "TERMINATED":
        if gap >= 100:
            issue = (
                f"This project was cancelled / terminated. The EU ceiling was {fmt_short_eur(ceiling)}, "
                f"with {fmt_short_eur(gap)} ({gap_pct}%) unassigned on the public partner list."
            )
        else:
            issue = f"This project ended early / was terminated with €0 math discrepancy (original EU maximum promise: {fmt_short_eur(ceiling)})."
        why = (
            "Official EU accounting rule EU-R6: Roughly 3–4% of EU research grants end early for routine reasons (researcher moves, company pivots, or trial stops). "
            "CORDIS does not publish a termination-reason field, and actual cash paid is usually lower than the original maximum ceiling."
        )
    elif p_count == 0 and ceiling > 0:
        issue = f"The EU lists a {fmt_short_eur(ceiling)} maximum grant, but 0 partner rows appear in the public EU partner file."
        why = "This can happen with newly signed grants or incomplete exports. Waiting for AI agents to check the official EU page."
    elif gap >= 100:
        issue = (
            f"The EU promised up to {fmt_short_eur(ceiling)}, but listed partners add up to {fmt_short_eur(partner_sum)} — "
            f"leaving {fmt_short_eur(gap)} ({gap_pct}%) not assigned to anyone on the public list."
        )
        reasons = []
        if fin.get("ended_participations", 0) > 0:
            reasons.append(f"{fin['ended_participations']} partner(s) left the project early")
        if fin.get("zero_eu_associated_partners", 0) > 0:
            reasons.append(f"{fin['zero_eu_associated_partners']} partner(s) show €0 EU money because their own country pays them separately")
        reasons.append("or a grant amendment / consortium update has not been fully detailed in the public EU spreadsheet")
        why = "Possible normal reasons: " + "; ".join(reasons) + ". Waiting for AI agents to check public records."
    elif gap <= -100:
        issue = f"Listed partner amounts ({fmt_short_eur(partner_sum)}) are {fmt_short_eur(abs(gap))} higher than the recorded EU ceiling ({fmt_short_eur(ceiling)})."
        why = "Usually happens when an official budget update changed one EU table before the other. Waiting for AI verification."
    else:
        issue = f"All {fmt_short_eur(ceiling)} matches the listed partner amounts cleanly on the public EU spreadsheet."
        if fin.get("zero_eu_associated_partners", 0) > 0:
            why = (
                f"Everything adds up cleanly. Note: {fin['zero_eu_associated_partners']} associated partner(s) list €0 EU money "
                "because their own national government funds their share."
            )
        else:
            why = "No math gap detected in the official EU numbers. Available for AI agents to verify."

    return {
        "source": "plain_english_catalog" if cat_entry.get("what_is_this") else "auto_from_eu_data",
        "topic": topic,
        "what_is_this": what_text,
        "who_got_the_money": who,
        "whats_the_issue": issue,
        "why_might_that_happen": why,
    }


def normalize_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url.strip())
    host = (parsed.hostname or "").lower()
    path = parsed.path.rstrip("/")
    query = f"?{parsed.query}" if parsed.query else ""
    return f"https://{host}{path}{query}"


def extract_authoritative_urls(audit: dict[str, Any], default_cordis_url: str) -> set[str]:
    default_norm = normalize_url(default_cordis_url)
    urls: set[str] = set()
    for src in audit.get("sources", []):
        if src.get("source_type") in ("official_eu", "official_external_record"):
            norm = normalize_url(src.get("url", ""))
            if norm and norm != default_norm:
                urls.add(norm)
    return urls


def pick_plain_english_from_group(group: list[dict[str, Any]]) -> dict[str, Any] | None:
    for a in reversed(group):
        pe = a.get("plain_english")
        if isinstance(pe, dict) and pe.get("what_is_this") and pe.get("whats_the_issue"):
            return {
                "source": "ai_scorecard",
                "contributor": a["contributor"]["github_handle"],
                "ai_brand": a["ai"]["brand"],
                "ai_model": a["ai"]["model"],
                "status": a["assessment"]["status"],
                "what_is_this": pe["what_is_this"],
                "whats_the_issue": pe["whats_the_issue"],
                "why_might_that_happen": pe.get("why_might_that_happen", ""),
            }
    return None


def compute_case_consensus(
    case_data: dict[str, Any],
    audits: list[dict[str, Any]],
    replies: list[dict[str, Any]],
    catalog: dict[str, dict[str, str]] | None = None,
) -> dict[str, Any]:
    ordered_audits = sorted(audits, key=lambda a: (a.get("submitted_at", ""), a["contributor"]["github_handle"].lower()))

    default_cordis = case_data.get("cordis_url", "")
    total_audits = len(ordered_audits)
    unique_contributors = sorted({a["contributor"]["github_handle"].lower() for a in ordered_audits})
    unique_ai_brands = sorted({a["ai"]["brand"] for a in ordered_audits})

    by_status: dict[str, list[dict[str, Any]]] = defaultdict(list)
    categories_count: dict[str, int] = defaultdict(int)
    for a in ordered_audits:
        st = a["assessment"]["status"]
        by_status[st].append(a)
        categories_count[a["assessment"]["category"]] += 1

    status_breakdown = {}
    for st in ("explained", "unexplained_anomaly", "insufficient_evidence"):
        group = by_status.get(st, [])
        status_breakdown[st] = {
            "count": len(group),
            "unique_contributors": len({a["contributor"]["github_handle"].lower() for a in group}),
            "unique_ai_brands": len({a["ai"]["brand"] for a in group}),
        }

    decisive_counts = [
        ("explained", status_breakdown["explained"]["unique_contributors"], status_breakdown["explained"]["unique_ai_brands"]),
        ("unexplained_anomaly", status_breakdown["unexplained_anomaly"]["unique_contributors"], status_breakdown["unexplained_anomaly"]["unique_ai_brands"]),
    ]
    decisive_counts.sort(key=lambda x: (-x[1], -x[2], x[0]))
    leading_status, lead_people, lead_brands = decisive_counts[0]
    runner_status, runner_people, runner_brands = decisive_counts[1]
    decisive_total = lead_people + runner_people

    new_evidence_triggers: list[dict[str, Any]] = []
    if lead_people >= 1 and runner_people >= 1:
        majority_group = by_status[leading_status]
        minority_group = by_status[runner_status]
        majority_urls: set[str] = set()
        for a in majority_group:
            majority_urls |= extract_authoritative_urls(a, default_cordis)

        first_introducer_by_url: dict[str, dict[str, Any]] = {}
        for m_audit in minority_group:
            for novel_url in sorted(extract_authoritative_urls(m_audit, default_cordis) - majority_urls):
                if novel_url not in first_introducer_by_url:
                    first_introducer_by_url[novel_url] = m_audit

        for novel_url, intro_audit in first_introducer_by_url.items():
            intro_handle = intro_audit["contributor"]["github_handle"].lower()
            other_verifiers = {
                a["contributor"]["github_handle"].lower()
                for a in ordered_audits
                if a["contributor"]["github_handle"].lower() != intro_handle
                and novel_url in extract_authoritative_urls(a, default_cordis)
            }
            if len(other_verifiers) < 2:
                new_evidence_triggers.append(
                    {
                        "contributor": intro_audit["contributor"]["github_handle"],
                        "ai_brand": intro_audit["ai"]["brand"],
                        "status": intro_audit["assessment"]["status"],
                        "category": intro_audit["assessment"]["category"],
                        "novel_urls": [novel_url],
                        "fresh_verifications_completed": len(other_verifiers),
                        "fresh_verifications_needed": max(0, 2 - len(other_verifiers)),
                    }
                )

    traffic_light = "gray"
    consensus_level = "unchecked"
    label = "Unchecked"
    reason = "No AI scorecards submitted yet."
    needs_fresh_verification = 0
    new_evidence_urls: list[str] = []

    top_category = max(categories_count.items(), key=lambda kv: kv[1])[0] if categories_count else None

    if total_audits == 0:
        pass
    elif new_evidence_triggers:
        traffic_light = "yellow"
        consensus_level = "disputed_new_evidence"
        label = "Disputed — New Evidence"
        new_evidence_urls = sorted({u for t in new_evidence_triggers for u in t["novel_urls"]})
        needs_fresh_verification = max(t["fresh_verifications_needed"] for t in new_evidence_triggers)
        reason = (
            f"A valid report ({new_evidence_triggers[0]['contributor']}) introduced new official/external evidence "
            f"contradicting the prior majority ({leading_status}). Requesting {needs_fresh_verification} fresh AI check(s) to verify."
        )
    elif decisive_total >= 2 and (lead_people / decisive_total) < 0.75:
        traffic_light = "yellow"
        consensus_level = "disputed"
        label = "Disputed — AIs Disagree"
        needs_fresh_verification = 2
        reason = (
            f"Contributors disagree: {lead_people} say '{leading_status}' vs {runner_people} say '{runner_status}' "
            "(below 75% agreement threshold)."
        )
    elif lead_people >= 5 and lead_brands >= 3 and decisive_total > 0 and (lead_people / decisive_total) >= 0.75:
        traffic_light = "green" if leading_status == "explained" else "red"
        consensus_level = "strong_consensus"
        label = "Strong Consensus: Explained" if traffic_light == "green" else "Strong Consensus: Agreed Anomaly"
        reason = f"{lead_people} independent contributors across {lead_brands} AI brands agree ({leading_status})."
    elif lead_people >= 3 and lead_brands >= 2 and decisive_total > 0 and (lead_people / decisive_total) >= 0.75:
        traffic_light = "green" if leading_status == "explained" else "red"
        consensus_level = "early_agreement"
        label = "Early Agreement: Explained" if traffic_light == "green" else "Early Agreement: Agreed Anomaly"
        reason = f"{lead_people} independent contributors across {lead_brands} AI brands agree ({leading_status}). Need 5+ people & 3+ AI brands for Strong Consensus."
    elif decisive_total > 0 and leading_status == "unexplained_anomaly":
        traffic_light = "orange"
        consensus_level = "suspected_anomaly"
        plural = "s" if total_audits != 1 else ""
        if top_category == "unexplained_allocation_gap":
            label = f"Suspected: Unexplained Gap ({total_audits} check{plural})"
        elif top_category == "unexplained_termination":
            label = f"Suspected: Unexplained Cancel ({total_audits} check{plural})"
        else:
            label = f"Suspected Anomaly ({total_audits} check{plural})"
        reason = (
            f"Early AI flag ({len(unique_contributors)} contributor(s), {len(unique_ai_brands)} AI brand(s)) found an unexplained anomaly. "
            "Needs at least 3 independent contributors across 2+ AI brands to confirm or explain."
        )
    else:
        traffic_light = "blue"
        consensus_level = "in_progress"
        plural = "s" if total_audits != 1 else ""
        if decisive_total > 0 and leading_status == "explained":
            label = f"In Progress · Looks Normal ({total_audits} check{plural})"
        else:
            label = f"In Progress ({total_audits} AI check{plural})"
        reason = (
            f"{len(unique_contributors)} contributor(s) and {len(unique_ai_brands)} AI brand(s) checked so far. "
            "Need at least 3 contributors across 2+ AI brands for Early Agreement."
        )

    auto_pe = build_auto_plain_english(case_data, catalog=catalog)
    ai_pe = pick_plain_english_from_group(by_status.get(leading_status, [])) if total_audits > 0 else None
    if not ai_pe and total_audits > 0:
        ai_pe = pick_plain_english_from_group(ordered_audits)

    disputed_pe = None
    if traffic_light == "yellow" and lead_people >= 1 and runner_people >= 1:
        side_a = pick_plain_english_from_group(by_status.get(leading_status, []))
        side_b = pick_plain_english_from_group(by_status.get(runner_status, []))
        if side_a or side_b:
            disputed_pe = {"majority_view": side_a, "challenging_view": side_b}

    return {
        "grant_id": case_data["grant_id"],
        "updated_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "traffic_light": traffic_light,
        "consensus_level": consensus_level,
        "label": label,
        "reason": reason,
        "leading_status": leading_status if total_audits > 0 else None,
        "top_category": top_category,
        "total_audits": total_audits,
        "unique_contributors": len(unique_contributors),
        "unique_ai_brands": len(unique_ai_brands),
        "ai_brands_used": unique_ai_brands,
        "status_breakdown": status_breakdown,
        "needs_fresh_verification": needs_fresh_verification,
        "new_evidence_urls": new_evidence_urls,
        "new_evidence_triggers": new_evidence_triggers,
        "has_official_reply": len(replies) > 0,
        "reply_count": len(replies),
        "auto_plain_english": auto_pe,
        "ai_plain_english": ai_pe,
        "disputed_plain_english": disputed_pe,
    }


def write_json_if_changed(
    path: Path,
    payload: Any,
    *,
    compact: bool = False,
    ignore_keys: tuple[str, ...] = ("updated_utc", "generated_utc"),
) -> bool:
    if path.exists():
        try:
            existing = json.loads(path.read_text(encoding="utf-8"))
            def strip_ts(obj: Any) -> Any:
                if isinstance(obj, dict):
                    return {k: strip_ts(v) for k, v in obj.items() if k not in ignore_keys}
                if isinstance(obj, list):
                    return [strip_ts(x) for x in obj]
                return obj
            if strip_ts(existing) == strip_ts(payload):
                return False
        except Exception:
            pass
    path.parent.mkdir(parents=True, exist_ok=True)
    text = (
        json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
        if compact
        else json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    )
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.write_text(text, encoding="utf-8")
    for attempt in range(5):
        try:
            os.replace(tmp_path, path)
            return True
        except OSError:
            if attempt == 4:
                tmp_path.unlink(missing_ok=True)
                raise
            time.sleep(0.15)
    return True


def write_json_gz_if_changed(
    path: Path,
    payload: Any,
    *,
    ignore_keys: tuple[str, ...] = ("updated_utc", "generated_utc"),
    compresslevel: int = 6,
) -> bool:
    """Write compact gzipped JSON (.json.gz) atomically if semantic content changed."""
    if path.exists():
        try:
            with gzip.open(path, "rt", encoding="utf-8") as fh:
                existing = json.load(fh)
            def strip_ts(obj: Any) -> Any:
                if isinstance(obj, dict):
                    return {k: strip_ts(v) for k, v in obj.items() if k not in ignore_keys}
                if isinstance(obj, list):
                    return [strip_ts(x) for x in obj]
                return obj
            if strip_ts(existing) == strip_ts(payload):
                return False
        except Exception:
            pass
    path.parent.mkdir(parents=True, exist_ok=True)
    raw_bytes = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.write_bytes(gzip.compress(raw_bytes, compresslevel=compresslevel, mtime=0))
    for attempt in range(5):
        try:
            os.replace(tmp_path, path)
            return True
        except OSError:
            if attempt == 4:
                tmp_path.unlink(missing_ok=True)
                raise
            time.sleep(0.15)
    return True


def iter_all_cases() -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    seen: set[str] = set()
    shard_dirs = [CASE_SHARDS_DIR] + [CASE_SHARDS_DIR / p for p in EXTRA_PROGRAMME_DIRS]
    for sdir in shard_dirs:
        if not sdir.exists():
            continue
        # Prefer .json.gz shards; fall back to plain .json if not yet compressed
        shard_files: dict[str, Path] = {}
        for sp in sorted(sdir.glob("*.json")):
            shard_files[sp.stem] = sp
        for sp in sorted(sdir.glob("*.json.gz")):
            stem = sp.name[:-len(".json.gz")]
            shard_files[stem] = sp
        for stem in sorted(shard_files):
            sp = shard_files[stem]
            if sp.suffix == ".gz":
                with gzip.open(sp, "rt", encoding="utf-8") as fh:
                    bucket = json.load(fh)
            else:
                bucket = json.loads(sp.read_text(encoding="utf-8"))
            for gid, cdata in bucket.items():
                if gid not in seen:
                    seen.add(gid)
                    cases.append(cdata)
    if CASES_DIR.exists():
        for p in sorted(CASES_DIR.iterdir()):
            cp = p / "case.json"
            if p.is_dir() and cp.exists():
                cdata = json.loads(cp.read_text(encoding="utf-8"))
                gid = str(cdata.get("grant_id", p.name))
                if gid not in seen:
                    seen.add(gid)
                    cases.append(cdata)
    return cases


def load_audits_and_replies_map() -> tuple[dict[str, list[dict[str, Any]]], dict[str, list[dict[str, Any]]]]:
    audits_map: dict[str, list[dict[str, Any]]] = defaultdict(list)
    replies_map: dict[str, list[dict[str, Any]]] = defaultdict(list)
    if not CASES_DIR.exists():
        return audits_map, replies_map
    with os.scandir(CASES_DIR) as top_it:
        for entry in top_it:
            if not entry.is_dir():
                continue
            gid = entry.name
            audits_path = os.path.join(entry.path, "audits")
            if os.path.isdir(audits_path):
                with os.scandir(audits_path) as a_it:
                    for af in a_it:
                        if af.is_file() and af.name.endswith(".json"):
                            try:
                                with open(af.path, "r", encoding="utf-8") as fh:
                                    audits_map[gid].append(json.load(fh))
                            except Exception as exc:
                                print(f"Warning: skipping unreadable audit {af.path}: {exc}")
            replies_path = os.path.join(entry.path, "replies")
            if os.path.isdir(replies_path):
                with os.scandir(replies_path) as r_it:
                    for rf in r_it:
                        if rf.is_file() and rf.name.endswith(".json"):
                            try:
                                with open(rf.path, "r", encoding="utf-8") as fh:
                                    replies_map[gid].append(json.load(fh))
                            except Exception as exc:
                                print(f"Warning: skipping unreadable reply {rf.path}: {exc}")
    return audits_map, replies_map


def row_to_columnar(item: dict[str, Any]) -> list[Any]:
    return [
        item["grant_id"],
        item.get("programme", "HORIZON"),
        item["acronym"],
        item["title"],
        item["topic"],
        item["status"],
        item["coordinator_name"],
        item["coordinator_id"],
        item["coordinator_country"],
        item["countries"],
        item["eu_grant_ceiling_eur"],
        item["sum_partner_allocations_eur"],
        item["allocation_gap_eur"],
        item["allocation_gap_pct"],
        item["partner_row_count"],
        item["zero_eu_associated_partners"],
        item["auto_flags"],
        item["traffic_light"],
        item["consensus_level"],
        item["consensus_label"],
        item["total_audits"],
        item["unique_contributors"],
        item["unique_ai_brands"],
        item.get("top_category") or "",
        item.get("needs_fresh_verification", 0),
        1 if item.get("has_official_reply") else 0,
        1 if item.get("has_ai_plain_english") else 0,
        item.get("plain_english_what") or "",
        item.get("plain_english_summary") or "",
        item.get("plain_english_why") or "",
        1 if item.get("has_source_incidents") else 0,
    ]


def summarize_bucket(
    items: list[dict[str, Any]],
    country_totals: dict[str, float],
    country_grants: dict[str, int],
    org_totals: dict[str, float],
    org_grants: dict[str, int],
    org_meta: dict[str, tuple[str, str]],
    ai_brands: set[str],
    incidents_total: int,
    total_orgs_count: int,
) -> dict[str, Any]:
    stats = defaultdict(int)
    total_ceiling = total_partner_sum = total_unassigned = total_term = active_assigned = active_unassigned = 0.0
    countries_set: set[str] = set()
    topics_set: set[str] = set()
    for it in items:
        c = it["eu_grant_ceiling_eur"]
        ps = it["sum_partner_allocations_eur"]
        g = it["allocation_gap_eur"]
        is_t = it["status"] == "TERMINATED"
        has_real_gap = "allocation_gap" in it["auto_flags"] and g >= 100
        total_ceiling += c
        total_partner_sum += ps
        if has_real_gap:
            total_unassigned += g
        if is_t:
            total_term += c
        else:
            if has_real_gap:
                active_unassigned += g
                active_assigned += max(0.0, c - g)
            else:
                active_assigned += c

        stats["total_cases"] += 1
        stats[f"light_{it['traffic_light']}"] += 1
        stats[f"level_{it['consensus_level']}"] += 1
        stats["total_audits"] += it["total_audits"]
        if it["total_audits"] > 0:
            stats["cases_with_audits"] += 1
        if it["auto_flags"]:
            stats["auto_flagged_cases"] += 1
        if "allocation_gap" in it["auto_flags"]:
            stats["allocation_gap_cases"] += 1
        if is_t:
            stats["terminated_cases"] += 1
        if it.get("has_official_reply"):
            stats["cases_with_replies"] += 1
        for ct in it["countries"]:
            countries_set.add(ct)
        topics_set.add(it["topic"])

    top_countries = [
        {"code": code, "name": country_name(code), "total_eur": round(eur, 2), "grant_count": country_grants[code]}
        for code, eur in sorted(country_totals.items(), key=lambda kv: -kv[1])[:20]
    ]
    top_orgs = [
        {
            "organisation_id": oid,
            "name": org_meta[oid][0],
            "country": org_meta[oid][1],
            "total_eur": round(eur, 2),
            "grant_count": org_grants[oid],
        }
        for oid, eur in sorted(org_totals.items(), key=lambda kv: -kv[1])[:25]
    ]
    return {
        "total_cases": stats["total_cases"],
        "total_audits": stats["total_audits"],
        "cases_with_audits": stats["cases_with_audits"],
        "auto_flagged_cases": stats["auto_flagged_cases"],
        "allocation_gap_cases": stats["allocation_gap_cases"],
        "terminated_cases": stats["terminated_cases"],
        "cases_with_replies": stats["cases_with_replies"],
        "red": stats["light_red"],
        "yellow": stats["light_yellow"],
        "orange": stats["light_orange"],
        "green": stats["light_green"],
        "blue": stats["light_blue"],
        "gray": stats["light_gray"],
        "strong_consensus": stats["level_strong_consensus"],
        "early_agreement": stats["level_early_agreement"],
        "disputed_new_evidence": stats["level_disputed_new_evidence"],
        "suspected_anomaly": stats["level_suspected_anomaly"],
        "in_progress": stats["level_in_progress"],
        "total_ceiling_eur": round(total_ceiling, 2),
        "total_partner_sum_eur": round(total_partner_sum, 2),
        "total_unassigned_gap_eur": round(total_unassigned, 2),
        "total_terminated_ceiling_eur": round(total_term, 2),
        "active_assigned_eur": round(active_assigned, 2),
        "active_unassigned_gap_eur": round(active_unassigned, 2),
        "total_organisations_count": total_orgs_count,
        "countries": sorted(countries_set),
        "topics": sorted(topics_set),
        "ai_brands_active": sorted(ai_brands),
        "top_countries": top_countries,
        "top_orgs": top_orgs,
        "source_health_incidents_total": incidents_total,
    }


def rebuild_all() -> dict[str, Any]:
    SITE_AUDIT_SHARDS_DIR.mkdir(parents=True, exist_ok=True)
    catalog = load_plain_english_catalog()
    incidents_by_grant = load_source_incidents_by_grant()
    audits_map, replies_map = load_audits_and_replies_map()
    all_cases = iter_all_cases()

    index_items: list[dict[str, Any]] = []
    by_prog_items: dict[str, list[dict[str, Any]]] = defaultdict(list)

    all_ai_brands: set[str] = set()
    prog_ai_brands: dict[str, set[str]] = defaultdict(set)

    global_country_totals: dict[str, float] = defaultdict(float)
    global_country_grants: dict[str, int] = defaultdict(int)
    global_org_totals: dict[str, float] = defaultdict(float)
    global_org_grants: dict[str, int] = defaultdict(int)
    global_org_meta: dict[str, tuple[str, str]] = {}

    prog_country_totals: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    prog_country_grants: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    prog_org_totals: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    prog_org_grants: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    prog_org_meta: dict[str, dict[str, tuple[str, str]]] = defaultdict(dict)

    audit_shards: dict[str, dict[str, Any]] = {f"{i:02x}": {} for i in range(NUM_AUDIT_SHARDS)}

    fts_horizon_overlap_cases = 0
    fts_horizon_overlap_eur = 0.0

    for case_data in all_cases:
        gid = case_data["grant_id"]
        prog = case_data.get("programme") or "HORIZON"
        if prog == "FTS" and "horizon europe" in (case_data.get("framework_programme") or "").lower():
            fts_horizon_overlap_cases += 1
            fts_horizon_overlap_eur += float(case_data["financials"]["eu_grant_ceiling_eur"])
        audits = audits_map.get(gid, [])
        replies = replies_map.get(gid, [])
        incidents = incidents_by_grant.get(gid, [])

        has_activity = bool(audits or replies or incidents)
        if has_activity:
            consensus = compute_case_consensus(case_data, audits, replies, catalog=catalog)
            audit_shards[shard_hex(gid)][gid] = {
                "grant_id": gid,
                "consensus": consensus,
                "audits": sorted(audits, key=lambda a: a.get("submitted_at", ""), reverse=True),
                "replies": replies,
                "source_incidents": incidents[-10:],
            }
            traffic_light = consensus["traffic_light"]
            consensus_level = consensus["consensus_level"]
            consensus_label = consensus["label"]
            top_category = consensus["top_category"]
            total_audits = consensus["total_audits"]
            unique_contributors = consensus["unique_contributors"]
            unique_ai_brands = consensus["unique_ai_brands"]
            needs_fresh = consensus["needs_fresh_verification"]
            new_ev_urls = consensus.get("new_evidence_urls") or []
            has_reply = consensus["has_official_reply"]
            has_ai_pe = consensus["ai_plain_english"] is not None
            ai_pe_what = (consensus["ai_plain_english"] or {}).get("what_is_this", "")
            ai_pe_issue = (consensus["ai_plain_english"] or {}).get("whats_the_issue", "")
            ai_pe_why = (consensus["ai_plain_english"] or {}).get("why_might_that_happen", "")
            for brand in consensus.get("ai_brands_used", []):
                all_ai_brands.add(brand)
                prog_ai_brands[prog].add(brand)
        else:
            traffic_light = "gray"
            consensus_level = "unchecked"
            consensus_label = "Unchecked"
            top_category = None
            total_audits = 0
            unique_contributors = 0
            unique_ai_brands = 0
            needs_fresh = 0
            new_ev_urls = []
            has_reply = False
            has_ai_pe = False
            ai_pe_what = ""
            ai_pe_issue = ""
            ai_pe_why = ""

        seen_org_in_grant: set[str] = set()
        seen_ctry_in_grant: set[str] = set()
        for p in case_data.get("partners", []):
            amt = float(p.get("net_ec_contribution_eur", 0.0))
            ctry = (p.get("country") or "").strip().upper()
            if ctry:
                global_country_totals[ctry] += amt
                prog_country_totals[prog][ctry] += amt
                if ctry not in seen_ctry_in_grant:
                    global_country_grants[ctry] += 1
                    prog_country_grants[prog][ctry] += 1
                    seen_ctry_in_grant.add(ctry)
            org_id = (p.get("organisation_id") or "").strip()
            org_name = (p.get("name") or "").strip()
            org_key = org_id or org_name
            if org_key and org_name:
                global_org_totals[org_key] += amt
                prog_org_totals[prog][org_key] += amt
                if org_key not in seen_org_in_grant:
                    global_org_grants[org_key] += 1
                    prog_org_grants[prog][org_key] += 1
                    seen_org_in_grant.add(org_key)
                if org_key not in global_org_meta:
                    global_org_meta[org_key] = (org_name, ctry)
                if org_key not in prog_org_meta[prog]:
                    prog_org_meta[prog][org_key] = (org_name, ctry)

        fin = case_data["financials"]
        cat_entry = catalog.get(gid, {})
        topic = cat_entry.get("topic") or case_data.get("topic") or "Science & Society"
        title = case_data.get("title", "")
        short_title = title if len(title) <= 145 else title[:142].rsplit(" ", 1)[0] + "..."

        row: dict[str, Any] = {
            "grant_id": gid,
            "programme": prog,
            "acronym": case_data["acronym"],
            "title": short_title,
            "topic": topic,
            "status": case_data["status"],
            "coordinator_name": case_data["coordinator"]["name"],
            "coordinator_id": case_data["coordinator"].get("organisation_id", ""),
            "coordinator_country": case_data["coordinator"]["country"],
            "countries": case_data.get("countries", []),
            "eu_grant_ceiling_eur": fin["eu_grant_ceiling_eur"],
            "sum_partner_allocations_eur": fin["sum_partner_allocations_eur"],
            "allocation_gap_eur": fin["allocation_gap_eur"],
            "allocation_gap_pct": fin["allocation_gap_pct"],
            "partner_row_count": fin["partner_row_count"],
            "zero_eu_associated_partners": fin.get("zero_eu_associated_partners", 0),
            "auto_flags": case_data["auto_screening"]["flags"],
            "traffic_light": traffic_light,
            "consensus_level": consensus_level,
            "consensus_label": consensus_label,
            "total_audits": total_audits,
            "unique_contributors": unique_contributors,
            "unique_ai_brands": unique_ai_brands,
        }
        if top_category:
            row["top_category"] = top_category
        if needs_fresh:
            row["needs_fresh_verification"] = needs_fresh
        if new_ev_urls:
            row["new_evidence_urls"] = new_ev_urls
        if has_reply:
            row["has_official_reply"] = True
        if has_ai_pe:
            row["has_ai_plain_english"] = True
            row["plain_english_what"] = ai_pe_what
            row["plain_english_summary"] = ai_pe_issue
            row["plain_english_why"] = ai_pe_why
        elif cat_entry.get("what_is_this"):
            row["plain_english_what"] = cat_entry["what_is_this"]
        if incidents:
            row["has_source_incidents"] = True

        index_items.append(row)
        by_prog_items[prog].append(row)

    # Write 64 compact gzipped sharded audit bundles (cuts site/data/audit_shards ~80% for GitHub Pages!)
    for skey, bucket in audit_shards.items():
        write_json_gz_if_changed(SITE_AUDIT_SHARDS_DIR / f"{skey}.json.gz", bucket)
        legacy_uncompressed = SITE_AUDIT_SHARDS_DIR / f"{skey}.json"
        if legacy_uncompressed.exists():
            legacy_uncompressed.unlink()

    # Clean up legacy per-grant site/data/audits/ directory so Pages stays fast & lean
    if SITE_AUDITS_DIR.exists():
        shutil.rmtree(SITE_AUDITS_DIR, ignore_errors=True)

    light_order = {"red": 0, "yellow": 1, "orange": 2, "green": 3, "blue": 4, "gray": 5}
    def sort_key(item: dict[str, Any]) -> tuple[Any, ...]:
        return (
            light_order.get(item["traffic_light"], 9),
            0 if "allocation_gap" in item["auto_flags"] else 1,
            -abs(item["allocation_gap_eur"]),
            -item["eu_grant_ceiling_eur"],
        )

    index_items.sort(key=sort_key)

    snapshot_meta = {}
    snap_path = SNAPSHOTS_DIR / "cordis_horizon_snapshot.json"
    if snap_path.exists():
        snapshot_meta = json.loads(snap_path.read_text(encoding="utf-8"))
    extra_snap_path = SNAPSHOTS_DIR / "eu_programmes_snapshot.json"
    if extra_snap_path.exists():
        snapshot_meta["programmes_meta"] = json.loads(extra_snap_path.read_text(encoding="utf-8")).get("programmes", {})

    incidents_total = sum(len(v) for v in incidents_by_grant.values())
    now_iso = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")

    global_summary = summarize_bucket(
        index_items,
        global_country_totals,
        global_country_grants,
        global_org_totals,
        global_org_grants,
        global_org_meta,
        all_ai_brands,
        incidents_total,
        len(global_org_meta),
    )
    if fts_horizon_overlap_cases > 0:
        global_summary["fts_horizon_overlap_cases"] = fts_horizon_overlap_cases
        global_summary["fts_horizon_overlap_eur"] = round(fts_horizon_overlap_eur, 2)
        global_summary["deduplicated_total_ceiling_eur"] = round(
            max(0.0, global_summary["total_ceiling_eur"] - fts_horizon_overlap_eur), 2
        )

    programmes_summary: dict[str, Any] = {}
    loaded_programmes: list[str] = []
    for prog in PROGRAMME_ORDER:
        p_items = by_prog_items.get(prog)
        if not p_items:
            continue
        loaded_programmes.append(prog)
        p_items.sort(key=sort_key)
        p_summary = summarize_bucket(
            p_items,
            prog_country_totals[prog],
            prog_country_grants[prog],
            prog_org_totals[prog],
            prog_org_grants[prog],
            prog_org_meta[prog],
            prog_ai_brands[prog],
            incidents_total,
            len(prog_org_meta[prog]),
        )
        programmes_summary[prog] = p_summary
        pack_payload = {
            "generated_utc": now_iso,
            "format": "columnar_v1",
            "programme": prog,
            "summary": p_summary,
            "cols": SITE_COLS,
            "rows": [row_to_columnar(it) for it in p_items],
        }
        write_json_gz_if_changed(SITE_DATA_DIR / f"index-{prog}.json.gz", pack_payload)
        legacy_idx = SITE_DATA_DIR / f"index-{prog}.json"
        if legacy_idx.exists():
            legacy_idx.unlink()

    # Write tiny (~30 KB) site/data/overview.json for instant "All EU Funds (Everything)" startup
    # Surface Red/Yellow first, then Orange (Suspected Anomalies — gaps first), then unchecked gaps across all 5 funds
    featured_items = sorted(
        index_items,
        key=lambda it: (
            0 if it["traffic_light"] in ("red", "yellow") else (
                1 if it["traffic_light"] == "orange" else 2
            ),
            0 if "allocation_gap" in it["auto_flags"] else 1,
            -abs(it["allocation_gap_eur"]),
            -it["eu_grant_ceiling_eur"],
        ),
    )[:200]
    overview_payload = {
        "generated_utc": now_iso,
        "format": "overview_v2",
        "snapshot": snapshot_meta,
        "loaded_programmes": loaded_programmes,
        "summary": global_summary,
        "programmes": programmes_summary,
        "cols": SITE_COLS,
        "featured_rows": [row_to_columnar(it) for it in featured_items],
    }
    write_json_if_changed(SITE_DATA_DIR / "overview.json", overview_payload, compact=True)

    # Remove old monolithic site/data/site-index.json if present (replaced by overview.json + index-<PROG>.json)
    legacy_site_idx = SITE_DATA_DIR / "site-index.json"
    if legacy_site_idx.exists():
        legacy_site_idx.unlink()

    # Verify-First Priority Queue for autonomous AI agents (data/site-index.json):
    #   1) verify_first   : Yellow (Disputed) -> Orange (Suspected Anomaly, 2 checks then 1 check, gaps first)
    #                       -> Blue (In Progress, 2 checks then 1 check) -> Early Agreement (<5 checks)
    #   2) unchecked_next : Unchecked math-gap -> Unchecked terminated -> Unchecked biggest budgets
    verify_candidates = [
        it for it in index_items
        if it["traffic_light"] in ("yellow", "orange", "blue")
        or (it["consensus_level"] == "early_agreement" and it["total_audits"] < 5)
    ]
    verify_candidates.sort(
        key=lambda it: (
            0 if it["consensus_level"] == "disputed_new_evidence" else (
                1 if it["traffic_light"] == "yellow" else (
                    2 if it["traffic_light"] == "orange" and it["total_audits"] >= 2 else (
                        3 if it["traffic_light"] == "orange" else (
                            4 if it["traffic_light"] == "blue" and it["total_audits"] >= 2 else (
                                5 if it["traffic_light"] == "blue" else 6
                            )
                        )
                    )
                )
            ),
            0 if "allocation_gap" in it["auto_flags"] else (1 if it["status"] == "TERMINATED" else 2),
            -it["total_audits"],
            -abs(it["allocation_gap_eur"]),
            -it["eu_grant_ceiling_eur"],
        )
    )
    verify_first = verify_candidates[:300]

    unchecked_candidates = [it for it in index_items if it["total_audits"] == 0]
    unchecked_candidates.sort(
        key=lambda it: (
            0 if "allocation_gap" in it["auto_flags"] else (
                1 if it["status"] == "TERMINATED" else 2
            ),
            -abs(it["allocation_gap_eur"]),
            -it["eu_grant_ceiling_eur"],
        )
    )
    unchecked_next = unchecked_candidates[:300]

    combined_queue = verify_first + unchecked_next
    agent_queue_index = {
        "generated_utc": now_iso,
        "priority_policy": "verify_first_then_unchecked",
        "note": (
            f"Verify-First priority queue across ALL {len(index_items):,} official EU grants ({', '.join(loaded_programmes)}). "
            "Always pick from `verify_first` first (skipping any grant your github_handle already audited) so in-progress & disputed grants reach multi-AI consensus fastest; "
            "then pick from `unchecked_next`. `cases` combines both lists in priority order. "
            "Full per-programme indexes live in site/data/index-<PROG>.json.gz; look up any grant via `python scripts/get_case.py <grant-id>`."
        ),
        "snapshot": snapshot_meta,
        "loaded_programmes": loaded_programmes,
        "summary": global_summary,
        "programmes": {
            p: {
                "total_cases": ps["total_cases"],
                "cases_with_audits": ps["cases_with_audits"],
                "total_ceiling_eur": ps["total_ceiling_eur"],
                "allocation_gap_cases": ps["allocation_gap_cases"],
                "terminated_cases": ps["terminated_cases"],
            }
            for p, ps in programmes_summary.items()
        },
        "verify_first": verify_first,
        "unchecked_next": unchecked_next,
        "cases": combined_queue,
    }
    write_json_if_changed(ROOT_DIR / "data" / "site-index.json", agent_queue_index, compact=False)

    # Auto-generate SEO sitemap.xml
    site_base = os.environ.get("OPEN_EU_AUDIT_SITE_URL") or "https://vektorerror.github.io/open-eu-audit/"
    if not site_base.endswith("/"):
        site_base += "/"
    lastmod = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    sitemap_urls = [
        (site_base, "1.0"),
        (f"{site_base}eu-accounting-rules.html", "0.95"),
        (f"{site_base}updates.html", "0.95"),
        (f"{site_base}?programme=HORIZON", "0.9"),
        (f"{site_base}?programme=H2020", "0.9"),
        (f"{site_base}?programme=FP7", "0.9"),
        (f"{site_base}?programme=FTS", "0.9"),
        (f"{site_base}?programme=KOHESIO", "0.9"),
        (f"{site_base}?filter=checked_by_ai", "0.8"),
        (f"{site_base}?filter=unassigned_gaps", "0.8"),
        (f"{site_base}?filter=terminated", "0.8"),
        (f"{site_base}llms.txt", "0.7"),
    ]
    for item in featured_items[:200]:
        sitemap_urls.append((f"{site_base}?grant={item['grant_id']}", "0.6"))
    sitemap_lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">',
    ]
    for u, prio in sitemap_urls:
        safe_u = u.replace("&", "&amp;")
        sitemap_lines.append(f"  <url><loc>{safe_u}</loc><lastmod>{lastmod}</lastmod><priority>{prio}</priority></url>")
    sitemap_lines.append("</urlset>")
    sitemap_text = "\n".join(sitemap_lines) + "\n"
    sitemap_path = ROOT_DIR / "site" / "sitemap.xml"
    if not sitemap_path.exists() or sitemap_path.read_text(encoding="utf-8") != sitemap_text:
        sitemap_path.write_text(sitemap_text, encoding="utf-8")

    return {
        "generated_utc": now_iso,
        "snapshot": snapshot_meta,
        "loaded_programmes": loaded_programmes,
        "summary": global_summary,
        "programmes": programmes_summary,
        "cases": index_items,
    }


def main() -> int:
    index = rebuild_all()
    s = index["summary"]
    progs = ", ".join(f"{p}:{index['programmes'][p]['total_cases']:,}" for p in index["loaded_programmes"])
    print(
        f"Consensus rebuilt for {s['total_cases']:,} EU grants ({progs}) | "
        f"Checked: {s['cases_with_audits']:,} | In Progress: {s['blue']:,} | Unchecked: {s['gray']:,} | "
        f"Total EU promised: {fmt_short_eur(s['total_ceiling_eur'])}, "
        f"Unassigned gap: {fmt_short_eur(s['total_unassigned_gap_eur'])}, "
        f"Terminated ceilings: {fmt_short_eur(s['total_terminated_ceiling_eur'])}."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
