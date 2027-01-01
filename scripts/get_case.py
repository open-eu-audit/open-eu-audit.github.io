#!/usr/bin/env python3
"""Helper to look up any grant across all official EU programmes in site/data/case_shards/."""

from __future__ import annotations

import gzip
import json
import os
import sys
from pathlib import Path
from typing import Any

ROOT_DIR = (
    Path(os.environ["OPEN_EU_AUDIT_ROOT"]).resolve()
    if os.environ.get("OPEN_EU_AUDIT_ROOT")
    else Path(__file__).resolve().parent.parent
)
CASE_SHARDS_DIR = ROOT_DIR / "site" / "data" / "case_shards"
EXTRA_PROGRAMME_DIRS = ("H2020", "FP7", "FTS", "KOHESIO")
_SHARD_CACHE: dict[Path, dict] = {}


def read_json_maybe_gz(path: Path) -> Any:
    """Read a plain .json or gzipped .json.gz file transparently."""
    if path.suffix == ".gz":
        with gzip.open(path, "rt", encoding="utf-8") as fh:
            return json.load(fh)
    return json.loads(path.read_text(encoding="utf-8"))


def shard_hex(grant_id: str, num_shards: int = 64) -> str:
    s = str(grant_id).strip()
    idx = int(s) % num_shards if s.isdigit() else sum(ord(ch) for ch in s) % num_shards
    return f"{idx:02x}"


def load_case(grant_id: str) -> dict | None:
    gid = str(grant_id).strip()
    skey = shard_hex(gid)
    # Fast path by prefix for FTS / KOHESIO
    if gid.startswith("FTS"):
        search_dirs = [CASE_SHARDS_DIR / "FTS", CASE_SHARDS_DIR]
    elif gid.startswith("KOH-"):
        search_dirs = [CASE_SHARDS_DIR / "KOHESIO", CASE_SHARDS_DIR]
    else:
        search_dirs = [CASE_SHARDS_DIR, *(CASE_SHARDS_DIR / p for p in EXTRA_PROGRAMME_DIRS)]

    for base in search_dirs:
        for fname in (f"{skey}.json.gz", f"{skey}.json"):
            shard_path = base / fname
            if shard_path.exists():
                bucket = _SHARD_CACHE.get(shard_path)
                if bucket is None:
                    bucket = read_json_maybe_gz(shard_path)
                    _SHARD_CACHE[shard_path] = bucket
                if gid in bucket:
                    return bucket[gid]
                break

    legacy = ROOT_DIR / "data" / "cases" / gid / "case.json"
    if legacy.exists():
        return json.loads(legacy.read_text(encoding="utf-8"))
    return None


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python scripts/get_case.py <grant_id>")
        sys.exit(1)
    c = load_case(sys.argv[1].strip())
    if not c:
        print(f"Grant {sys.argv[1]} not found.", file=sys.stderr)
        sys.exit(1)
    print(json.dumps(c, indent=2, ensure_ascii=False))
