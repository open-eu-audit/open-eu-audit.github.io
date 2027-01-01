#!/usr/bin/env python3
"""
Deep Multi-Round Bug-Hunt Test Suite (Rounds 1–4) for open-eu-audit.

Round 1: 90s timeout x 2 retry logic & shared source_health_log.json incident tracking
Round 2: Consensus & game-theory edge cases (75% boundary, blog-vs-official proof, URL normalization,
         insufficient_evidence quorum, corrupt files, Right of Reply)
Round 3: Full 100-grant data integrity audit, European currency parser, and verdict="disputed" math rules
Round 4: GitHub Actions workflow wiring, multi-block Issue intake, case-insensitive duplicates, and edge inputs
"""

from __future__ import annotations

import copy
import http.server
import json
import math
import re
import socketserver
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
from decimal import Decimal
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
CASES_DIR = ROOT_DIR / "data" / "cases"
sys.path.insert(0, str(ROOT_DIR / "scripts"))
sys.path.insert(0, str(ROOT_DIR / "tests"))

from get_case import load_case, read_json_maybe_gz  # noqa: E402
from validate_scorecard import (  # noqa: E402
    DEFAULT_LINK_RETRIES,
    DEFAULT_LINK_TIMEOUT_SECONDS,
    check_url_live,
    record_source_incident,
    validate_scorecard_file,
)
from build_consensus import compute_case_consensus, rebuild_all  # noqa: E402
from fetch_cordis_pilot import parse_euro  # noqa: E402
from ingest_issue_submission import extract_scorecards_from_text, ingest_issue  # noqa: E402
from test_adversarial_qa import build_valid_scorecard_for_grant  # noqa: E402


class _FlakyHandler(http.server.BaseHTTPRequestHandler):
    state: dict[str, int] = {"flaky_hits": 0}

    def log_message(self, format: str, *args: Any) -> None:
        return  # silence server logs during tests

    def do_HEAD(self) -> None:
        if self.path == "/head-405-get-200":
            self.send_response(405)
            self.end_headers()
            return
        if self.path == "/flaky":
            self.state["flaky_hits"] += 1
            code = 503 if self.state["flaky_hits"] == 1 else 200
            self.send_response(code)
            self.end_headers()
            return
        if self.path == "/hang":
            time.sleep(2.0)
            self.send_response(200)
            self.end_headers()
            return
        self.send_response(200)
        self.end_headers()

    def do_GET(self) -> None:
        if self.path == "/head-405-get-200":
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"OK")
            return
        if self.path == "/hang":
            time.sleep(2.0)
            self.send_response(200)
            self.end_headers()
            return
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"OK")


class TestRound1SourceHealthAndRetry(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        socketserver.TCPServer.allow_reuse_address = True
        cls.httpd = socketserver.ThreadingTCPServer(("127.0.0.1", 0), _FlakyHandler)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def test_r1_defaults_are_90s_and_2_retries(self) -> None:
        self.assertEqual(DEFAULT_LINK_TIMEOUT_SECONDS, 90)
        self.assertEqual(DEFAULT_LINK_RETRIES, 2)

    def test_r1_retry_on_503_and_head_405_fallback(self) -> None:
        _FlakyHandler.state["flaky_hits"] = 0
        ok_flaky, msg_flaky, attempts_flaky = check_url_live(
            f"http://127.0.0.1:{self.port}/flaky", timeout=5, retries=2
        )
        self.assertTrue(ok_flaky, f"Expected retry to succeed on attempt 2, got: {msg_flaky}")
        self.assertEqual(attempts_flaky, 2)

        ok_get, msg_get, attempts_get = check_url_live(
            f"http://127.0.0.1:{self.port}/head-405-get-200", timeout=5, retries=2
        )
        self.assertTrue(ok_get, f"Expected HEAD 405 -> GET 200 fallback to succeed, got: {msg_get}")
        self.assertEqual(attempts_get, 1)

    def test_r1_timeout_fails_after_2_attempts_and_logs_incident(self) -> None:
        ok, msg, attempts = check_url_live(
            f"http://127.0.0.1:{self.port}/hang", timeout=1, retries=2
        )
        self.assertFalse(ok)
        self.assertEqual(attempts, 2)
        self.assertIn("2 attempt(s)", msg)

        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "source_health_log.json"
            record_source_incident(
                grant_id="101052200",
                url="https://cordis.europa.eu/project/id/101052200/en",
                error=msg,
                attempts=attempts,
                timeout_seconds=90,
                contributor_handle="qa-tester",
                ai_brand="anthropic",
                ai_model="claude-3-7-sonnet",
                log_path=log_path,
            )
            data = json.loads(log_path.read_text(encoding="utf-8"))
            self.assertEqual(len(data["incidents"]), 1)
            inc = data["incidents"][0]
            self.assertEqual(inc["grant_id"], "101052200")
            self.assertEqual(inc["host"], "cordis.europa.eu")
            self.assertEqual(inc["attempts"], 2)
            self.assertEqual(inc["timeout_seconds"], 90)
            self.assertEqual(inc["ai_brand"], "anthropic")

    def test_r1_canonical_official_eu_waf_waiver_and_strict_rejections(self) -> None:
        """
        Verify canonical official_eu WAF/rate-limit (HTTP 403/429) waiver:
          1. Canonical case["cordis_url"] on kohesio.ec.europa.eu returning HTTP 403 -> passes with warning.
          2. Canonical case["cordis_url"] returning HTTP 429 -> passes with warning.
          3. Canonical case["cordis_url"] returning HTTP 404 or 410 -> still rejected.
          4. Non-canonical official_eu URL returning HTTP 403 -> still rejected.
          5. External URL (official_external_record / news_or_third_party) returning HTTP 403 -> still rejected.
        """
        gid = "KOH-Q85989"
        canonical_url = "https://kohesio.ec.europa.eu/en/projects/Q85989"
        base_card = build_valid_scorecard_for_grant(
            gid,
            "qa-waf-bot",
            "google",
            "gemini-2.5-pro",
            "explained",
            "clean_match",
            "Modernizing Poland's Warsaw-Otwock railway section under EU regional cohesion funding.",
            "The €316.64M EU grant ceiling matches the single Polish ministry beneficiary allocation exactly.",
            "All listed figures align cleanly with no unassigned difference in the public Cohesion record.",
            "Verified official EU Kohesio record for KOH-Q85989: €316,636,975.10 EU grant ceiling matches the listed beneficiary allocation of €316,636,975.10 out of €372,514,088.36 total project cost. Grant ceilings represent maximum EU commitments, not final disbursed cash.",
        )

        audits_dir = CASES_DIR / gid / "audits"
        audits_dir.mkdir(parents=True, exist_ok=True)
        sc_path = audits_dir / "_qa_waf_test_google.json"

        try:
            # 1. Canonical Kohesio URL returning HTTP 403 -> passes with warning & logs waived incident
            sc_path.write_text(json.dumps(base_card, indent=2), encoding="utf-8")
            with tempfile.TemporaryDirectory() as tmp:
                log_path = Path(tmp) / "source_health_log.json"
                warnings: list[str] = []
                with mock.patch(
                    "validate_scorecard.check_url_live",
                    return_value=(False, "HTTP 403", 1),
                ):
                    errs = validate_scorecard_file(
                        sc_path,
                        skip_network=False,
                        health_log_path=log_path,
                        warnings=warnings,
                    )
                self.assertEqual(errs, [], f"Expected canonical 403 waiver to pass, got errors: {errs}")
                self.assertEqual(len(warnings), 1)
                self.assertIn("HTTP 403", warnings[0])
                self.assertIn(canonical_url, warnings[0])
                logged = json.loads(log_path.read_text(encoding="utf-8"))
                self.assertEqual(len(logged["incidents"]), 1)
                self.assertIn("waived", logged["incidents"][0]["error"])

            # 2. Canonical Kohesio URL returning HTTP 429 -> passes with warning
            warnings_429: list[str] = []
            with mock.patch(
                "validate_scorecard.check_url_live",
                return_value=(False, "HTTP 429", 2),
            ):
                errs_429 = validate_scorecard_file(
                    sc_path,
                    skip_network=False,
                    health_log_path=None,
                    warnings=warnings_429,
                )
            self.assertEqual(errs_429, [], f"Expected canonical 429 waiver to pass, got errors: {errs_429}")
            self.assertEqual(len(warnings_429), 1)
            self.assertIn("HTTP 429", warnings_429[0])

            # 3. Canonical URL returning HTTP 404 or HTTP 410 -> MUST still be rejected
            for bad_code in ("HTTP 404", "HTTP 410"):
                warnings_bad: list[str] = []
                with mock.patch(
                    "validate_scorecard.check_url_live",
                    return_value=(False, bad_code, 1),
                ):
                    errs_bad = validate_scorecard_file(
                        sc_path,
                        skip_network=False,
                        health_log_path=None,
                        warnings=warnings_bad,
                    )
                self.assertTrue(
                    any("failed live link check" in e and bad_code in e for e in errs_bad),
                    f"Expected canonical {bad_code} to be rejected, got: {errs_bad}",
                )
                self.assertEqual(warnings_bad, [])

            # 4. Non-canonical official_eu URL returning HTTP 403 -> MUST still be rejected
            non_canon = copy.deepcopy(base_card)
            non_canon["sources"][0]["url"] = "https://kohesio.ec.europa.eu/en/projects/Q999999999"
            sc_path.write_text(json.dumps(non_canon, indent=2), encoding="utf-8")
            warnings_nc: list[str] = []
            with mock.patch(
                "validate_scorecard.check_url_live",
                return_value=(False, "HTTP 403", 1),
            ):
                errs_nc = validate_scorecard_file(
                    sc_path,
                    skip_network=False,
                    health_log_path=None,
                    warnings=warnings_nc,
                )
            self.assertTrue(
                any("failed live link check (HTTP 403)" in e for e in errs_nc),
                f"Expected non-canonical official_eu 403 to be rejected, got: {errs_nc}",
            )
            self.assertEqual(warnings_nc, [])

            # 5. External URLs (official_external_record & news_or_third_party) returning HTTP 403 -> MUST still be rejected
            for ext_type in ("official_external_record", "news_or_third_party"):
                ext_card = copy.deepcopy(base_card)
                ext_url = "https://example.org/project-notice"
                ext_card["sources"].append(
                    {
                        "url": ext_url,
                        "title": "External Project Record",
                        "source_type": ext_type,
                        "accessed_date": "2026-12-29",
                    }
                )
                sc_path.write_text(json.dumps(ext_card, indent=2), encoding="utf-8")

                def _fake_check(url: str, timeout: int = 90, retries: int = 2) -> tuple[bool, str, int]:
                    if url == canonical_url:
                        return (False, "HTTP 403", 1)
                    return (False, "HTTP 403", 1)

                warnings_ext: list[str] = []
                with mock.patch("validate_scorecard.check_url_live", side_effect=_fake_check):
                    errs_ext = validate_scorecard_file(
                        sc_path,
                        skip_network=False,
                        health_log_path=None,
                        warnings=warnings_ext,
                    )
                self.assertTrue(
                    any(ext_url in e and "HTTP 403" in e for e in errs_ext),
                    f"Expected external ({ext_type}) HTTP 403 to be rejected, got: {errs_ext}",
                )
                # Canonical source was waived, while the external source caused rejection
                self.assertEqual(len(warnings_ext), 1)
        finally:
            sc_path.unlink(missing_ok=True)
            # Remove empty directories created solely for this test
            try:
                audits_dir.rmdir()
                (CASES_DIR / gid).rmdir()
            except OSError:
                pass


class TestRound2ConsensusAndGameTheory(unittest.TestCase):
    def setUp(self) -> None:
        self.micro = load_case("101083409")
        assert self.micro is not None
        self.created_files: list[Path] = []

    def tearDown(self) -> None:
        for p in self.created_files:
            p.unlink(missing_ok=True)

    @classmethod
    def tearDownClass(cls) -> None:
        rebuild_all()

    def _card(self, handle: str, brand: str, status: str, category: str, extra_sources: list[dict[str, str]] | None = None) -> dict[str, Any]:
        sc = build_valid_scorecard_for_grant(
            "101083409", handle, brand, f"{brand}-model", status, category,
            "Building a compact wood-pellet and solar unit to heat and power apartment buildings.",
            "EU promised up to €3.92M, listed partners total €3.37M, leaving €551k unassigned.",
            "Factual explanation of the gap or missing amendment document on CORDIS.",
            "Verified official CORDIS figures for Micro-Bio-CHP (101083409): €3,924,195.00 ceiling minus €3,373,043.75 across 6 partners leaves €551,151.25. Grant ceilings represent maximum commitments, not disbursed funds.",
        )
        if extra_sources:
            sc["sources"].extend(extra_sources)
        return sc

    def test_r2_75_percent_boundary_and_disputed_split(self) -> None:
        # 3 Red vs 1 Green (75.0%, no new official URL) -> Red Early Agreement
        audits_75 = [
            self._card("u1", "openai", "unexplained_anomaly", "unexplained_allocation_gap"),
            self._card("u2", "anthropic", "unexplained_anomaly", "unexplained_allocation_gap"),
            self._card("u3", "google", "unexplained_anomaly", "unexplained_allocation_gap"),
            self._card("u4", "mistral", "explained", "grant_amendment_or_unused_ceiling"),
        ]
        c75 = compute_case_consensus(self.micro, audits_75, [])
        self.assertEqual(c75["traffic_light"], "red")
        self.assertEqual(c75["consensus_level"], "early_agreement")

        # 2 Red vs 1 Green (66.7% < 75%) -> Yellow Disputed
        c66 = compute_case_consensus(self.micro, audits_75[:2] + [audits_75[3]], [])
        self.assertEqual(c66["traffic_light"], "yellow")
        self.assertEqual(c66["consensus_level"], "disputed")

    def test_r2_blog_cannot_hijack_strong_consensus_and_url_normalization(self) -> None:
        official_proof = [{"url": "https://catator.com/news/kickoff/", "title": "Catator notice", "source_type": "official_external_record", "accessed_date": "2026-12-29"}]
        same_proof_upper = [{"url": "https://CATATOR.COM/news/kickoff", "title": "Catator notice", "source_type": "official_external_record", "accessed_date": "2026-12-29"}]
        blog_only = [{"url": "https://randomblog.example.com/post", "title": "Blog opinion", "source_type": "news_or_third_party", "accessed_date": "2026-12-29"}]

        strong_5 = [
            self._card("u1", "openai", "unexplained_anomaly", "unexplained_allocation_gap", official_proof),
            self._card("u2", "anthropic", "unexplained_anomaly", "unexplained_allocation_gap", official_proof),
            self._card("u3", "google", "unexplained_anomaly", "unexplained_allocation_gap", official_proof),
            self._card("u4", "mistral", "unexplained_anomaly", "unexplained_allocation_gap", official_proof),
            self._card("u5", "meta_llama", "unexplained_anomaly", "unexplained_allocation_gap", official_proof),
        ]

        # 1 minority citing ONLY news_or_third_party -> MUST NOT flip 5-person Strong Consensus to Yellow
        c_blog = compute_case_consensus(
            self.micro,
            strong_5 + [self._card("u6", "deepseek", "explained", "other_documented_factor", blog_only)],
            [],
        )
        self.assertEqual(c_blog["traffic_light"], "red")
        self.assertEqual(c_blog["consensus_level"], "strong_consensus")

        # 1 minority citing SAME URL with uppercase & no trailing slash -> MUST NOT trigger "new evidence"
        c_norm = compute_case_consensus(
            self.micro,
            strong_5 + [self._card("u6", "deepseek", "explained", "other_documented_factor", same_proof_upper)],
            [],
        )
        self.assertEqual(c_norm["traffic_light"], "red")
        self.assertEqual(c_norm["new_evidence_urls"], [])

    def test_r2_all_insufficient_evidence_never_reaches_consensus(self) -> None:
        insuff_5 = [
            self._card(f"u{i}", brand, "insufficient_evidence", "missing_or_incomplete_data")
            for i, brand in enumerate(["openai", "anthropic", "google", "mistral", "meta_llama"])
        ]
        c = compute_case_consensus(self.micro, insuff_5, [])
        self.assertEqual(c["traffic_light"], "blue")
        self.assertEqual(c["consensus_level"], "in_progress")

    def test_r2_corrupt_audit_file_and_right_of_reply(self) -> None:
        bad_file = CASES_DIR / "101083409" / "audits" / "_r2_corrupt.json"
        bad_file.parent.mkdir(parents=True, exist_ok=True)
        bad_file.write_text("{not valid json!!!", encoding="utf-8")
        self.created_files.append(bad_file)

        reply_file = CASES_DIR / "101083409" / "replies" / "_r2_reply.json"
        reply_file.parent.mkdir(parents=True, exist_ok=True)
        reply_file.write_text(
            json.dumps({
                "organisation": "BIOS Bioenergiesysteme GmbH",
                "explanation": "Confirmed coordinator transfer following 2024 restructuring.",
                "official_url": "https://cordis.europa.eu/project/id/101083409/en",
            }),
            encoding="utf-8",
        )
        self.created_files.append(reply_file)

        idx = rebuild_all()
        item = next(c for c in idx["cases"] if c["grant_id"] == "101083409")
        self.assertTrue(item["has_official_reply"])
        shard_path = ROOT_DIR / "site" / "data" / "audit_shards" / "11.json.gz"
        shard = read_json_maybe_gz(shard_path)
        self.assertEqual(len(shard["101083409"]["replies"]), 1)


class TestRound3DataIntegrityAndParsers(unittest.TestCase):
    def test_r3_all_118947_grants_data_integrity(self) -> None:
        ov = json.loads((ROOT_DIR / "site" / "data" / "overview.json").read_text(encoding="utf-8"))
        self.assertEqual(ov.get("format"), "overview_v2")
        self.assertEqual(set(ov["loaded_programmes"]), {"HORIZON", "H2020", "FP7", "FTS", "KOHESIO"})
        seen_ids: set[str] = set()
        total_rows = 0
        for prog in ov["loaded_programmes"]:
            gz_path = ROOT_DIR / "site" / "data" / f"index-{prog}.json.gz"
            raw = read_json_maybe_gz(gz_path if gz_path.exists() else ROOT_DIR / "site" / "data" / f"index-{prog}.json")
            self.assertEqual(raw.get("format"), "columnar_v1")
            cols = raw["cols"]
            rows = raw["rows"]
            total_rows += len(rows)
            idx_gid = cols.index("grant_id")
            idx_topic = cols.index("topic")
            idx_ceil = cols.index("eu_grant_ceiling_eur")
            idx_sum = cols.index("sum_partner_allocations_eur")
            idx_gap = cols.index("allocation_gap_eur")
            idx_pct = cols.index("allocation_gap_pct")
            for r in rows:
                gid = r[idx_gid]
                self.assertNotIn(gid, seen_ids)
                seen_ids.add(gid)
                self.assertTrue(r[idx_topic], f"Missing topic on {gid}")
                for pos in (idx_ceil, idx_sum, idx_gap, idx_pct):
                    self.assertTrue(math.isfinite(r[pos]), f"Non-finite number on {gid}")
                self.assertAlmostEqual(r[idx_ceil] - r[idx_sum], r[idx_gap], delta=0.06, msg=f"Gap mismatch on {gid}")
        self.assertEqual(total_rows, 119004)
        s = ov["summary"]
        self.assertEqual(s["total_cases"], 119004)
        self.assertGreater(s["total_ceiling_eur"], 400_000_000_000)
        self.assertIn("cases_with_audits", s)
        self.assertIn("top_countries", s)
        self.assertIn("top_orgs", s)
        self.assertIn("source_health_incidents_total", s)
        # Verify-First agent queue checks
        q = json.loads((ROOT_DIR / "data" / "site-index.json").read_text(encoding="utf-8"))
        self.assertEqual(q.get("priority_policy"), "verify_first_then_unchecked")
        self.assertGreater(len(q.get("verify_first", [])), 0)
        if s["cases_with_audits"] < s["total_cases"]:
            self.assertGreater(len(q.get("unchecked_next", [])), 0)
        else:
            self.assertEqual(len(q.get("unchecked_next", [])), 0)

    def test_r3_org_profiles_integrity_and_horizon_totals(self) -> None:
        orgs_dir = ROOT_DIR / "site" / "data" / "orgs"
        shard_files = sorted(orgs_dir.glob("*.json.gz")) or sorted(orgs_dir.glob("*.json"))
        self.assertEqual(len(shard_files), 64, "Expected 64 sharded org profile files")
        orgs: dict[str, Any] = {}
        total_analyzed = 0
        for sf in shard_files:
            sd = read_json_maybe_gz(sf)
            total_analyzed = sd["total_horizon_grants_analyzed"]
            orgs.update(sd["organisations"])
        self.assertGreaterEqual(len(orgs), 36000)
        self.assertEqual(total_analyzed, 24628)

        # Spot-check Fraunhofer (999984059) across all 24,628 grants
        fr = orgs["999984059"]
        self.assertEqual(fr["country"], "DE")
        self.assertEqual(fr["activity_type"], "REC")
        self.assertTrue(fr["vat_number"].startswith("DE"))
        self.assertGreater(fr["horizon_totals"]["total_grants"], 500)
        self.assertGreater(fr["horizon_totals"]["total_eu_promised_eur"], 100_000_000)
        self.assertTrue(fr["yearly_eu_promised_eur"])
        self.assertTrue(fr["frequent_partners"])
        self.assertTrue(fr["top_horizon_grants"])

        # Verify every single profile has finite math and valid share % (0..100)
        for pic, o in orgs.items():
            ht = o["horizon_totals"]
            self.assertTrue(0.0 <= ht["eu_funding_share_pct"] <= 100.0, f"Bad share pct on {pic}")
            self.assertTrue(math.isfinite(ht["total_eu_promised_eur"]), f"Non-finite EU total on {pic}")
            self.assertGreaterEqual(ht["total_grants"], 1)

    def test_r3_parse_euro_all_european_formats(self) -> None:
        self.assertEqual(parse_euro("1546605,50"), Decimal("1546605.50"))
        self.assertEqual(parse_euro("1.234.567,89"), Decimal("1234567.89"))
        self.assertEqual(parse_euro("1,234,567.89"), Decimal("1234567.89"))
        self.assertEqual(parse_euro(" 1\u00a0234,50 "), Decimal("1234.50"))
        self.assertEqual(parse_euro(""), Decimal("0.00"))
        self.assertEqual(parse_euro(None), Decimal("0.00"))
        self.assertEqual(parse_euro("N/A"), Decimal("0.00"))
        self.assertEqual(parse_euro("-50,25"), Decimal("-50.25"))

    def test_r3_disputed_math_verdict_still_enforces_internal_arithmetic(self) -> None:
        sc = build_valid_scorecard_for_grant(
            "101083409", "qa-disputed-math", "openai", "gpt-4o",
            "explained", "grant_amendment_or_unused_ceiling",
            "Building a compact wood-pellet and solar unit to heat and power apartment buildings.",
            "CORDIS updated the partner amounts since the snapshot date.",
            "A newer official CORDIS page reflects updated partner figures.",
            "Official CORDIS page updated partner totals to €3,924,195.00 matching the €3,924,195.00 ceiling. Grant ceilings represent maximum commitments, not actual cash disbursed.",
        )
        sc["math_check"]["verdict"] = "disputed"
        sc["math_check"]["sum_partner_allocations_eur"] = 3924195.0
        sc["math_check"]["allocation_gap_eur"] = 0.0
        p = CASES_DIR / "101083409" / "audits" / "_r3_disputed_ok.json"
        p.write_text(json.dumps(sc, indent=2), encoding="utf-8")
        try:
            self.assertEqual(validate_scorecard_file(p, skip_network=True), [])
            # Now break internal arithmetic (ceiling - sum != gap) -> MUST fail even when verdict="disputed"!
            sc["math_check"]["allocation_gap_eur"] = 12345.0
            p.write_text(json.dumps(sc, indent=2), encoding="utf-8")
            errs = validate_scorecard_file(p, skip_network=True)
            self.assertTrue(any("internal math error" in e.lower() for e in errs))
        finally:
            p.unlink(missing_ok=True)


class TestRound4WorkflowsAndIntakeEdgeCases(unittest.TestCase):
    def setUp(self) -> None:
        self.created_files: list[Path] = []

    def tearDown(self) -> None:
        for p in self.created_files:
            p.unlink(missing_ok=True)

    @classmethod
    def tearDownClass(cls) -> None:
        rebuild_all()

    def test_r4_github_workflows_wiring_and_safety(self) -> None:
        bouncer = (ROOT_DIR / ".github" / "workflows" / "bouncer.yml").read_text(encoding="utf-8")
        intake = (ROOT_DIR / ".github" / "workflows" / "issue-intake.yml").read_text(encoding="utf-8")
        rebuild = (ROOT_DIR / ".github" / "workflows" / "rebuild-consensus.yml").read_text(encoding="utf-8")

        # Extract exact workflow names and confirm rebuild-consensus.yml references them verbatim!
        bouncer_name = re.search(r"^name:\s*(.+)$", bouncer, re.M).group(1).strip()
        intake_name = re.search(r"^name:\s*(.+)$", intake, re.M).group(1).strip()
        self.assertIn(f'"{bouncer_name}"', rebuild)
        self.assertIn(f'"{intake_name}"', rebuild)

        # Shared writer concurrency group + open-state guard + health log commit
        self.assertIn("group: open-eu-audit-main-writer", intake)
        self.assertIn("group: open-eu-audit-main-writer", rebuild)
        self.assertIn("github.event.issue.state == 'open'", intake)
        self.assertIn("data/source_health_log.json", intake)
        self.assertIn('status")=="removed"', bouncer)

    def test_r4_multi_fenced_blocks_and_case_insensitive_duplicate_handle(self) -> None:
        c1 = build_valid_scorecard_for_grant(
            "101083409", "AuditTesterMixed", "anthropic", "claude-3-7-sonnet",
            "unexplained_anomaly", "unexplained_allocation_gap",
            "Building a compact wood-pellet and solar unit to heat and power apartment buildings.",
            "EU promised up to €3.92M, listed partners total €3.37M, leaving €551k unassigned.",
            "Waiting for non-public amendment paperwork to explain the difference.",
            "Verified official CORDIS figures for Micro-Bio-CHP (101083409): €3,924,195.00 ceiling minus €3,373,043.75 across 6 partners leaves €551,151.25. Grant ceilings represent maximum commitments.",
        )
        c2 = build_valid_scorecard_for_grant(
            "101183277", "audittestermixed", "google", "gemini-2.5-pro",
            "explained", "clean_match",
            "A European pilot factory developing ultra-advanced computer chips smaller than 2 nanometers.",
            "All €700.00M matches the listed partner shares cleanly with zero arithmetic gap.",
            "Partner shares add up exactly to the maximum EU grant ceiling.",
            "Verified official CORDIS figures for NanoIC (101183277): €700,000,000.00 maximum EU grant ceiling matches the exact €700,000,000.00 sum across 10 partners. Grant ceilings are maximum commitments.",
        )

        # Two separate ```json blocks in one Issue body -> both extracted!
        body = f"Here are my two audits:\n\n```json\n{json.dumps(c1)}\n```\n\nAnd the second:\n\n```json\n{json.dumps(c2)}\n```"
        extracted = extract_scorecards_from_text(body)
        self.assertEqual(len(extracted), 2)

        acc, rej, _ = ingest_issue(body, "AuditTesterMixed", skip_network=True)
        self.created_files.extend(acc)
        self.assertEqual(len(acc), 2)
        self.assertEqual(rej, [])

        # Re-submitting same grant with DIFFERENT case handle ("audittestermixed") & different AI brand -> MUST reject as duplicate!
        c1_dup = copy.deepcopy(c1)
        c1_dup["ai"]["brand"] = "openai"
        acc2, rej2, _ = ingest_issue(json.dumps(c1_dup), "audittestermixed", skip_network=True)
        self.created_files.extend(acc2)
        self.assertEqual(acc2, [])
        self.assertEqual(len(rej2), 1)
        self.assertTrue(any("duplicate" in e.lower() for e in rej2[0][1]))


class TestRound5EUAccountingRules(unittest.TestCase):
    """Verify v1.1 Official EU Accounting Rules (EU-R1 through EU-R8) in parsers and Automatic Bouncer."""

    def setUp(self) -> None:
        self.created_files: list[Path] = []

    def tearDown(self) -> None:
        for p in self.created_files:
            p.unlink(missing_ok=True)

    def _write_temp_card(self, gid: str, name: str, card: dict[str, Any]) -> Path:
        p = CASES_DIR / gid / "audits" / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(card, indent=2), encoding="utf-8")
        self.created_files.append(p)
        return p

    def test_r5_eu_rules_json_and_web_page_exist(self) -> None:
        rules_json = json.loads((ROOT_DIR / "site" / "data" / "eu-accounting-rules.json").read_text(encoding="utf-8"))
        rule_ids = [r["id"] for r in rules_json["rules"]]
        self.assertEqual(rule_ids, [f"EU-R{i}" for i in range(1, 11)])
        cov = rules_json.get("eu_budget_coverage") or {}
        self.assertEqual(len(cov.get("management_modes", [])), 3)
        self.assertGreaterEqual(len(cov.get("known_blind_spots", [])), 5)
        html = (ROOT_DIR / "site" / "eu-accounting-rules.html").read_text(encoding="utf-8")
        self.assertIn("data/eu-accounting-rules.json", html)
        self.assertIn("eu-budget-scope", html)

    def test_r5_parser_reconciled_known_false_positives(self) -> None:
        # EU-R1: FTS multi-tranche CSL.1882 (IMEC NanoIC) -> exact €0.00 match across 3 Budget Refs
        csl = load_case("FTS2025-CSL_1882")
        self.assertIsNotNone(csl)
        self.assertLess(abs(csl["financials"]["allocation_gap_eur"]), 1.0)
        self.assertIn("EU-R1", csl["auto_screening"].get("accounting_rule_codes", []))
        self.assertNotIn("allocation_gap", csl["auto_screening"]["flags"])

        # EU-R3: FTS unsplit joint contract EAS.568016 (Schuman Building lease) -> tagged EU-R3, NOT allocation_gap
        eas = load_case("FTS2025-EAS_568016")
        self.assertIsNotNone(eas)
        self.assertIn("EU-R3", eas["auto_screening"].get("accounting_rule_codes", []))
        self.assertNotIn("allocation_gap", eas["auto_screening"]["flags"])

        # EU-R4: Clean Sky 2 GAM umbrella grant 807085 -> tagged EU-R4, NOT allocation_gap
        cs2 = load_case("807085")
        self.assertIsNotNone(cs2)
        self.assertIn("EU-R4", cs2["auto_screening"].get("accounting_rule_codes", []))
        self.assertNotIn("allocation_gap", cs2["auto_screening"]["flags"])

        # EU-R5: Portable ERC transfer FP7 336679 -> former host excluded, exact match
        erc = load_case("336679")
        self.assertIsNotNone(erc)
        self.assertLess(abs(erc["financials"]["allocation_gap_eur"]), 1.0)
        self.assertIn("EU-R5", erc["auto_screening"].get("accounting_rule_codes", []))

        # EU-R5: HORIZON MSCA Global Fellowship 101207180 -> associatedPartner blank ecContribution excluded
        msca = load_case("101207180")
        self.assertIsNotNone(msca)
        self.assertLess(abs(msca["financials"]["allocation_gap_eur"]), 1.0)
        self.assertIn("EU-R5", msca["auto_screening"].get("accounting_rule_codes", []))

        # EU-R7: FTS provisional framework commitment EAS.570034 -> tagged EU-R7, NOT allocation_gap
        prov = load_case("FTS2025-EAS_570034")
        self.assertIsNotNone(prov)
        self.assertIn("EU-R7", prov["auto_screening"].get("accounting_rule_codes", []))
        self.assertNotIn("allocation_gap", prov["auto_screening"]["flags"])

        # EU-R8: Legacy FP7 unsplit DG ENER project 249812 -> tagged EU-R8, NOT allocation_gap
        leg = load_case("249812")
        self.assertIsNotNone(leg)
        self.assertIn("EU-R8", leg["auto_screening"].get("accounting_rule_codes", []))
        self.assertNotIn("allocation_gap", leg["auto_screening"]["flags"])

        # EU-R9: H2020 ERC purged-host (818085) & UTRO merger (643071) -> advisory EU-R9 clue, STAYS allocation_gap!
        for gid in ("818085", "643071"):
            c_r9 = load_case(gid)
            self.assertIsNotNone(c_r9)
            self.assertIn("EU-R9", c_r9["auto_screening"].get("accounting_rule_codes", []))
            self.assertIn("allocation_gap", c_r9["auto_screening"]["flags"])

        # EU-R10: Kohesio Managing Authority role + FTS-Horizon overlap deduplication in overview.json
        koh = load_case("KOH-Q4430500")
        self.assertIsNotNone(koh)
        self.assertEqual(koh["partners"][0]["role"], "managing_authority")
        self.assertIn("EU-R10", koh["auto_screening"].get("accounting_rule_codes", []))

        ov = json.loads((ROOT_DIR / "site" / "data" / "overview.json").read_text(encoding="utf-8"))["summary"]
        self.assertEqual(ov.get("fts_horizon_overlap_cases"), 6689)
        self.assertGreater(ov.get("fts_horizon_overlap_eur", 0), 11_000_000_000)
        self.assertAlmostEqual(
            ov["total_ceiling_eur"] - ov["fts_horizon_overlap_eur"],
            ov["deduplicated_total_ceiling_eur"],
            delta=1.0,
        )

    def test_r5_bouncer_blocks_eu_rule_violations_and_allows_external_override(self) -> None:
        # 1. EU-R2: sub-€100 gap CANNOT be unexplained_allocation_gap
        c_r2 = build_valid_scorecard_for_grant(
            "101183277", "qa-eur2", "openai", "gpt-4o",
            "unexplained_anomaly", "unexplained_allocation_gap",
            "A European pilot factory developing ultra-advanced computer chips under 2 nanometers.",
            "Minor rounding difference observed on the grant spreadsheet.",
            "Public records do not list cents-level rounding adjustments.",
            "Testing EU-R2 guardrail on NanoIC (101183277): grant ceilings represent maximum commitments rather than cash disbursed.",
        )
        p_r2 = self._write_temp_card("101183277", "_r5_eur2_bad.json", c_r2)
        errs_r2 = validate_scorecard_file(p_r2, skip_network=True)
        self.assertTrue(any("EU-R2" in e for e in errs_r2), f"Expected EU-R2 rejection, got: {errs_r2}")

        # 2. EU-R4: Clean Sky 2 GAM (807085) CANNOT be unexplained_allocation_gap without external proof
        c_r4 = build_valid_scorecard_for_grant(
            "807085", "qa-eur4", "anthropic", "claude-3-7-sonnet",
            "unexplained_anomaly", "unexplained_allocation_gap",
            "Large European aircraft engine research programme under Clean Sky 2.",
            "Grant ceiling exceeds sum of listed CORDIS partner rows.",
            "Public CORDIS CSV does not include every partner sub-allocation.",
            "Testing EU-R4 guardrail on Clean Sky 2 GAM 807085: grant ceilings represent maximum commitments rather than actual disbursed payments.",
        )
        p_r4 = self._write_temp_card("807085", "_r5_eur4_bad.json", c_r4)
        errs_r4 = validate_scorecard_file(p_r4, skip_network=True)
        self.assertTrue(any("EU-R4" in e for e in errs_r4), f"Expected EU-R4 rejection, got: {errs_r4}")

        # 2b. Adding independent official_external_record overrides EU-R4 cleanly!
        c_r4["sources"].append({
            "url": "https://www.eca.europa.eu/en/publications",
            "title": "European Court of Auditors Report on Clean Sky 2",
            "source_type": "official_eu",
            "accessed_date": "2026-12-31",
        })
        p_r4.write_text(json.dumps(c_r4, indent=2), encoding="utf-8")
        self.assertEqual(validate_scorecard_file(p_r4, skip_network=True), [])

        # 3. EU-R6: Terminated grant with €0 math gap (101096329) CANNOT be unexplained_termination without external proof
        c_r6 = build_valid_scorecard_for_grant(
            "101096329", "qa-eur6", "google", "gemini-2.5-pro",
            "unexplained_anomaly", "unexplained_termination",
            "European clinical research project developing non-invasive breast imaging.",
            "Project was terminated early with no math gap on the CORDIS sheet.",
            "CORDIS does not publish a termination-reason column.",
            "Testing EU-R6 guardrail on terminated €0-gap grant 101096329: grant ceilings represent maximum commitments rather than disbursed cash.",
        )
        p_r6 = self._write_temp_card("101096329", "_r5_eur6_bad.json", c_r6)
        errs_r6 = validate_scorecard_file(p_r6, skip_network=True)
        self.assertTrue(any("EU-R6" in e for e in errs_r6), f"Expected EU-R6 rejection, got: {errs_r6}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
