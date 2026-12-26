from __future__ import annotations

from delivery_safety import atomic_json, exclusive_run, guarded_delivery

import base64
import json
import os
import subprocess
import sys
import tempfile
import time
from datetime import datetime, time as dt_time
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo


TZ = ZoneInfo("America/Chicago")
PROJECT_ROOT = Path("/Users/petersargent/Automation/NationalSeaScoutDashboard")
DASHBOARD_ROOT = PROJECT_ROOT / "dashboard-repo"
PYTHON = Path("/Users/petersargent/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3")
CAPTURE_DIR = Path(
    "/Users/petersargent/Library/CloudStorage/"
    "GoogleDrive-petersargent@seascout.org/"
    "Shared drives/NSSC Membership Spreadsheet Capture"
)
SOURCE_URL = "https://docs.google.com/spreadsheets/d/1Y5DqDHs3qyH8Kx9z4jPSRIg0Fq0Ju-sDCxfVhRgx_dM/edit?gid=121605045#gid=121605045"
SHEET_ID = "1Y5DqDHs3qyH8Kx9z4jPSRIg0Fq0Ju-sDCxfVhRgx_dM"
TOKEN_FILE = Path.home() / ".config/nssc-dashboard/github-token"
EMAIL_TO = "peter@imetpetersargent.com"
EMAIL_FROM = "petersargent@seascout.org"
SUCCESS_TO = ["gate70@hotmail.com", "hriley717@gmail.com", "wguglielmi@gmail.com"]
SUCCESS_CC = [EMAIL_FROM]
DASHBOARD_URL = "https://pbsargent.github.io/National-Sea-Scout-Dashboard/"
BRANCH = "main"


def now_chicago() -> datetime:
    return datetime.now(TZ)


def log(message: str) -> None:
    print(f"[{now_chicago().strftime('%Y-%m-%d %H:%M:%S %Z')}] {message}", flush=True)


def display_args(args: list[str]) -> str:
    safe_args = []
    for arg in args:
        if "extraheader=AUTHORIZATION:" in arg:
            safe_args.append("http.https://github.com/.extraheader=AUTHORIZATION: [REDACTED]")
        else:
            safe_args.append(arg)
    return " ".join(safe_args)


def run(args: list[str], cwd: Path = DASHBOARD_ROOT, env: dict[str, str] | None = None, check: bool = True, timeout: int = 300) -> dict[str, Any]:
    log("$ " + display_args(args))
    result = subprocess.run(
        args,
        cwd=cwd,
        env=env,
        text=True,
        capture_output=True,
        timeout=timeout,
    )
    if result.stdout:
        print(result.stdout, end="", flush=True)
    if result.stderr:
        print(result.stderr, end="", file=sys.stderr, flush=True)
    payload = {
        "args": args,
        "cwd": str(cwd),
        "returncode": result.returncode,
        "stdout": result.stdout,
        "stderr": result.stderr,
    }
    if check and result.returncode != 0:
        raise RuntimeError(f"Command failed with exit {result.returncode}: {display_args(args)}")
    return payload


def enforce_start_gate(run_date: str) -> datetime:
    current = now_chicago()
    target_date = datetime.fromisoformat(run_date).date()
    gate = datetime.combine(target_date, dt_time(7, 0), TZ)
    if current.date() == target_date and current < gate:
        wait_seconds = (gate - current).total_seconds()
        log(f"Started before 07:00 America/Chicago; waiting {int(wait_seconds)} seconds")
        time.sleep(wait_seconds)
        current = now_chicago()
    return current


def mail_status(subject: str, body: str, success: bool = False) -> dict[str, Any]:
    to_addresses = SUCCESS_TO if success else [EMAIL_TO]
    cc_addresses = SUCCESS_CC if success else []
    script = (
        'tell application "Mail"\n'
        '  set senderFound to false\n'
        '  repeat with mailAccount in every account\n'
        f'    if {json.dumps(EMAIL_FROM)} is in (email addresses of mailAccount) then set senderFound to true\n'
        '  end repeat\n'
        '  if not senderFound then error "Configured Sea Scout sender account is unavailable"\n' 
        f'  set newMessage to make new outgoing message with properties {{sender:{json.dumps(EMAIL_FROM)}, subject:{json.dumps(subject)}, content:{json.dumps(body + chr(10))}, visible:false}}\n'
    )
    for address in to_addresses:
        script += f'  tell newMessage to make new to recipient at end of to recipients with properties {{address:{json.dumps(address)}}}\n'
    for address in cc_addresses:
        script += f'  tell newMessage to make new cc recipient at end of cc recipients with properties {{address:{json.dumps(address)}}}\n'
    script += '  if not (send newMessage) then error "Mail did not accept the send request"\nend tell\n' 
    return run(["osascript", "-e", script], cwd=PROJECT_ROOT, check=False, timeout=60)


def make_success_email_body(report: dict[str, Any]) -> str:
    return (
        f"The National Sea Scout dashboard refresh completed successfully for {report['run_date']}.\n\n"
        f"View the dashboard: {DASHBOARD_URL}\n\n"
        "The dashboard checks for source updates hourly from 7:00 AM to 5:00 PM Central Time and refreshes once per day after the data changes.\n\n"
        "Pathfinder for Peter\n"
    )


def load_token() -> str:
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or ""
    if not token and TOKEN_FILE.exists():
        token = TOKEN_FILE.read_text(encoding="utf-8").strip()
    if token == "PASTE_GITHUB_TOKEN_HERE":
        return ""
    return token


def git(args: list[str], check: bool = True, env: dict[str, str] | None = None) -> dict[str, Any]:
    return run(["git", *args], cwd=DASHBOARD_ROOT, env=env, check=check)


def tokenized_git_env(token: str) -> dict[str, str]:
    env = os.environ.copy()
    env["GH_TOKEN"] = token
    env["GITHUB_TOKEN"] = token
    return env


def push_with_token(token: str, expected_remote: str) -> dict[str, Any]:
    if token:
        auth = base64.b64encode(f"x-access-token:{token}".encode("utf-8")).decode("ascii")
        return git(
            [
                "-c",
                f"http.https://github.com/.extraheader=AUTHORIZATION: basic {auth}",
                "push",
                f"--force-with-lease=refs/heads/{BRANCH}:{expected_remote}",
                "origin",
                f"HEAD:{BRANCH}",
            ],
            env=tokenized_git_env(token),
        )
    return git(
        [
            "push",
            f"--force-with-lease=refs/heads/{BRANCH}:{expected_remote}",
            "origin",
            f"HEAD:{BRANCH}",
        ]
    )


def assert_archive_script_points_to_source() -> None:
    script = DASHBOARD_ROOT / "scripts/archive_membership_spreadsheet.py"
    content = script.read_text(encoding="utf-8")
    if SHEET_ID not in content:
        raise RuntimeError(f"Archive script does not contain required sheet ID {SHEET_ID}")


def verify_capture(run_date: str) -> Path:
    expected = CAPTURE_DIR / f"SeaScoutShips-{run_date}.xlsx"
    if not expected.exists() or expected.stat().st_size == 0:
        raise RuntimeError(f"Expected capture is missing or empty: {expected}")
    captures = sorted(CAPTURE_DIR.glob("SeaScoutShips-*.xlsx"), key=lambda path: path.stem, reverse=True)
    if not captures or captures[0].name != expected.name:
        newest = captures[0].name if captures else "none"
        raise RuntimeError(f"Today's capture is not newest by filename. Expected {expected.name}; newest is {newest}")
    return expected


def validate_dashboard_json(run_date: str) -> dict[str, Any]:
    path = DASHBOARD_ROOT / "data/dashboard-data.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    expected_name = f"SeaScoutShips-{run_date}.xlsx"
    actual_name = data.get("meta", {}).get("sourceCaptureName")
    if actual_name != expected_name:
        raise RuntimeError(f"Dashboard JSON names {actual_name}; expected {expected_name}")
    return data


def publish_historyless(run_date: str, token: str) -> dict[str, Any]:
    publish: dict[str, Any] = {"status": "not needed"}
    # FETCH_HEAD can be offloaded as a macOS File Provider "dataless" file in
    # managed folders. We only consume origin/<branch>, so do not write it.
    git(["fetch", "--no-write-fetch-head", "origin", BRANCH])
    expected_remote = git(["rev-parse", f"origin/{BRANCH}"])["stdout"].strip()

    # Historyless publications are unrelated root commits, so normal
    # ahead/behind comparisons report divergence after every remote update.
    # Build from the fetched remote tree in a temporary index and overlay only
    # the generated data files. This preserves current GitHub code/UI without
    # changing or trusting the external clone's stale branch or working index.
    with tempfile.NamedTemporaryFile(prefix="nssc-dashboard-index-", delete=False) as handle:
        index_path = Path(handle.name)
    index_path.unlink(missing_ok=True)
    index_env = os.environ.copy()
    index_env["GIT_INDEX_FILE"] = str(index_path)
    try:
        git(["read-tree", f"origin/{BRANCH}"], env=index_env)
        git(["add", "--", "data/ships.csv", "data/dashboard-data.json"], env=index_env)
        changed = git(["diff", "--cached", "--quiet"], check=False, env=index_env)["returncode"] != 0
        tree = git(["write-tree"], env=index_env)["stdout"].strip() if changed else ""
    finally:
        index_path.unlink(missing_ok=True)

    if changed:
        commit = git(["commit-tree", tree, "-m", f"Refresh dashboard data for {run_date}"])["stdout"].strip()
        if token:
            auth = base64.b64encode(f"x-access-token:{token}".encode("utf-8")).decode("ascii")
            git(
                [
                    "-c",
                    f"http.https://github.com/.extraheader=AUTHORIZATION: basic {auth}",
                    "push",
                    f"--force-with-lease=refs/heads/{BRANCH}:{expected_remote}",
                    "origin",
                    f"{commit}:refs/heads/{BRANCH}",
                ],
                env=tokenized_git_env(token),
            )
        else:
            git(
                [
                    "push",
                    f"--force-with-lease=refs/heads/{BRANCH}:{expected_remote}",
                    "origin",
                    f"{commit}:refs/heads/{BRANCH}",
                ]
            )
        publish.update({"status": "pushed", "commit": commit, "historyless": True})
    return publish


def write_report(run_date: str, report: dict[str, Any]) -> Path:
    run_dir = PROJECT_ROOT / "production-runs" / run_date
    run_dir.mkdir(parents=True, exist_ok=True)
    path = run_dir / "nssc-dashboard-refresh-report.json"
    atomic_json(path, report)
    return path


def make_email_body(report: dict[str, Any]) -> str:
    lines = [
        f"NSSC membership dashboard refresh - {report['run_date']}",
        "",
        f"Status: {report['status']}",
        f"Started: {report['started_at']}",
        f"Completed: {report['completed_at']}",
        "",
        f"Source workbook: {SOURCE_URL}",
        f"Archive: {report.get('archive_status', 'not run')}",
        f"Capture path: {report.get('capture_path', 'not captured')}",
        f"Dashboard source capture: {report.get('dashboard_source_capture', 'not refreshed')}",
        f"Data changed/published: {report.get('publish_status', 'not published')}",
        f"GitHub commit: {report.get('published_commit', 'not published')}",
        f"GitHub Pages: {report.get('pages_status', 'push not completed')}",
        f"Report: {report.get('report_path', 'not written')}",
    ]
    if report.get("attention"):
        lines.extend(["", "Needs attention:"])
        lines.extend(f"- {item}" for item in report["attention"])
    else:
        lines.extend(["", "No corrective actions were needed."])
    lines.extend(["", "Pathfinder for Peter"])
    return "\n".join(lines)


def run_refresh() -> int:
    started = now_chicago()
    run_date = os.environ.get("NSSC_RUN_DATE") or started.date().isoformat()
    report: dict[str, Any] = {
        "run_date": run_date,
        "started_at": started.isoformat(timespec="seconds"),
        "status": "ACTION NEEDED",
        "attention": [],
    }
    try:
        gated_at = enforce_start_gate(run_date)
        report["gated_at"] = gated_at.isoformat(timespec="seconds")
        token = load_token()
        if not token:
            report["attention"].append(f"GitHub token is not configured at {TOKEN_FILE}")

        run_dir = PROJECT_ROOT / "production-runs" / run_date
        run_dir.mkdir(parents=True, exist_ok=True)
        build_result_path = run_dir / "build-result.json"
        run(
            [str(PYTHON), str(PROJECT_ROOT / "build_nssc_dashboard.py"), "--date", run_date,
             "--result-json", str(build_result_path)],
            cwd=PROJECT_ROOT,
            timeout=360,
        )
        build_result = json.loads(build_result_path.read_text(encoding="utf-8"))
        report["archive_status"] = "captured today's workbook"
        report["capture_path"] = build_result["capture_path"]
        report["capture_size"] = build_result["capture_size"]
        report["dashboard_source_capture"] = build_result["dashboard_source_capture"]
        report["row_count"] = build_result["row_count"]

        publish_result_path = run_dir / f"publish-result-{started.strftime('%H%M%S-%f')}.json"
        report["publish_receipt"] = str(publish_result_path)
        publication = run(
            [str(PYTHON), str(PROJECT_ROOT / "force_publish_dashboard_historyless.py"),
             "--message", f"Refresh dashboard data for {run_date}",
             "--capture-date", run_date,
             "--result-json", str(publish_result_path),
             "data/ships.csv", "data/dashboard-data.json"],
            cwd=PROJECT_ROOT,
            env=tokenized_git_env(token),
            timeout=1800, check=False,
        )
        publish = json.loads(publish_result_path.read_text(encoding="utf-8"))
        if publish.get("status") not in {"pushed", "not needed"}:
            raise RuntimeError(f"Unexpected publisher status: {publish.get('status')}")
        report["publish_status"] = publish["status"]
        report["published_commit"] = publish.get("commit", "no data changes")
        report["pages_status"] = "pushed; GitHub Pages should deploy" if publish["status"] == "pushed" else "not triggered; no data changes"

        if publication["returncode"]:
            report["pages_status"] = publish.get("pages_status", "needs attention")
            raise RuntimeError(publish.get("verification_error", "Publisher failed; see preserved publication receipt"))
        report["live_verification"] = publish.get("live_verification", {})
        if (report["live_verification"].get("status") != "verified live"
                or report["live_verification"].get("commit") != publish.get("commit")):
            raise RuntimeError("Publisher did not verify the live dashboard")
        report["pages_status"] = "verified live: data and dashboard assets match published commit"
        if not report["attention"]:
            report["status"] = "SUCCESS"
    except Exception as exc:  # noqa: BLE001 - final report must survive failures.
        report["attention"].append(str(exc))
        log(f"ERROR: {exc}")
    finally:
        report["completed_at"] = now_chicago().isoformat(timespec="seconds")
        report_path = write_report(run_date, report)
        report["report_path"] = str(report_path)
        atomic_json(report_path, report)
        subject = f"NSSC membership dashboard refresh - {run_date} - {report['status']}"
        success = report["status"] == "SUCCESS"
        email_body = make_success_email_body(report) if success else make_email_body(report)
        report["email_to"] = SUCCESS_TO if success else [EMAIL_TO]
        report["email_cc"] = SUCCESS_CC if success else []
        report["email_from"] = EMAIL_FROM
        try:
            if success:
                email = guarded_delivery(PROJECT_ROOT / "production-runs", run_date,
                    lambda: mail_status(subject, email_body, success=True))
            else:
                email = mail_status(subject, email_body, success=False)
        except Exception as exc:
            email = {"returncode": 1, "stderr": str(exc)}
        report["email_status"] = email.get("delivery_status", "accepted_by_mail" if email["returncode"] == 0 else "needs_review")
        if email["returncode"] != 0:
            failure = DASHBOARD_ROOT / f"dashboard-email-failure-{run_date}.txt"
            failure.write_text(
                f"From: {EMAIL_FROM}\nTo: {report['email_to']}\nCC: {report['email_cc']}\nSubject: {subject}\n\n{email_body}\n\nError:\n{email['stderr']}",
                encoding="utf-8",
            )
            report["attention"].append(f"Email failed; wrote {failure}")
            report["status"] = "ACTION NEEDED"
        atomic_json(report_path, report)
        log(f"Final status: {report['status']}")
        log(f"Report: {report_path}")
    return 0 if report["status"] == "SUCCESS" else 1


FIRST_CHECK = dt_time(7, 0)
FINAL_CHECK_HOUR = 17


def today_already_succeeded(run_date: str) -> bool:
    path = PROJECT_ROOT / "production-runs" / run_date / "nssc-dashboard-refresh-report.json"
    if not path.exists():
        return False
    try:
        return json.loads(path.read_text(encoding="utf-8")).get("status") == "SUCCESS"
    except (OSError, ValueError):
        return False


def record_check(run_date: str, entry: dict[str, Any]) -> None:
    run_dir = PROJECT_ROOT / "production-runs" / run_date
    run_dir.mkdir(parents=True, exist_ok=True)
    with (run_dir / "change-checks.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry) + "\n")


def final_no_change_notice(run_date: str, detail: str) -> None:
    marker = PROJECT_ROOT / "production-runs" / run_date / "no-change-notice.json"
    if marker.exists():
        return
    atomic_json(marker, {"status": "pending", "run_date": run_date})
    subject = f"NSSC membership dashboard - {run_date} - no source change detected"
    body = (f"No change in dashboard data was detected for {run_date} between 7:00 AM and the final "
            f"5:00 PM Central check, so the dashboard was not refreshed or emailed today.\n\n{detail}\n\nPathfinder for Peter")
    try:
        email = mail_status(subject, body, success=False)
        status = "accepted_by_mail" if email["returncode"] == 0 else "needs_review"
    except Exception as exc:  # noqa: BLE001
        status = f"needs_review: {exc}"
    atomic_json(marker, {"status": status, "run_date": run_date})


def scheduled_entry() -> int:
    """Hourly 07:00-17:00 entry (Peter, 2026-10-30): refresh once after dashboard data changes."""
    now = now_chicago()
    run_date = os.environ.get("NSSC_RUN_DATE") or now.date().isoformat()
    if today_already_succeeded(run_date):
        log(f"Already SUCCESS for {run_date}; nothing to do")
        return 0
    if os.environ.get("NSSC_SKIP_CHANGE_CHECK") == "1":
        log("NSSC_SKIP_CHANGE_CHECK=1; running full refresh without change check")
        return run_refresh()
    if now.date().isoformat() == run_date and now.time() < FIRST_CHECK:
        log("Before 07:00 America/Chicago; no check yet")
        return 0
    import source_change_check
    entry: dict[str, Any] = {"checked_at": now.isoformat(timespec="seconds")}
    try:
        result = source_change_check.check(run_date)
        entry.update(result)
    except Exception as exc:  # noqa: BLE001
        entry["error"] = str(exc)
        record_check(run_date, entry)
        log(f"Change check failed: {exc}; will retry next hour")
        if now.hour >= FINAL_CHECK_HOUR:
            final_no_change_notice(run_date, f"Final change check failed: {exc}")
        return 1
    record_check(run_date, entry)
    if result["changed"]:
        log("Dashboard data changed versus published data; running full refresh")
        return run_refresh()
    log("No dashboard data change versus published data; will recheck next hour")
    if now.hour >= FINAL_CHECK_HOUR:
        final_no_change_notice(run_date, f"Published capture remains {result.get('published_capture')}.")
    return 0


def main() -> int:
    try:
        sys.path.insert(0, str(DASHBOARD_ROOT/'scripts'))
        from pages_recovery import assert_installed_script
        assert_installed_script(__file__, DASHBOARD_ROOT)
        with exclusive_run(PROJECT_ROOT / "production-runs"):
            return scheduled_entry()
    except Exception as exc:
        log(f"Refresh could not start: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
