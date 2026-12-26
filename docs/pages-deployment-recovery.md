# GitHub Pages deployment recovery

Peter authorized this standing workflow on November 6, 2026 after native Pages
build 1347087991 / workflow 42274452785 recovered a stuck Actions retry.

Both the daily controller and standalone publisher require fresh live readback
before success. Verification compares required data plus all dashboard HTML, JS and CSS
assets against the exact accepted Git commit, not an uncommitted working tree.
A production capture must also have the required source-capture date.

Normal observation is bounded at ten minutes. A failed Pages workflow can
enter recovery sooner. Recovery checks that main still points at the intended
commit and that Pages retains its legacy main/root configuration. Active jobs
must settle after a bounded cancellation request; approval gates are never
bypassed. Queued records and their recorded job states are preserved explicitly.

When GitHub reports a waiting run, the verifier checks its pending deployment
protections and continues polling through temporary waits. Required reviewers
or an explicit action-required status stop verification for operator attention.
Pending timers, other protection rules, and unavailable protection status block
automatic recovery through the observation deadline.

Recovery requests one native `POST /repos/{owner}/{repo}/pages/builds`, using
the same existing commit. It does not rerun Actions jobs, download source
workbooks, rebuild analytics, create a commit, change Pages settings, or send
email. Native recovery is observed for at most ten further minutes. Success
requires exact live bytes; accepted requests and workflow success alone are
insufficient. A newer main commit stops recovery of an older one.

A durable commit-keyed ledger in production-runs/pages-recovery records intent
**before** POST, then the response and returned build/run IDs. A crash, timeout,
lost response or later invocation cannot issue a second native request for that
commit. An uncertain request is observed/reconciled, never blindly retried.
A shared lock prevents concurrent local recovery owners. Errors retain the
accepted publication receipt and return ACTION NEEDED; the existing successful
group-delivery guard is reached only after verified live output.

Manual recovery without data acquisition or email:

```sh
/Users/petersargent/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3 /Users/petersargent/Automation/NationalSeaScoutDashboard/verify_nssc_pages.py --commit ALREADY_PUBLISHED_SHA --result-json RUN_SPECIFIC_RECEIPT.json
```

Resume the same commit to inspect an existing recovery; do not erase its ledger
to obtain another automatic attempt. Inspect attention/unknown state before
any separately authorized manual intervention. A superseded commit requires
reconciling the current intended publication, not republishing an old tree.

Reviewed source contracts protect the recovery module, tests and maintained
copies of all three runtime entrypoints. Installed runtime files must match
those copies. Preflight runs the failure-path and integration tests before
publication. Schedules, credential locations, production paths and delivery
ledgers are unchanged. Preserved failure receipts and the successful live
readback from November 6 remain in canonical project Evidence.

## Navigation checks after December 1, 2026

Source preflight runs the dashboard JavaScript in a headless browser against
the local assets. The selected commit is checked again before push against
that commit's assets. Both checks open every dashboard navigation link from
each page and compare its href and the URL after clicking with the source
destination. A script-created release parameter must satisfy the documented
release-date exception in America/Chicago. Unexpected destinations, missing
links, page errors and failed destinations stop publication.

After live assets match the accepted commit, the shared live verifier opens
the actual Pages site in a fresh browser context and repeats the clicks.
The verification receipt includes each source page, href and final URL.
A navigation failure stops verification and records needs attention.
Use the installed Node Playwright runtime and its Chromium browser.
