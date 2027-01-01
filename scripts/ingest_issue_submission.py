#!/usr/bin/env python3
"""
GitHub Issue Auto-Intake for open-eu-audit.

Allows any citizen or AI agent to submit 1 scorecard OR a batch JSON array of
up to 25 scorecards simply by opening a GitHub Issue (no Git, no Python, no PR needed!).

Runs inside GitHub Actions (.github/workflows/issue-intake.yml):
  1. Extracts JSON object or JSON array from the Issue body
  2. Stamps contributor.github_handle = GitHub Issue author (prevents handle spoofing)
  3. Validates every scorecard with the Automatic Bouncer (validate_scorecard.py)
  4. Saves all valid scorecards into data/cases/<grant-id>/audits/
  5. Writes a clean Markdown summary report for the bot to post back on the Issue

Zero external dependencies (Python 3 standard library only).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

ROOT_DIR = (
    Path(os.environ["OPEN_EU_AUDIT_ROOT"]).resolve()
    if os.environ.get("OPEN_EU_AUDIT_ROOT")
    else Path(__file__).resolve().parent.parent
)
CASES_DIR = ROOT_DIR / "data" / "cases"
SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from get_case import load_case  # noqa: E402
from validate_scorecard import GRANT_ID_RE, validate_scorecard_file  # noqa: E402

MAX_BATCH_PER_ISSUE = 25


def extract_scorecards_from_text(body: str) -> list[dict[str, Any]]:
    text = (body or "").strip()
    if not text:
        raise ValueError("Issue body is empty. Paste a JSON scorecard object or a JSON array of scorecards.")

    # Prefer fenced ```json ... ``` blocks if present
    blocks = re.findall(r"```(?:json)?\s*([\s\S]*?)\s*```", text, re.IGNORECASE)
    candidates = blocks if blocks else [text]

    parsed_items: list[dict[str, Any]] = []
    last_err: Exception | None = None

    for chunk in candidates:
        chunk = chunk.strip()
        if not chunk:
            continue
        # Trim any surrounding prose if not inside a fence
        if not blocks:
            first_obj = chunk.find("{")
            first_arr = chunk.find("[")
            starts = [i for i in (first_obj, first_arr) if i != -1]
            if starts:
                start = min(starts)
                end = max(chunk.rfind("}"), chunk.rfind("]"))
                if end > start:
                    chunk = chunk[start : end + 1]
        try:
            obj = json.loads(chunk)
        except Exception as exc:
            last_err = exc
            continue

        if isinstance(obj, dict):
            parsed_items.append(obj)
        elif isinstance(obj, list):
            for idx, item in enumerate(obj):
                if not isinstance(item, dict):
                    raise ValueError(f"Batch item #{idx + 1} is not a JSON object.")
                parsed_items.append(item)
        else:
            raise ValueError("Submitted JSON must be a scorecard object `{...}` or a batch array `[{...}, ...]`.")

    if not parsed_items:
        raise ValueError(f"Could not find valid JSON scorecard(s) in issue body: {last_err}")

    if len(parsed_items) > MAX_BATCH_PER_ISSUE:
        raise ValueError(f"Too many scorecards in one issue ({len(parsed_items)}). Maximum per issue is {MAX_BATCH_PER_ISSUE}.")

    return parsed_items


def ingest_issue(
    body: str,
    issue_author: str,
    *,
    skip_network: bool = False,
    min_account_age_days: int = 0,
) -> tuple[list[Path], list[tuple[str, list[str]]], str]:
    try:
        scorecards = extract_scorecards_from_text(body)
    except ValueError as exc:
        report = (
            "### Automatic Bouncer — Submission Needs Fix\n\n"
            f"Could not read scorecard JSON from your issue:\n- {exc}\n\n"
            "Please paste valid scorecard JSON (see `AGENTS.md` or use the **Paste & Check** box on the website) and reopen or submit a new issue."
        )
        return [], [("parse", [str(exc)])], report

    accepted_paths: list[Path] = []
    rejected: list[tuple[str, list[str]]] = []

    for idx, sc in enumerate(scorecards, start=1):
        gid = str(sc.get("grant_id", "")).strip() or f"item-{idx}"
        # Always bind contributor handle to the authenticated GitHub Issue author
        if not isinstance(sc.get("contributor"), dict):
            sc["contributor"] = {}
        sc["contributor"]["github_handle"] = issue_author
        if sc["contributor"].get("submission_method") not in ("ai_auditor_cli", "web_paste_tool", "manual_pr"):
            sc["contributor"]["submission_method"] = "web_paste_tool"

        if not GRANT_ID_RE.match(gid) or load_case(gid) is None:
            rejected.append((gid, [f"Grant '{gid}' does not exist in the official Horizon Europe catalog."]))
            continue

        ai_obj = sc.get("ai") if isinstance(sc.get("ai"), dict) else {}
        brand = re.sub(r"[^A-Za-z0-9_-]", "", str(ai_obj.get("brand", "other"))).lower() or "other"
        safe_handle = re.sub(r"[^A-Za-z0-9_-]", "", issue_author).lower() or "contributor"
        audits_dir = CASES_DIR / gid / "audits"
        audits_dir.mkdir(parents=True, exist_ok=True)
        out_path = audits_dir / f"{safe_handle}_{brand}.json"

        # Preserve pre-existing file if updating is not allowed? Bouncer checks duplicate handles in OTHER files;
        # if the exact same filename already exists, reject duplicate cleanly unless different grant.
        if out_path.exists():
            rejected.append(
                (
                    gid,
                    [
                        f"Duplicate submission: '@{issue_author}' already has a scorecard for grant {gid} ({out_path.name})."
                    ],
                )
            )
            continue

        out_path.write_text(json.dumps(sc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        errs = validate_scorecard_file(
            out_path,
            skip_network=skip_network,
            pr_author=issue_author,
            min_account_age_days=min_account_age_days,
        )
        if errs:
            out_path.unlink(missing_ok=True)
            rejected.append((gid, errs))
        else:
            accepted_paths.append(out_path)

    lines = ["### Automatic Bouncer — Submission Report", ""]
    if accepted_paths:
        lines.append(f"**Accepted ({len(accepted_paths)}/{len(scorecards)}):**")
        for p in accepted_paths:
            rel = p.relative_to(ROOT_DIR).as_posix()
            lines.append(f"- `{rel}`")
        lines.append("")
        lines.append("Community Notes consensus and website data are rebuilding automatically now.")
        lines.append("")

    if rejected:
        lines.append(f"**Rejected ({len(rejected)}/{len(scorecards)}):**")
        for gid, errs in rejected:
            lines.append(f"- **Grant `{gid}`:**")
            for e in errs:
                lines.append(f"  - {e}")
        lines.append("")

    return accepted_paths, rejected, "\n".join(lines).strip() + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Ingest single or batch AI scorecards from a GitHub Issue body.")
    parser.add_argument("--body-file", type=Path, required=True, help="Path to text file containing the GitHub Issue body.")
    parser.add_argument("--author", required=True, help="GitHub username of the Issue author.")
    parser.add_argument("--report-file", type=Path, default=None, help="Optional path to write Markdown comment report.")
    parser.add_argument("--skip-network", action="store_true", help="Skip live HTTP link & GitHub account-age checks.")
    parser.add_argument("--min-account-age", type=int, default=0, help="Minimum GitHub account age in days.")
    args = parser.parse_args()

    body = args.body_file.read_text(encoding="utf-8")
    accepted, rejected, report = ingest_issue(
        body,
        args.author,
        skip_network=args.skip_network,
        min_account_age_days=args.min_account_age,
    )
    print(report)
    if args.report_file:
        args.report_file.write_text(report, encoding="utf-8")

    # Exit codes:
    #   0 = all submitted scorecards accepted (workflow commits + closes issue)
    #   1 = partial batch (some accepted, some rejected: workflow commits valid ones, comments report, keeps issue open)
    #   2 = zero accepted (workflow comments errors, keeps issue open)
    if accepted and not rejected:
        return 0
    if accepted and rejected:
        return 1
    return 2


if __name__ == "__main__":
    sys.exit(main())
