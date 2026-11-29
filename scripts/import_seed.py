"""Read the embedded JSON as data. Keep all third-party working material local."""

import argparse
from collections import Counter, defaultdict
import json
import re
from pathlib import Path
from urllib.parse import urlsplit

from db import LOCAL, ROOT, digest, normalize_url, records, write


def import_seed(path):
    raw = path.read_text(encoding="utf-8")
    start = re.search(r"\bconst\s+DATA\s*=\s*(?=\[)", raw)
    if not start:
        raise ValueError("找不到内嵌 DATA 数组")
    rows, _ = json.JSONDecoder().raw_decode(raw, start.end())
    if len(rows) != 95:
        raise ValueError(f"原始资料应有 95 行，实际为 {len(rows)}")
    provinces = defaultdict(lambda: Counter({"total": 0, "found": 0, "coverage_only": 0}))
    url_groups = defaultdict(list)
    titles = defaultdict(list)
    mapping = defaultdict(list)
    for record in records():
        for key in record["seed_ids"] or []:
            mapping[key].append(record["record_id"])

    classified = []
    for index, row in enumerate(rows, 1):
        seed_id = f"seed-{index:03}"
        link = row["source_url"]
        host = urlsplit(link).hostname or ""
        source = "无链接"
        if link:
            source = "政府域名线索" if host.endswith(".gov.cn") else "其他域名线索"
            url_groups[normalize_url(link)].append(seed_id)
        found = row["found"] is True
        coverage = provinces[row["province"]]
        coverage["total"] += 1
        coverage["found" if found else "coverage_only"] += 1
        if found:
            titles[re.sub(r"[^\w]", "", row["policy_name"])].append(seed_id)
        classified.append({
            "seed_id": seed_id,
            "type": "政策线索" if found else "覆盖记录",
            "source_screen": source,
            "mapped_records": mapping[seed_id],
            "raw": row,
        })

    candidates = [entry for entry in classified if entry["type"] == "政策线索"]
    return {
        "source_sha256": digest(raw),
        "count": len(rows),
        "policy_leads": len(candidates),
        "coverage_only": len(rows) - len(candidates),
        "province_counts": dict(sorted(provinces.items())),
        "all_levels": dict(Counter(row["level"] for row in rows)),
        "lead_levels": dict(Counter(entry["raw"]["level"] for entry in candidates)),
        "lead_source_screen": dict(Counter(entry["source_screen"] for entry in candidates)),
        "lead_fields_present": {key: sum(bool(entry["raw"][key].strip()) for entry in candidates)
                                for key in ("valid_until", "ratio", "max_amount", "budget")},
        "application_mentions_no_request": sum("免申即享" in entry["raw"]["apply_method"] for entry in candidates),
        "mapped_seed_count": sum(bool(entry["mapped_records"]) for entry in candidates),
        "shared_source_groups": [group for group in url_groups.values() if len(group) > 1],
        "exact_title_groups": [group for group in titles.values() if len(group) > 1],
        "budget_audit": "原版89亿元缺少逐项计算表；资金字段混有基金、计划额度、预算与兑付，且多个条目可指向同一政策。当前不发布跨地区合计。",
        "records": classified,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path, nargs="?", default=ROOT / "全国算力券补贴政策全景 · 95条 · 31省区市.html")
    args = parser.parse_args()
    result = import_seed(args.path)
    write(LOCAL / "seed-audit.json", result)
    print(json.dumps({k: v for k, v in result.items() if k not in {"records", "province_counts"}}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
