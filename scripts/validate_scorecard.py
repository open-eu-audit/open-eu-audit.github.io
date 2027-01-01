#!/usr/bin/env python3
"""
The Automatic Bouncer for open-eu-audit.

Validates one or more submitted scorecard JSON files against:
  1. Completeness & strict schema rules
  2. Exact arithmetic verification against official EU CORDIS case.json
  3. Safe, factual-only wording (blocks accusatory/defamatory terms)
  4. Live source URL verification (HTTP status < 400)
  5. Anti-spam rules (1 scorecard per contributor per grant; optional PR handle + GitHub account age check)

Zero external dependencies (Python 3 standard library only).
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import math
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT_DIR = (
    Path(os.environ["OPEN_EU_AUDIT_ROOT"]).resolve()
    if os.environ.get("OPEN_EU_AUDIT_ROOT")
    else Path(__file__).resolve().parent.parent
)
CASES_DIR = ROOT_DIR / "data" / "cases"
SOURCE_HEALTH_LOG_PATH = ROOT_DIR / "data" / "source_health_log.json"
SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))
from get_case import load_case  # noqa: E402
DEFAULT_LINK_TIMEOUT_SECONDS = 90
DEFAULT_LINK_RETRIES = 2
MAX_HEALTH_LOG_ENTRIES = 500
MAX_CONCURRENT_PER_HOST = 3
WAF_BLOCK_RE = re.compile(r"\bHTTP (403|429)\b")

VALID_PROGRAMMES = {"HORIZON", "H2020", "FP7", "FP6", "FP5", "FTS", "KOHESIO", "ECA_TRANSPORT"}
VALID_SUBMISSION_METHODS = {"ai_auditor_cli", "web_paste_tool", "manual_pr"}
VALID_AI_BRANDS = {
    "openai",
    "anthropic",
    "google",
    "xai",
    "mistral",
    "meta_llama",
    "deepseek",
    "qwen",
    "other",
}
VALID_MATH_VERDICTS = {"reproduced", "disputed", "not_applicable"}
VALID_STATUSES = {"explained", "unexplained_anomaly", "insufficient_evidence"}
VALID_CATEGORIES = {
    "clean_match",
    "associated_partner_zero_eu",
    "coordinator_change_or_insolvency",
    "grant_amendment_or_unused_ceiling",
    "terminated_with_public_reason",
    "unexplained_allocation_gap",
    "unexplained_termination",
    "missing_or_incomplete_data",
    "other_documented_factor",
}
VALID_CONFIDENCE = {"low", "medium", "high"}
VALID_SOURCE_TYPES = {"official_eu", "official_external_record", "news_or_third_party"}

EXPLAINED_ONLY_CATEGORIES = {
    "clean_match",
    "associated_partner_zero_eu",
    "terminated_with_public_reason",
}
ANOMALY_ONLY_CATEGORIES = {
    "unexplained_allocation_gap",
    "unexplained_termination",
}

HANDLE_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?$")
GRANT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
ISO_TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$")

# Strictly block accusatory / defamatory terms (and common inflections) to keep all public records factual and legally safe.
BLOCKED_WORDS_RE = re.compile(
    r"\b("
    r"fraud|fraudulent|fraudster|fraudsters|defraud|defrauded|defrauding|"
    r"scam|scams|scammer|scammers|scammed|scamming|"
    r"embezzle|embezzled|embezzling|embezzlement|"
    r"misappropriate|misappropriated|misappropriating|misappropriation|"
    r"stolen|steal|steals|stealing|theft|thief|thieves|"
    r"corrupt|corrupted|corrupting|corruption|"
    r"criminal|criminals|bribe|bribes|bribed|bribery|kickback|kickbacks|kick-back|kick-backs|"
    r"money[\s-]+laundering|laundered|crook|crooks|crooked|racket|illegal\s+scheme"
    r")\b",
    re.IGNORECASE,
)

OFFICIAL_EU_DOMAINS = (
    "europa.eu",
    "cordis.europa.eu",
    "ec.europa.eu",
    "eca.europa.eu",
    "data.europa.eu",
)


def is_official_eu_url(url: str) -> bool:
    try:
        host = (urllib.parse.urlparse(url).hostname or "").lower()
    except ValueError:
        return False
    return any(host == d or host.endswith("." + d) for d in OFFICIAL_EU_DOMAINS)


def is_waf_or_rate_limit_error(msg: str) -> bool:
    """Return True only when an HTTP check failed with 403 (WAF block) or 429 (rate-limit)."""
    return bool(WAF_BLOCK_RE.search(msg or ""))


def record_source_incident(
    *,
    grant_id: str,
    url: str,
    error: str,
    attempts: int,
    timeout_seconds: int,
    contributor_handle: str = "",
    ai_brand: str = "",
    ai_model: str = "",
    log_path: Path = SOURCE_HEALTH_LOG_PATH,
) -> None:
    """Append a failed/timed-out source URL check to the shared source_health_log.json."""
    try:
        host = (urllib.parse.urlparse(url).hostname or "").lower()
    except ValueError:
        host = ""

    payload: dict[str, Any] = {
        "schema_version": "1.0",
        "description": (
            "Shared log of official EU / external source loading failures or timeouts "
            "(after 2 attempts at 90s each) encountered by the Automatic Bouncer, so other AI agents "
            "and contributors can cross-check whether CORDIS or another source had loading issues on a grant."
        ),
        "incidents": [],
    }
    if log_path.exists():
        try:
            existing = json.loads(log_path.read_text(encoding="utf-8"))
            if isinstance(existing, dict) and isinstance(existing.get("incidents"), list):
                payload = existing
        except Exception:
            pass

    payload["incidents"].append(
        {
            "timestamp_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "grant_id": grant_id,
            "url": url,
            "host": host,
            "error": error,
            "attempts": attempts,
            "timeout_seconds": timeout_seconds,
            "reported_by_handle": contributor_handle,
            "ai_brand": ai_brand,
            "ai_model": ai_model,
        }
    )
    if len(payload["incidents"]) > MAX_HEALTH_LOG_ENTRIES:
        payload["incidents"] = payload["incidents"][-MAX_HEALTH_LOG_ENTRIES:]

    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def check_url_live(
    url: str,
    timeout: int = DEFAULT_LINK_TIMEOUT_SECONDS,
    retries: int = DEFAULT_LINK_RETRIES,
) -> tuple[bool, str, int]:
    """
    Verify URL responds with HTTP 200-399.
    Allows up to `timeout` seconds per attempt (default 90s for slow CORDIS pages)
    and tries up to `retries` attempts (default 2) before returning failure.
    Returns (ok, status_or_error, attempts_made).
    """
    headers = {
        "User-Agent": "open-eu-audit-bouncer/1.0 (+https://github.com/VektorError/open-eu-audit)",
        "Accept": "text/html,application/json,*/*;q=0.8",
        "Accept-Encoding": "gzip",
        "Connection": "close",
    }
    last_err = "Unreachable"
    attempts_made = 0
    for attempt in range(max(1, retries)):
        attempts_made = attempt + 1
        for method in ("HEAD", "GET"):
            req = urllib.request.Request(url, headers=headers, method=method)
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    code = getattr(resp, "status", 200)
                    if 200 <= code < 400:
                        return True, f"HTTP {code}", attempts_made
                    last_err = f"HTTP {code}"
                    if code < 500:
                        return False, last_err, attempts_made
            except urllib.error.HTTPError as exc:
                # Some servers reject HEAD with 403/405/501 but succeed on GET
                if method == "HEAD" and exc.code in (403, 405, 501):
                    continue
                last_err = f"HTTP {exc.code}"
                if (exc.code >= 500 or exc.code == 429) and attempt < retries - 1:
                    break
                return False, last_err, attempts_made
            except Exception as exc:
                last_err = str(exc)
                if method == "HEAD":
                    continue
        if attempt < retries - 1:
            time.sleep(min(2.0, max(0.1, timeout / 45.0)))
    return False, f"Failed after {attempts_made} attempt(s) ({timeout}s timeout each): {last_err}", attempts_made


def check_github_account_age(handle: str, min_days: int) -> tuple[bool, str]:
    url = f"https://api.github.com/users/{urllib.parse.quote(handle)}"
    headers = {
        "User-Agent": "open-eu-audit-bouncer/1.0",
        "Accept": "application/vnd.github+json",
    }
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        created_at = data.get("created_at")
        if not created_at:
            return False, "GitHub API did not return created_at for contributor handle"
        created_dt = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
        age_days = (datetime.now(timezone.utc) - created_dt).days
        if age_days < min_days:
            return False, f"GitHub account '@{handle}' is {age_days} days old (minimum required: {min_days} days)"
        return True, f"Account age OK ({age_days} days)"
    except Exception as exc:
        return False, f"Could not verify GitHub account age for '@{handle}': {exc}"


def validate_scorecard_file(
    scorecard_path: Path,
    *,
    skip_network: bool = False,
    pr_author: str | None = None,
    min_account_age_days: int = 0,
    link_timeout_seconds: int = DEFAULT_LINK_TIMEOUT_SECONDS,
    link_retries: int = DEFAULT_LINK_RETRIES,
    health_log_path: Path | None = SOURCE_HEALTH_LOG_PATH,
    url_cache: dict[str, tuple[bool, str, int]] | None = None,
    account_age_cache: dict[str, tuple[bool, str]] | None = None,
    warnings: list[str] | None = None,
) -> list[str]:
    errors: list[str] = []
    scorecard_path = scorecard_path.resolve()

    if not scorecard_path.exists():
        return [f"File does not exist: {scorecard_path}"]

    try:
        data: dict[str, Any] = json.loads(scorecard_path.read_text(encoding="utf-8"))
    except Exception as exc:
        return [f"Invalid JSON: {exc}"]

    if not isinstance(data, dict):
        return ["Scorecard root must be a JSON object"]

    # 1. Required top-level keys
    required_top = [
        "schema_version",
        "grant_id",
        "programme",
        "snapshot_date",
        "submitted_at",
        "contributor",
        "ai",
        "math_check",
        "assessment",
        "plain_english",
        "sources",
    ]
    for key in required_top:
        if key not in data:
            errors.append(f"Missing required field: '{key}'")
    if errors:
        return errors

    if data["schema_version"] != "1.0":
        errors.append(f"Unsupported schema_version '{data['schema_version']}' (expected '1.0')")

    grant_id = str(data["grant_id"]).strip()
    if not GRANT_ID_RE.match(grant_id):
        return [f"Invalid grant_id '{grant_id}' (only letters, digits, hyphens, and underscores allowed)"]
    if data["programme"] not in VALID_PROGRAMMES:
        errors.append(f"Invalid programme '{data['programme']}'")
    if not isinstance(data["snapshot_date"], str) or not DATE_RE.match(data["snapshot_date"]):
        errors.append("snapshot_date must be YYYY-MM-DD")
    if not isinstance(data["submitted_at"], str) or not ISO_TS_RE.match(data["submitted_at"]):
        errors.append("submitted_at must be an ISO-8601 UTC timestamp (e.g. 2026-12-29T16:15:00Z)")

    # Verify folder placement: data/cases/<grant_id>/audits/<file>.json
    expected_audits_dir = (CASES_DIR / grant_id / "audits").resolve()
    if scorecard_path.parent != expected_audits_dir:
        errors.append(
            f"Scorecard must be placed inside data/cases/{grant_id}/audits/ (found in {scorecard_path.parent})"
        )

    case_data = load_case(grant_id)
    if not case_data:
        errors.append(
            f"Grant '{grant_id}' does not exist in official EU catalog (site/data/case_shards/ or data/cases/{grant_id}/case.json)"
        )
        return errors

    # 2. Contributor validation + anti-spam
    contributor = data.get("contributor")
    if not isinstance(contributor, dict):
        errors.append("contributor must be a JSON object")
        contributor = {}
    handle = contributor.get("github_handle", "")
    if not isinstance(handle, str) or not HANDLE_RE.match(handle):
        errors.append(f"Invalid contributor.github_handle: '{handle}'")
    if contributor.get("submission_method") not in VALID_SUBMISSION_METHODS:
        errors.append(f"Invalid contributor.submission_method: '{contributor.get('submission_method')}'")

    if pr_author and handle.lower() != pr_author.lower():
        errors.append(
            f"Contributor handle '@{handle}' must match the Pull Request author '@{pr_author}'"
        )

    # Anti-spam: Max 1 scorecard per contributor per grant
    if expected_audits_dir.exists() and isinstance(handle, str) and handle:
        for existing_file in expected_audits_dir.glob("*.json"):
            if existing_file.resolve() == scorecard_path:
                continue
            try:
                existing_data = json.loads(existing_file.read_text(encoding="utf-8"))
                existing_handle = existing_data.get("contributor", {}).get("github_handle", "")
                if existing_handle.lower() == handle.lower():
                    errors.append(
                        f"Duplicate submission: '@{handle}' already submitted a scorecard for grant {grant_id} ({existing_file.name}). "
                        "Update your existing file instead of adding a second scorecard."
                    )
            except Exception:
                continue

    if min_account_age_days > 0 and not skip_network and isinstance(handle, str) and HANDLE_RE.match(handle):
        age_key = f"{handle.lower()}:{min_account_age_days}"
        if account_age_cache is not None and age_key in account_age_cache:
            ok_age, msg_age = account_age_cache[age_key]
        else:
            ok_age, msg_age = check_github_account_age(handle, min_account_age_days)
            if account_age_cache is not None:
                account_age_cache[age_key] = (ok_age, msg_age)
        if not ok_age:
            errors.append(msg_age)

    # 3. AI metadata validation
    ai = data.get("ai")
    if not isinstance(ai, dict):
        errors.append("ai must be a JSON object")
        ai = {}
    if ai.get("brand") not in VALID_AI_BRANDS:
        errors.append(f"Invalid ai.brand '{ai.get('brand')}' (must be one of {sorted(VALID_AI_BRANDS)})")
    model = ai.get("model", "")
    if not isinstance(model, str) or not (2 <= len(model.strip()) <= 80):
        errors.append("ai.model must be a string between 2 and 80 characters")
    if not isinstance(ai.get("prompt_version"), str) or not ai.get("prompt_version").strip():
        errors.append("ai.prompt_version is required")

    # 4. Deterministic Math Re-Verification against official EU case.json
    mc = data.get("math_check")
    if not isinstance(mc, dict):
        errors.append("math_check must be a JSON object")
        mc = {}
    verdict = mc.get("verdict")
    if verdict not in VALID_MATH_VERDICTS:
        errors.append(f"Invalid math_check.verdict '{verdict}'")

    def parse_finite_number(val: Any) -> float:
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            raise ValueError("not a numeric value")
        f = float(val)
        if not math.isfinite(f):
            raise ValueError("non-finite number")
        return f

    try:
        reported_ceiling = parse_finite_number(mc["eu_grant_ceiling_eur"])
        reported_sum = parse_finite_number(mc["sum_partner_allocations_eur"])
        reported_gap = parse_finite_number(mc["allocation_gap_eur"])
        raw_count = mc["partner_row_count"]
        if isinstance(raw_count, bool) or not isinstance(raw_count, int) or raw_count < 0:
            raise ValueError("partner_row_count must be a non-negative integer")
        reported_count = raw_count
    except (KeyError, TypeError, ValueError):
        errors.append("math_check numeric fields (eu_grant_ceiling_eur, sum_partner_allocations_eur, allocation_gap_eur, partner_row_count) must be valid finite numbers")
        reported_ceiling = reported_sum = reported_gap = 0.0
        reported_count = -1

    if reported_count >= 0:
        # Internal arithmetic check
        if abs((reported_ceiling - reported_sum) - reported_gap) > 0.05:
            errors.append(
                f"Internal math error: eu_grant_ceiling_eur ({reported_ceiling:.2f}) - "
                f"sum_partner_allocations_eur ({reported_sum:.2f}) != allocation_gap_eur ({reported_gap:.2f})"
            )

        official = case_data["financials"]
        if verdict == "reproduced":
            if abs(reported_ceiling - official["eu_grant_ceiling_eur"]) > 0.05:
                errors.append(
                    f"Math mismatch: reported ceiling €{reported_ceiling:,.2f} != official EU ceiling €{official['eu_grant_ceiling_eur']:,.2f}"
                )
            if abs(reported_sum - official["sum_partner_allocations_eur"]) > 0.05:
                errors.append(
                    f"Math mismatch: reported partner sum €{reported_sum:,.2f} != official EU partner sum €{official['sum_partner_allocations_eur']:,.2f}"
                )
            if abs(reported_gap - official["allocation_gap_eur"]) > 0.05:
                errors.append(
                    f"Math mismatch: reported allocation gap €{reported_gap:,.2f} != official EU gap €{official['allocation_gap_eur']:,.2f}"
                )
            if reported_count != official["partner_row_count"]:
                errors.append(
                    f"Partner count mismatch: reported {reported_count} != official {official['partner_row_count']}"
                )

    # 5. Assessment completeness, logical consistency & legal-safety filter
    assessment = data.get("assessment")
    if not isinstance(assessment, dict):
        errors.append("assessment must be a JSON object")
        assessment = {}
    status = assessment.get("status")
    category = assessment.get("category")
    confidence = assessment.get("confidence")
    summary = assessment.get("summary", "")
    limitations = assessment.get("limitations", "")

    if status not in VALID_STATUSES:
        errors.append(f"Invalid assessment.status '{status}'")
    if category not in VALID_CATEGORIES:
        errors.append(f"Invalid assessment.category '{category}'")
    if confidence not in VALID_CONFIDENCE:
        errors.append(f"Invalid assessment.confidence '{confidence}'")

    if status == "unexplained_anomaly" and category in EXPLAINED_ONLY_CATEGORIES:
        errors.append(f"Inconsistent assessment: category '{category}' cannot have status 'unexplained_anomaly'")
    if status == "explained" and category in ANOMALY_ONLY_CATEGORIES:
        errors.append(f"Inconsistent assessment: category '{category}' cannot have status 'explained'")
    if category == "clean_match" and verdict == "reproduced":
        official_gap = abs(case_data["financials"]["allocation_gap_eur"])
        if official_gap >= 100.0 or case_data.get("status") == "TERMINATED":
            errors.append(
                f"Inconsistent category 'clean_match': official EU record has an allocation gap of €{official_gap:,.2f} "
                f"and status '{case_data.get('status')}'."
            )

    # 5a. Official EU Accounting Rules enforcement (EU-R2, EU-R3, EU-R4, EU-R6, EU-R7, EU-R8)
    # See: https://vektorerror.github.io/open-eu-audit/eu-accounting-rules.html
    auto_screening = case_data.get("auto_screening") if isinstance(case_data, dict) else {}
    rule_codes = set((auto_screening or {}).get("accounting_rule_codes") or [])
    auto_flags = set((auto_screening or {}).get("flags") or [])
    official_gap_abs = abs(case_data["financials"]["allocation_gap_eur"])
    canonical_eu_url = str(case_data.get("cordis_url") or "").strip()

    # Check if contributor cited an independent authoritative source beyond the default EU page
    has_external_evidence = False
    raw_sources = data.get("sources")
    if isinstance(raw_sources, list):
        for s in raw_sources:
            if isinstance(s, dict):
                su = str(s.get("url") or "").strip()
                st = s.get("source_type")
                if st in ("official_eu", "official_external_record") and su and su != canonical_eu_url:
                    has_external_evidence = True
                    break

    if category == "unexplained_allocation_gap" and verdict == "reproduced":
        if official_gap_abs < 100.0:
            errors.append(
                f"EU Accounting Rule EU-R2 violation: allocation gap is €{official_gap_abs:,.2f} (< €100 rounding tolerance). "
                "Do not classify sub-€100 rounding differences as 'unexplained_allocation_gap' (use 'explained' / 'clean_match'). "
                "See https://vektorerror.github.io/open-eu-audit/eu-accounting-rules.html#EU-R2"
            )
        elif "allocation_gap" not in auto_flags and not has_external_evidence:
            doc_rules = sorted(rule_codes & {"EU-R2", "EU-R3", "EU-R4", "EU-R7", "EU-R8"})
            if doc_rules:
                primary_rule = doc_rules[0]
                errors.append(
                    f"EU Accounting Rule {primary_rule} violation: this grant's difference is a documented EU open-data reporting convention "
                    f"({', '.join(doc_rules)}), not an unexplained gap. Classify as 'explained' ('other_documented_factor' / 'grant_amendment_or_unused_ceiling') "
                    "or 'insufficient_evidence' ('missing_or_incomplete_data'), OR cite an independent external primary source proving an actual irregularity. "
                    f"See https://vektorerror.github.io/open-eu-audit/eu-accounting-rules.html#{primary_rule}"
                )

    if category == "unexplained_termination" and verdict == "reproduced":
        if case_data.get("status") == "TERMINATED" and official_gap_abs < 100.0 and not has_external_evidence:
            errors.append(
                "EU Accounting Rule EU-R6 violation: terminated grant has €0 math gap and CORDIS publishes no termination-reason field. "
                "Do not classify as 'unexplained_termination' without citing an external primary source documenting an irregularity "
                "(use 'insufficient_evidence' / 'missing_or_incomplete_data', or 'explained' / 'terminated_with_public_reason' if a public reason was found). "
                "See https://vektorerror.github.io/open-eu-audit/eu-accounting-rules.html#EU-R6"
            )

    if not isinstance(summary, str) or not (80 <= len(summary.strip()) <= 3500):
        errors.append("assessment.summary must be 80–3,500 characters")
    if not isinstance(limitations, str) or not (20 <= len(limitations.strip()) <= 1000):
        errors.append("assessment.limitations must be 20–1,000 characters")

    # 5b. Plain English summary completeness & legal-safety filter
    pe = data.get("plain_english", {})
    if not isinstance(pe, dict):
        errors.append("plain_english must be an object with what_is_this, whats_the_issue, and why_might_that_happen")
    else:
        pe_limits = (
            ("what_is_this", 20, 260),
            ("whats_the_issue", 20, 260),
            ("why_might_that_happen", 20, 320),
        )
        for pe_key, min_len, max_len in pe_limits:
            val = pe.get(pe_key, "")
            if not isinstance(val, str) or not (min_len <= len(val.strip()) <= max_len):
                errors.append(f"plain_english.{pe_key} must be {min_len}–{max_len} characters of everyday English")

    # Legal-safety factual wording check (applies to both technical summary and Plain English)
    text_fields_to_check = [
        ("assessment.summary", summary),
        ("assessment.limitations", limitations),
    ]
    if isinstance(pe, dict):
        for pe_key in ("what_is_this", "whats_the_issue", "why_might_that_happen"):
            text_fields_to_check.append((f"plain_english.{pe_key}", pe.get(pe_key, "")))

    for field_name, text_val in text_fields_to_check:
        if isinstance(text_val, str):
            found = BLOCKED_WORDS_RE.findall(text_val)
            if found:
                unique_words = sorted({w.lower() for w in found})
                errors.append(
                    f"Blocked accusatory term(s) in {field_name}: {unique_words}. "
                    "Keep scorecards strictly factual (describe arithmetic differences, amendments, or missing public records—never accuse anyone of fraud or illegal conduct)."
                )

    # 6. Sources validation & live link checks
    sources = data.get("sources")
    canonical_url = str(case_data.get("cordis_url") or "").strip() if isinstance(case_data, dict) else ""
    if not isinstance(sources, list) or not (1 <= len(sources) <= 15):
        errors.append("sources must be a list of 1 to 15 source objects")
    else:
        has_official_eu = False
        seen_urls: set[str] = set()
        for idx, src in enumerate(sources):
            if not isinstance(src, dict):
                errors.append(f"sources[{idx}] must be an object")
                continue
            raw_url = src.get("url")
            raw_title = src.get("title")
            url = raw_url.strip() if isinstance(raw_url, str) else ""
            title = raw_title.strip() if isinstance(raw_title, str) else ""
            stype = src.get("source_type")
            accessed = src.get("accessed_date", "")

            if not url.startswith("https://") or any(ch.isspace() for ch in url):
                errors.append(f"sources[{idx}].url must be a valid https:// URL without spaces (got '{url}')")
            if url in seen_urls:
                errors.append(f"Duplicate URL in sources: '{url}'")
            seen_urls.add(url)

            if len(title) < 3 or len(title) > 200:
                errors.append(f"sources[{idx}].title must be 3–200 characters")
            if stype not in VALID_SOURCE_TYPES:
                errors.append(f"sources[{idx}].source_type invalid: '{stype}'")
            if not isinstance(accessed, str) or not DATE_RE.match(accessed):
                errors.append(f"sources[{idx}].accessed_date must be YYYY-MM-DD")

            if stype == "official_eu":
                if not is_official_eu_url(url):
                    errors.append(
                        f"sources[{idx}] is marked 'official_eu' but URL '{url}' is not on an official europa.eu domain"
                    )
                else:
                    has_official_eu = True

            if not skip_network and url.startswith("https://") and not any(ch.isspace() for ch in url):
                if url_cache is not None and url in url_cache:
                    ok_url, msg_url, attempts_made = url_cache[url]
                else:
                    ok_url, msg_url, attempts_made = check_url_live(
                        url, timeout=link_timeout_seconds, retries=link_retries
                    )
                    if url_cache is not None:
                        url_cache[url] = (ok_url, msg_url, attempts_made)
                if not ok_url:
                    is_canonical_waf_waiver = (
                        stype == "official_eu"
                        and is_official_eu_url(url)
                        and bool(canonical_url)
                        and url == canonical_url
                        and is_waf_or_rate_limit_error(msg_url)
                    )
                    if is_canonical_waf_waiver:
                        if health_log_path is not None:
                            record_source_incident(
                                grant_id=grant_id,
                                url=url,
                                error=f"{msg_url} (waived: canonical official_eu URL blocked by cloud WAF/rate-limit)",
                                attempts=attempts_made,
                                timeout_seconds=link_timeout_seconds,
                                contributor_handle=handle if isinstance(handle, str) else "",
                                ai_brand=str(ai.get("brand", "")) if isinstance(ai, dict) else "",
                                ai_model=str(ai.get("model", "")) if isinstance(ai, dict) else "",
                                log_path=health_log_path,
                            )
                        warn_msg = (
                            f"sources[{idx}].url returned {msg_url} (cloud WAF/rate-limit) on canonical "
                            f"official_eu catalog URL for {grant_id}; waived without rejecting scorecard: {url}"
                        )
                        if warnings is not None:
                            warnings.append(warn_msg)
                        else:
                            print(f"[WARNING]  {scorecard_path}: {warn_msg}")
                    else:
                        if health_log_path is not None:
                            record_source_incident(
                                grant_id=grant_id,
                                url=url,
                                error=msg_url,
                                attempts=attempts_made,
                                timeout_seconds=link_timeout_seconds,
                                contributor_handle=handle if isinstance(handle, str) else "",
                                ai_brand=str(ai.get("brand", "")) if isinstance(ai, dict) else "",
                                ai_model=str(ai.get("model", "")) if isinstance(ai, dict) else "",
                                log_path=health_log_path,
                            )
                        errors.append(
                            f"sources[{idx}].url failed live link check ({msg_url}): {url} "
                            "(logged in data/source_health_log.json for cross-checking)"
                        )

        if not has_official_eu:
            errors.append("At least one official_eu source on europa.eu (e.g., the CORDIS grant page) is required")

    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description="Automatic Bouncer: validate open-eu-audit scorecards.")
    parser.add_argument("files", nargs="*", help="Specific scorecard JSON file(s) to validate. If omitted, validates all audits.")
    parser.add_argument("--skip-network", action="store_true", help="Skip live HTTP link and GitHub account-age checks (for offline testing).")
    parser.add_argument("--pr-author", default=None, help="GitHub username of the Pull Request author (enforces handle match).")
    parser.add_argument("--min-account-age", type=int, default=0, help="Minimum GitHub account age in days (set 2 for public repo).")
    parser.add_argument("--link-timeout", type=int, default=DEFAULT_LINK_TIMEOUT_SECONDS, help="HTTP timeout per attempt in seconds (default: 90).")
    parser.add_argument("--no-health-log", action="store_true", help="Do not write failed URL checks to data/source_health_log.json.")
    args = parser.parse_args()

    targets = [Path(f) for f in args.files] if args.files else sorted(CASES_DIR.glob("*/audits/*.json"))
    if not targets:
        print("No scorecard files found to validate.")
        return 0

    # Pre-check all unique https:// source URLs across the entire batch in parallel (12 concurrent workers)
    # so large 50–100 scorecard PRs validate in seconds instead of waiting one URL at a time.
    url_cache: dict[str, tuple[bool, str, int]] = {}
    account_age_cache: dict[str, tuple[bool, str]] = {}
    if not args.skip_network:
        unique_urls: list[str] = []
        seen_urls: set[str] = set()
        for path in targets:
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(raw, dict) and isinstance(raw.get("sources"), list):
                    for src in raw["sources"]:
                        if isinstance(src, dict) and isinstance(src.get("url"), str):
                            u = src["url"].strip()
                            if u.startswith("https://") and not any(ch.isspace() for ch in u) and u not in seen_urls:
                                seen_urls.add(u)
                                unique_urls.append(u)
            except Exception:
                continue
        if len(unique_urls) > 1:
            workers = min(12, len(unique_urls))
            host_semaphores: dict[str, threading.Semaphore] = {}
            host_sem_lock = threading.Lock()

            def _check_with_host_limit(target_url: str) -> tuple[bool, str, int]:
                host = (urllib.parse.urlparse(target_url).hostname or "").lower()
                with host_sem_lock:
                    sem = host_semaphores.get(host)
                    if sem is None:
                        sem = threading.Semaphore(MAX_CONCURRENT_PER_HOST)
                        host_semaphores[host] = sem
                with sem:
                    return check_url_live(target_url, args.link_timeout, DEFAULT_LINK_RETRIES)

            print(
                f"Checking {len(unique_urls)} unique source URL(s) in parallel "
                f"({workers} workers, max {MAX_CONCURRENT_PER_HOST}/host)..."
            )
            with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
                future_map = {
                    pool.submit(_check_with_host_limit, u): u
                    for u in unique_urls
                }
                for fut in concurrent.futures.as_completed(future_map):
                    u = future_map[fut]
                    try:
                        url_cache[u] = fut.result()
                    except Exception as exc:
                        url_cache[u] = (False, str(exc), 1)

    failed = 0
    for path in targets:
        file_warnings: list[str] = []
        errs = validate_scorecard_file(
            path,
            skip_network=args.skip_network,
            pr_author=args.pr_author,
            min_account_age_days=args.min_account_age,
            link_timeout_seconds=args.link_timeout,
            health_log_path=None if args.no_health_log else SOURCE_HEALTH_LOG_PATH,
            url_cache=url_cache,
            account_age_cache=account_age_cache,
            warnings=file_warnings,
        )
        for w in file_warnings:
            print(f"[WARNING]  {path}: {w}")
        if errs:
            failed += 1
            print(f"[REJECTED] {path}")
            for e in errs:
                print(f"   - {e}")
        else:
            print(f"[PASSED]   {path}")

    print(f"\nBouncer summary: {len(targets) - failed}/{len(targets)} scorecard(s) passed.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
