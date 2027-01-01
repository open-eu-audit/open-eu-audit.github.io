#!/usr/bin/env python3
"""
End-to-end test suite for open-eu-audit.

Verifies:
  1. Official CORDIS pilot data integrity (including flagship grant 101083409 Micro-Bio-CHP)
  2. Automatic Bouncer rejections (bad math, accusatory words, spoofed EU URL, duplicate user, PR handle mismatch, inconsistent category)
  3. Automatic Bouncer live HTTP link check against real official CORDIS page
  4. Tiered Community Notes consensus:
       - Gray (<3 people or <2 AI brands, even with 5 same-brand bots)
       - Early Agreement (3+ people & 2+ AI brands)
       - Strong Consensus (5+ people & 3+ AI brands)
       - Yellow Disputed / New Evidence trigger when 1 valid report cites a new official external link
       - Resolution once 2 fresh independent verifiers check that new evidence
  5. AI Auditor prompt generator and site index integrity

All temporary test scorecards are cleaned up automatically so data/cases/ stays spotless.
"""

from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
CASES_DIR = ROOT_DIR / "data" / "cases"
sys.path.insert(0, str(ROOT_DIR / "scripts"))

from get_case import load_case, read_json_maybe_gz  # noqa: E402
from validate_scorecard import validate_scorecard_file  # noqa: E402
from build_consensus import compute_case_consensus, rebuild_all  # noqa: E402
from ingest_issue_submission import ingest_issue  # noqa: E402


def make_micro_bio_scorecard(
    handle: str,
    brand: str,
    model: str,
    status: str = "unexplained_anomaly",
    category: str = "unexplained_allocation_gap",
    submitted_at: str = "2026-12-29T16:00:00Z",
    extra_sources: list[dict[str, str]] | None = None,
    summary: str | None = None,
    gap_override: float | None = None,
) -> dict[str, Any]:
    sources = [
        {
            "url": "https://cordis.europa.eu/project/id/101083409/en",
            "title": "CORDIS Official Project Fact Sheet — Micro-Bio-CHP",
            "source_type": "official_eu",
            "accessed_date": "2026-12-29",
        }
    ]
    if extra_sources:
        sources.extend(extra_sources)

    return {
        "schema_version": "1.0",
        "grant_id": "101083409",
        "programme": "HORIZON",
        "snapshot_date": "2026-12-29",
        "submitted_at": submitted_at,
        "contributor": {
            "github_handle": handle,
            "submission_method": "ai_auditor_cli",
        },
        "ai": {
            "brand": brand,
            "model": model,
            "prompt_version": "1.0",
        },
        "math_check": {
            "eu_grant_ceiling_eur": 3924195.0,
            "sum_partner_allocations_eur": 3373043.75,
            "allocation_gap_eur": 551151.25 if gap_override is None else gap_override,
            "partner_row_count": 6,
            "verdict": "reproduced",
        },
        "assessment": {
            "status": status,
            "category": category,
            "confidence": "high",
            "summary": summary
            or (
                "Verified official CORDIS figures for Micro-Bio-CHP (101083409): maximum EU grant ceiling is "
                "EUR 3,924,195.00 and the sum of the 6 listed partner allocations is EUR 3,373,043.75, leaving "
                "an arithmetic difference of EUR 551,151.25 (14.04%). Grant ceilings represent maximum authorized "
                "commitments rather than actual disbursed payments."
            ),
            "limitations": "Actual disbursed payments and non-public grant amendment annexes are not listed in CORDIS.",
        },
        "plain_english": {
            "what_is_this": "A research project building a small wood-pellet and solar power unit to heat and power apartment buildings.",
            "whats_the_issue": "The EU promised up to €3.92M, but the 6 listed partners add up to €3.37M, leaving €551k unassigned on the public list.",
            "why_might_that_happen": (
                "Original lead company Windhager went bankrupt in January 2024 and BIOS took over; the remaining €551k likely reflects that change, though updated EU paperwork is not public."
                if status == "explained"
                else "No public EU amendment explains the €551k difference yet; grant ceilings are maximum limits, not cash already spent."
            ),
        },
        "sources": sources,
    }


class TestOpenEuAudit(unittest.TestCase):
    def setUp(self) -> None:
        self.test_files: list[Path] = []
        self.micro_case = load_case("101083409")
        assert self.micro_case is not None

    def tearDown(self) -> None:
        for f in self.test_files:
            f.unlink(missing_ok=True)

    def write_temp_audit(self, filename: str, payload: dict[str, Any]) -> Path:
        path = CASES_DIR / "101083409" / "audits" / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        self.test_files.append(path)
        return path

    def test_01_full_horizon_catalog_integrity(self) -> None:
        case_shards = sorted((ROOT_DIR / "site" / "data" / "case_shards").glob("*.json.gz")) or sorted(
            (ROOT_DIR / "site" / "data" / "case_shards").glob("*.json")
        )
        self.assertEqual(len(case_shards), 64, "Expected 64 official Horizon Europe case shards")
        total_grants = sum(len(read_json_maybe_gz(p)) for p in case_shards)
        self.assertEqual(total_grants, 24628, "Full catalog should contain all 24,628 official Horizon Europe grants")
        fin = self.micro_case["financials"]
        self.assertAlmostEqual(fin["eu_grant_ceiling_eur"], 3924195.0, places=2)
        self.assertAlmostEqual(fin["sum_partner_allocations_eur"], 3373043.75, places=2)
        self.assertAlmostEqual(fin["allocation_gap_eur"], 551151.25, places=2)
        self.assertEqual(fin["partner_row_count"], 6)

    def test_02_bouncer_passes_clean_scorecard_with_live_eu_link(self) -> None:
        p = self.write_temp_audit("_test_valid_alice.json", make_micro_bio_scorecard("alice-audit", "anthropic", "claude-3-7-sonnet"))
        errs = validate_scorecard_file(p, skip_network=False, pr_author="alice-audit")
        self.assertEqual(errs, [], f"Expected valid scorecard to pass Bouncer, got: {errs}")

    def test_03_bouncer_rejects_bad_math(self) -> None:
        p = self.write_temp_audit("_test_bad_math.json", make_micro_bio_scorecard("bob-math", "openai", "gpt-4o", gap_override=1000.0))
        errs = validate_scorecard_file(p, skip_network=True)
        self.assertTrue(any("math" in e.lower() for e in errs), f"Expected math rejection, got: {errs}")

    def test_04_bouncer_rejects_accusatory_words(self) -> None:
        bad_summary = (
            "This project clearly committed massive fraud and stolen EU taxpayer money across its six partners "
            "amounting to EUR 551,151.25 in missing funds."
        )
        p = self.write_temp_audit("_test_defamation.json", make_micro_bio_scorecard("carol-bad", "google", "gemini-2.5", summary=bad_summary))
        errs = validate_scorecard_file(p, skip_network=True)
        self.assertTrue(any("blocked accusatory" in e.lower() for e in errs), f"Expected accusation block, got: {errs}")

        sc_pe_bad = make_micro_bio_scorecard("carol-pe", "google", "gemini-2.5")
        sc_pe_bad["plain_english"]["whats_the_issue"] = "This looks like a total scam where €551k was stolen by partners."
        p_pe = self.write_temp_audit("_test_pe_bad.json", sc_pe_bad)
        errs_pe = validate_scorecard_file(p_pe, skip_network=True)
        self.assertTrue(any("plain_english.whats_the_issue" in e for e in errs_pe), f"Expected plain_english accusation block, got: {errs_pe}")

    def test_05_bouncer_rejects_duplicate_contributor_and_pr_spoofing(self) -> None:
        p1 = self.write_temp_audit("_test_dup1.json", make_micro_bio_scorecard("dave-user", "openai", "gpt-4o"))
        p2 = self.write_temp_audit("_test_dup2.json", make_micro_bio_scorecard("dave-user", "anthropic", "claude-3-5"))
        errs_dup = validate_scorecard_file(p2, skip_network=True)
        self.assertTrue(any("duplicate submission" in e.lower() for e in errs_dup), f"Expected duplicate block, got: {errs_dup}")

        errs_spoof = validate_scorecard_file(p1, skip_network=True, pr_author="someone-else")
        self.assertTrue(any("pull request author" in e.lower() for e in errs_spoof), f"Expected PR handle check, got: {errs_spoof}")

    def test_06_bouncer_rejects_spoofed_official_eu_domain(self) -> None:
        sc = make_micro_bio_scorecard("eve-spoof", "mistral", "mistral-large")
        sc["sources"] = [
            {
                "url": "https://example.com/fake-eu-page",
                "title": "Fake EU page",
                "source_type": "official_eu",
                "accessed_date": "2026-12-29",
            }
        ]
        p = self.write_temp_audit("_test_spoof_eu.json", sc)
        errs = validate_scorecard_file(p, skip_network=True)
        self.assertTrue(any("europa.eu" in e.lower() for e in errs), f"Expected europa.eu check, got: {errs}")

    def test_07_tiered_consensus_and_disputed_new_evidence(self) -> None:
        # 0 audits -> Gray ("unchecked")
        c_zero = compute_case_consensus(self.micro_case, [], [])
        self.assertEqual(c_zero["traffic_light"], "gray")
        self.assertEqual(c_zero["consensus_level"], "unchecked")

        # 5 bots all using SAME AI brand (openai) voting unexplained_anomaly -> MUST stay Orange ("suspected_anomaly"), never Red consensus!
        same_brand_audits = [
            make_micro_bio_scorecard(f"bot-{i}", "openai", "gpt-4o-mini", submitted_at=f"2026-12-29T10:0{i}:00Z")
            for i in range(5)
        ]
        c_same = compute_case_consensus(self.micro_case, same_brand_audits, [])
        self.assertEqual(c_same["traffic_light"], "orange")
        self.assertEqual(c_same["consensus_level"], "suspected_anomaly")

        # 3 different people across 2 AI brands -> Early Agreement (Red)
        early_audits = [
            make_micro_bio_scorecard("user-1", "openai", "gpt-4o", submitted_at="2026-12-29T10:01:00Z"),
            make_micro_bio_scorecard("user-2", "anthropic", "claude-3-7-sonnet", submitted_at="2026-12-29T10:02:00Z"),
            make_micro_bio_scorecard("user-3", "openai", "gpt-4.1", submitted_at="2026-12-29T10:03:00Z"),
        ]
        c_early = compute_case_consensus(self.micro_case, early_audits, [])
        self.assertEqual(c_early["traffic_light"], "red")
        self.assertEqual(c_early["consensus_level"], "early_agreement")

        # 5 different people across 3 AI brands -> Strong Consensus (Red)
        strong_audits = early_audits + [
            make_micro_bio_scorecard("user-4", "google", "gemini-2.5-pro", submitted_at="2026-12-29T10:04:00Z"),
            make_micro_bio_scorecard("user-5", "meta_llama", "llama-3.3-70b", submitted_at="2026-12-29T10:05:00Z"),
        ]
        c_strong = compute_case_consensus(self.micro_case, strong_audits, [])
        self.assertEqual(c_strong["traffic_light"], "red")
        self.assertEqual(c_strong["consensus_level"], "strong_consensus")

        # 6th person brings NEW official external evidence (Windhager insolvency / consortium notice)
        # -> MUST immediately flip to Yellow ("disputed_new_evidence") & ask for 2 fresh checks!
        new_proof = [
            {
                "url": "https://www.catator.com/news/micro-bio-chp-kickoff-windhager",
                "title": "Consortium kickoff naming original coordinator Windhager Zentralheizung",
                "source_type": "official_external_record",
                "accessed_date": "2026-12-29",
            }
        ]
        contradicting = make_micro_bio_scorecard(
            "user-6-investigator",
            "deepseek",
            "deepseek-r1",
            status="explained",
            category="coordinator_change_or_insolvency",
            submitted_at="2026-12-29T11:00:00Z",
            extra_sources=new_proof,
        )
        c_disputed = compute_case_consensus(self.micro_case, strong_audits + [contradicting], [])
        self.assertEqual(c_disputed["traffic_light"], "yellow")
        self.assertEqual(c_disputed["consensus_level"], "disputed_new_evidence")
        self.assertEqual(c_disputed["needs_fresh_verification"], 2)
        self.assertIn("https://www.catator.com/news/micro-bio-chp-kickoff-windhager", c_disputed["new_evidence_urls"])
        self.assertIsNotNone(c_disputed["disputed_plain_english"])
        self.assertIn("Windhager", c_disputed["disputed_plain_english"]["challenging_view"]["why_might_that_happen"])

        # 2 fresh independent verifiers examine that new proof -> fresh verification count drops to 0
        fresh_checks = [
            make_micro_bio_scorecard(
                "user-7-fresh",
                "anthropic",
                "claude-3-7-sonnet",
                status="explained",
                category="coordinator_change_or_insolvency",
                submitted_at="2026-12-29T12:00:00Z",
                extra_sources=new_proof,
            ),
            make_micro_bio_scorecard(
                "user-8-fresh",
                "google",
                "gemini-2.5-pro",
                status="explained",
                category="coordinator_change_or_insolvency",
                submitted_at="2026-12-29T12:05:00Z",
                extra_sources=new_proof,
            ),
        ]
        c_after_fresh = compute_case_consensus(self.micro_case, strong_audits + [contradicting] + fresh_checks, [])
        # 5 Red vs 3 Green = 62.5% (<75%) -> now regular Yellow "disputed" (no longer unverified new evidence)
        self.assertEqual(c_after_fresh["consensus_level"], "disputed")
        self.assertEqual(c_after_fresh["new_evidence_triggers"], [])

    def test_08_agents_md_and_issue_batch_intake(self) -> None:
        agents_md = (ROOT_DIR / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("plain_english", agents_md)
        self.assertIn("data/cases/", agents_md)

        # Test batch GitHub Issue intake: 1 valid scorecard + 1 bad-math scorecard in one JSON array!
        good_sc = make_micro_bio_scorecard("spoofed-name", "anthropic", "claude-3-7-sonnet")
        bad_sc = make_micro_bio_scorecard("spoofed-name", "openai", "gpt-4o", gap_override=999.0)
        issue_body = "```json\n" + json.dumps([good_sc, bad_sc], indent=2) + "\n```"

        accepted, rejected, report = ingest_issue(issue_body, "real-gh-author", skip_network=True)
        for p in accepted:
            self.test_files.append(p)

        self.assertEqual(len(accepted), 1, f"Expected 1 accepted scorecard, got report:\n{report}")
        self.assertEqual(len(rejected), 1, f"Expected 1 rejected scorecard, got report:\n{report}")
        saved_data = json.loads(accepted[0].read_text(encoding="utf-8"))
        # Must bind handle to the real GitHub Issue author (preventing spoofing!)
        self.assertEqual(saved_data["contributor"]["github_handle"], "real-gh-author")

        # Clean up test file before rebuilding spotless site index
        accepted[0].unlink(missing_ok=True)
        idx = rebuild_all()
        self.assertEqual(idx["summary"]["total_cases"], 119004)
        self.assertEqual(set(idx["loaded_programmes"]), {"HORIZON", "H2020", "FP7", "FTS", "KOHESIO"})
        self.assertTrue((ROOT_DIR / "site" / "data" / "overview.json").exists())
        self.assertTrue((ROOT_DIR / "site" / "data" / "audit_shards" / "11.json.gz").exists())

    def test_09_security_path_traversal_and_idempotent_rebuild(self) -> None:
        # Path traversal attempt in grant_id via GitHub Issue MUST be rejected cleanly
        evil = make_micro_bio_scorecard("attacker", "openai", "gpt-4o")
        evil["grant_id"] = "../../.github/workflows"
        accepted, rejected, _ = ingest_issue(json.dumps(evil), "attacker", skip_network=True)
        self.assertEqual(accepted, [])
        self.assertEqual(len(rejected), 1)

        # Running rebuild_all() twice with no data changes should NOT modify timestamps/files
        before = (ROOT_DIR / "site" / "data" / "overview.json").read_text(encoding="utf-8")
        rebuild_all()
        after = (ROOT_DIR / "site" / "data" / "overview.json").read_text(encoding="utf-8")
        self.assertEqual(before, after, "rebuild_all() should be idempotent and avoid noisy timestamp-only diffs")


if __name__ == "__main__":
    unittest.main(verbosity=2)
