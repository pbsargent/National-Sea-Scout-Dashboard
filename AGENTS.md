# National Sea Scout Dashboard project rules

Preserve Peter's inherited Scout storage, cleanup and membership-terminology instructions.

## Renewal rule confirmed November 6, 2026

Use current calendar month plus next calendar month, anchored to the dashboard
refresh date. September 2026 has two calendar months of grace through November
30; October 2026 has two calendar months of grace through December 31. No grace
continues after December 31, 2026; do not repeat this exception in later years.
December renewals become Past on January 1. Keep backend counts, national/CST
filters, board statuses, explanations and documentation aligned. Run pinned
before/on/after cutoff tests and preserve the guarded refresh source contract.
See docs/renewal-window-rule.md for the authoritative local definition.

## National youth headlines

Use From Excel AI2/AK2 for Total Youth/change and AI3/AK3 for Primary Youth/change.
AI3 includes Scouts without a unit from AI13. Read comparator date from AJ1 and baseline
values AJ2/AJ3 each refresh. Never replace national headline changes with sums
of ship-level YoY. These national youth cards stay national under ship filters.

## Scouts without a unit — confirmed November 6, 2026

Refer to the AI13 population as **Scouts without a unit**, never as Lone Scouts
in dashboard labels, summaries, or narrative. Peter clarified that this is
not the Lone Scout membership category. Preserve the count and its inclusion
in Primary Youth. The workbook's original AI13 label and the legacy
`loneScouts` JSON identifier may be retained only for provenance/compatibility;
they must not determine displayed terminology. Do not change source originals.

## Native Pages deployment recovery — November 6, 2026

Use the guarded native Pages recovery for failed/stuck deployments. Verify
live dashboard HTML, code, styles and data against the exact accepted commit
before declaring success or notifying the group. Allow one durable native
Pages build request per commit; never blindly repeat a timed-out/unknown
request or rerun completed workbook acquisition/analytics/email. Refuse
recovery of an older commit after main advances, preserve approval gates,
and settle or explicitly disclose prior writers. Keep accepted commit/build
IDs and before/after evidence. See docs/pages-deployment-recovery.md.

Production and standalone publishing share the verifier. Recovery-only
command: /Users/petersargent/Automation/NationalSeaScoutDashboard/verify_nssc_pages.py .
Schedules and delivery ledgers remain unchanged.

## Dashboard navigation and release tags

Keep dashboard navigation URLs clean. When JavaScript or CSS needs cache
invalidation, version the URL for the affected file.

If a release needs a navigation tag, use a dated tag, document why it is
needed, and verify the affected links on the live dashboard after publishing.
Use `YYYYMMDD` or `YYYYMMDD-description` and include the exact tag and its
reason in `docs/navigation-release-tags.json` in the same publish.
Preflight permits the documented tag only on that date in America/Chicago.
Remove the tag and publish the clean links on the next calendar day after
the date in the tag, using America/Chicago. Verify the live links again after
removal.

The scheduled cleanup runs at 12:15 a.m. Central. It removes expired
`release` parameters with `force_publish_dashboard_historyless.sh
--expire-navigation-tags`. It publishes only the affected links and verifies
the accepted commit and cleaned dashboard destinations on the live site.
The publisher saves a receipt under `production-runs/navigation-cleanup`.

## Maintained annual history — December 1, 2026

Read annual Total Youth from Data Source Y2:AC3, with the dated checkpoint
in AC2. Exclude the checkpoint year from completed annual history.
The Primary Youth history table is unmaintained and may move or disappear.
Do not read it or use it to gate refreshes. Show historical Primary Youth
as unavailable and offer Total Youth for the annual history chart.
Current national Primary Youth and its change continue to use From Excel
AI3/AK3 and the AJ1/AJ3 comparator.

## JavaScript navigation verification — December 1, 2026

Preflight must execute the dashboard scripts and click every dashboard
navigation link from every page. Check the href and URL after clicking.
Apply the dated, documented America/Chicago release-tag exception to URLs
created by scripts. Run the same checks on the exact selected commit before
push and on the real Pages site after publication. Preserve per-link URL
evidence in the live verification receipt and stop success reporting when
any navigation check fails.
