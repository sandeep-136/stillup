"""Tests for Stillup's reductions. No network: every test builds its own payloads."""

import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

import pipeline

NOW = datetime(2026, 12, 23, 10, 0, tzinfo=timezone.utc)


def iso(days=0, hours=0, minutes=0):
    return (NOW - timedelta(days=days, hours=hours, minutes=minutes)).isoformat().replace("+00:00", "Z")


def incident(start_minutes_ago, length_minutes=None, impact="major", name="Incident", status="resolved"):
    created = NOW - timedelta(minutes=start_minutes_ago)
    resolved = None if length_minutes is None else created + timedelta(minutes=length_minutes)
    return {
        "name": name,
        "impact": impact,
        "status": status,
        "created_at": created.isoformat().replace("+00:00", "Z"),
        "resolved_at": resolved.isoformat().replace("+00:00", "Z") if resolved else None,
        "shortlink": "https://stspg.io/example",
    }


def summary(indicator="none", components=None):
    return {
        "status": {"indicator": indicator, "description": "All Systems Operational"},
        "components": components if components is not None else [],
    }


def component(name, status="operational", group=False):
    return {"name": name, "status": status, "group": group}


class TimestampTests(unittest.TestCase):
    def test_parses_zulu(self):
        stamp = pipeline.parse_ts("2026-12-22T16:30:56.522Z")
        self.assertEqual(stamp.tzinfo, timezone.utc)
        self.assertEqual(stamp.hour, 16)

    def test_parses_offset_and_naive(self):
        self.assertEqual(pipeline.parse_ts("2026-12-22T16:30:56+00:00"), pipeline.parse_ts("2026-12-22T16:30:56Z"))
        self.assertEqual(pipeline.parse_ts("2026-12-22T16:30:56").tzinfo, timezone.utc)

    def test_missing_value_is_none(self):
        self.assertIsNone(pipeline.parse_ts(None))
        self.assertIsNone(pipeline.parse_ts(""))


class IntervalTests(unittest.TestCase):
    def test_merges_overlaps_and_touching(self):
        base = NOW
        intervals = [
            (base, base + timedelta(minutes=10)),
            (base + timedelta(minutes=5), base + timedelta(minutes=20)),
            (base + timedelta(minutes=20), base + timedelta(minutes=30)),
        ]
        merged = pipeline.merge_intervals(intervals)
        self.assertEqual(merged, [(base, base + timedelta(minutes=30))])

    def test_keeps_disjoint(self):
        base = NOW
        intervals = [(base, base + timedelta(minutes=5)), (base + timedelta(minutes=10), base + timedelta(minutes=12))]
        self.assertEqual(len(pipeline.merge_intervals(intervals)), 2)

    def test_drops_empty(self):
        self.assertEqual(pipeline.merge_intervals([(NOW, NOW)]), [])


class WindowTests(unittest.TestCase):
    def test_overlapping_incidents_count_once(self):
        incidents = [incident(60, 30), incident(50, 30)]
        minutes = pipeline.minutes_covered(incidents, NOW - timedelta(days=30), NOW, NOW)
        self.assertEqual(minutes, 40)  # 60..30 and 50..20 minutes ago overlap: 60..20 is 40 minutes

    def test_unresolved_incident_runs_to_now(self):
        incidents = [incident(45, None, status="investigating")]
        self.assertEqual(pipeline.minutes_covered(incidents, NOW - timedelta(days=30), NOW, NOW), 45)

    def test_clips_at_window_start(self):
        incidents = [incident(30 * 24 * 60 + 60, 120)]  # started an hour before the window
        minutes = pipeline.minutes_covered(incidents, NOW - timedelta(days=30), NOW, NOW)
        self.assertEqual(minutes, 60)

    def test_clips_at_window_end(self):
        window_end = NOW - timedelta(minutes=30)
        incidents = [incident(60, 120)]  # runs from 60 minutes ago to 60 minutes from now
        minutes = pipeline.minutes_covered(incidents, NOW - timedelta(days=30), window_end, NOW)
        self.assertEqual(minutes, 30)

    def test_incident_entirely_outside_window_is_zero(self):
        incidents = [incident(40 * 24 * 60, 30)]
        self.assertEqual(pipeline.minutes_covered(incidents, NOW - timedelta(days=30), NOW, NOW), 0)

    def test_incident_minutes_single(self):
        self.assertEqual(pipeline.incident_minutes(incident(120, 45), NOW), 45)


class TruncationTests(unittest.TestCase):
    def test_flags_when_cap_reaches_inside_window(self):
        incidents = [incident(i * 10, 5) for i in range(50)]
        self.assertTrue(pipeline.is_truncated(incidents, NOW - timedelta(days=30)))

    def test_no_flag_when_fewer_than_cap(self):
        incidents = [incident(i * 10, 5) for i in range(49)]
        self.assertFalse(pipeline.is_truncated(incidents, NOW - timedelta(days=30)))

    def test_no_flag_when_cap_is_older_than_window(self):
        incidents = [incident(40 * 24 * 60 + i, 5) for i in range(50)]
        self.assertFalse(pipeline.is_truncated(incidents, NOW - timedelta(days=30)))


class ComponentTests(unittest.TestCase):
    def test_groups_are_dropped(self):
        components = [component("API", group=True), component("API - read")]
        self.assertEqual(len(pipeline.leaf_components(components)), 1)

    def test_degraded_lists_non_operational(self):
        components = [
            component("API"), component("Dashboard", "partial_outage"),
            component("Search", "under_maintenance"), component("Group", "operational", group=True),
        ]
        health = pipeline.component_health(components)
        self.assertEqual(health["total"], 3)
        self.assertEqual(health["operational"], 1)
        self.assertEqual([d["name"] for d in health["degraded"]], ["Dashboard", "Search"])


class BuildServiceTests(unittest.TestCase):
    def test_shape_and_impact_counts(self):
        incidents = [incident(60, 30, impact="critical"), incident(200, 10, impact="minor"), incident(300, 5, impact="weird")]
        service = pipeline.build_service("github", "GitHub", "https://x", summary("minor"), incidents, NOW)
        self.assertEqual(service["slug"], "github")
        self.assertEqual(service["indicator"], "minor")
        self.assertEqual(service["window"]["incidents"], 3)
        self.assertEqual(service["window"]["by_impact"], {"critical": 1, "major": 0, "minor": 1, "none": 1})
        self.assertEqual(service["recent"][0]["impact"], "critical")
        self.assertEqual(len(service["recent"]), 3)

    def test_old_incidents_excluded(self):
        incidents = [incident(60, 30), incident(45 * 24 * 60, 30)]
        service = pipeline.build_service("x", "X", "https://x", summary(), incidents, NOW)
        self.assertEqual(service["window"]["incidents"], 1)

    def test_recent_is_capped_and_newest_first(self):
        incidents = [incident(i * 60, 5, name=f"i{i}") for i in range(1, 9)]
        service = pipeline.build_service("x", "X", "https://x", summary(), incidents, NOW)
        self.assertEqual([r["name"] for r in service["recent"]], ["i1", "i2", "i3", "i4", "i5"])


class HistoryTests(unittest.TestCase):
    def test_same_day_replaces_and_orders(self):
        rows = [{"date": "2026-12-21", "minutes": 10, "incidents": 1}]
        rows = pipeline.update_history(rows, "2026-12-22", 5, 1)
        rows = pipeline.update_history(rows, "2026-12-22", 7, 2)
        self.assertEqual([r["date"] for r in rows], ["2026-12-21", "2026-12-22"])
        self.assertEqual(rows[-1]["minutes"], 7)

    def test_trims_to_keep_days(self):
        rows = [{"date": f"2026-01-{day:02d}", "minutes": day, "incidents": 1} for day in range(1, 11)]
        rows = pipeline.update_history(rows, "2026-02-01", 1, 1, keep_days=5)
        self.assertEqual(len(rows), 5)
        self.assertEqual(rows[-1]["date"], "2026-02-01")


class RunTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.root, "api", "v1"), exist_ok=True)
        os.makedirs(os.path.join(self.root, "data", "history"), exist_ok=True)
        self.calls = []

    def fetcher(self, payloads, failing=()):
        def call(url):
            self.calls.append(url)
            for slug in failing:
                if f"//{slug}" in url or slug in url:
                    raise RuntimeError("boom")
            return payloads["incidents"] if url.endswith("incidents.json") else payloads["summary"]
        return call

    def test_writes_status_json_and_history(self):
        payloads = {"summary": summary(), "incidents": {"incidents": [incident(60, 30)]}}
        payload = pipeline.run(self.root, now=NOW, fetcher=self.fetcher(payloads))
        path = os.path.join(self.root, "api", "v1", "status.json")
        self.assertTrue(os.path.exists(path))
        with open(path, encoding="utf-8") as handle:
            written = json.load(handle)
        self.assertEqual(len(written["services"]), len(pipeline.SERVICES))
        self.assertEqual(written["totals"]["with_incidents"], len(pipeline.SERVICES))
        history = json.load(open(os.path.join(self.root, "data", "history", "github.json"), encoding="utf-8"))
        self.assertEqual(history[-1]["date"], "2026-12-23")
        self.assertEqual(history[-1]["minutes"], 30)

    def test_failed_service_is_listed_not_faked(self):
        payloads = {"summary": summary(), "incidents": {"incidents": []}}
        payload = pipeline.run(self.root, now=NOW, fetcher=self.fetcher(payloads, failing=("githubstatus",)))
        self.assertEqual([f["slug"] for f in payload["failed"]], ["github"])
        self.assertNotIn("github", [s["slug"] for s in payload["services"]])
        self.assertEqual(payload["totals"]["services"], len(pipeline.SERVICES) - 1)

    def test_sort_puts_the_worst_indicator_first(self):
        payloads = {"summary": summary(), "incidents": {"incidents": []}}
        payload = pipeline.run(self.root, now=NOW, fetcher=self.fetcher(payloads))
        self.assertEqual(payload["services"][0]["indicator"], "none")
        service = pipeline.build_service("a", "A", "https://a", summary("critical"), [], NOW)
        service2 = pipeline.build_service("b", "B", "https://b", summary("none"), [], NOW)
        self.assertEqual(sorted([service, service2], key=pipeline.sort_key)[0]["indicator"], "critical")


if __name__ == "__main__":
    unittest.main()
