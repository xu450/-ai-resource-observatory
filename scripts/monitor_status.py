"""Track completed source checks independently of policy additions."""
import argparse
from datetime import datetime, timedelta

from db import DATA, LOCAL, now, read, write

STATUS = DATA / "monitor-status.json"


def last_success():
    return read(STATUS).get("last_success_at") if STATUS.is_file() else None


def due(current, previous):
    if not previous:
        return True
    elapsed = datetime.fromisoformat(current) - datetime.fromisoformat(previous)
    return elapsed < timedelta() or elapsed >= timedelta(hours=5, minutes=30)


def effective(report):
    return (not report.get("probe") and report.get("status") in {"ok", "partial"}
            and any(row["status"] in {"ok", "partial"}
                    for row in report.get("sources", []) + report.get("history", [])))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["due", "record"])
    args = parser.parse_args()
    if args.action == "due":
        print(str(due(now(), last_success())).lower())
    else:
        report = read(LOCAL / "crawl-report.json")
        if effective(report):
            write(STATUS, {"last_success_at": report["started_at"],
                           "last_finished_at": report["finished_at"]})
