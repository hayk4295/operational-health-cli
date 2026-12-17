#!/usr/bin/env python3
"""Summarize recorded health signals without probing running services."""

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

SERVICE = re.compile(r"[a-z][a-z0-9-]{0,62}")
STAMP = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])"
)
STATUSES = {"healthy", "degraded", "down", "unknown"}


def parse_timestamp(value, label):
    if not isinstance(value, str) or not STAMP.fullmatch(value):
        raise ValueError(f"{label}: use YYYY-MM-DDTHH:MM:SSZ or a numeric offset")
    if value.endswith("-00:00"):
        raise ValueError(f"{label}: unknown offset -00:00 is not supported")
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)
    except (ValueError, OverflowError) as ex:
        raise ValueError(f"{label}: invalid timestamp") from ex


def format_timestamp(value):
    return value.isoformat().replace("+00:00", "Z")


def reject_duplicate_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=reject_duplicate_keys)


def fields(data, expected, label):
    if not isinstance(data, dict) or set(data) != expected:
        raise ValueError(f"{label}: expected fields {', '.join(sorted(expected))}")


def read_inventory(path):
    data = read_json(path)
    fields(data, {"services"}, "inventory")
    if not isinstance(data["services"], list) or not data["services"]:
        raise ValueError("inventory: services must be a non-empty array")
    inventory = {}
    for line, entry in enumerate(data["services"], 1):
        label = f"inventory entry {line}"
        fields(entry, {"service", "tier", "max_age_seconds"}, label)
        name, tier, age = entry["service"], entry["tier"], entry["max_age_seconds"]
        if not isinstance(name, str) or not SERVICE.fullmatch(name):
            raise ValueError(f"{label}: invalid service name")
        if name in inventory:
            raise ValueError(f"{label}: duplicate service {name}")
        if tier not in ("critical", "supporting"):
            raise ValueError(f"{label}: tier must be critical or supporting")
        if type(age) is not int or age < 1:
            raise ValueError(f"{label}: max_age_seconds must be a positive integer")
        inventory[name] = (tier, age)
    return inventory


def read_observations(path, inventory, at):
    data = read_json(path)
    fields(data, {"observations"}, "snapshot")
    if not isinstance(data["observations"], list):
        raise ValueError("snapshot: observations must be an array")
    latest = {}
    seen = set()
    future = 0
    for line, entry in enumerate(data["observations"], 1):
        label = f"observation {line}"
        fields(entry, {"service", "observed_at", "status"}, label)
        name = entry["service"]
        if not isinstance(name, str) or name not in inventory:
            raise ValueError(f"{label}: service must exist in the inventory")
        stamp = parse_timestamp(entry["observed_at"], label)
        state = entry["status"]
        if not isinstance(state, str) or state not in STATUSES:
            raise ValueError(f"{label}: invalid observed status")
        key = (name, stamp)
        if key in seen:
            raise ValueError(f"{label}: duplicate observation for {name} at {format_timestamp(stamp)}")
        seen.add(key)
        if stamp > at:
            future += 1
            continue
        if name not in latest or stamp > latest[name][0]:
            latest[name] = (stamp, state)
    return latest, future


def summarize(inventory, observations, at, future):
    rows = []
    summary = "healthy"
    for name, (tier, max_age) in sorted(inventory.items()):
        row = {"service": name, "tier": tier, "max_age_seconds": max_age,
               "observed_at": None, "observed_status": None, "age_seconds": None}
        if name not in observations:
            row["status"] = "missing"
        else:
            stamp, observed = observations[name]
            age = int((at - stamp).total_seconds())
            row.update(observed_at=format_timestamp(stamp), observed_status=observed, age_seconds=age)
            row["status"] = "stale" if age > max_age else observed
        if tier == "critical" and row["status"] in {"down", "unknown", "stale", "missing"}:
            summary = "blocked"
        elif row["status"] != "healthy" and summary != "blocked":
            summary = "attention"
        rows.append(row)
    return {"as_of": format_timestamp(at), "summary": summary,
            "ignored_future_observations": future, "services": rows}


def render_text(result):
    print(f'{result["summary"].upper()} at {result["as_of"]}')
    for row in result["services"]:
        age = row["age_seconds"]
        details = "no observation at or before report time" if age is None else (
            f'{age}s old, limit {row["max_age_seconds"]}s, last signal {row["observed_status"]}'
        )
        print(f'{row["service"]} [{row["tier"]}]: {row["status"]} ({details})')
    if result["ignored_future_observations"]:
        print(f'Ignored future observations: {result["ignored_future_observations"]}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inventory", type=Path, help="JSON inventory of expected services")
    parser.add_argument("snapshot", type=Path, help="JSON export of recorded observations")
    parser.add_argument("--at", required=True, help="timezone-aware report timestamp")
    parser.add_argument("--format", choices=["text", "json"], default="text")
    args = parser.parse_args()
    try:
        at = parse_timestamp(args.at, "--at")
        inventory = read_inventory(args.inventory)
        observations, future = read_observations(args.snapshot, inventory, at)
        result = summarize(inventory, observations, at, future)
    except (OSError, ValueError) as ex:
        print(f"health: {ex}", file=sys.stderr)
        return 2
    if args.format == "json":
        print(json.dumps(result, indent=2))
    else:
        render_text(result)
    return {"healthy": 0, "attention": 1, "blocked": 3}[result["summary"]]


if __name__ == "__main__":
    raise SystemExit(main())
