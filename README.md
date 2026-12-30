# Weekslot Check

Check whether a scheduling agent's Microsoft Graph request keeps a weekly meeting at the requested local time. Run it on the outgoing event JSON before sending invitations.

A request for **Mondays at 09:00 in New York** can look right on October 26 and put the same meeting at 08:00 on November 2. The first start alone cannot catch the mistake. Weekslot Check compares all projected starts with an independently supplied schedule and prints the dates that disagree.

## Try it

Requires Python 3.11 or later. Runs offline.

```sh
python -m pip install https://github.com/zhaizhoux/weekslot-check/releases/download/v0.1.0/weekslot_check-0.1.0-py3-none-any.whl
weekslot-check demo
```

The demo checks two complete request bodies across the November 2026 US clock change.

```text
utc-weekly
1/2 expected starts matched in America/New_York
  missing    2026-11-02T09:00-05:00
  unexpected 2026-11-02T08:00-05:00
local-weekly
2/2 expected starts matched in America/New_York
```

The [UTC request](weekslot_check/utc-weekly.json) and [New York request](weekslot_check/local-weekly.json) describe the same first instant. The second uses the named Eastern time zone for the series.

## Check an agent request

Save the JSON body your integration would post to Graph as `meeting.json`. Take the weekday, time and zone from the user's scheduling request.

```sh
weekslot-check check meeting.json --zone America/New_York --on mon --at 09:00 --from 2026-10-26 --through 2026-11-02
```

Use `-` for a JSON body on stdin and `--json` for the full report. Multiple weekdays use a comma-separated list such as `mon,thu`. Both dates are inclusive in the requested zone. Choose a window that contains the dates you care about, including any clock change. Each selected weekday inside the window is expected exactly once.

| Exit | Meaning |
| --- | --- |
| 0 | All expected starts matched and there were no extra starts. The demo also exits 0 after showing both examples. |
| 1 | At least one start was missing or unexpected. The report gives the local timestamps and UTC offsets. |
| 2 | The input was invalid, unsupported or ambiguous, or the window contained no requested weekday. |

## Use it in a test

```python
import json
from pathlib import Path
from weekslot_check import check_weekly

event = json.loads(Path("meeting.json").read_text(encoding="utf-8"))
report = check_weekly(
    event,
    zone="America/New_York",
    on="mon",
    at="09:00",
    start="2026-10-26",
    through="2026-11-02",
)
assert report["status"] == "pass", report
```

## How the check works

The request side expands the Graph weekly pattern in its start time zone. It respects the interval, first day of the week, selected weekdays and `noEnd`, `endDate` or `numbered` range. The expectation side builds the requested local slots independently. Comparing instants catches both clock drift and weekday shifts across midnight. The report contains timing metadata and excludes subjects, attendees and message bodies. [Graph weekly patterns](https://learn.microsoft.com/en-us/graph/api/resources/recurrencepattern) · [Graph ranges](https://learn.microsoft.com/en-us/graph/api/resources/recurrencerange)

Version 0.1 checks **scheduled start times** at whole-minute precision in windows of up to 366 days. Use a timed weekly create-event body with an offset-free `start.dateTime`, a named `start.timeZone` and an explicit `firstDayOfWeek`. IANA zone names and CLDR's default Windows-to-IANA mappings are supported. A distinct recurrence zone, an edited instance, or a local start that falls in a skipped or repeated hour needs separate handling. Use a specific IANA zone if the Windows territory default is unsuitable.

The projection uses local time-zone rules. Exchange acceptance, server-side exceptions, duration and attendee availability require separate checks.

## Development

```sh
python -m pip install -e . ruff build
python -m unittest discover -s tests -v
ruff check .
ruff format --check .
python -m build
```
