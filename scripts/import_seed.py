"""Read the embedded JSON as data. Keep all third-party working material local."""

import argparse
from collections import Counter, defaultdict
from datetime import date
import json
import re
from pathlib import Path
from urllib.parse import urlsplit

from db import DATA, IMPORTED, LOCAL, ROOT, digest, normalize_url, now, ordered_record, read, records, update_lock, write
from validate import validate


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


MEDIA = ("people.com.cn", "xinhuanet.com", "bjd.com.cn", "nfnews.com", "sxdaily.com.cn",
         "gxnews.com.cn", "huanbohainews.com.cn", "cinic.org.cn")
TOOLS = ("算力创新券", "智算券", "训力券", "推理券", "模型券", "词元券", "Token券",
         "数据券", "语料券", "算力服务券", "算力券", "场景券", "科技创新券", "创新券",
         "应用券", "词元调用补贴")


def source_type(link):
    if not link:
        return "来源待补充"
    parts = urlsplit(link)
    if any(parts.hostname == host or parts.hostname.endswith("." + host) for host in MEDIA):
        return "权威媒体报道"
    if parts.hostname.endswith(".gov.cn") and re.search(
        r"/(?:zcwj|zfwj|zfgui|xzgfxwj|szfwj|zcqtwj|bmwj|fdzdgknr)(?:/|_)", parts.path
    ) and not any(key in parts.path for key in ("zcjd", "jyta", "yabl")):
        return "官方原文"
    return "其他公开来源"


def typed_date(value):
    if re.fullmatch(r"20\d{2}-\d{2}-\d{2}", value):
        parsed = date.fromisoformat(value)
        if parsed.isoformat() <= now()[:10]:
            return value
    return None


def finance_kind(value):
    if not value or "未公开" in value:
        return None
    kinds = []
    if re.search(r"基金", value):
        kinds.append("产业基金")
    if re.search(r"已兑付|已兑现|实际发放|实际兑现", value):
        kinds.append("实际兑付")
    if re.search(r"每年|年度|/年", value):
        kinds.append("年度资金规模")
    if re.search(r"多年度|\d年共|\d{4}\s*[-—–至]\s*20\d{2}", value):
        kinds.append("多年度资金规模")
    if "预算" in value and not kinds:
        return "财政预算"
    return "／".join(kinds) or "其他财政支持或口径待核"


def imported_row(entry, stamp):
    raw = entry["raw"]
    key = entry["seed_id"]
    issue = raw["issue_date"].strip()
    title = raw["policy_name"].strip()
    link = normalize_url(raw["source_url"]) if raw["source_url"] else None
    location = raw["city"].strip()
    mechanism = raw["subsidy_type"].strip()
    tools = [tool for tool in TOOLS if tool in mechanism]
    if "科技创新券" in tools and "创新券" in tools:
        tools.remove("创新券")
    city = location if not location.startswith("省本级") else None
    area = raw["province"] if not city else city
    document = re.search(r"[\u4e00-\u9fffA-Za-z]+〔20\d{2}〕\s*\d+\s*号", title)
    context = {"seed-001": "汇编列出企业规模和算力自主可控程度对应的差异化档位，并提到一人公司社区运营主体。",
               "seed-002": "算力券与模型券额度可按汇编所列机制调剂。",
               "seed-004": "汇编列明算力采购资格条件及省、市、区级政策的衔接。",
               "seed-066": "汇编所列母基金与算力券属不同资金口径，另有个人词元与企业卡时安排。",
               "seed-092": "汇编列出具身智能等未来产业和中小微企业的分档支持，并单列服务平台改造补贴。"}.get(key)
    return ordered_record({
        "record_id": key.replace("seed", "legacy"), "policy_id": key.replace("seed", "legacy"),
        "title": title, "institution_type": "政府", "category": "cn-government",
        "country": "中国", "province": raw["province"], "city": city, "level": raw["level"],
        "document_type": "征求意见稿线索" if re.search(r"征求意见|送审稿", title) else "政策资料",
        "document_number": document[0].replace(" ", "") if document else None,
        "publication_date": typed_date(issue), "source_date_note": issue or None,
        "validity_note": raw["valid_until"].strip() or None,
        "instrument_type": tools or ["其他资源支持"], "support_method": mechanism or "资源成本支持",
        "subsidy_ratio": raw["ratio"].strip() or None, "subsidy_cap": raw["max_amount"].strip() or None,
        "budget": raw["budget"].strip() or None, "budget_type": finance_kind(raw["budget"]),
        "application_method": raw["apply_method"].strip() or None,
        "summary": f"汇编记载{area}通过{mechanism or '资源成本支持措施'}提供支持。" + (context or ""),
        "source_url": link, "source_type": source_type(link), "verification_status": IMPORTED,
        "first_seen_at": stamp, "seed_ids": [key],
    })


def publish_seed(path):
    with update_lock():
        audit = import_seed(path)
        old = read(DATA / "policies.json")
        rows = [ordered_record(row) for row in old]
        practices = [ordered_record(row) for row in read(DATA / "practices.json")]
        mapped = {seed: row for row in rows for seed in (row["seed_ids"] or [])}
        coverage = []
        added = 0
        for entry in audit["records"]:
            key = entry["seed_id"]
            raw = entry["raw"]
            if entry["type"] == "覆盖记录":
                coverage.append({"seed_id": key, "province": raw["province"],
                                 "city": raw["city"], "level": raw["level"]})
            elif key not in mapped:
                record = imported_row(entry, now()[:10])
                rows.append(record)
                mapped[key] = record
                added += 1
            elif key in {"seed-011", "seed-082", "seed-090"}:
                record = mapped[key]
                link = normalize_url(raw["source_url"])
                if link != normalize_url(record["source_url"]):
                    record["reference_urls"] = list(dict.fromkeys((record["reference_urls"] or []) + [link]))
        validate(official=rows + practices)
        if rows != old:
            write(LOCAL / "backups" / "policies-before-seed-import.json", old)
            write(DATA / "policies.json", rows)
        if practices != read(DATA / "practices.json"):
            write(DATA / "practices.json", practices)
        write(DATA / "coverage.json", coverage)
        validate()
        return added


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path, nargs="?", default=ROOT / "全国算力券补贴政策全景 · 95条 · 31省区市.html")
    parser.add_argument("--publish", action="store_true", help="将公开事实纳入可展示数据库")
    args = parser.parse_args()
    if args.publish:
        print("新增导入政策", publish_seed(args.path))
    result = import_seed(args.path)
    write(LOCAL / "seed-audit.json", result)
    print(json.dumps({k: v for k, v in result.items() if k not in {"records", "province_counts"}}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
