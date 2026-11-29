"""Public news discovery and conservative classification of newly found hosts."""

from datetime import date, timedelta
import ipaddress
import json
import re
import socket
from urllib.parse import urlencode, urlsplit

from db import digest, normalize_url

GDELT = "https://api.gdeltproject.org/api/v2/doc/doc"
HN = "https://hn.algolia.com/api/v1/search"
DOMAIN = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,63}")
COUNTRIES = {"cn": "中国", "us": "美国", "uk": "英国", "ca": "加拿大",
             "de": "德国", "fr": "法国", "jp": "日本", "kr": "韩国", "es": "西班牙",
             "br": "巴西", "pt": "葡萄牙", "mx": "墨西哥", "in": "印度", "au": "澳大利亚",
             "sg": "新加坡", "id": "印度尼西亚", "za": "南非", "nz": "新西兰"}


def checked_url(value):
    if not isinstance(value, str) or len(value) > 2000:
        raise ValueError("公开索引链接格式无效")
    link = normalize_url(value)
    host = urlsplit(link).hostname
    if not DOMAIN.fullmatch(host) or host.endswith((".local", ".internal", ".localhost", ".test", ".invalid")):
        raise ValueError("索引链接缺少公开域名")
    return link


def require_public_host(host):
    addresses = {row[4][0] for row in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)}
    if not addresses or not all(ipaddress.ip_address(ip).is_global for ip in addresses):
        raise ValueError("来源未解析到公网地址")


def rotated(rows, ordinal, limit):
    if not rows:
        return []
    offset = ordinal * limit % len(rows)
    return (rows[offset:] + rows[:offset])[:limit]


def search(fetcher, rules, ordinal):
    phrases = rotated(rules["discovery_queries"], ordinal, 1)[0]
    query = "(" + " OR ".join(f'"{phrase}"' for phrase in phrases) + ")"
    link = GDELT + "?" + urlencode({"query": query, "mode": "artlist", "format": "json",
                                  "timespan": "21d", "maxrecords": 30, "sort": "hybridrel"})
    _, _, raw = fetcher.get(link, {"api.gdeltproject.org"})
    try:
        data = json.loads(raw)
    except (ValueError, UnicodeError) as exc:
        raise ValueError("GDELT 未返回可解析的 JSON") from exc
    if not isinstance(data, dict) or ("articles" in data and not isinstance(data["articles"], list)):
        raise ValueError("GDELT 检索响应结构异常")

    return query, normalize_hits(data.get("articles", []))


def normalize_hits(items):
    results = {}
    for item in items[:30]:
        try:
            article = checked_url(item["url"])
            title = " ".join(item["title"].split())[:250]
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
        if not title:
            continue
        results[digest(article)[:24]] = {
            "url": article, "title": title, "publisher_domain": urlsplit(article).hostname,
            "publisher_country": str(item.get("sourcecountry") or "")[:100] or None,
            "language": str(item.get("language") or "")[:50] or None,
        }
    return results


def search_hn(fetcher, rules, ordinal):
    query = rotated(rules["discovery_fallback_queries"], ordinal, 1)[0]
    since = (date.fromordinal(ordinal) - timedelta(days=365) - date(1970, 1, 1)).days * 86400
    link = HN + "?" + urlencode({"query": query, "tags": "story", "hitsPerPage": 25,
                                "numericFilters": f"created_at_i>{since}"})
    _, _, raw = fetcher.get(link, {"hn.algolia.com"})
    try:
        response = json.loads(raw)
    except (ValueError, UnicodeError) as exc:
        raise ValueError("Algolia 未返回可解析 JSON") from exc
    if not isinstance(response, dict) or not isinstance(response.get("hits"), list):
        raise ValueError("Algolia 检索响应结构异常")
    return query, normalize_hits(response["hits"])


def official_class(host, country_hint):
    parts = host.split(".")
    if len(parts) < 2:
        return None
    government = {"gov", "go", "gob", "gouv", "gv", "gub", "government"}
    academic = {"edu", "ac"}
    if parts[-1] in {"gov", "edu"}:
        kind = "government" if parts[-1] == "gov" else "university"
        country = "美国"
    elif len(parts) >= 3 and len(parts[-1]) == 2:
        if parts[-2] in government:
            kind = "government"
        elif parts[-2] in academic:
            kind = "university"
        else:
            return None
        code = parts[-1]
        country = COUNTRIES.get(code, country_hint)
        if not country:
            return None
    else:
        return None
    return ("cn" if country == "中国" else "world") + "-" + kind, country
