"""Stillup: read the public status pages of developer services and publish a
single JSON snapshot.

Every number here comes from a statuspage.io v2 API, which is the service
reporting on itself. These pages do not publish an uptime percentage, so this
project does not invent one: it counts the incidents a service logged and the
time covered by at least one of them.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

WINDOW_DAYS = 30
HISTORY_DAYS = 60
MAX_INCIDENTS = 50  # statuspage.io returns at most this many
IMPACTS = ("critical", "major", "minor", "none")
NON_OPERATIONAL = ("degraded_performance", "partial_outage", "major_outage", "under_maintenance")
SEVERITY = {"critical": 3, "major": 2, "minor": 1, "none": 0}

SERVICES = [
    ("github", "GitHub", "https://www.githubstatus.com"),
    ("cloudflare", "Cloudflare", "https://www.cloudflarestatus.com"),
    ("npm", "npm", "https://status.npmjs.org"),
    ("vercel", "Vercel", "https://www.vercel-status.com"),
    ("digitalocean", "DigitalOcean", "https://status.digitalocean.com"),
    ("discord", "Discord", "https://discordstatus.com"),
    ("figma", "Figma", "https://status.figma.com"),
    ("twilio", "Twilio", "https://status.twilio.com"),
    ("reddit", "Reddit", "https://www.redditstatus.com"),
    ("atlassian", "Atlassian", "https://status.atlassian.com"),
]


# --- time helpers -----------------------------------------------------------

def parse_ts(value):
    """Parse a statuspage timestamp. They end in Z, which fromisoformat wants as +00:00."""
    if not value:
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    stamp = datetime.fromisoformat(text)
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp.astimezone(timezone.utc)


# --- incident maths ---------------------------------------------------------

def merge_intervals(intervals):
    """Union of [start, end) pairs, so overlapping incidents are counted once."""
    ordered = sorted((s, e) for s, e in intervals if e > s)
    merged = []
    for start, end in ordered:
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def incident_span(incident, now):
    """The interval an incident covers, with an unresolved incident running to `now`."""
    start = parse_ts(incident.get("created_at"))
    if start is None:
        return None
    end = parse_ts(incident.get("resolved_at")) or now
    if end < start:
        return None
    return (start, end)


def minutes_covered(incidents, window_start, window_end, now):
    """Minutes inside the window covered by at least one incident."""
    spans = []
    for incident in incidents:
        span = incident_span(incident, now)
        if span is None:
            continue
        start = max(span[0], window_start)
        end = min(span[1], window_end)
        if end > start:
            spans.append((start, end))
    total = sum((end - start).total_seconds() for start, end in merge_intervals(spans))
    return int(round(total / 60))


def incident_minutes(incident, now):
    span = incident_span(incident, now)
    if span is None:
        return 0
    return int(round((span[1] - span[0]).total_seconds() / 60))


def is_truncated(incidents, window_start):
    """True when the API's 50-incident cap reaches back inside the window.

    Then the window's counts are a floor, not a total, and the page says so.
    """
    if len(incidents) < MAX_INCIDENTS:
        return False
    oldest = None
    for incident in incidents:
        started = parse_ts(incident.get("created_at"))
        if started and (oldest is None or started < oldest):
            oldest = started
    return oldest is not None and oldest > window_start


# --- components -------------------------------------------------------------

def leaf_components(components):
    """Drop group containers: their children carry the statuses that matter."""
    return [c for c in components if not c.get("group") and not c.get("components")]


def component_health(components):
    leaves = leaf_components(components)
    degraded = [
        {"name": c.get("name", "Unnamed"), "status": c.get("status", "unknown")}
        for c in leaves
        if c.get("status") in NON_OPERATIONAL
    ]
    return {
        "total": len(leaves),
        "operational": len(leaves) - len(degraded),
        "degraded": degraded,
    }


# --- one service ------------------------------------------------------------

def build_service(slug, name, homepage, summary, incidents, now, window_days=WINDOW_DAYS):
    window_start = now - timedelta(days=window_days)
    in_window = [
        i for i in incidents
        if (parse_ts(i.get("created_at")) or now) >= window_start
    ]
    by_impact = {level: 0 for level in IMPACTS}
    for incident in in_window:
        impact = incident.get("impact") or "none"
        by_impact[impact if impact in by_impact else "none"] += 1

    status = summary.get("status") or {}
    recent = []
    for incident in sorted(in_window, key=lambda i: parse_ts(i.get("created_at")) or now, reverse=True)[:5]:
        recent.append({
            "name": incident.get("name", "Untitled"),
            "impact": incident.get("impact") or "none",
            "status": incident.get("status") or "unknown",
            "started": incident.get("created_at"),
            "resolved": incident.get("resolved_at"),
            "minutes": incident_minutes(incident, now),
            "url": incident.get("shortlink"),
        })

    return {
        "slug": slug,
        "name": name,
        "homepage": homepage,
        "indicator": status.get("indicator") or "unknown",
        "description": status.get("description") or "",
        "components": component_health(summary.get("components") or []),
        "window": {
            "days": window_days,
            "incidents": len(in_window),
            "minutes": minutes_covered(in_window, window_start, now, now),
            "by_impact": by_impact,
            "truncated": is_truncated(incidents, window_start),
        },
        "recent": recent,
        "read_at": now.isoformat().replace("+00:00", "Z"),
    }


def sort_key(service):
    return (-SEVERITY.get(service["indicator"], 0), -service["window"]["minutes"], service["name"].lower())


# --- history ----------------------------------------------------------------

def update_history(rows, today, minutes, incidents, keep_days=HISTORY_DAYS):
    """One row per day: today's run replaces an earlier run from the same day."""
    kept = [r for r in rows if r.get("date") != today]
    kept.append({"date": today, "minutes": minutes, "incidents": incidents})
    kept.sort(key=lambda r: r["date"])
    return kept[-keep_days:]


# --- fetch ------------------------------------------------------------------

def fetch_json(url, timeout=25, attempts=2):
    last = None
    for _ in range(attempts):
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "stillup/1.0 (+github.com/sandeep-136)"})
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as error:
            last = error
    raise RuntimeError(str(last))


def load_history(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def write_json(path, payload):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, separators=(",", ":"), sort_keys=False)
        handle.write("\n")


def run(root, now=None, fetcher=fetch_json):
    now = now or datetime.now(timezone.utc)
    today = now.date().isoformat()
    services, failed = [], []

    for slug, name, homepage in SERVICES:
        history_path = os.path.join(root, "data", "history", f"{slug}.json")
        try:
            summary = fetcher(f"{homepage}/api/v2/summary.json")
            incidents = fetcher(f"{homepage}/api/v2/incidents.json").get("incidents") or []
        except RuntimeError as error:
            failed.append({"slug": slug, "name": name, "error": str(error)[:200]})
            continue
        service = build_service(slug, name, homepage, summary, incidents, now)
        history = update_history(
            load_history(history_path), today,
            service["window"]["minutes"], service["window"]["incidents"],
        )
        write_json(history_path, history)
        service["history"] = history[-14:]
        services.append(service)

    services.sort(key=sort_key)
    payload = {
        "generated_at": now.isoformat().replace("+00:00", "Z"),
        "window_days": WINDOW_DAYS,
        "source": "statuspage.io v2 summary and incidents APIs, as published by each service",
        "services": services,
        "failed": failed,
        "totals": {
            "services": len(services),
            "operational": sum(1 for s in services if s["indicator"] == "none"),
            "with_incidents": sum(1 for s in services if s["window"]["incidents"] > 0),
            "minutes": sum(s["window"]["minutes"] for s in services),
        },
    }
    write_json(os.path.join(root, "api", "v1", "status.json"), payload)
    return payload


def main():
    root = os.path.dirname(os.path.abspath(__file__))
    payload = run(root)
    print(f"{len(payload['services'])} services, {len(payload['failed'])} failed")
    for service in payload["services"]:
        print(f"  {service['name']:<14} {service['indicator']:<10} {service['window']['incidents']:>2} incidents  {service['window']['minutes']:>5} min")
    return 0 if payload["services"] else 1


if __name__ == "__main__":
    sys.exit(main())
