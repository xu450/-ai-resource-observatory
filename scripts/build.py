"""Build the self-contained Pages artifact from the reviewed database."""

import argparse
import csv
from collections import defaultdict
from pathlib import Path
import shutil
import tempfile

from openpyxl import Workbook

from db import CATEGORIES, DATA, LOCAL, ROOT, fields, normalize_url, now, read, records, safe_csv_cell, write
from validate import validate
from triage import preview


def package(output, report_path, run_url, previous_site=None, snapshot=None):
    folder = snapshot or DATA
    monitoring = read(folder / "pending.json")
    rows = (read(folder / "policies.json") + read(folder / "practices.json")) if snapshot else records()
    if snapshot:
        validate(official=rows, pending=monitoring)
    else:
        validate()
    routing = preview(monitoring, rows)
    if output.exists() and (not output.is_dir() or not (output / ".observatory-build").is_file()):
        raise ValueError("输出目录已存在且不是本项目生成的构建产物")
    dictionary = fields()
    columns = [field["field"] for field in dictionary]
    pending = list(monitoring["candidates"].values())
    coverage_path = DATA / "coverage.json"
    coverage = read(coverage_path) if coverage_path.exists() else []
    formal_by_url = defaultdict(list)
    for row in rows:
        for link in [row["source_url"], *(row["reference_urls"] or [])]:
            if link:
                formal_by_url[normalize_url(link)].append(row["record_id"])
    for item in pending:
        item["related_record_ids"] = sorted(set(item["related_record_ids"] + formal_by_url[item["source_url"]]))
    report = read(report_path) if report_path and report_path.is_file() else None
    if previous_site and previous_site.is_file():
        try:
            previous = read(previous_site)
            previous_report = previous.get("report") or {}
        except (ValueError, OSError, AttributeError):
            previous_report = {}
        if report is None and previous_report:
            report = previous_report
            run_url = previous.get("run_url") or run_url
        elif report["status"] in {"all_failed", "validation_failed"}:
            report["last_success_at"] = (previous_report.get("finished_at")
                                         if previous_report.get("status") in {"ok", "partial"}
                                         else previous_report.get("last_success_at"))
    sources = read(ROOT / "sources" / "sources.json") + list(monitoring.get("source_candidates", {}).values())
    last_update = max([row["last_checked_at"] or row["first_seen_at"] for row in rows] +
                      [version["observed_at"] for item in pending for version in item["versions"]], default=None)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent, prefix=".observatory-") as tmp:
        stage = Path(tmp) / "site"
        shutil.copytree(ROOT / "site", stage)
        (stage / ".nojekyll").touch()
        (stage / ".observatory-build").touch()
        downloads = stage / "downloads"
        downloads.mkdir()
        write(stage / "observatory.json", {
            "triage": {"monitored": routing["monitored"], "counts": routing["counts"]},
            "records": rows, "pending": pending, "dictionary": dictionary, "categories": CATEGORIES,
            "sources": sources, "coverage": coverage, "report": report,
            "search_hits": list(monitoring.get("search_hits", {}).values()), "run_url": run_url, "built_at": now(),
            "last_database_update": last_update,
        })
        status_path = folder / "monitor-status.json"
        monitor = read(status_path) if status_path.is_file() else {}
        write(stage / "status.json", {
            "last_database_update": last_update,
            "last_successful_check": monitor.get("last_finished_at"),
        })
        write(downloads / "records.json", rows)
        write(downloads / "coverage.json", coverage)
        write(downloads / "monitoring.json", {
            "routing": routing["decisions"],
            "observations": pending, "search_hits": list(monitoring.get("search_hits", {}).values()),
            "source_candidates": list(monitoring.get("source_candidates", {}).values()),
        })
        shutil.copyfile(DATA / "dictionary.csv", downloads / "dictionary.csv")
        with (downloads / "records.csv").open("w", encoding="utf-8-sig", newline="") as output_csv:
            writer = csv.writer(output_csv)
            writer.writerow(columns)
            writer.writerows([safe_csv_cell(row[key]) for key in columns] for row in rows)
        book = Workbook()
        sheet = book.active
        sheet.title = "政策与实践"
        sheet.append(columns)
        for row in rows:
            sheet.append([safe_csv_cell(row[key]) for key in columns])
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
        dictionary_sheet = book.create_sheet("数据字典")
        dictionary_sheet.append(list(dictionary[0]))
        for field in dictionary:
            dictionary_sheet.append(list(field.values()))
        book.save(downloads / "records.xlsx")
        if output.exists():
            previous = Path(tmp) / "previous"
            output.rename(previous)
            try:
                stage.rename(output)
            except OSError:
                previous.rename(output)
                raise
        else:
            stage.rename(output)
    print(f"构建通过：{len(rows)} 条正式记录，{len(pending)} 个监测条目，产物 {output}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "dist")
    parser.add_argument("--report", type=Path, default=LOCAL / "crawl-report.json")
    parser.add_argument("--run-url")
    parser.add_argument("--previous-site", type=Path)
    parser.add_argument("--snapshot", type=Path, help="只读预览目录，需包含正式库和监测数据")
    args = parser.parse_args()
    package(args.output.resolve(), None if args.snapshot else args.report, args.run_url, args.previous_site, args.snapshot)
