# Stillup

Ten developer services, read from their own public status pages once a day: the current status, the incidents each one logged in the last 30 days, and the time those incidents covered. Live at **https://sandeep-136.github.io/stillup/**

## How it works

A GitHub Action runs once a day, reads each service's statuspage.io v2 API (`summary.json` and `incidents.json`), reduces what came back, and commits the result. The page is static: it reads `api/v1/status.json` and needs no server.

- `pipeline.py` fetches and reduces, `data/history/<service>.json` keeps one row per day (that is the only stored state, and it is what the sparklines draw), `api/v1/status.json` is the published snapshot.
- The page has three screens: the list, a page per service, and the method page that says what each number does and does not mean.

## The numbers, and what they are not

These status pages do not publish an uptime percentage, so this project does not invent one.

- **Time covered** is the time inside the last 30 days covered by at least one incident the service logged. Overlapping incidents are merged first, so two incidents running at once count once, and an unresolved incident runs to the time of the read.
- **Incidents** is the count of incident records created inside the window.
- **Components up** counts leaf components only, so group headings are not counted twice.
- **The 50-incident cap**: the API returns at most 50 incidents. When a service logged more than that inside the window, the page says the figure is a floor rather than a total.
- **Impact** is the service's own label (critical, major, minor, none), not a measure of how many people were affected.
- Everything here is **self-reported**. A service that never opens an incident looks perfect; a regional partial outage or a slow API with no incident opened does not appear at all.

## Tests

```
python3 -m unittest -q test_pipeline.py
```

25 tests, no network: the timestamp parsing, the interval merge, the window clipping, the unresolved-incident rule, the overlap rule, the truncation check, the component reduction, the per-service payload, the sort order, the daily history replacement and trimming, and a full run against a faked fetcher including one failing service.

## Run it

```
python3 pipeline.py          # reads the live APIs and rewrites api/v1/ and data/history/
python3 -m http.server 8000  # then open http://localhost:8000/
```

Python 3 standard library only, no dependencies.

A project by Sandeep Sagar
