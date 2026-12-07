"""Monitor public sources and stage evidence for human review."""

import argparse
import os
from collections import Counter
from datetime import date, datetime, timedelta
from email.utils import parsedate_to_datetime
from io import BytesIO
from pathlib import Path
import re
import time
from uuid import uuid4
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser
from xml.etree import ElementTree

import requests
from bs4 import BeautifulSoup
from pypdf import PdfReader

try:  # Optional fallback; the site still works when the extra is not installed.
    import trafilatura
except ImportError:  # pragma: no cover - deployment installs requirements.txt
    trafilatura = None

from db import DATA, LOCAL, ROOT, clip, digest, normalize_url, now, read, records, update_lock, write
from discovery import GDELT, HN, checked_url, official_class, require_public_host, rotated, search, search_hn
from tavily_search import search as tavily_search
from validate import validate

AGENT = "AIResourceObservatory"
MAX_BYTES = 8 * 1024 * 1024
TIMEOUT = (4, 9)
DATE_RE = re.compile(r"\b(20\d{2})[-/.年](\d{1,2})[-/.月](\d{1,2})")


class CrawlError(Exception):
    pass


class Fetcher:
    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": f"{AGENT}/1.0"})
        self.last_request = {}
        self.robots = {}
        self.delays = {}
        self.responses = {}

    def request(self, url):
        host = urlsplit(url).hostname
        for attempt in range(2):
            pause = self.delays.get(host, 1.0) - (time.monotonic() - self.last_request.get(host, 0))
            if pause > 0:
                time.sleep(pause)
            self.last_request[host] = time.monotonic()
            try:
                timeout = (6, 18) if host == "api.gdeltproject.org" else (8, 27) if attempt else TIMEOUT
                response = self.session.get(url, timeout=timeout, allow_redirects=False, stream=True)
                if response.status_code not in {500, 502, 503, 504} or attempt:
                    return response
                response.close()
            except (requests.ConnectionError, requests.Timeout) as exc:
                if attempt:
                    raise CrawlError(type(exc).__name__) from exc
        raise CrawlError("请求失败")

    def can_fetch(self, url):
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        if origin not in self.robots:
            parser = RobotFileParser()
            with self.request(origin + "/robots.txt") as response:
                if response.status_code == 200:
                    content = self.body(response, 512 * 1024).decode("utf-8", errors="replace")
                    parser.parse(content.splitlines())
                    delay = parser.crawl_delay(AGENT) or parser.crawl_delay("*")
                    if delay and delay > 30:
                        raise CrawlError(f"robots.txt 请求间隔为 {delay} 秒；暂缓此站")
                    if delay:
                        self.delays[parts.hostname] = max(1, delay)
                elif response.status_code in (404, 410):
                    parser.parse([])
                else:
                    raise CrawlError(f"robots.txt HTTP {response.status_code}")
            self.robots[origin] = parser
        return self.robots[origin].can_fetch(AGENT, url)

    @staticmethod
    def body(response, limit=MAX_BYTES):
        data = bytearray()
        deadline = time.monotonic() + 18
        try:
            for chunk in response.iter_content(65536):
                data.extend(chunk)
                if len(data) > limit or time.monotonic() > deadline:
                    raise CrawlError("响应超出体积或时间限制")
        except requests.RequestException as exc:
            raise CrawlError(type(exc).__name__) from exc
        return bytes(data)

    def get(self, raw_url, allowed_hosts):
        url = normalize_url(raw_url)
        initial = url
        for _ in range(4):
            parts = urlsplit(url)
            if parts.hostname not in allowed_hosts:
                raise CrawlError("链接或跳转超出来源配置")
            if url in self.responses:
                return self.responses[url]
            if not self.can_fetch(url):
                raise CrawlError("robots.txt 禁止抓取")
            with self.request(url) as response:
                if response.is_redirect:
                    location = response.headers.get("Location")
                    if not location:
                        raise CrawlError("跳转缺少 Location")
                    url = normalize_url(urljoin(url, location))
                    continue
                if response.status_code != 200:
                    raise CrawlError(f"HTTP {response.status_code}")
                result = (url, response.headers.get("Content-Type", ""), self.body(response))
                self.responses[initial] = self.responses[url] = result
                return result
        raise CrawlError("跳转次数超过限制")


def clean(value):
    return " ".join(value.split())


def parse_date(value):
    if not value:
        return None
    matched = DATE_RE.search(value)
    if matched:
        try:
            return date(*map(int, matched.groups())).isoformat()
        except ValueError:
            return None
    try:
        return parsedate_to_datetime(value).date().isoformat()
    except (ValueError, TypeError, OverflowError):
        return None


def keyword_matches(title, body, rules):
    title = title.casefold()
    if any(term.casefold() in title for term in rules["ignore_title"]):
        return []
    body = body.casefold()
    haystack = title + " " + body
    matches = [term for term in rules["strong"] if term.casefold() in haystack]
    if matches:
        return matches
    resources = [term for term in rules["resource"] if term.casefold() in haystack]
    support = [term for term in rules["support"] if term.casefold() in haystack]
    title_has_signal = any(term.casefold() in title for term in resources + support)
    return resources + support if resources and support and title_has_signal else []


def html_links(soup, base):
    for link in soup.select("a[href]"):
        label = clean(link.get_text(" ", strip=True) or link.get("title", ""))
        if label:
            yield urljoin(base, link["href"]), label, None


def feed_links(raw, base, kind):
    if b"<!doctype" in raw.lower() or b"<!entity" in raw.lower():
        raise CrawlError("XML 声明了外部或自定义实体")
    root = ElementTree.fromstring(raw)
    root_tag = root.tag.rsplit("}", 1)[-1]
    if kind == "sitemap" and root_tag not in {"urlset", "sitemapindex"}:
        raise CrawlError("响应不是站点地图")
    if kind == "feed" and root_tag not in {"rss", "feed", "RDF"}:
        raise CrawlError("响应不是 RSS 或 Atom")
    for item in root.iter():
        tag = item.tag.rsplit("}", 1)[-1]
        if tag not in {"item", "entry", "url", "sitemap"}:
            continue
        fields = {element.tag.rsplit("}", 1)[-1]: element for element in item}
        link = fields.get("link")
        if link is None:
            link = fields.get("loc")
        if link is None:
            continue
        href = link.get("href") or link.text
        if not href:
            continue
        title = fields["title"].text if "title" in fields else ""
        timestamp = next((fields[key].text for key in ("pubDate", "published", "updated", "lastmod")
                          if key in fields), None)
        yield urljoin(base, href), title or "", timestamp


def trafilatura_body(raw, url):
    """Best-effort readable text for pages whose main container is not marked up."""
    if trafilatura is None:
        return ""
    try:
        text = trafilatura.extract(raw, url=url, include_tables=True, include_comments=False, favor_recall=True)
    except Exception:
        return ""
    return clean(text or "")


def trafilatura_date(raw):
    if trafilatura is None:
        return None
    try:
        metadata = trafilatura.extract_metadata(
            trafilatura.load_html(raw), date_config={"original_date": True, "extensive_search": False},
            extensive=False,
        )
    except Exception:
        return None
    return parse_date(getattr(metadata, "date", None))


def article(fetcher, url, hosts, fallback, listing_date=None):
    resolved, kind, raw = fetcher.get(url, hosts)
    if "pdf" in kind.casefold() or raw.startswith(b"%PDF-"):
        reader = PdfReader(BytesIO(raw))
        body = clean(" ".join(page.extract_text() or "" for page in reader.pages[:12]))
        if len(body) < 50:
            raise CrawlError("PDF 未提取到足够正文，可能需要人工 OCR")
        return resolved, fallback, parse_date(listing_date), body, [], "PDF"
    soup = BeautifulSoup(raw, "html.parser")
    if not soup.html and not soup.select_one("article, main, h1, p"):
        raise CrawlError("响应缺少可解析的 HTML 正文")
    for node in soup.select("script, style, nav, footer, noscript, header"):
        node.decompose()
    title = soup.select_one("h1, h2.article-title, .article-title") or soup.title
    title = clean(title.get_text(" ", strip=True)) if title else fallback
    area = soup.select_one("#zoom, #UCAP-CONTENT, .TRS_Editor, .article-content, article, main") or soup.body or soup
    body = clean(area.get_text(" ", strip=True))
    if len(body) < 200:
        readable = trafilatura_body(raw, resolved)
        if len(readable) > len(body):
            body = readable
    if len(body) < 50:
        raise CrawlError("正文过短，可能需要人工检查动态页面")
    published = soup.select_one('meta[property="article:published_time"], meta[name="publishdate" i], meta[name="pubdate" i], time[datetime]')
    stamp = (published.get("content") or published.get("datetime")) if published else None
    visible_date = re.search(r"(?:发布日期|发布时间|发表时间|时间)\s*[:：]?\s*(20\d{2}[-/.年]\d{1,2}[-/.月]\d{1,2})", body[:1100])
    if visible_date and not stamp:
        stamp = visible_date[1]
    if not stamp and not listing_date:
        stamp = trafilatura_date(raw)
    attachments = [(u, t) for u, t, _ in html_links(area, resolved)
                   if urlsplit(u).path.lower().endswith(".pdf")][:2]
    return resolved, title, parse_date(stamp or listing_date), body, attachments, "HTML"


def collect_source(source, fetcher, rules, formal, result, max_articles):
    hosts = set(source["hosts"])
    kind = source["kind"]
    if kind == "document":
        links = [(source["url"], source["name"], None)]
    else:
        base, _, raw = fetcher.get(source["url"], hosts)
        if kind in {"feed", "sitemap"}:
            links = list(feed_links(raw, base, kind))
            if kind == "sitemap" and b"sitemapindex" in raw[:1000]:
                sorted_maps = sorted(links, key=lambda row: row[2] or "", reverse=True)[:2]
                links = [item for link, _, _ in sorted_maps
                         for item in feed_links(fetcher.get(link, hosts)[2], link, kind)]
        else:
            soup = BeautifulSoup(raw, "html.parser")
            selector = source.get("selector")
            area = (soup.select_one(selector) if selector else soup.select_one("main, [role=main]")) or soup.body or soup
            links = list(html_links(area, base))
        if not links:
            raise CrawlError("栏目可访问，但没有解析到条目")

    body_first = kind == "feed" and source.get("prefilter") == "body"
    if body_first:
        links.sort(key=lambda link: parse_date(link[2]) or "", reverse=True)
        max_articles = min(max_articles, 5)
    inspected, fetched, changes, errors = 0, 0, 0, []
    before = len(result)
    seen = set()
    cutoff = (date.fromisoformat(now()[:10]) - timedelta(days=120)).isoformat()
    for raw, label, stamp in links:
        if inspected >= max_articles:
            break
        try:
            url = normalize_url(raw)
        except ValueError:
            continue
        if url in seen or urlsplit(url).hostname not in hosts:
            continue
        seen.add(url)
        if kind == "sitemap" and (not parse_date(stamp) or parse_date(stamp) < cutoff):
            continue
        if not body_first and kind not in {"sitemap", "document"} and not keyword_matches(label, "", rules) and not (
            len(label) >= 8 and any(term.casefold() in label.casefold() for term in rules["resource"])
        ):
            continue
        inspected += 1
        try:
            final, title, published, body, attachments, format_name = article(fetcher, url, hosts, label, None if kind == "sitemap" else stamp)
            fetched += 1
            if not title or not title.strip():
                raise CrawlError("页面缺少可识别标题")
            matches = keyword_matches(title, body, rules)
            if not matches and (kind != "document" or source.get("require_match")):
                continue
            item = result.get(digest(final)[:24])
            previous_attachments = {entry["url"]: entry for entry in item["versions"][-1]["attachments"]} if item else {}
            attachment_details = []
            for attachment, name in attachments:
                if urlsplit(attachment).hostname not in hosts:
                    continue
                try:
                    linked, _, _, text, _, _ = article(fetcher, attachment, hosts, name)
                    attachment_matches = keyword_matches(name, text, rules)
                    attachment_details.append({"url": linked, "title": clip(name, 180), "sha256": digest(text),
                                               "keywords": attachment_matches})
                except (CrawlError, ValueError, OSError) as exc:
                    errors.append({"url": attachment, "reason": str(exc)[:180]})
                    if attachment in previous_attachments:
                        attachment_details.append(previous_attachments[attachment])
                except Exception as exc:
                    errors.append({"url": attachment, "reason": type(exc).__name__})
                    if attachment in previous_attachments:
                        attachment_details.append(previous_attachments[attachment])
            key = digest(final)[:24]
            item = result.get(key)
            if item is None:
                item = {
                    "source_url": final, "source_id": source["id"], "category": source["category"],
                    "institution": source["institution"], "country": source["country"], "province": source.get("province"),
                    "first_seen_at": now(),
                    "related_record_ids": sorted(set(formal.get(final, []) + formal.get(url, []))),
                    "versions": [],
                }
            hit = re.search("|".join(re.escape(term) for term in matches), body, re.IGNORECASE) if matches else None
            excerpt = clip(body[max(0, hit.start() - 35):] if hit else body, 105)
            version = {"title": clip(title, 260), "publication_date": published, "format": format_name,
                       "keywords": matches, "excerpt": excerpt, "attachments": attachment_details,
                       "field_signals": dict(extract_signals(body)),
                       "content_sha256": digest(body)}
            fingerprint = digest(str(version))
            if not item["versions"] or item["versions"][-1]["fingerprint"] != fingerprint:
                item["versions"].append({**version, "fingerprint": fingerprint, "observed_at": now()})
                result[key] = item
                changes += 1
        except (CrawlError, ValueError, OSError) as exc:
            errors.append({"url": url, "reason": str(exc)[:180]})
        except Exception as exc:
            errors.append({"url": url, "reason": type(exc).__name__})
    successful = fetched > 0 or (inspected == 0 and kind != "document")
    return {"id": source["id"], "status": "partial" if errors and successful else "ok" if successful else "failed",
            "inspected": inspected, "fetched": fetched, "changes": changes, "errors": errors,
            "new": len(result) - before}


def extract_signals(body):
    patterns = {
        "补贴比例": r"(?:补贴|支持|资助|subsidy|reimburse)[^。；.;]{0,34}?\d{1,3}(?:\.\d+)?[ %％]*[%％]",
        "资金额度": r"(?:预算|财政资金|补贴|兑现|funding|budget)[^。；.;]{0,28}?(?:[$€£]\s*[\d,.]+|\d+(?:\.\d+)?\s*(?:万|亿)?元)",
        "词元额度": r"(?:免费|额度|每月|free|quota|credits)[^。；.;]{0,25}?\d+(?:[,.]\d+)*\s*(?:万|亿|million|billion)?\s*(?:tokens?\b|词元)",
        "支持对象": r"(?:支持对象|申报对象|eligibility|eligible applicants)[:：\s]*[^。；.;]{4,75}",
    }
    for label, pattern in patterns.items():
        matches = list(dict.fromkeys(re.findall(pattern, body, re.I)))[:3]
        if matches:
            yield label, matches


def fetch_source(source, fetcher, rules, formal, result, max_articles):
    try:
        if isinstance(fetcher, Fetcher) and source["id"].startswith("discovered-"):
            require_public_host(urlsplit(checked_url(source["url"])).hostname)
        return collect_source(source, fetcher, rules, formal, result, max_articles)
    except (CrawlError, ValueError, OSError, ElementTree.ParseError, requests.RequestException) as exc:
        return {"id": source["id"], "status": "failed", "inspected": 0, "fetched": 0,
                "changes": 0, "errors": [{"url": source["url"], "reason": str(exc)[:180]}]}


def source_failure(reason):
    if "robots" in reason or re.search(r"HTTP (401|403|412|429)", reason):
        return "访问限制"
    if re.search(r"HTTP (404|410)", reason) or "超出来源配置" in reason:
        return "地址或跳转异常"
    if re.search(r"Timeout|Connection|HTTP 5|SSL", reason):
        return "网络或服务异常"
    if "动态" in reason or "没有解析到条目" in reason or "HTML 正文" in reason:
        return "结构或动态加载"
    return "内容解析异常"


def scan_history(rows, fetcher, rules, formal, result, ordinal):
    targets = {}
    for row in rows:
        for link in [row["source_url"], *(row["reference_urls"] or [])]:
            if link:
                targets.setdefault(normalize_url(link), row)
    batch = rotated(sorted(targets), ordinal, 8)
    outcomes = []
    for url in batch:
        row = targets[url]
        host = urlsplit(url).hostname
        profile = {"id": "history-rotation", "name": row["title"], "kind": "document",
                   "url": url, "hosts": [host], "institution": row["institution"] or row["province"] or host,
                   "country": row["country"], "category": row["category"], "province": row["province"]}
        try:
            checked_url(url)
            if isinstance(fetcher, Fetcher):
                require_public_host(host)
            outcome = fetch_source(profile, fetcher, rules, formal, result, 1)
        except (OSError, ValueError) as exc:
            outcome = {"status": "failed", "inspected": 1, "fetched": 0, "changes": 0,
                       "errors": [{"url": url, "reason": str(exc)[:180]}]}
        outcomes.append({**outcome, "record_ids": formal[url]})
    return outcomes


def verify_discovered_listing(fetcher, rules, link):
    host = urlsplit(link).hostname
    _, kind, raw = fetcher.get(link, {host})
    if "pdf" in kind or raw.startswith(b"%PDF-"):
        return None
    soup = BeautifulSoup(raw, "html.parser")
    directories = []
    for feed in soup.select('link[rel~="alternate"][type="application/rss+xml"][href], link[rel~="alternate"][type="application/atom+xml"][href]')[:2]:
        directories.append((urljoin(link, feed["href"]), "feed"))
    for anchor in soup.select("nav a[href], [role=navigation] a[href]"):
        label = clean(anchor.get_text(" ", strip=True)).casefold()
        if label in {"新闻", "新闻动态", "政务公开", "通知公告", "news", "latest news", "announcements", "press releases"}:
            directories.append((urljoin(link, anchor["href"]), "html"))
            break
    for url, kind in directories:
        if urlsplit(url).hostname != host or urlsplit(url).scheme != "https":
            continue
        try:
            final, _, content = fetcher.get(url, {host})
            if kind == "feed":
                links = feed_links(content, final, "feed")
            else:
                listing = BeautifulSoup(content, "html.parser")
                links = html_links(listing.select_one("main") or listing, final)
            relevant = {u for u, title, _ in links if urlsplit(u).hostname == host
                        and u != link and keyword_matches(title, "", rules)}
            if relevant:
                return final, kind
        except (CrawlError, ValueError, OSError, ElementTree.ParseError, requests.RequestException):
            continue
    return None


def scan_global(fetcher, config, rules, formal, state, ordinal):
    result = {"id": "global-discovery", "provider": "GDELT DOC 2.0", "inspected": 0,
              "results": 0, "new": 0, "changes": 0, "activated": 0, "errors": []}
    try:
        query, hits = search(fetcher, rules, ordinal)
    except (CrawlError, ValueError, OSError, requests.RequestException) as exc:
        result["errors"].append({"url": GDELT, "reason": str(exc)[:180]})
        try:
            query, hits = search_hn(fetcher, rules, ordinal)
            result["provider"] = "Algolia Hacker News"
        except (CrawlError, ValueError, OSError, requests.RequestException) as fallback_error:
            result["errors"].append({"url": HN, "reason": str(fallback_error)[:180]})
            return {**result, "status": "failed"}
    result.update(query=query, results=len(hits))
    stored = state.setdefault("search_hits", {})
    suggestions = state.setdefault("source_candidates", {})
    config_hosts = {host: row for row in config for host in row["hosts"]}
    eligible = []
    for key, hit in hits.items():
        if not keyword_matches(hit["title"], "", rules):
            continue
        if key not in stored:
            stored[key] = {**hit, "first_seen_at": now()}
            result["new"] += 1
        host = hit["publisher_domain"]
        meta = config_hosts.get(host)
        classification = (meta["category"], meta["country"]) if meta else official_class(host, hit["publisher_country"])
        if classification and urlsplit(hit["url"]).scheme == "https":
            eligible.append((hit, meta, classification))
    for hit, source, (category, country) in rotated(eligible, ordinal, 3):
        host = hit["publisher_domain"]
        url = hit["url"]
        if digest(url)[:24] in state["candidates"]:
            continue
        result["inspected"] += 1
        try:
            if isinstance(fetcher, Fetcher):
                require_public_host(host)
            profile = {"id": "global-discovery", "name": hit["title"], "kind": "document",
                       "url": url, "hosts": [host], "institution": source["institution"] if source else host,
                       "country": country, "category": category, "require_match": True}
            observation = fetch_source(profile, fetcher, rules, formal, state["candidates"], 1)
            result["changes"] += observation["changes"]
            result["errors"].extend(observation["errors"])
            if source or not observation["changes"]:
                continue
            key = f"discovered-{digest(host)[:16]}"
            entry = suggestions.setdefault(key, {
                "id": key, "name": host, "institution": host, "category": category, "country": country,
                "hosts": [host], "url": url, "kind": "document", "mode": "全球发现候选",
                "first_seen_at": now(), "enabled": False,
            })
            listing = verify_discovered_listing(fetcher, rules, url)
            if listing and not entry["enabled"]:
                entry.update(url=listing[0], kind=listing[1], mode="全球发现后验证启用",
                             enabled=True, activated_at=now())
                result["activated"] += 1
        except (CrawlError, OSError, ValueError, requests.RequestException) as exc:
            result["errors"].append({"url": url, "reason": str(exc)[:180]})
    result["status"] = "partial" if result["errors"] else "ok"
    return result


TAVILY_QUERIES = {
    "cn-government": ["算力券 智算券 训力券 申报 兑付", "模型券 词元券 推理算力 API调用 补贴", "数据券 语料券 实施细则", "公共算力服务 人工智能应用补贴 创业 中小企业"],
    "cn-university": ["高校 信息化 免费 大模型 API Token 额度", "大学 网络中心 词元 资源积分 追加配额", "高校 智算中心 免费 科研算力 服务账户", "高校 图书馆 校级AI订阅 统一采购 师生 报销"],
    "world-government": ["government AI compute credits grants startups public research Asia Africa Middle East", "France Allemagne accès calcul IA financement public KI Rechenleistung Förderung", "gobierno subvención cómputo inteligencia artificial apoio computação IA Brasil", "政府 生成AI 計算資源 公募 AI 컴퓨팅 자원 지원"],
    "world-university": ["university campus free ChatGPT Claude Gemini researchers AI API credits", "Universität KI kostenlos Studierende crédits calcul IA université", "universidad acceso IA estudiantes servicio institucional universidade computação pesquisa", "大学 学生 教職員 生成AI 無償 API 대학 학생 생성형 AI 무료"],
}


def scan_tavily(state):
    result = {"id": "tavily-discovery", "provider": "Tavily", "status": "ok",
              "queries": 0, "credits": 0, "results": 0, "new": 0, "changes": 0, "errors": []}
    stored = state.setdefault("search_hits", {})
    # One query per category and run; rotate wording across the four daily runs.
    clock = datetime.fromisoformat(now())
    ordinal = clock.date().toordinal()
    slot = ordinal * 5 + clock.hour // 6
    extra = 90 if clock.day == 1 else 30 if clock.weekday() == 0 else None
    windows = [7, extra] if clock.hour < 6 and extra else [7]
    if os.environ.get("OBSERVATORY_BACKFILL") == "true":
        windows = [7, 90]
    for category, queries in TAVILY_QUERIES.items():
        for index, days in enumerate(windows):
            query = queries[(slot + index) % len(queries)]
            try:
                response = tavily_search(query, depth="advanced" if days == 90 else "basic", days=days)
                result["queries"] += 1
                usage = response.get("usage", {})
                if isinstance(usage, dict) and isinstance(usage.get("credits"), (int, float)):
                    if result["credits"] is not None:
                        result["credits"] += usage["credits"]
                else:
                    result["credits"] = None
                hits = response.get("results", [])
                result["results"] += len(hits)
                for hit in hits:
                    try:
                        link = checked_url(hit["url"])
                        title = " ".join(hit["title"].split())[:250]
                    except (KeyError, TypeError, ValueError, AttributeError):
                        continue
                    key = digest(link)[:24]
                    if title and key not in stored:
                        stored[key] = {"url": link, "title": title,
                                       "publisher_domain": urlsplit(link).hostname,
                                       "publisher_country": None, "language": None,
                                       "first_seen_at": now(), "discovery_channel": "Tavily",
                                       "query": query, "category_hint": category}
                        result["new"] += 1
            except (ValueError, requests.RequestException) as exc:
                result["errors"].append({"url": "https://api.tavily.com/search", "reason": str(exc)[:120]})
                result["status"] = "partial" if result["queries"] else "failed"
                if "432" in str(exc) or "401" in str(exc) or "403" in str(exc):
                    return result
    return result


def scan_tavily_official_hits(state, sources, fetcher, rules, formal, primary_urls, limit=36):
    """Prioritize new official evidence while reserving capacity for older leads."""
    count = 0
    hits = list(state.get("search_hits", {}).values())
    def rank(hit):
        known = any(s.get("enabled", True) and hit["publisher_domain"] in s["hosts"] for s in sources)
        official = official_class(hit["publisher_domain"], hit.get("publisher_country"))
        return (bool(known or official), bool(keyword_matches(hit["title"], "", rules)), hit["first_seen_at"])
    hits.sort(key=rank, reverse=True)
    # Alternate recent, high-confidence leads with the oldest never-attempted leads.
    backlog = iter(sorted((h for h in hits if not h.get("last_processed_at")), key=lambda h: h["first_seen_at"]))
    priority = []
    for index, hit in enumerate(hits):
        priority.append(hit)
        if index % 3 == 0:
            older = next(backlog, None)
            if older:
                priority.append(older)
    processed = set()
    for hit in priority:
        url = hit["url"]
        if url in processed:
            continue
        processed.add(url)
        last_attempt = hit.get("last_processed_at")
        if last_attempt and datetime.fromisoformat(now()) - datetime.fromisoformat(last_attempt) < timedelta(days=1):
            continue
        if digest(url)[:24] in state["candidates"] or url in primary_urls:
            continue
        source = next((s for s in sources if s.get("enabled", True)
                       and hit["publisher_domain"] in s["hosts"]), None)
        if not source:
            classification = official_class(hit["publisher_domain"], hit.get("publisher_country"))
            if classification:
                category, country = classification
            else:
                category = hit.get("category_hint")
                if category not in {"cn-government", "cn-university", "world-government", "world-university"}:
                    continue
                country = "待确定"
            source = {"id": "global-discovery", "name": hit["title"], "kind": "document",
                      "url": url, "hosts": [hit["publisher_domain"]], "institution": hit["publisher_domain"],
                      "country": country, "category": category, "require_match": True}
        if count >= limit:
            break
        count += 1
        document = {**source, "url": url, "kind": "document", "require_match": True}
        outcome = fetch_source(document, fetcher, rules, formal, state["candidates"], 1)
        hit["last_processed_at"] = now()
        hit["processing_status"] = outcome["status"]
        print("tavily-original", outcome["status"], hit["publisher_domain"], flush=True)
    return count


def crawl(source_ids=None, max_articles=5, probe=False, fetcher=None):
    with update_lock():
        validate()
        old = read(DATA / "pending.json")
        result = read(DATA / "pending.json")
        formal = {}
        rows = records()
        for row in rows:
            for link in [row["source_url"], *(row["reference_urls"] or [])]:
                if link:
                    formal.setdefault(normalize_url(link), []).append(row["record_id"])
        config = read(ROOT / "sources" / "sources.json")
        rules = read(ROOT / "sources" / "keywords.json")
        started = now()
        ordinal = date.fromisoformat(started[:10]).toordinal()
        enabled_dynamic = [entry for entry in result.get("source_candidates", {}).values() if entry["enabled"]]
        available = config + enabled_dynamic
        selected = [item for item in available if item.get("enabled", True) and
                    (source_ids is None or item["id"] in source_ids)]
        if not selected or (source_ids and set(source_ids) - {item["id"] for item in selected}):
            raise ValueError("未找到指定的已启用来源")
        if source_ids is None:
            dynamic_batch = {entry["id"] for entry in rotated(enabled_dynamic, ordinal, 4)}
            selected = [entry for entry in selected if not entry["id"].startswith("discovered-") or entry["id"] in dynamic_batch]
        fetcher = fetcher or Fetcher()
        outcomes = []
        for source in selected:
            outcome = fetch_source(source, fetcher, rules, formal, result["candidates"], max_articles)
            outcomes.append(outcome)
            print(source["id"], outcome["status"], outcome["inspected"], flush=True)

        tavily = scan_tavily(result) if source_ids is None and os.environ.get("TAVILY_API_KEY") else None
        if tavily:
            print("tavily-discovery", tavily["status"], tavily["queries"], tavily["new"], flush=True)
        if source_ids is None:
            primary_urls = {normalize_url(row["source_url"]) for row in rows if row["source_url"]}
            scan_tavily_official_hits(result, available, fetcher, rules, formal, primary_urls)
        discovery = scan_global(fetcher, available, rules, formal, result, ordinal) if source_ids is None else None
        if discovery:
            print("global-discovery", discovery["status"], discovery["results"], flush=True)
        history = scan_history(rows, fetcher, rules, formal, result["candidates"], ordinal) if source_ids is None else []
        if history:
            print("history-rotation", sum(item["status"] != "failed" for item in history), "/", len(history), flush=True)
        all_outcomes = outcomes + history + ([discovery] if discovery else []) + ([tavily] if tavily else [])
        for item in all_outcomes:
            for error in item["errors"]:
                error["type"] = source_failure(error["reason"])
        counts = Counter(item["status"] for item in all_outcomes)
        status = "all_failed" if counts["failed"] == len(all_outcomes) else (
            "partial" if counts["failed"] or counts["partial"] else "ok")
        report = {"started_at": started, "finished_at": now(), "status": status, "probe": probe,
                  "new_candidates": len(result["candidates"].keys() - old["candidates"].keys()),
                  "changed_versions": sum(item["changes"] for item in all_outcomes),
                  "sources": outcomes, "discovery": discovery, "tavily": tavily, "history": history}
        if not probe and result != old and status != "all_failed":
            validate(pending=result)
            write(LOCAL / "backups" / f"pending-{started.replace(':', '-')}-{uuid4().hex[:8]}.json", old)
            write(DATA / "pending.json", result)
        return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", action="append", dest="sources")
    parser.add_argument("--max-articles", type=int, default=5)
    parser.add_argument("--allow-unavailable", action="store_true", help="所有来源不可用时允许发布历史数据和故障报告")
    parser.add_argument("--probe", action="store_true", help="只验证访问与解析，不写入待核验数据库")
    parser.add_argument("--report", type=Path, default=LOCAL / "crawl-report.json")
    args = parser.parse_args()
    if not 1 <= args.max_articles <= 30:
        parser.error("每来源最多抓取数必须为 1 至 30")
    try:
        report = crawl(args.sources, args.max_articles, args.probe)
    except ValueError as exc:
        report = {"status": "validation_failed", "finished_at": now(), "error": str(exc), "sources": []}
    write(args.report, report)
    print(report["status"], report.get("new_candidates", 0), report.get("changed_versions", 0))
    failed = report["status"] == "validation_failed" or (report["status"] == "all_failed" and not args.allow_unavailable)
    raise SystemExit(2 if failed else 0)


if __name__ == "__main__":
    main()
