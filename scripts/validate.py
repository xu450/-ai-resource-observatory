"""Apply schema, provenance and cross-record checks before any publication."""

from datetime import date, datetime
import math
import re
from urllib.parse import urlsplit

from db import CATEGORIES, DATA, HISTORICAL, IMPORTED, ROOT, SOURCE_TYPES, VERIFIED, digest, fields, normalize_url, now, read, records

REQUIRED = (
    "record_id", "policy_id", "title", "institution_type",
    "category", "country", "level", "document_type", "instrument_type",
    "support_method", "summary", "source_type", "verification_status", "first_seen_at",
)
IDENTIFIER = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
SHA256 = re.compile(r"[a-f0-9]{64}")


def ensure(condition, message):
    if not condition:
        raise ValueError(message)


def validate(official=None, pending=None):
    if official is None:
        policies, practices = (read(DATA / name) for name in ("policies.json", "practices.json"))
        ensure(all(row["category"].endswith("-government") for row in policies), "政府文件含非政府专题记录")
        ensure(all(row["category"].endswith("-university") for row in practices), "高校文件含非高校专题记录")
        official = records()
    if pending is None:
        pending = read(DATA / "pending.json")
    config = read(ROOT / "sources" / "sources.json")
    field_types = {field["field"]: field["type"] for field in fields()}
    ids, source_urls, seeds = {}, set(), set()
    today = now()[:10]
    for row in official:
        key = row.get("record_id")
        ensure(row.keys() == field_types.keys(), f"{key} 字段与数据字典不一致")
        ensure(all(row[name] for name in REQUIRED), f"{key} 缺少必填事实或来源")
        for name, typ in field_types.items():
            value = row[name]
            if value is None:
                continue
            if typ == "array":
                ensure(isinstance(value, list) and value, f"{key} {name} 应为非空数组")
                if name not in {"support_details", "quota_details"}:
                    ensure(all(isinstance(item, str) and item.strip() for item in value), f"{key} 数组成员无效")
            elif typ == "number":
                ensure(type(value) in {int, float} and math.isfinite(value) and value >= 0,
                       f"{key} {name} 数值无效")
            else:
                ensure(isinstance(value, str) and value.strip(), f"{key} {name} 应为非空文本")
                if typ == "date":
                    ensure(date.fromisoformat(value).isoformat() == value, f"{key} 日期格式错误")
        ensure(IDENTIFIER.fullmatch(key) and key not in ids and IDENTIFIER.fullmatch(row["policy_id"]),
               f"{key} 重复或标识格式错误")
        ids[key] = row
        ensure(row["category"] in CATEGORIES, f"{key} 专题无效")
        imported = row["verification_status"] == IMPORTED
        ensure(row["source_type"] in SOURCE_TYPES, f"{key} 来源分类无效")
        if imported:
            ensure(row["seed_ids"] and not row["last_checked_at"],
                   f"{key} 汇编导入需有追溯编号并保留空核验日期")
            ensure(bool(row["source_url"]) == (row["source_type"] != "来源待补充"), f"{key} 来源链接与类型不一致")
        else:
            additional = ("institution", "evidence_excerpt", "source_url", "last_checked_at")
            ensure(all(row[name] for name in additional) and (row["source_type"] in {"官方原文", "全文转发", "机构公告"} and row["verification_status"] in {VERIFIED, HISTORICAL, "自动提取"}
                        or row["source_type"] == "权威媒体报道" and row["verification_status"] == "权威媒体核验"), f"{key} 缺少来源、证据或核验状态")
        if row["source_url"]:
            url = normalize_url(row["source_url"])
            # A compilation can cite one article for several distinct jurisdictions.
            identity = (url, row["province"], row["city"], row["title"]) if imported else url
            ensure(identity not in source_urls, f"{key} 重复收录同一资料")
            source_urls.add(identity)
        for link in row["reference_urls"] or []:
            normalize_url(link)
        ensure("未检索到" not in row["title"], f"{key} 覆盖记录混入正式数据库")
        checked = row["last_checked_at"] or today
        ensure(row["first_seen_at"] <= checked <= today, f"{key} 核验日期无效")
        ensure(not row["publication_date"] or row["publication_date"] <= checked,
               f"{key} 发布日期晚于核验日期")
        ensure(not (row["effective_date"] and row["expiry_date"]) or row["effective_date"] <= row["expiry_date"],
               f"{key} 效力日期颠倒")
        ensure(row["subsidy_ratio_pct"] is None or row["subsidy_ratio_pct"] <= 100, f"{key} 比例超过100%")
        if row["budget_amount"] is not None:
            ensure(row["budget"] and row["budget_type"] and row["currency"], f"{key} 预算数值缺少口径或币种")
        if row["subsidy_cap_amount"] is not None:
            ensure(row["subsidy_cap"] and row["currency"], f"{key} 补贴金额缺少口径或币种")
        if row["token_quota_amount"] is not None:
            ensure(row["token_quota"] and row["quota_period"], f"{key} Token数值缺少口径或周期")
        if row["currency"]:
            ensure(re.fullmatch("[A-Z]{3}", row["currency"]), f"{key} 币种格式无效")
        for detail in row["support_details"] or []:
            ensure(isinstance(detail, dict) and detail.get("instrument") in row["instrument_type"],
                   f"{key} 分项工具无效")
            ratio = detail.get("ratio_pct", 0)
            ensure(type(ratio) in {int, float} and 0 <= ratio <= 100, f"{key} 分项比例无效")
            for amount in ("budget_amount", "cap_amount"):
                if amount in detail:
                    ensure(type(detail[amount]) in {int, float} and math.isfinite(detail[amount])
                           and detail[amount] >= 0 and re.fullmatch("[A-Z]{3}", detail.get("currency", "")),
                           f"{key} 分项金额无效")
            ensure("budget_amount" not in detail or detail.get("budget_type"), f"{key} 分项金额缺少资金口径")
        for quota in row["quota_details"] or []:
            ensure(isinstance(quota, dict) and quota.get("unit") and quota.get("period") and quota.get("target")
                   and type(quota.get("amount")) in {int, float} and math.isfinite(quota["amount"]) and quota["amount"] >= 0,
                   f"{key} 额度分项无效")
        for seed in row["seed_ids"] or []:
            ensure(re.fullmatch(r"seed-0(?:0[1-9]|[1-8]\d|9[0-5])", seed) and seed not in seeds,
                   f"{key} 线索编号无效或已关联")
            seeds.add(seed)
    coverage_path = DATA / "coverage.json"
    if coverage_path.exists():
        coverage = read(coverage_path)
        coverage_ids = {entry["seed_id"] for entry in coverage}
        ensure(len(coverage) == len(coverage_ids) == 10 and not coverage_ids & seeds
               and seeds | coverage_ids == {f"seed-{i:03}" for i in range(1, 96)},
               "覆盖记录与政策线索映射不完整或重复")
    for key, row in ids.items():
        for other in (row["related_record_ids"] or []) + (row["supersedes"] or []):
            ensure(other != key and other in ids and ids[other]["policy_id"] == row["policy_id"],
                   f"{key} 关联需要同一政策组内其他记录")
        for old in row["supersedes"] or []:
            ensure(ids[old]["verification_status"] == HISTORICAL
                   and ids[old]["publication_date"] and row["publication_date"]
                   and ids[old]["publication_date"] < row["publication_date"], f"{key} 替代关系不满足历史顺序")
    state_keys = {"candidates", "search_hits", "source_candidates"}
    ensure("candidates" in pending and pending.keys() <= state_keys
           and all(isinstance(value, dict) for value in pending.values()), "待核验数据结构无效")
    for entry in [*pending['candidates'].values(), *pending.get('search_hits', {}).values()]:
        if 'resolution' in entry:
            decision = entry['resolution']
            ensure(decision['record_id'] in ids and decision['reason'] and
                   (decision['hash'] is None or SHA256.fullmatch(decision['hash'])), '无效的线索归档依据')
    for key, value in pending.get("search_hits", {}).items():
        link = normalize_url(value["url"])
        ensure(key == digest(link)[:24] and urlsplit(link).hostname == value["publisher_domain"]
               and value["title"] and len(value["title"]) <= 250, "开放检索记录无效")
    for key, item in pending.get("source_candidates", {}).items():
        ensure(key == item["id"] and key.startswith("discovered-")
               and type(item["enabled"]) is bool and (not item["enabled"] or item.get("activated_at")),
               f"{key} 动态来源状态无效")
        config.append(item)
    source_ids = set()
    for source in config:
        ensure(IDENTIFIER.fullmatch(source["id"]) and source["id"] not in source_ids,
               f"来源编号重复或无效 {source['id']}")
        source_ids.add(source["id"])
        ensure(source["category"] in CATEGORIES and source["kind"] in {"feed", "sitemap", "html", "document"},
               f"来源类型无效 {source['id']}")
        host = urlsplit(normalize_url(source["url"])).hostname
        ensure(host in source["hosts"] and all(re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+", h)
                                               and not h.rsplit(".", 1)[-1].isdigit() for h in source["hosts"]),
               f"来源主机配置无效 {source['id']}")
    for key, item in pending["candidates"].items():
        ensure(key == digest(normalize_url(item["source_url"]))[:24] and item["source_id"] in source_ids | {"global-discovery", "history-rotation"}
               and item["category"] in CATEGORIES and item["versions"], f"{key} 线索身份无效")
        ensure(datetime.fromisoformat(item["first_seen_at"]).tzinfo is not None, f"{key} 首次发现缺少时区")
        ensure(all(other in ids for other in item["related_record_ids"]), f"{key} 找不到关联记录")
        previous_fingerprint = None
        for version in item["versions"]:
            ensure(SHA256.fullmatch(version["fingerprint"]) and SHA256.fullmatch(version["content_sha256"])
                   and version["title"] and len(version["excerpt"]) <= 105
                   and len(version["title"]) <= 260 and version["format"] in {"HTML", "PDF"}
                   and version["fingerprint"] != previous_fingerprint
                   and datetime.fromisoformat(version["observed_at"]).tzinfo is not None, f"{key} 线索版本无效: title={bool(version.get('title'))} excerpt_length={len(version.get('excerpt', ''))} format={version.get('format')} duplicate={version.get('fingerprint') == previous_fingerprint}")
            previous_fingerprint = version["fingerprint"]
            for attachment in version["attachments"]:
                normalize_url(attachment["url"])
                ensure(SHA256.fullmatch(attachment["sha256"]), f"{key} 附件哈希无效")
    return len(official), len(pending["candidates"])


if __name__ == "__main__":
    try:
        print("数据校验通过", *validate())
    except (ValueError, KeyError, TypeError, OSError) as error:
        raise SystemExit(f"数据校验失败：{error}") from error
