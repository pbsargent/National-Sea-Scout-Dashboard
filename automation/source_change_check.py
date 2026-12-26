"""Dry-run source change check for the NSSC dashboard (Pathfinder, 2026-10-30, Peter pt27u).

Downloads a fresh export of the live Sheet to a temp folder (never the capture
folder), builds the dashboard payload in memory with the production
refresh_data/public_data code, and compares the dashboard-used content
(summary, breakdowns, ships) with the currently PUBLISHED
data/dashboard-data.json on origin/main. Writes nothing in dashboard-repo/data.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

PROJECT_ROOT = Path("/Users/petersargent/Automation/NationalSeaScoutDashboard")
REPO = PROJECT_ROOT / "dashboard-repo"
SHEET_ID = "1Y5DqDHs3qyH8Kx9z4jPSRIg0Fq0Ju-sDCxfVhRgx_dM"
EXPORT_URL = f"https://docs.google.com/spreadsheets/d/{SHEET_ID}/export?format=xlsx"
COMPARED_KEYS = ("summary", "breakdowns", "ships")


def fingerprint(payload: dict) -> str:
    subset = {key: payload.get(key) for key in COMPARED_KEYS}
    return hashlib.sha256(json.dumps(subset, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def published_payload() -> dict:
    subprocess.run(["git", "fetch", "--no-write-fetch-head", "origin", "main"], cwd=REPO, check=True,
                   capture_output=True, timeout=120)
    text = subprocess.run(["git", "show", "origin/main:data/dashboard-data.json"], cwd=REPO, check=True,
                          capture_output=True, text=True, timeout=60).stdout
    return json.loads(text)


def candidate_payload(run_date: str) -> dict:
    sys.path.insert(0, str(REPO / "scripts"))
    import refresh_data  # production code; module import has no side effects
    with tempfile.TemporaryDirectory(prefix="nssc-change-check-") as tmp:
        path = Path(tmp) / f"SeaScoutShips-{run_date}.xlsx"
        with urllib.request.urlopen(EXPORT_URL, timeout=90) as response:
            payload = response.read()
        if len(payload) < 1024 or not payload.startswith(b"PK"):
            raise RuntimeError("Live export does not look like an .xlsx workbook")
        path.write_bytes(payload)
        rows = refresh_data.load_rows(path)
        return refresh_data.sanitize_payload(refresh_data.build_payload(rows, path))


def check(run_date: str) -> dict:
    published = published_payload()
    candidate = candidate_payload(run_date)
    pub_fp, cand_fp = fingerprint(published), fingerprint(candidate)
    return {
        "changed": pub_fp != cand_fp,
        "published_capture": published.get("meta", {}).get("sourceCaptureName"),
        "published_rows": published.get("meta", {}).get("rowCount"),
        "candidate_rows": candidate.get("meta", {}).get("rowCount"),
        "published_fingerprint": pub_fp,
        "candidate_fingerprint": cand_fp,
        "compared_keys": list(COMPARED_KEYS),
    }


if __name__ == "__main__":
    from datetime import datetime
    from zoneinfo import ZoneInfo
    print(json.dumps(check(datetime.now(ZoneInfo("America/Chicago")).date().isoformat()), indent=2))
