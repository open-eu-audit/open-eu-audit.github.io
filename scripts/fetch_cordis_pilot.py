#!/usr/bin/env python3
"""
Download official Horizon Europe open data from the European Commission's
CORDIS portal and generate the ultra-fast sharded catalog covering ALL
24,628 Horizon Europe grants and 36,367+ organisations.

Source: https://cordis.europa.eu/data/cordis-HORIZONprojects-csv.zip
Zero external dependencies (Python 3 standard library only).
"""

from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import io
import json
import re
import sys
import urllib.request
import zipfile
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any

CORDIS_HORIZON_ZIP_URL = "https://cordis.europa.eu/data/cordis-HORIZONprojects-csv.zip"
ROOT_DIR = Path(__file__).resolve().parent.parent
RAW_CACHE_DIR = ROOT_DIR / "data" / "raw_cache"
SNAPSHOTS_DIR = ROOT_DIR / "data" / "snapshots"
CASES_DIR = ROOT_DIR / "data" / "cases"
SITE_DATA_DIR = ROOT_DIR / "site" / "data"
CASE_SHARDS_DIR = SITE_DATA_DIR / "case_shards"
ORG_SHARDS_DIR = SITE_DATA_DIR / "orgs"
PLAIN_ENGLISH_CATALOG_PATH = ROOT_DIR / "data" / "plain_english_catalog.json"

NUM_SHARDS = 64

TOPIC_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("Health & Medicine", re.compile(r"\b(cancer|health|medic|clinical|disease|virus|viral|brain|neuro|alzheimer|patient|hospital|pharma|drug|therap|vaccin|pandemic|biomed|cell|gene|genom|immuno|cardiac|heart|mental|biolog|diagnos|infecti|oncolog)\b", re.I)),
    ("Clean Energy", re.compile(r"\b(energy|solar|wind|photovoltaic|battery|batteries|hydrogen|fusion|nuclear|grid|renewable|geothermal|biomass|biogas|biomethane|electrif|power plant|fuel cell|euratom|heat pump|microgrid)\b", re.I)),
    ("Chips, AI & Cyber", re.compile(r"\b(semiconductor|chip|chips|photonic|quantum|artificial intelligence|\bai\b|machine learning|cyber|cloud|iot|computing|software|algorithm|robot|autonomous|5g|6g|data space|digital twin|microelectron|neuromorphic|blockchain)\b", re.I)),
    ("Space & Satellites", re.compile(r"\b(space|satellite|orbit|earth observation|copernicus|galileo|aerospace|astrophys|astronomy|rocket|lunar|mars|gnss)\b", re.I)),
    ("Transport & Aviation", re.compile(r"\b(aviation|aircraft|maritime|shipping|vessel|rail|railway|mobility|transport|vehicle|electric car|urban mobility|logistics|traffic|airport|port|autonomous driving)\b", re.I)),
    ("Food & Farming", re.compile(r"\b(food|farm|agricult|crop|soil|livestock|aquaculture|fisheries|nutrition|agrifood|fertilis|agroecolog|dairy|harvest|plant breeding)\b", re.I)),
    ("Climate & Nature", re.compile(r"\b(climate|biodivers|ecosystem|forest|ocean|marine|water|flood|drought|circular economy|recycl|waste|pollution|carbon|co2|emission|plastic|sustainab|environment|green deal|nature)\b", re.I)),
    ("Industry & Materials", re.compile(r"\b(manufactur|industrial|steel|cement|material|polymer|alloy|composite|3d printing|additive|laser|mining|raw material|chemical|catalyst|nanomat|textile|construction|building|factory|sme)\b", re.I)),
]


def classify_topic(title: str, keywords: str, topics_code: str, catalog_entry: dict[str, str] | None = None) -> str:
    if catalog_entry and catalog_entry.get("topic"):
        return catalog_entry["topic"]
    tc = (topics_code or "").upper()
    if "HLTH" in tc or "HEALTH" in tc:
        return "Health & Medicine"
    if "EURATOM" in tc or "CL5" in tc and "D3" in tc:
        return "Clean Energy"
    if "CL5" in tc and ("D5" in tc or "D6" in tc):
        return "Transport & Aviation"
    if "CL6" in tc:
        return "Climate & Nature"
    if "CL4" in tc and ("DIGITAL" in tc or "DATA" in tc or "HUMAN" in tc):
        return "Chips, AI & Cyber"
    if "CL4" in tc and "SPACE" in tc:
        return "Space & Satellites"
    hay = f"{title} {keywords}"
    for label, pattern in TOPIC_RULES:
        if pattern.search(hay):
            return label
    return "Science & Society"


def shard_hex(key: str, num_shards: int = NUM_SHARDS) -> str:
    s = str(key or "").strip()
    if s.isdigit():
        idx = int(s) % num_shards
    else:
        idx = sum(ord(ch) for ch in s) % num_shards
    return f"{idx:02x}"


def parse_euro(value: str | None) -> Decimal:
    if not value:
        return Decimal("0.00")
    cleaned = value.strip().replace("\u00a0", "").replace(" ", "")
    if not cleaned:
        return Decimal("0.00")
    if "," in cleaned and "." not in cleaned:
        cleaned = cleaned.replace(",", ".")
    elif "," in cleaned and "." in cleaned:
        if cleaned.rfind(",") > cleaned.rfind("."):
            cleaned = cleaned.replace(".", "").replace(",", ".")
        else:
            cleaned = cleaned.replace(",", "")
    try:
        return Decimal(cleaned).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except InvalidOperation:
        return Decimal("0.00")


def download_cordis_zip(dest_path: Path, force: bool = False) -> tuple[Path, str]:
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    if not dest_path.exists() or force:
        print(f"Downloading official EU CORDIS Horizon Europe dataset:\n  {CORDIS_HORIZON_ZIP_URL}")
        req = urllib.request.Request(
            CORDIS_HORIZON_ZIP_URL,
            headers={"User-Agent": "open-eu-audit/1.0 (public EU open-data transparency tool)"},
        )
        with urllib.request.urlopen(req, timeout=120) as resp:
            data = resp.read()
        dest_path.write_bytes(data)
        print(f"Saved {len(data) / (1024 * 1024):.2f} MB to {dest_path}")
    else:
        print(f"Using cached official EU CORDIS archive: {dest_path}")

    sha256 = hashlib.sha256(dest_path.read_bytes()).hexdigest()
    return dest_path, sha256


def open_csv_from_zip(zf: zipfile.ZipFile, filename: str) -> csv.DictReader:
    raw = zf.read(filename)
    text = raw.decode("utf-8-sig", errors="replace")
    first_line = text.splitlines()[0] if text else ""
    delimiter = ";" if first_line.count(";") >= first_line.count(",") else ","
    return csv.DictReader(io.StringIO(text), delimiter=delimiter)


def build_cases_from_zip(zip_path: Path, snapshot_date: str) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    catalog = {}
    if PLAIN_ENGLISH_CATALOG_PATH.exists():
        try:
            catalog = json.loads(PLAIN_ENGLISH_CATALOG_PATH.read_text(encoding="utf-8"))
        except Exception:
            catalog = {}

    with zipfile.ZipFile(zip_path, "r") as zf:
        names = {Path(n).name.lower(): n for n in zf.namelist()}
        project_file = names.get("project.csv")
        org_file = names.get("organization.csv")
        if not project_file or not org_file:
            raise RuntimeError(f"Expected project.csv and organization.csv in {zip_path}, found: {zf.namelist()}")

        orgs_by_project: dict[str, list[dict[str, Any]]] = defaultdict(list)
        org_meta: dict[str, dict[str, Any]] = {}

        for row in open_csv_from_zip(zf, org_file):
            pid = (row.get("projectID") or "").strip()
            if not pid:
                continue
            pic = (row.get("organisationID") or "").strip()
            role_raw = (row.get("role") or "").strip()
            net_raw = (row.get("netEcContribution") or "").strip()
            ec_raw = (row.get("ecContribution") or "").strip()
            raw_net_ec = parse_euro(net_raw if net_raw else ec_raw)
            ec_contrib = parse_euro(ec_raw if ec_raw else net_raw)
            # Rule EU-R5: Non-EU associatedPartners in Horizon Europe (e.g. MSCA Global Fellowships)
            # receive €0 direct EU funding under the MGA; blank ecContribution with populated
            # netEcContribution reflects outgoing-phase host costs already inside coordinator ceiling.
            assoc_excluded_eur = Decimal("0.00")
            if role_raw.lower() == "associatedpartner" and not ec_raw:
                assoc_excluded_eur = raw_net_ec
                net_ec = Decimal("0.00")
            else:
                net_ec = raw_net_ec
            total_cost = parse_euro(row.get("totalCost"))
            end_part = (row.get("endOfParticipation") or "false").strip().lower() == "true"
            is_sme = (row.get("SME") or "false").strip().lower() == "true"
            act_type = (row.get("activityType") or "").strip().upper()
            name = (row.get("name") or "").strip()
            country = (row.get("country") or "").strip().upper()
            city = (row.get("city") or "").strip()

            if pic:
                if pic not in org_meta:
                    org_meta[pic] = {
                        "organisation_id": pic,
                        "name": name,
                        "short_name": (row.get("shortName") or "").strip(),
                        "vat_number": (row.get("vatNumber") or "").strip(),
                        "sme": is_sme,
                        "activity_type": act_type,
                        "street": (row.get("street") or "").strip(),
                        "post_code": (row.get("postCode") or "").strip(),
                        "city": city,
                        "country": country,
                        "geolocation": (row.get("geolocation") or "").strip(),
                        "organization_url": (row.get("organizationURL") or "").strip(),
                    }
                else:
                    m = org_meta[pic]
                    for field, col in (
                        ("short_name", "shortName"),
                        ("vat_number", "vatNumber"),
                        ("activity_type", "activityType"),
                        ("street", "street"),
                        ("post_code", "postCode"),
                        ("city", "city"),
                        ("geolocation", "geolocation"),
                        ("organization_url", "organizationURL"),
                    ):
                        if not m.get(field) and (row.get(col) or "").strip():
                            m[field] = (row.get(col) or "").strip()
                    if is_sme:
                        m["sme"] = True

            # Keep per-grant partner entry ultra-lean (full address/VAT/map live in org shards!)
            p_entry: dict[str, Any] = {
                "organisation_id": pic,
                "name": name,
                "country": country,
                "role": role_raw,
                "net_ec_contribution_eur": float(net_ec),
                "total_cost_eur": float(total_cost),
            }
            if city:
                p_entry["city"] = city
            if is_sme:
                p_entry["sme"] = True
            if act_type:
                p_entry["activity_type"] = act_type
            if end_part:
                p_entry["end_of_participation"] = True
            if ec_contrib != net_ec:
                p_entry["ec_contribution_eur"] = float(ec_contrib)
            if assoc_excluded_eur > 0:
                p_entry["outgoing_phase_non_eu_eur"] = float(assoc_excluded_eur)
            orgs_by_project[pid].append(p_entry)

        cases: list[dict[str, Any]] = []
        for row in open_csv_from_zip(zf, project_file):
            pid = (row.get("id") or "").strip()
            if not pid:
                continue

            ceiling = parse_euro(row.get("ecMaxContribution"))
            total_cost = parse_euro(row.get("totalCost"))
            status = (row.get("status") or "").strip().upper()
            topics_code = (row.get("topics") or "").strip()
            master_call = (row.get("masterCall") or "").strip()
            partners = orgs_by_project.get(pid, [])

            rule_codes: list[str] = []
            info_notes: list[str] = []

            if any(p.get("outgoing_phase_non_eu_eur", 0) > 0 for p in partners):
                rule_codes.append("EU-R5")
                info_notes.append(
                    "EU-R5: Excluded outgoing-phase netEcContribution on non-EU associatedPartner with blank ecContribution (covered by EU coordinator ceiling)."
                )

            sum_partners = sum(
                (Decimal(str(p["net_ec_contribution_eur"])) for p in partners),
                Decimal("0.00"),
            ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

            ended_count = sum(1 for p in partners if p.get("end_of_participation"))

            # Rule EU-R5 (Portable grant host transfer): if endOfParticipation=true duplicates full grant ceiling
            if ceiling > 0 and (ceiling - sum_partners) <= Decimal("-100.00") and ended_count > 0:
                sum_active = sum(
                    (Decimal(str(p["net_ec_contribution_eur"])) for p in partners if not p.get("end_of_participation")),
                    Decimal("0.00"),
                ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                if abs(ceiling - sum_active) < Decimal("100.00"):
                    for p in partners:
                        if p.get("end_of_participation") and p["net_ec_contribution_eur"] > 0:
                            p["ended_duplicate_eur"] = p["net_ec_contribution_eur"]
                            p["net_ec_contribution_eur"] = 0.0
                    sum_partners = sum_active
                    if "EU-R5" not in rule_codes:
                        rule_codes.append("EU-R5")
                    info_notes.append(
                        "EU-R5: Portable grant host transfer — excluded former host marked endOfParticipation=true from active sum to prevent double-counting."
                    )

            # Rule EU-R5 (ecContribution exact match): linked third-party redistribution
            if ceiling > 0 and abs(ceiling - sum_partners) >= Decimal("100.00") and partners:
                sum_ec = sum(
                    (
                        Decimal(str(p.get("ec_contribution_eur", p["net_ec_contribution_eur"])))
                        for p in partners
                        if not (p["role"].lower() == "associatedpartner" and p["net_ec_contribution_eur"] == 0.0 and p.get("outgoing_phase_non_eu_eur", 0) > 0)
                    ),
                    Decimal("0.00"),
                ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                if abs(ceiling - sum_ec) < Decimal("100.00"):
                    for p in partners:
                        if "ec_contribution_eur" in p and not (p["role"].lower() == "associatedpartner" and p.get("outgoing_phase_non_eu_eur", 0) > 0):
                            p["raw_net_ec_eur"] = p["net_ec_contribution_eur"]
                            p["net_ec_contribution_eur"] = p["ec_contribution_eur"]
                    sum_partners = sum_ec
                    if "EU-R5" not in rule_codes:
                        rule_codes.append("EU-R5")
                    info_notes.append(
                        "EU-R5: Used official CORDIS ecContribution (exact match to ecMaxContribution; netEcContribution reflects internal linked-third-party redistribution)."
                    )

            gap = (ceiling - sum_partners).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            gap_pct = float((gap / ceiling * Decimal("100")).quantize(Decimal("0.01"))) if ceiling > 0 else 0.0

            zero_assoc_count = sum(
                1
                for p in partners
                if p["role"].lower() == "associatedpartner" and p["net_ec_contribution_eur"] == 0.0
            )
            coordinator = next((p for p in partners if p["role"].lower() == "coordinator"), None)
            countries = sorted({p["country"] for p in partners if p["country"]})

            is_cs2_gam = ("CS2-GAM" in topics_code.upper()) or ("CS2-GAMS" in master_call.upper())
            is_unsplit_legacy = ceiling > 0 and len(partners) > 0 and sum_partners == Decimal("0.00")

            auto_flags: list[str] = []
            if ceiling > 0 and len(partners) == 0:
                auto_flags.append("missing_partner_data")
            elif is_cs2_gam and abs(gap) >= Decimal("100.00"):
                rule_codes.append("EU-R4")
                info_notes.append(
                    "EU-R4: Clean Sky 2 Joint Undertaking multi-annual GAM umbrella grant — flat CORDIS organization.csv does not reflect full multi-phase/third-party breakdown."
                )
            elif is_unsplit_legacy:
                rule_codes.append("EU-R8")
                info_notes.append(
                    "EU-R8: Official CORDIS export lists consortium partners without per-partner EUR amounts (all partners €0)."
                )
            elif ceiling > 0 and abs(gap) >= Decimal("100.00"):
                auto_flags.append("allocation_gap")
            elif ceiling > 0 and Decimal("0.00") < abs(gap) < Decimal("100.00"):
                rule_codes.append("EU-R2")
                info_notes.append(
                    f"EU-R2: Minor rounding difference (€{float(gap):,.2f}, under €100 threshold) — treated as clean match."
                )

            if status == "TERMINATED":
                auto_flags.append("terminated")
                if abs(gap) < Decimal("100.00"):
                    rule_codes.append("EU-R6")
                    info_notes.append(
                        "EU-R6: Terminated grant with €0 math gap — CORDIS does not publish termination reasons; do not classify as unexplained_anomaly without external red flags."
                    )

            if zero_assoc_count > 0:
                info_notes.append(f"{zero_assoc_count} associated partner(s) listed at €0 EU contribution (typically nationally funded)")
            if ended_count > 0:
                info_notes.append(f"{ended_count} organisation entry marked endOfParticipation=true")

            title = (row.get("title") or "").strip()
            keywords = (row.get("keywords") or "").strip()
            objective = (row.get("objective") or "").strip()
            if len(objective) > 650:
                objective = objective[:647].rsplit(" ", 1)[0] + "..."

            topic_label = classify_topic(title, keywords, topics_code, catalog.get(pid))

            auto_screening: dict[str, Any] = {
                "flags": auto_flags,
                "notes": info_notes,
            }
            if rule_codes:
                auto_screening["accounting_rule_codes"] = rule_codes

            cases.append(
                {
                    "grant_id": pid,
                    "programme": "HORIZON",
                    "acronym": (row.get("acronym") or pid).strip(),
                    "title": title,
                    "objective": objective,
                    "topic": topic_label,
                    "status": status,
                    "start_date": (row.get("startDate") or "").strip(),
                    "end_date": (row.get("endDate") or "").strip(),
                    "ec_signature_date": (row.get("ecSignatureDate") or "").strip(),
                    "framework_programme": (row.get("frameworkProgramme") or "HORIZON").strip(),
                    "funding_scheme": (row.get("fundingScheme") or "").strip(),
                    "topics": topics_code,
                    "cordis_url": f"https://cordis.europa.eu/project/id/{pid}/en",
                    "snapshot_date": snapshot_date,
                    "coordinator": {
                        "name": coordinator["name"] if coordinator else "",
                        "country": coordinator["country"] if coordinator else "",
                        "organisation_id": coordinator["organisation_id"] if coordinator else "",
                    },
                    "countries": countries,
                    "financials": {
                        "eu_grant_ceiling_eur": float(ceiling),
                        "total_cost_eur": float(total_cost),
                        "sum_partner_allocations_eur": float(sum_partners),
                        "allocation_gap_eur": float(gap),
                        "allocation_gap_pct": gap_pct,
                        "partner_row_count": len(partners),
                        "ended_participations": ended_count,
                        "zero_eu_associated_partners": zero_assoc_count,
                    },
                    "auto_screening": auto_screening,
                    "partners": partners,
                }
            )
        return cases, org_meta


def normalize_address_key(street: str, post_code: str, city: str, country: str) -> str:
    s = " ".join((street or "").upper().split())
    pc = " ".join((post_code or "").upper().split())
    c = " ".join((city or "").upper().split())
    ct = (country or "").strip().upper()
    if not s or not c:
        return ""
    return f"{ct}|{pc}|{c}|{s}"


def build_all_org_profiles(
    all_cases: list[dict[str, Any]],
    org_meta: dict[str, dict[str, Any]],
    snapshot_date: str,
) -> dict[str, dict[str, Any]]:
    """Build complete Horizon Europe profiles across ALL 24,628 grants for EVERY organisation."""
    orgs_by_addr: dict[str, dict[str, str]] = defaultdict(dict)
    for pic, meta in org_meta.items():
        akey = normalize_address_key(meta["street"], meta["post_code"], meta["city"], meta["country"])
        if akey and pic not in orgs_by_addr[akey]:
            orgs_by_addr[akey][pic] = meta["name"]

    org_stats: dict[str, dict[str, Any]] = defaultdict(
        lambda: {
            "grant_ids": set(),
            "coord_ids": set(),
            "term_ids": set(),
            "ended_count": 0,
            "eu_sum": 0.0,
            "cost_sum": 0.0,
            "yearly": defaultdict(float),
            "co_partners": defaultdict(int),
            "grants_list": [],
        }
    )

    for c in all_cases:
        gid = c["grant_id"]
        year = (c.get("start_date") or c.get("ec_signature_date") or "")[:4]
        is_term = c.get("status") == "TERMINATED"
        partners = c.get("partners", [])
        distinct_pics = list({p["organisation_id"] for p in partners if p.get("organisation_id")})
        # Skip O(n^2) co-partner cross product only on 150+ mega consortia? No, even 194^2=37k is tiny (~2ms)!

        for p in partners:
            pic = p.get("organisation_id", "")
            if not pic:
                continue
            st = org_stats[pic]
            eu_amt = float(p.get("net_ec_contribution_eur", 0.0))
            cost_amt = float(p.get("total_cost_eur", 0.0))
            st["grant_ids"].add(gid)
            if (p.get("role") or "").lower() == "coordinator":
                st["coord_ids"].add(gid)
            if is_term:
                st["term_ids"].add(gid)
            if p.get("end_of_participation"):
                st["ended_count"] += 1
            st["eu_sum"] += eu_amt
            st["cost_sum"] += cost_amt
            if year.isdigit() and len(year) == 4:
                st["yearly"][year] = round(st["yearly"][year] + eu_amt, 2)
            st["grants_list"].append((eu_amt, gid, c.get("acronym", gid), year, p.get("role", ""), c.get("status", "")))

            for opic in distinct_pics:
                if opic != pic:
                    st["co_partners"][opic] += 1

    profiles: dict[str, dict[str, Any]] = {}
    for pic, meta in org_meta.items():
        st = org_stats.get(pic)
        if not st or not st["grant_ids"]:
            continue
        eu_total = round(st["eu_sum"], 2)
        cost_total = round(st["cost_sum"], 2)
        eu_share_pct = round((eu_total / cost_total) * 100, 1) if cost_total > 0 else (100.0 if eu_total > 0 else 0.0)
        eu_share_pct = min(100.0, max(0.0, eu_share_pct))

        akey = normalize_address_key(meta["street"], meta["post_code"], meta["city"], meta["country"])
        same_addr_peers = [
            oname for opic, oname in (orgs_by_addr.get(akey, {}) if akey else {}).items() if opic != pic
        ]
        same_addr_peers.sort()

        top_partners = sorted(st["co_partners"].items(), key=lambda kv: (-kv[1], kv[0]))[:5]
        freq_partners = [
            {
                "organisation_id": opic,
                "name": org_meta.get(opic, {}).get("name", opic),
                "country": org_meta.get(opic, {}).get("country", ""),
                "shared_grants": cnt,
            }
            for opic, cnt in top_partners
        ]

        best_grant_rows: dict[str, tuple[float, str, str, str, str, str]] = {}
        for row in st["grants_list"]:
            gid = row[1]
            if gid not in best_grant_rows or row[0] > best_grant_rows[gid][0]:
                best_grant_rows[gid] = row
        top_grants = [
            {
                "grant_id": r[1],
                "acronym": r[2],
                "year": r[3],
                "role": r[4],
                "status": r[5],
                "eu_eur": round(r[0], 2),
            }
            for r in sorted(best_grant_rows.values(), key=lambda x: (-x[0], x[1]))[:10]
        ]

        compact_meta = {k: v for k, v in meta.items() if v not in ("", False, None)}
        compact_meta["organisation_id"] = pic
        compact_meta["name"] = meta["name"]
        compact_meta["country"] = meta["country"]
        prof_entry: dict[str, Any] = {
            **compact_meta,
            "horizon_totals": {
                "total_grants": len(st["grant_ids"]),
                "coordinator_grants": len(st["coord_ids"]),
                "terminated_grants": len(st["term_ids"]),
                "ended_participations": st["ended_count"],
                "total_eu_promised_eur": eu_total,
                "total_project_cost_eur": cost_total,
                "eu_funding_share_pct": eu_share_pct,
            },
            "yearly_eu_promised_eur": {yr: st["yearly"][yr] for yr in sorted(st["yearly"].keys())},
            "frequent_partners": freq_partners,
            "top_horizon_grants": top_grants,
        }
        if same_addr_peers:
            prof_entry["same_address_org_count"] = len(same_addr_peers)
            prof_entry["same_address_examples"] = same_addr_peers[:5]
        profiles[pic] = prof_entry
    return profiles


def write_sharded_catalog(
    cases: list[dict[str, Any]],
    org_profiles: dict[str, dict[str, Any]],
    snapshot_meta: dict[str, Any],
) -> None:
    SNAPSHOTS_DIR.mkdir(parents=True, exist_ok=True)
    CASE_SHARDS_DIR.mkdir(parents=True, exist_ok=True)
    ORG_SHARDS_DIR.mkdir(parents=True, exist_ok=True)

    # Clear old shard files (both plain .json and stale .json.gz)
    for old in list(ORG_SHARDS_DIR.glob("*.json")) + list(ORG_SHARDS_DIR.glob("*.json.gz")):
        old.unlink()
    for old in list(CASE_SHARDS_DIR.glob("*.json")) + list(CASE_SHARDS_DIR.glob("*.json.gz")):
        old.unlink()

    # Remove stale legacy monolithic files if present
    (ROOT_DIR / "data" / "org_profiles.json").unlink(missing_ok=True)
    (SITE_DATA_DIR / "org_profiles.json").unlink(missing_ok=True)
    old_site_cases = SITE_DATA_DIR / "cases"
    if old_site_cases.exists():
        for f in old_site_cases.glob("*.json"):
            f.unlink()

    # Write 64 gzipped case shards (site/data/case_shards/00.json.gz .. 3f.json.gz)
    case_shards: dict[str, dict[str, Any]] = {f"{i:02x}": {} for i in range(NUM_SHARDS)}
    for c in cases:
        case_shards[shard_hex(c["grant_id"])][c["grant_id"]] = c
    total_case_bytes = 0
    for skey, bucket in case_shards.items():
        raw_bytes = json.dumps(bucket, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        gz_bytes = gzip.compress(raw_bytes, compresslevel=6, mtime=0)
        (CASE_SHARDS_DIR / f"{skey}.json.gz").write_bytes(gz_bytes)
        total_case_bytes += len(gz_bytes)

    # Write 64 gzipped org shards (site/data/orgs/00.json.gz .. 3f.json.gz)
    org_shards: dict[str, dict[str, Any]] = {f"{i:02x}": {} for i in range(NUM_SHARDS)}
    for pic, prof in org_profiles.items():
        org_shards[shard_hex(pic)][pic] = prof
    total_org_bytes = 0
    for skey, bucket in org_shards.items():
        payload = {
            "snapshot_date": snapshot_meta["snapshot_date"],
            "total_horizon_grants_analyzed": len(cases),
            "organisations": bucket,
        }
        raw_bytes = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        gz_bytes = gzip.compress(raw_bytes, compresslevel=6, mtime=0)
        (ORG_SHARDS_DIR / f"{skey}.json.gz").write_bytes(gz_bytes)
        total_org_bytes += len(gz_bytes)

    # Clean up empty unaudited legacy data/cases/<id>/ folders while keeping any folder with audits/ or replies/
    if CASES_DIR.exists():
        for d in list(CASES_DIR.iterdir()):
            if not d.is_dir():
                continue
            has_audits = (d / "audits").exists() and any((d / "audits").glob("*.json"))
            has_replies = (d / "replies").exists() and any((d / "replies").glob("*.json"))
            if not has_audits and not has_replies:
                for sub in d.rglob("*"):
                    if sub.is_file():
                        sub.unlink()
                for sub in sorted(d.rglob("*"), reverse=True):
                    if sub.is_dir():
                        sub.rmdir()
                d.rmdir()

    snapshot_meta["case_shards_count"] = NUM_SHARDS
    snapshot_meta["org_shards_count"] = NUM_SHARDS
    snapshot_meta["case_shards_mb"] = round(total_case_bytes / (1024 * 1024), 2)
    snapshot_meta["org_shards_mb"] = round(total_org_bytes / (1024 * 1024), 2)
    (SNAPSHOTS_DIR / "cordis_horizon_snapshot.json").write_text(
        json.dumps(snapshot_meta, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print(f"Wrote {NUM_SHARDS} case shards ({snapshot_meta['case_shards_mb']} MB) covering {len(cases):,} grants")
    print(f"Wrote {NUM_SHARDS} org shards ({snapshot_meta['org_shards_mb']} MB) covering {len(org_profiles):,} organisations")


def main() -> int:
    parser = argparse.ArgumentParser(description="Fetch official EU CORDIS Horizon Europe full sharded catalog.")
    parser.add_argument("--limit", type=int, default=0, help="Number of grants (0 = ALL Horizon Europe grants). Default: 0")
    parser.add_argument("--force-download", action="store_true", help="Re-download official CORDIS ZIP even if cached.")
    args = parser.parse_args()

    zip_path, sha256 = download_cordis_zip(RAW_CACHE_DIR / "cordis-HORIZONprojects-csv.zip", force=args.force_download)
    snapshot_date = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    print("Parsing all official CORDIS project.csv and organization.csv records...")
    all_cases, org_meta = build_cases_from_zip(zip_path, snapshot_date)
    print(f"Parsed {len(all_cases):,} official Horizon Europe grants and {len(org_meta):,} unique organisations.")

    selected = all_cases if args.limit <= 0 else all_cases[: args.limit]
    print("Building complete Horizon Europe organisation profiles across all grants...")
    org_profiles = build_all_org_profiles(all_cases, org_meta, snapshot_date)

    snapshot_meta = {
        "source_name": "European Commission CORDIS — Horizon Europe Open Data",
        "source_url": CORDIS_HORIZON_ZIP_URL,
        "license": "European Commission Reuse Notice (Decision 2011/833/EU / CC BY 4.0)",
        "downloaded_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "snapshot_date": snapshot_date,
        "archive_sha256": sha256,
        "total_horizon_grants_in_archive": len(all_cases),
        "selected_grants_count": len(selected),
        "total_organisations_count": len(org_profiles),
    }

    write_sharded_catalog(selected, org_profiles, snapshot_meta)
    return 0


if __name__ == "__main__":
    sys.exit(main())
