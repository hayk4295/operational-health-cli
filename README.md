# Operational Health CLI

A short handover report for a handful of services. It reads a local inventory and timestamped health observations, then distinguishes a fresh signal from one that is missing or too old. A critical database last reported healthy two minutes ago, but that may not be enough evidence to call it healthy now.

Python 3.10+ and the standard library are all you need. The script does not run checks, contact services, or change either input. Its outputs describe the supplied evidence, not guaranteed current uptime or incident impact.

## Run the demo

```sh
python health.py inventory.example.json snapshot.example.json --at 2026-12-15T10:00:00Z
python health.py inventory.example.json snapshot.example.json --at 2026-12-15T10:01:00Z --format json
python -m unittest -q
```

At 10:00 the result is **blocked** (exit 3). The last database signal says healthy, but it is 121 seconds old, one second beyond its 120-second limit. A fresh confirmation at 10:00:10 cannot be used yet. At 10:01 the database is fresh, so the outcome moves to **attention** (exit 1): the supporting report worker is still down.

### Reading the result

| Result | Meaning | Exit |
| --- | --- | --- |
| Healthy | Every listed service has a fresh healthy signal | 0 |
| Attention | At least one service needs attention, but no critical blocker; includes degraded critical services | 1 |
| Invalid input | No report is issued | 2 |
| Blocked | A critical service is down, unknown, stale, or missing | 3 |

Inventory sets the expected services, their tier (critical or supporting), and the maximum observation age in whole seconds. Observations contain a service, timestamp and state (healthy, degraded, down or unknown). The newest observation at or before the report timestamp wins; file order does not matter. The exact age limit is still fresh. A stale result retains its last recorded state for context, and a future observation is counted but not used. Duplicate timestamps for the same service, unknown services, and timestamps without explicit timezone offsets are rejected so they cannot produce a misleading green report.

## Practice

1. Run at 09:59:40Z. Which critical service has no signal yet? Which has a report?
2. Advance to 10:01:00Z. In a copy of the snapshot, add a fresh healthy report for the worker. Re-run; the summary should now be healthy.
3. Advance to 10:03:01Z without changing the snapshot. Check the ages and say which critical services now have stale evidence. Explain the difference between **stale** and **down**.
