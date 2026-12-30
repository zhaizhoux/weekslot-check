"""Check a weekly Graph meeting against an independent local schedule."""

import argparse
import json
import sys
from importlib.resources import files
from pathlib import Path

from .schedule import check_weekly


def _load(stream):
    data = stream.read(1_048_577)
    if len(data) > 1_048_576:
        raise ValueError("event JSON exceeds 1 MiB")

    def unique_keys(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError("duplicate JSON property")
        return obj

    return json.loads(data, object_pairs_hook=unique_keys)


def _show(report, as_json):
    if as_json:
        print(json.dumps(report))
        return
    print(f"{report['matched']}/{report['expected']} expected starts matched in {report['zone']}")
    for key in ("missing", "unexpected"):
        for value in report[key][:3]:
            print(f"  {key:10} {value}")
        if len(report[key]) > 3:
            print(f"  {len(report[key]) - 3} more {key} (see --json)")


def main(argv=None):
    parser = argparse.ArgumentParser(prog="weekslot-check", description=__doc__)
    cmds = parser.add_subparsers(dest="command", required=True)
    cmd = cmds.add_parser("check", help="check a prospective Graph create-event JSON body")
    cmd.add_argument("event", help="JSON path, or - for stdin")
    cmd.add_argument("--zone", required=True, help="intended local time zone")
    cmd.add_argument("--on", required=True, help="weekly weekdays, e.g. mon,thu")
    cmd.add_argument("--at", required=True, help="local time as HH:MM")
    cmd.add_argument("--from", required=True, dest="start", help="first local date (inclusive)")
    cmd.add_argument("--through", required=True, help="last local date (inclusive)")
    cmd.add_argument("--json", action="store_true")
    demo = cmds.add_parser("demo", help="compare fixed UTC and local-zone requests across DST")
    demo.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.command == "demo":
            reports = {}
            for name in ("utc-weekly", "local-weekly"):
                with files("weekslot_check").joinpath(name + ".json").open("rb") as data:
                    reports[name] = check_weekly(
                        _load(data),
                        zone="America/New_York",
                        on="mon",
                        at="09:00",
                        start="2026-10-26",
                        through="2026-11-02",
                    )
            if args.json:
                print(json.dumps(reports))
            else:
                for name, report in reports.items():
                    print(name)
                    _show(report, False)
            return 0
        if args.event == "-":
            event = _load(sys.stdin.buffer)
        else:
            with Path(args.event).open("rb") as data:
                event = _load(data)
        report = check_weekly(
            event, zone=args.zone, on=args.on, at=args.at, start=args.start, through=args.through
        )
    except (ValueError, OSError, OverflowError, RecursionError) as error:
        print(f"weekslot-check: {error}", file=sys.stderr)
        return 2
    _show(report, args.json)
    return int(report["status"] != "pass")
