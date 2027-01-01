#!/usr/bin/env python3
"""
Adversarial QA & Good/Bad Case Test Suite for open-eu-audit.

Exercises:
  - 4 real Good Cases across all 4 pilot categories (math_gap, mega-consortium, terminated, clean_control)
    with live CORDIS URL checks and full GitHub Issue Form ingestion
  - 16 Bad Cases (blocked words & inflections across every text field, incomplete data, null-object crashes,
    boolean/string math bypasses, bad timestamps, fake clean_match on gap/terminated grants, URL spoofs,
    dead 404 links, over-limit batches, partial batches, duplicate grants in one batch, and garbage inputs)

Cleans up all temporary test scorecards automatically.
"""

from __future__ import annotations

import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
CASES_DIR = ROOT_DIR / "data" / "cases"
sys.path.insert(0, str(ROOT_DIR / "scripts"))

from get_case import load_case  # noqa: E402
from validate_scorecard import validate_scorecard_file  # noqa: E402
from ingest_issue_submission import ingest_issue  # noqa: E402
from build_consensus import rebuild_all  # noqa: E402


def build_valid_scorecard_for_grant(
    grant_id: str,
    handle: str,
    brand: str,
    model: str,
    status: str,
    category: str,
    what_is_this: str,
    whats_the_issue: str,
    why_might_that_happen: str,
    summary: str,
) -> dict[str, Any]:
    case = load_case(grant_id)
    assert case is not None, f"Grant {grant_id} not found"
    fin = case["financials"]
    return {
        "schema_version": "1.0",
        "grant_id": grant_id,
        "programme": case["programme"],
        "snapshot_date": case["snapshot_date"],
        "submitted_at": "2026-12-29T20:15:00Z",
        "contributor": {
            "github_handle": handle,
            "submission_method": "web_paste_tool",
        },
        "ai": {
            "brand": brand,
            "model": model,
            "prompt_version": "1.0",
        },
        "math_check": {
            "eu_grant_ceiling_eur": fin["eu_grant_ceiling_eur"],
            "sum_partner_allocations_eur": fin["sum_partner_allocations_eur"],
            "allocation_gap_eur": fin["allocation_gap_eur"],
            "partner_row_count": fin["partner_row_count"],
            "verdict": "reproduced",
        },
        "assessment": {
            "status": status,
            "category": category,
            "confidence": "high",
            "summary": summary,
            "limitations": "Actual disbursed EU payments and non-public amendment annexes are not listed in CORDIS.",
        },
        "plain_english": {
            "what_is_this": what_is_this,
            "whats_the_issue": whats_the_issue,
            "why_might_that_happen": why_might_that_happen,
        },
        "sources": [
            {
                "url": case["cordis_url"],
                "title": f"CORDIS Official Fact Sheet — {case['acronym']}",
                "source_type": "official_eu",
                "accessed_date": "2026-12-29",
            }
        ],
    }


class TestAdversarialQA(unittest.TestCase):
    def setUp(self) -> None:
        self.created_files: list[Path] = []

    def tearDown(self) -> None:
        for p in self.created_files:
            p.unlink(missing_ok=True)

    @classmethod
    def tearDownClass(cls) -> None:
        rebuild_all()

    def write_temp_audit(self, grant_id: str, filename: str, payload: Any) -> Path:
        p = CASES_DIR / grant_id / "audits" / filename
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        self.created_files.append(p)
        return p

    # ── GOOD CASES (Across all 4 pilot grant types + live CORDIS HTTP checks) ──

    def test_good_cases_across_all_4_grant_types_and_issue_form_batch(self) -> None:
        good_1 = build_valid_scorecard_for_grant(
            "101083409", "qa-good-user", "anthropic", "claude-3-7-sonnet",
            "explained", "coordinator_change_or_insolvency",
            "Building a compact wood-pellet and solar unit to heat and power apartment buildings.",
            "EU promised up to €3.92M, listed partners total €3.37M, leaving €551k unassigned.",
            "Original lead Windhager entered Austrian insolvency in 2024 and BIOS took over; updated EU annex is not public.",
            "Verified official CORDIS numbers for Micro-Bio-CHP (101083409): €3,924,195.00 ceiling minus €3,373,043.75 across 6 partners leaves €551,151.25 (14.04%). Ceilings represent maximum commitments, not actual cash spent.",
        )
        good_2 = build_valid_scorecard_for_grant(
            "101052200", "qa-good-user", "google", "gemini-2.5-pro",
            "explained", "grant_amendment_or_unused_ceiling",
            "Europe's joint research programme working toward a nuclear fusion power plant for grid electricity.",
            "EU promised up to €549.44M across 194 organisations, with €1.24M (0.23%) unassigned on the public list.",
            "One partner ended participation early and three are nationally funded; a 0.23% gap likely reflects a minor amendment.",
            "Verified official CORDIS figures for EUROfusion (101052200): €549,442,000.00 ceiling vs €548,197,398.76 sum across 194 partners (€1,244,601.24 difference, 0.23%). Ceilings are maximum limits, not actual disbursements.",
        )
        good_3 = build_valid_scorecard_for_grant(
            "101113259", "qa-good-user", "openai", "gpt-4o",
            "unexplained_anomaly", "unexplained_termination",
            "A 3-year EU industrial innovation plan helping European factories modernize and cut emissions.",
            "This grant is marked cancelled/terminated in CORDIS with an original €58.02M maximum ceiling.",
            "No public termination explanation appears on the CORDIS page; actual disbursed funds are likely much lower than the ceiling.",
            "Verified official CORDIS record for EITM BP 2023-2025 (101113259): marked TERMINATED with original ceiling €58,024,522.00 matching 97 partner rows. Grant ceilings do not indicate actual cash disbursed before cancellation.",
        )
        good_4 = build_valid_scorecard_for_grant(
            "101183277", "qa-good-user", "meta_llama", "llama-3.3-70b",
            "explained", "clean_match",
            "A European pilot factory developing ultra-advanced computer chips smaller than 2 nanometers.",
            "All €700.00M matches the listed partner shares cleanly with zero gap on the public EU spreadsheet.",
            "Partner shares add up exactly to the maximum EU grant ceiling with no unexplained arithmetic difference.",
            "Verified official CORDIS figures for NanoIC (101183277): €700,000,000.00 maximum EU grant ceiling matches the exact €700,000,000.00 sum across all 10 listed partner organisations. Ceilings represent maximum commitments.",
        )

        baseline_audits = len(list(CASES_DIR.glob("*/audits/*.json")))
        # Simulate a real GitHub Issue Form body with markdown heading + fenced batch array
        issue_form_body = (
            "### Scorecard JSON (single object or batch array)\n\n"
            "```json\n"
            + json.dumps([good_1, good_2, good_3, good_4], indent=2)
            + "\n```\n"
        )
        accepted, rejected, report = ingest_issue(issue_form_body, "qa-good-user", skip_network=False)
        self.created_files.extend(accepted)
        self.assertEqual(len(accepted), 4, f"All 4 real good cases should pass live CORDIS checks! Report:\n{report}")
        self.assertEqual(rejected, [], f"Expected 0 rejections, got: {rejected}")

        # Rebuild consensus & confirm all 4 show up in site-index cleanly on top of baseline
        idx = rebuild_all()
        self.assertEqual(idx["summary"]["total_audits"], baseline_audits + 4)

    # ── BAD CASES (Adversarial wording, incomplete data, crashes, spoofs, logic errors) ──

    def test_bad_case_01_blocked_words_and_inflections_in_all_5_fields(self) -> None:
        base = build_valid_scorecard_for_grant(
            "101083409", "qa-bad-words", "openai", "gpt-4o",
            "unexplained_anomaly", "unexplained_allocation_gap",
            "Building a compact wood-pellet and solar unit to heat and power apartment buildings.",
            "EU promised up to €3.92M, listed partners total €3.37M, leaving €551k unassigned.",
            "No public EU amendment explains the €551k difference yet on CORDIS.",
            "Verified official CORDIS numbers for Micro-Bio-CHP (101083409): €3,924,195.00 ceiling minus €3,373,043.75 across 6 partners leaves €551,151.25. Ceilings represent maximum limits, not disbursed cash.",
        )
        bad_probes = [
            (("assessment", "summary"), "This grant clearly defrauded EU taxpayers out of €551,151.25 across six partner rows without any public explanation."),
            (("assessment", "limitations"), "We could not access internal records showing who took bribes or kick-backs."),
            (("plain_english", "what_is_this"), "A suspicious project linked to scams and crooked energy consultants."),
            (("plain_english", "whats_the_issue"), "Half a million euros appears to be misappropriated or embezzled here."),
            (("plain_english", "why_might_that_happen"), "Possibly corrupted officials or money-laundering inside the consortium."),
        ]
        for idx, ((section, key), bad_text) in enumerate(bad_probes):
            sc = copy.deepcopy(base)
            sc[section][key] = bad_text
            p = self.write_temp_audit("101083409", f"_qa_badword_{idx}.json", sc)
            errs = validate_scorecard_file(p, skip_network=True)
            self.assertTrue(
                any("blocked accusatory" in e.lower() for e in errs),
                f"Expected blocked word in {section}.{key} to be caught, got: {errs}",
            )
            p.unlink(missing_ok=True)

    def test_bad_case_02_incomplete_and_whitespace_only_fields(self) -> None:
        base = build_valid_scorecard_for_grant(
            "101083409", "qa-incomplete", "anthropic", "claude-3-7-sonnet",
            "unexplained_anomaly", "unexplained_allocation_gap",
            "Building a compact wood-pellet and solar unit to heat and power apartment buildings.",
            "EU promised up to €3.92M, listed partners total €3.37M, leaving €551k unassigned.",
            "No public EU amendment explains the €551k difference yet on CORDIS.",
            "Verified official CORDIS numbers for Micro-Bio-CHP (101083409): €3,924,195.00 ceiling minus €3,373,043.75 across 6 partners leaves €551,151.25. Ceilings represent maximum limits, not disbursed cash.",
        )

        # Missing plain_english
        sc1 = copy.deepcopy(base)
        del sc1["plain_english"]
        p1 = self.write_temp_audit("101083409", "_qa_no_pe.json", sc1)
        self.assertTrue(validate_scorecard_file(p1, skip_network=True))
        p1.unlink(missing_ok=True)

        # Whitespace-only summary and plain_english
        sc2 = copy.deepcopy(base)
        sc2["assessment"]["summary"] = " " * 150
        sc2["plain_english"]["what_is_this"] = "   \t\n   " * 10
        p2 = self.write_temp_audit("101083409", "_qa_ws.json", sc2)
        errs2 = validate_scorecard_file(p2, skip_network=True)
        self.assertTrue(any("assessment.summary" in e for e in errs2))
        self.assertTrue(any("plain_english.what_is_this" in e for e in errs2))
        p2.unlink(missing_ok=True)

        # Invalid submitted_at timestamp
        sc3 = copy.deepcopy(base)
        sc3["submitted_at"] = "not-a-timestamp"
        p3 = self.write_temp_audit("101083409", "_qa_ts.json", sc3)
        errs3 = validate_scorecard_file(p3, skip_network=True)
        self.assertTrue(any("submitted_at" in e for e in errs3))
        p3.unlink(missing_ok=True)

    def test_bad_case_03_null_objects_and_type_confusion_never_crash(self) -> None:
        evil_null = {
            "schema_version": "1.0",
            "grant_id": "101083409",
            "programme": "HORIZON",
            "snapshot_date": "2026-12-29",
            "submitted_at": "2026-12-29T20:00:00Z",
            "contributor": None,
            "ai": None,
            "math_check": None,
            "assessment": None,
            "plain_english": None,
            "sources": [None, {"url": 12345, "title": None, "source_type": "official_eu", "accessed_date": None}],
        }
        p = self.write_temp_audit("101083409", "_qa_nulls.json", evil_null)
        errs = validate_scorecard_file(p, skip_network=True)
        self.assertGreaterEqual(len(errs), 5, f"Expected clean validation errors for null objects, got: {errs}")
        p.unlink(missing_ok=True)

        # Same null payload through GitHub Issue Auto-Intake must NOT crash
        accepted, rejected, _ = ingest_issue(json.dumps(evil_null), "qa-null-tester", skip_network=True)
        self.assertEqual(accepted, [])
        self.assertEqual(len(rejected), 1)

    def test_bad_case_04_boolean_math_and_fake_clean_match_rejected(self) -> None:
        base = build_valid_scorecard_for_grant(
            "101083409", "qa-math-trick", "google", "gemini-2.5",
            "explained", "clean_match",
            "Building a compact wood-pellet and solar unit to heat and power apartment buildings.",
            "EU promised up to €3.92M, listed partners total €3.37M, leaving €551k unassigned.",
            "Trying to wrongly label a €551k gap grant as a clean_match.",
            "Verified official CORDIS numbers for Micro-Bio-CHP (101083409): €3,924,195.00 ceiling minus €3,373,043.75 across 6 partners leaves €551,151.25. Ceilings represent maximum limits, not disbursed cash.",
        )
        p1 = self.write_temp_audit("101083409", "_qa_fake_clean.json", base)
        errs1 = validate_scorecard_file(p1, skip_network=True)
        self.assertTrue(any("clean_match" in e for e in errs1), f"Expected clean_match rejection on math-gap grant, got: {errs1}")
        p1.unlink(missing_ok=True)

        # Boolean math trick (in Python True == 1)
        sc_bool = copy.deepcopy(base)
        sc_bool["assessment"]["category"] = "coordinator_change_or_insolvency"
        sc_bool["math_check"]["partner_row_count"] = True
        sc_bool["math_check"]["allocation_gap_eur"] = True
        p2 = self.write_temp_audit("101083409", "_qa_bool_math.json", sc_bool)
        errs2 = validate_scorecard_file(p2, skip_network=True)
        self.assertTrue(any("finite numbers" in e for e in errs2), f"Expected boolean math rejection, got: {errs2}")
        p2.unlink(missing_ok=True)

    def test_bad_case_05_url_spoofs_spaces_and_dead_404_link(self) -> None:
        base = build_valid_scorecard_for_grant(
            "101083409", "qa-url-spoof", "mistral", "mistral-large",
            "unexplained_anomaly", "unexplained_allocation_gap",
            "Building a compact wood-pellet and solar unit to heat and power apartment buildings.",
            "EU promised up to €3.92M, listed partners total €3.37M, leaving €551k unassigned.",
            "No public EU amendment explains the €551k difference yet on CORDIS.",
            "Verified official CORDIS numbers for Micro-Bio-CHP (101083409): €3,924,195.00 ceiling minus €3,373,043.75 across 6 partners leaves €551,151.25. Ceilings represent maximum limits, not disbursed cash.",
        )

        # Subdomain spoof & @-auth spoof & HTTP & spaces
        for idx, bad_url in enumerate([
            "https://europa.eu.evil.com/project/id/101083409/en",
            "https://cordis.europa.eu@evil.com/project/id/101083409/en",
            "http://cordis.europa.eu/project/id/101083409/en",
            "https://cordis.europa.eu/project/id/101083409/en extra",
        ]):
            sc = copy.deepcopy(base)
            sc["sources"][0]["url"] = bad_url
            p = self.write_temp_audit("101083409", f"_qa_badurl_{idx}.json", sc)
            errs = validate_scorecard_file(p, skip_network=True)
            self.assertTrue(errs, f"Expected spoof/bad URL '{bad_url}' to be rejected!")
            p.unlink(missing_ok=True)

        # Dead 404 link on real europa.eu (live network check; do not pollute real health log)
        sc_404 = copy.deepcopy(base)
        sc_404["sources"][0]["url"] = "https://cordis.europa.eu/project/id/999999999999999/en"
        p404 = self.write_temp_audit("101083409", "_qa_404.json", sc_404)
        errs404 = validate_scorecard_file(p404, skip_network=False, link_timeout_seconds=15, health_log_path=None)
        self.assertTrue(any("failed live link check" in e.lower() for e in errs404), f"Expected 404 rejection, got: {errs404}")
        p404.unlink(missing_ok=True)

    def test_bad_case_06_issue_intake_overlimit_duplicate_and_partial_exit_code(self) -> None:
        good = build_valid_scorecard_for_grant(
            "101083409", "qa-partial", "anthropic", "claude-3-7-sonnet",
            "unexplained_anomaly", "unexplained_allocation_gap",
            "Building a compact wood-pellet and solar unit to heat and power apartment buildings.",
            "EU promised up to €3.92M, listed partners total €3.37M, leaving €551k unassigned.",
            "No public EU amendment explains the €551k difference yet on CORDIS.",
            "Verified official CORDIS numbers for Micro-Bio-CHP (101083409): €3,924,195.00 ceiling minus €3,373,043.75 across 6 partners leaves €551,151.25. Ceilings represent maximum limits, not disbursed cash.",
        )

        # 26 scorecards (> max 25) -> rejected
        acc26, rej26, _ = ingest_issue(json.dumps([good] * 26), "qa-overlimit", skip_network=True)
        self.assertEqual(acc26, [])
        self.assertTrue(rej26)

        # Garbage / empty issue -> rejected
        acc_g, rej_g, _ = ingest_issue("Hello! I think EU spending is cool!", "qa-garbage", skip_network=True)
        self.assertEqual(acc_g, [])
        self.assertTrue(rej_g)

        # Same user submits TWO scorecards for the SAME grant (different AI brands) in 1 batch -> 1st passes, 2nd rejected as duplicate!
        dup_same_grant = copy.deepcopy(good)
        dup_same_grant["ai"]["brand"] = "openai"
        with tempfile.TemporaryDirectory() as tmp:
            body_file = Path(tmp) / "issue.txt"
            rep_file = Path(tmp) / "report.md"
            body_file.write_text(json.dumps([good, dup_same_grant]), encoding="utf-8")
            proc = subprocess.run(
                [
                    sys.executable,
                    str(ROOT_DIR / "scripts" / "ingest_issue_submission.py"),
                    "--body-file", str(body_file),
                    "--author", "qa-partial",
                    "--report-file", str(rep_file),
                    "--skip-network",
                ],
                capture_output=True,
                text=True,
            )
            created = CASES_DIR / "101083409" / "audits" / "qa-partial_anthropic.json"
            if created.exists():
                self.created_files.append(created)
            self.assertEqual(proc.returncode, 1, f"Expected exit code 1 for partial batch (1 accepted, 1 duplicate), got {proc.returncode}:\n{proc.stdout}")
            self.assertIn("Duplicate submission", rep_file.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
