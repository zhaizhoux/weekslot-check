import contextlib
import io
import json
import tempfile
import unittest
from datetime import date, timedelta
from importlib.resources import files
from pathlib import Path

from weekslot_check import check_weekly
from weekslot_check.cli import main
from weekslot_check.schedule import DAYS, Series, _zone


def sample(name="local-weekly"):
    return json.loads(files("weekslot_check").joinpath(name + ".json").read_bytes())


def check(event, **options):
    defaults = dict(
        zone="America/New_York", on="mon", at="09:00", start="2026-10-26", through="2026-11-02"
    )
    return check_weekly(event, **(defaults | options))


def series(start, zone, days, clock):
    event = sample()
    event["start"] = {"dateTime": start + "T" + clock, "timeZone": zone}
    event["recurrence"]["range"]["startDate"] = start
    event["recurrence"]["pattern"]["daysOfWeek"] = days
    return event


class ProjectionTests(unittest.TestCase):
    def test_fixed_utc_request_moves_after_dst(self):
        r = check(sample("utc-weekly"))
        self.assertEqual((r["expected"], r["projected"], r["matched"]), (2, 2, 1))
        self.assertEqual(r["missing"], ["2026-11-02T09:00-05:00"])
        self.assertEqual(r["unexpected"], ["2026-11-02T08:00-05:00"])

    def test_windows_name_keeps_both_local_meetings(self):
        event = sample()
        event["recurrence"]["range"]["recurrenceTimeZone"] = "America/New_York"
        self.assertEqual(check(event)["status"], "pass")
        self.assertEqual(check(event, zone="Eastern Standard Time")["matched"], 2)

    def test_starting_after_series_began(self):
        self.assertEqual(check(sample(), start="2027-03-01", through="2027-03-31")["matched"], 5)

    def test_no_match_when_outside_series(self):
        r = check(sample(), start="2026-10-19", through="2026-10-19")
        self.assertEqual((r["status"], r["projected"], len(r["missing"])), ("mismatch", 0, 1))

    def test_date_line_requires_two_days_of_padding(self):
        event = series("2026-10-31", "Pacific/Kiritimati", ["saturday"], "00:15:00")
        r = check(
            event,
            zone="Pacific/Pago_Pago",
            on="thu",
            at="23:15",
            start="2026-10-29",
            through="2026-10-29",
        )
        self.assertEqual(r["status"], "pass")

    def test_quarter_hour_offset_crosses_weekday(self):
        event = series("2026-10-25", "UTC", ["sunday"], "23:30:00")
        r = check(event, zone="Asia/Kathmandu", on="mon", at="05:15")
        self.assertEqual(r["matched"], 2)

    def test_southern_half_hour_dst(self):
        event = series("2026-09-25", "UTC", ["friday"], "22:30:00")
        r = check(
            event,
            zone="Australia/Lord_Howe",
            on="sat",
            at="09:00",
            start="2026-09-26",
            through="2026-10-10",
        )
        self.assertEqual((r["matched"], r["projected"]), (2, 3))
        self.assertEqual(r["unexpected"], ["2026-10-10T09:30+11:00"])

    def test_multi_weekday_partial_first_week_and_numbered_end(self):
        event = series("2026-10-28", "America/New_York", ["monday", "thursday"], "09:00:00")
        event["recurrence"]["range"].update(type="numbered", numberOfOccurrences=2)
        r = check(event, on="mon,thu", start="2026-10-29", through="2026-11-05")
        self.assertEqual(r["matched"], 2)
        self.assertEqual(r["missing"], ["2026-11-05T09:00-05:00"])
        late = check(event, start="2030-01-07", through="2030-01-07")
        self.assertEqual(late["projected"], 0)

    def test_end_date_is_inclusive(self):
        event = sample()
        event["recurrence"]["range"].update(type="endDate", endDate="2026-11-02")
        r = check(event, through="2026-11-09")
        self.assertEqual((r["matched"], r["missing"]), (2, ["2026-11-09T09:00-05:00"]))

    def test_unrequested_day_is_reported(self):
        event = sample()
        event["recurrence"]["pattern"]["daysOfWeek"].append("thursday")
        r = check(event)
        self.assertEqual(r["missing"], [])
        self.assertEqual(r["unexpected"], ["2026-10-29T09:00-04:00"])
        self.assertEqual(r["status"], "mismatch")

    def test_interval_phase_depends_on_first_day_of_week(self):
        event = series("2026-10-28", "UTC", ["sunday"], "09:00:00")
        p = event["recurrence"]["pattern"]
        p["interval"] = 2
        r = check(event, zone="UTC", on="sun", start="2026-11-01", through="2026-11-08")
        self.assertEqual(r["missing"], ["2026-11-01T09:00+00:00"])
        p["firstDayOfWeek"] = "monday"
        r = check(event, zone="UTC", on="sun", start="2026-11-01", through="2026-11-08")
        self.assertEqual(r["missing"], ["2026-11-08T09:00+00:00"])

    def test_fast_forward_matches_week_by_week_reference(self):
        anchor = date(2026, 1, 1)
        first, last = anchor + timedelta(days=30), anchor + timedelta(days=120)
        for week_start in (0, 2, 6):
            for interval in (1, 2, 3):
                for count in (3, 11, 25):
                    event = series(
                        anchor.isoformat(), "UTC", ["monday", "thursday", "sunday"], "12:00"
                    )
                    event["recurrence"]["pattern"].update(
                        interval=interval, firstDayOfWeek=DAYS[week_start]
                    )
                    event["recurrence"]["range"].update(type="numbered", numberOfOccurrences=count)
                    dates = []
                    week = anchor - timedelta(days=(anchor.weekday() - week_start) % 7)
                    while week <= last and len(dates) < count:
                        for n in range(7):
                            day = week + timedelta(days=n)
                            if day >= anchor and day.weekday() in (0, 3, 6):
                                dates.append(day)
                        week += timedelta(weeks=interval)
                    expected = {d for d in dates[:count] if first <= d <= last}
                    actual = Series.read(event).project(first, last, _zone("UTC"))
                    self.assertEqual({v.date() for v in actual}, expected)


class InputTests(unittest.TestCase):
    def test_nonexistent_and_ambiguous_requested_time(self):
        for day, clock, term in (
            ("2026-03-08", "02:30", "nonexistent"),
            ("2026-11-01", "01:30", "ambiguous"),
        ):
            with self.subTest(day=day), self.assertRaisesRegex(ValueError, term):
                check(sample(), start=day, through=day, on="sun", at=clock)

    def test_nonexistent_projected_time(self):
        event = series("2026-03-01", "Eastern Standard Time", ["sunday"], "02:30")
        with self.assertRaisesRegex(ValueError, "nonexistent"):
            check(event, start="2026-03-08", through="2026-03-08", zone="UTC", on="sun", at="07:30")

    def test_ambiguous_neighbour_outside_window_does_not_block(self):
        event = series("2026-10-25", "America/New_York", ["sunday", "monday"], "01:30")
        r = check(event, start="2026-11-02", through="2026-11-02", zone="UTC", on="mon", at="06:30")
        self.assertEqual(r["status"], "pass")

    def test_seven_zero_fractional_digits(self):
        event = sample()
        event["start"]["dateTime"] += ".0000000"
        self.assertEqual(check(event)["status"], "pass")

    def test_reject_unhandled_series_and_invalid_fields(self):
        cases = [
            (["type"], "exception"),
            (["isAllDay"], True),
            (["isCancelled"], True),
            (["exceptionOccurrences"], ["moved"]),
            (["start", "timeZone"], "Not/A_TimeZone"),
            (["start", "dateTime"], "2026-10-26T09:00:00Z"),
            (["recurrence", "range", "startDate"], "2026-10-25"),
            (["recurrence", "range", "recurrenceTimeZone"], "UTC"),
            (["recurrence", "pattern", "type"], "monthly"),
            (["recurrence", "pattern", "interval"], True),
            (["recurrence", "pattern", "interval"], 0),
            (["recurrence", "pattern", "daysOfWeek"], []),
            (["recurrence", "pattern", "daysOfWeek"], ["monday", "monday"]),
            (["recurrence", "pattern", "firstDayOfWeek"], "mon"),
            (["recurrence", "range", "type"], "numbered"),
            (["recurrence", "range", "type"], "endDate"),
        ]
        for path, value in cases:
            event = sample()
            node = event
            for field in path[:-1]:
                node = node[field]
            node[path[-1]] = value
            with self.subTest(field=path, value=value), self.assertRaises(ValueError):
                check(event)

    def test_invalid_window_and_empty_expectation(self):
        for options in (
            {"through": "2028-01-01"},
            {"through": "2026-01-01"},
            {"start": "2026-10-28", "through": "2026-10-28"},
            {"on": "funday"},
            {"at": "25:00"},
        ):
            with self.subTest(options=options), self.assertRaises(ValueError):
                check(sample(), **options)

    def test_cli_input_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.json"
            for data in ("{", '{"start":1,"start":2}', "x" * 1_048_577):
                path.write_text(data, encoding="utf-8")
                with contextlib.redirect_stderr(io.StringIO()) as err:
                    self.assertEqual(
                        main(
                            [
                                "check",
                                str(path),
                                "--zone",
                                "UTC",
                                "--on",
                                "mon",
                                "--at",
                                "09:00",
                                "--from",
                                "2026-10-26",
                                "--through",
                                "2026-11-02",
                            ]
                        ),
                        2,
                    )
                    self.assertTrue(err.getvalue())

    def test_cli_json_and_demo(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(main(["demo", "--json"]), 0)
            body = json.loads(out.getvalue())
            self.assertEqual(body["utc-weekly"]["status"], "mismatch")
            self.assertEqual(body["local-weekly"]["status"], "pass")
