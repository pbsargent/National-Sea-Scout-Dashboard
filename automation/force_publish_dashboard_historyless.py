from __future__ import annotations

import argparse
import base64
import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path


PROJECT_ROOT = Path("/Users/petersargent/Automation/NationalSeaScoutDashboard")
REPO = PROJECT_ROOT / "dashboard-repo"
TOKEN_FILE = Path.home() / ".config/nssc-dashboard/github-token"
EXPECTED_REMOTE = "https://github.com/pbsargent/National-Sea-Scout-Dashboard.git"
BRANCH = "main"
DEFAULT_PATHS = ("data/ships.csv", "data/dashboard-data.json")


def run(args: list[str], *, env: dict[str, str] | None = None) -> str:
    shown = ["[AUTH REDACTED]" if "AUTHORIZATION:" in arg else arg for arg in args]
    print("$", " ".join(shown), flush=True)
    result = subprocess.run(
        args,
        cwd=REPO,
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    if result.stdout:
        print(result.stdout, end="", flush=True)
    if result.stderr:
        print(result.stderr, end="", flush=True)
    if result.returncode:
        raise RuntimeError(f"Command failed with exit {result.returncode}: {' '.join(shown)}")
    return result.stdout.strip()


def git(args: list[str], *, env: dict[str, str] | None = None) -> str:
    return run(["git", *args], env=env)


def load_token() -> str:
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or ""
    if not token and TOKEN_FILE.exists():
        token = TOKEN_FILE.read_text(encoding="utf-8").strip()
    return "" if token == "PASTE_GITHUB_TOKEN_HERE" else token


def finish_publication(result, args):
    # Persist the accepted commit before any verification or recovery can fail.
    from pages_recovery import verify_and_recover, save_json
    if args.result_json:
        save_json(args.result_json, result)
    try:
        result['live_verification'] = verify_and_recover(
            REPO, result['commit'], load_token(),
            PROJECT_ROOT/'production-runs'/'pages-recovery',
            capture_date=args.capture_date, selected_paths=result['paths'])
        if (result['live_verification'].get('status')!='verified live'
                or result['live_verification'].get('commit')!=result['commit']):
            raise RuntimeError('Live verifier did not certify this publication commit')
        if 'cleaned_links' in result:
            from expire_navigation_tags import verify_cleaned_links
            result['verified_clean_link_targets'] = verify_cleaned_links(result['cleaned_links'])
    except Exception as error:
        result.update(pages_status='needs attention', verification_error=str(error))
        if args.result_json:
            save_json(args.result_json, result)
        raise
    result['pages_status'] = 'verified live: data and dashboard assets match published commit'
    if args.result_json:
        save_json(args.result_json, result)
    print(result['pages_status'], flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Publish selected local dashboard files as a single parentless GitHub commit."
    )
    parser.add_argument(
        "paths",
        nargs="*",
        default=list(DEFAULT_PATHS),
        help="Repository-relative files to overlay on GitHub's current tree (defaults to dashboard data files).",
    )
    parser.add_argument("--message", help="Root commit message.")
    parser.add_argument("--result-json", type=Path, help="Optional machine-readable result path.")
    parser.add_argument('--capture-date', help='Require this capture date for a production refresh')
    parser.add_argument('--expire-navigation-tags', action='store_true',
                        help='Remove expired navigation tags from the published and local pages')
    args = parser.parse_args()
    if args.expire_navigation_tags:
        if args.paths != list(DEFAULT_PATHS) or args.capture_date:
            parser.error('Navigation cleanup selects its own paths and cannot be combined with a capture date')
        from delivery_safety import exclusive_run
        with exclusive_run(PROJECT_ROOT/'production-runs'):
            return publish(args)
    return publish(args)


def publish(args):
    cleanup = args.expire_navigation_tags
    receipt_dir = PROJECT_ROOT/'production-runs'/(
        'navigation-cleanup' if cleanup else 'publication-receipts'
    )
    if args.result_json is None:
        args.result_json = receipt_dir/(datetime.now().strftime('%Y%m%dT%H%M%S-%f')+'.json')
    print(f'Publication receipt: {args.result_json}', flush=True)
    sys.path.insert(0, str(REPO/'scripts'))
    from pages_recovery import CENTRAL_TIME, assert_installed_script, committed_files, save_json
    assert_installed_script(__file__, REPO)

    if not REPO.is_dir() or not (REPO / ".git").exists():
        raise RuntimeError(f"Dashboard repository not found: {REPO}")
    if git(["remote", "get-url", "origin"]) != EXPECTED_REMOTE:
        raise RuntimeError(f"Refusing to publish: origin is not {EXPECTED_REMOTE}")
    if git(["branch", "--show-current"]) != BRANCH:
        raise RuntimeError(f"Refusing to publish: checked-out branch is not {BRANCH}")

    def preflight():
        run([sys.executable, "scripts/check_refresh_sources.py"])

    if not cleanup:
        paths = list(dict.fromkeys(args.paths))
        missing = [path for path in paths if not (REPO / path).is_file()]
        if missing:
            raise RuntimeError("Selected files do not exist: " + ", ".join(missing))
        preflight()
        if any(path in DEFAULT_PATHS for path in paths):
            run([sys.executable, "scripts/validate_public_exports.py"])

    git(["fetch", "--no-write-fetch-head", "origin", BRANCH])
    expected_remote = git(["rev-parse", f"origin/{BRANCH}"])

    result = {}
    if cleanup:
        from expire_navigation_tags import clean_local_sources, remove_expired_tags
        today = datetime.now(CENTRAL_TIME).date()
        assets = committed_files(REPO, expected_remote)
        changed, links = remove_expired_tags(assets, today)
        local_changed = clean_local_sources(REPO, today, preflight)
        if not changed:
            receipts = sorted(receipt_dir.glob('*.json'))
            if receipts:
                previous = json.loads(receipts[-1].read_text())
                if previous.get('live_verification', {}).get('status') != 'verified live' or previous.get('verification_error'):
                    result = {'status': 'verification resumed', 'commit': expected_remote, 'paths': [],
                              'previous_cleanup_commit': previous['commit']}
                    if previous['commit'] == expected_remote:
                        result['cleaned_links'] = previous.get('cleaned_links', [])
                    finish_publication(result, args)
                    return 0
            print('No expired navigation release tags on GitHub.')
            return 0
        if not local_changed:
            preflight()
        paths = list(changed)
        result = {'cleaned_links': links, 'cleaned_paths': paths}

    with tempfile.NamedTemporaryFile(prefix="nssc-dashboard-index-", delete=False) as handle:
        index_path = Path(handle.name)
    index_path.unlink(missing_ok=True)
    index_env = os.environ.copy()
    index_env["GIT_INDEX_FILE"] = str(index_path)
    try:
        git(["read-tree", expected_remote], env=index_env)
        if cleanup:
            for path, content in changed.items():
                blob = subprocess.run(
                    ["git", "hash-object", "-w", "--stdin"], cwd=REPO, input=content,
                    capture_output=True, check=True,
                ).stdout.decode().strip()
                mode = git(["ls-tree", expected_remote, "--", path]).split()[0]
                git(["update-index", "--cacheinfo", mode, blob, path], env=index_env)
        else:
            git(["add", "--", *paths], env=index_env)
        tree = git(["write-tree"], env=index_env)
    finally:
        index_path.unlink(missing_ok=True)

    remote_tree = git(["rev-parse", f"{expected_remote}^{{tree}}"])
    if tree == remote_tree:
        result = {"status": "not needed", "commit": expected_remote, "historyless": True, "paths": paths}
        if args.result_json:
            save_json(args.result_json, result)
        print("No selected-file changes need publishing.")
        finish_publication(result, args)
        return 0

    default_message = ("Remove expired dashboard navigation release tags" if cleanup else
                       f"Refresh dashboard data for {datetime.now().date().isoformat()}")
    message = args.message or default_message
    commit = git(["commit-tree", tree, "-m", message])
    token = load_token()
    push_args = [
        "push",
        f"--force-with-lease=refs/heads/{BRANCH}:{expected_remote}",
        "origin",
        f"{commit}:refs/heads/{BRANCH}",
    ]
    push_env = os.environ.copy()
    if token:
        auth = base64.b64encode(f"x-access-token:{token}".encode()).decode("ascii")
        push_args = ["-c", f"http.https://github.com/.extraheader=AUTHORIZATION: basic {auth}", *push_args]
        push_env["GH_TOKEN"] = token
        push_env["GITHUB_TOKEN"] = token
    committed_files(REPO, commit, publishing=True)
    result.update(status="prepared", commit=commit, historyless=True, paths=[] if cleanup else paths)
    if cleanup:
        save_json(args.result_json, result)
    git(push_args, env=push_env)

    result['status'] = 'pushed'
    if args.result_json:
        save_json(args.result_json, result)

    finish_publication(result, args)
    print(f"Published parentless commit {commit}")
    print("Published files:")
    for path in paths:
        print(f"- {path}")
    print("Capture, data refresh, email, and scheduler steps were not run.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
