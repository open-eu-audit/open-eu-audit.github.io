#!/usr/bin/env python3
"""
Simulate 50 concurrent investigative reporters visiting open-eu-audit
at http://127.0.0.1:8080/ to research EU grants, filter by beat/country/org,
inspect individual grant dossiers, and pull full 24,628-grant organisation profiles.
"""

from __future__ import annotations

import concurrent.futures
import gzip
import json
import random
import statistics
import sys
import time
import urllib.request
from typing import Any

BASE_URL = "http://127.0.0.1:8080"

REPORTER_BEATS = [
    {"beat": "Unassigned Money Gaps", "filter": "unassigned_gaps", "country": "", "topic": ""},
    {"beat": "Cancelled / Terminated Grants", "filter": "terminated", "country": "", "topic": ""},
    {"beat": "Germany Clean Energy", "filter": "all", "country": "DE", "topic": "Clean Energy"},
    {"beat": "France Health & Medicine", "filter": "all", "country": "FR", "topic": "Health & Medicine"},
    {"beat": "Austria Gap Investigation", "filter": "unassigned_gaps", "country": "AT", "topic": ""},
    {"beat": "Chips & Semiconductors", "filter": "all", "country": "", "topic": "Chips, AI & Cyber"},
    {"beat": "Spain Climate & Nature", "filter": "all", "country": "ES", "topic": "Climate & Nature"},
    {"beat": "Italy Transport & Aviation", "filter": "all", "country": "IT", "topic": "Transport & Aviation"},
    {"beat": "Switzerland Associated Partners", "filter": "all", "country": "CH", "topic": ""},
    {"beat": "Belgium Biggest Budgets", "filter": "all", "country": "BE", "topic": ""},
]


def fetch_url(path: str, timeout: int = 30) -> tuple[int, bytes, float]:
    t0 = time.perf_counter()
    req = urllib.request.Request(f"{BASE_URL}{path}", headers={"User-Agent": "open-eu-audit-reporter-sim/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = resp.read()
        code = getattr(resp, "status", 200)
    return code, body, (time.perf_counter() - t0) * 1000.0


def decode_json_bytes(raw: bytes) -> Any:
    if len(raw) >= 2 and raw[0] == 0x1F and raw[1] == 0x8B:
        raw = gzip.decompress(raw)
    return json.loads(raw.decode("utf-8"))


def shard_hex_64(key: str) -> str:
    s = str(key or "").strip()
    idx = int(s) % 64 if s.isdigit() else sum(ord(ch) for ch in s) % 64
    return f"{idx:02x}"


def simulate_one_reporter(reporter_id: int) -> dict[str, Any]:
    rng = random.Random(1000 + reporter_id)
    beat = REPORTER_BEATS[reporter_id % len(REPORTER_BEATS)]
    latencies: list[float] = []
    bytes_received = 0
    errors: list[str] = []
    requests_made = 0

    try:
        # 1. Load landing page + assets + tiny overview.json + a rotating EU programme pack!
        progs = ["HORIZON", "H2020", "FP7", "FTS", "KOHESIO"]
        chosen_prog = progs[reporter_id % len(progs)]
        for asset in ("/", "/styles.css?v=20261230h", "/app.js?v=20261230i", "/data/overview.json", f"/data/index-{chosen_prog}.json.gz"):
            code, body, ms = fetch_url(asset)
            requests_made += 1
            latencies.append(ms)
            bytes_received += len(body)
            if code != 200 or not body:
                errors.append(f"{asset}: HTTP {code} (len={len(body)})")
            if asset == "/data/overview.json":
                ov_data = decode_json_bytes(body)
                if ov_data.get("summary", {}).get("total_cases") != 118947:
                    errors.append(f"Expected 118,947 total grants in overview.json, got {ov_data.get('summary', {}).get('total_cases')}")
            if asset.startswith("/data/index-"):
                index_data = decode_json_bytes(body)

        cols = index_data.get("cols", [])
        rows = index_data.get("rows", [])
        cases = [dict(zip(cols, r)) for r in rows] if cols else index_data.get("cases", [])
        if not cases:
            errors.append(f"Empty pack for {chosen_prog}")

        # 2. Apply reporter's editorial filter (fallback to full programme if beat is CORDIS-specific like terminated on FTS/Kohesio)
        matched = []
        for c in cases:
            if beat["filter"] == "unassigned_gaps" and c["allocation_gap_eur"] < 100:
                continue
            if beat["filter"] == "terminated" and c["status"] != "TERMINATED":
                continue
            if beat["country"] and beat["country"] not in c.get("countries", []):
                continue
            if beat["topic"] and c.get("topic") != beat["topic"]:
                continue
            matched.append(c)
        if not matched:
            matched = cases[:20]

        # 3. Inspect 2 matching grant dossiers via 64-way programme case_shards (+ audit_shards when audited)
        sample_grants = rng.sample(matched, k=min(2, len(matched)))
        org_ids_to_check: list[str] = []
        for g in sample_grants:
            skey = shard_hex_64(g["grant_id"])
            shard_url = f"/data/case_shards/{skey}.json.gz" if chosen_prog == "HORIZON" else f"/data/case_shards/{chosen_prog}/{skey}.json.gz"
            code, body, ms = fetch_url(shard_url)
            requests_made += 1
            latencies.append(ms)
            bytes_received += len(body)
            if code != 200:
                errors.append(f"{shard_url}: HTTP {code}")
                continue
            shard_bucket = decode_json_bytes(body)
            cdata = shard_bucket.get(g["grant_id"])
            if not cdata:
                errors.append(f"Grant {g['grant_id']} missing in {shard_url}")
                continue
            fin = cdata["financials"]
            if abs((fin["eu_grant_ceiling_eur"] - fin["sum_partner_allocations_eur"]) - fin["allocation_gap_eur"]) > 0.06:
                errors.append(f"Math mismatch in case {g['grant_id']}")
            if chosen_prog == "HORIZON" and g.get("total_audits", 0) > 0:
                acode, abody, ams = fetch_url(f"/data/audit_shards/{skey}.json.gz")
                requests_made += 1
                latencies.append(ams)
                bytes_received += len(abody)
                if acode != 200 or g["grant_id"] not in decode_json_bytes(abody):
                    errors.append(f"Audit shard missing {g['grant_id']}")
            for p in cdata.get("partners", []):
                oid = str(p.get("organisation_id") or "")
                if chosen_prog == "HORIZON" and oid.isdigit():
                    org_ids_to_check.append(oid)
                    break

        # 4. Pull 64-way sharded Organisation Profile dossier(s)
        checked_orgs = 0
        for oid in org_ids_to_check[:2]:
            skey = shard_hex_64(oid)
            code, body, ms = fetch_url(f"/data/orgs/{skey}.json.gz")
            requests_made += 1
            latencies.append(ms)
            bytes_received += len(body)
            if code != 200:
                errors.append(f"orgs/{skey}.json.gz: HTTP {code}")
                continue
            org_store = decode_json_bytes(body)
            prof = org_store.get("organisations", {}).get(oid)
            if not prof:
                errors.append(f"Org profile missing for PIC {oid}")
            else:
                if prof["horizon_totals"]["total_grants"] < 1:
                    errors.append(f"Invalid grant count for PIC {oid}")
                checked_orgs += 1

        return {
            "reporter_id": reporter_id,
            "beat": beat["beat"],
            "matched_count": len(matched),
            "requests": requests_made,
            "bytes": bytes_received,
            "latencies_ms": latencies,
            "errors": errors,
            "grants_checked": len(sample_grants),
            "orgs_checked": min(2, len(org_ids_to_check)),
        }
    except Exception as exc:
        errors.append(f"Exception: {exc}")
        return {
            "reporter_id": reporter_id,
            "beat": beat["beat"],
            "requests": requests_made,
            "bytes": bytes_received,
            "latencies_ms": latencies,
            "errors": errors,
            "grants_checked": 0,
            "orgs_checked": 0,
        }


def main() -> int:
    total_reporters = 50
    t_start = time.perf_counter()
    with concurrent.futures.ThreadPoolExecutor(max_workers=total_reporters) as pool:
        futures = [pool.submit(simulate_one_reporter, i) for i in range(total_reporters)]
        results = [f.result() for f in concurrent.futures.as_completed(futures)]
    elapsed = time.perf_counter() - t_start

    all_latencies = [ms for r in results for ms in r["latencies_ms"]]
    all_errors = [(r["reporter_id"], r["beat"], e) for r in results for e in r["errors"]]
    total_reqs = sum(r["requests"] for r in results)
    total_mb = sum(r["bytes"] for r in results) / (1024 * 1024)
    total_grants = sum(r["grants_checked"] for r in results)
    total_orgs = sum(r["orgs_checked"] for r in results)

    p50 = statistics.median(all_latencies) if all_latencies else 0.0
    p95 = sorted(all_latencies)[int(len(all_latencies) * 0.95)] if all_latencies else 0.0
    pmax = max(all_latencies) if all_latencies else 0.0

    print(f"=== 50-Reporter Concurrent Simulation ({BASE_URL}) ===")
    print(f"Reporters completed : {len(results)}/{total_reporters} in {elapsed:.2f}s")
    print(f"Total HTTP requests : {total_reqs} ({total_reqs / max(elapsed, 0.01):.1f} req/s)")
    print(f"Total data served   : {total_mb:.1f} MB")
    print(f"Dossiers verified   : {total_grants} grant dossiers + {total_orgs} org profiles")
    print(f"Latency (ms)        : p50={p50:.1f}ms | p95={p95:.1f}ms | max={pmax:.1f}ms")
    print(f"Errors              : {len(all_errors)}")
    if all_errors:
        for rid, beat, err in all_errors[:10]:
            print(f"  [Reporter #{rid} - {beat}] {err}")
        return 1
    print("RESULT: ALL 50 CONCURRENT REPORTERS GOT CLEAN, VERIFIED DATA WITH ZERO ERRORS!")
    return 0


if __name__ == "__main__":
    sys.exit(main())
