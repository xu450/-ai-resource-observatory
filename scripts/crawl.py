"""Monitor public sources and stage evidence for human review."""

import argparse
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

from db import DATA, LOCAL, ROOT, clip, digest, normalize_url, now, read, records, update_lock, write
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
        self.responses = {}

    def request(self, url):
        host = urlsplit(url).hostname
        for attempt in range(2):
            pause = 1.0 - (time.monotonic() - self.last_request.get(host, 0))
            if pause > 0:
                time.sleep(pause)
            self.last_request[host] = time.monotonic()
            try:
                response = self.session.get(url, timeout=TIMEOUT, allow_redirects=False, stream=True)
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
                    if delay and delay > 1:
                        raise CrawlError(f"robots.txt 请求间隔为 {delay} 秒；暂缓此站")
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
    if len(body) < 50:
        raise CrawlError("正文过短，可能需要人工检查动态页面")
    published = soup.select_one('meta[property="article:published_time"], meta[name="publishdate" i], meta[name="pubdate" i], time[datetime]')
    stamp = (published.get("content") or published.get("datetime")) if published else None
    visible_date = re.search(r"(?:发布日期|发布时间|发表时间|时间)\s*[:：]?\s*(20\d{2}[-/.年]\d{1,2}[-/.月]\d{1,2})", body[:1100])
    if visible_date and not stamp:
        stamp = visible_date[1]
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
        if kind not in {"sitemap", "document"} and not keyword_matches(label, "", rules) and not (
            len(label) >= 8 and any(term.casefold() in label.casefold() for term in rules["resource"])
        ):
            continue
        inspected += 1
        try:
            final, title, published, body, attachments, format_name = article(fetcher, url, hosts, label, None if kind == "sitemap" else stamp)
            fetched += 1
            matches = keyword_matches(title, body, rules)
            if not matches and kind != "document":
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
            "inspected": inspected, "changes": changes, "errors": errors,
            "new": len(result) - before}


def crawl(source_ids=None, max_articles=5, probe=False, fetcher=None):
    with update_lock():
        validate()
        old = read(DATA / "pending.json")
        result = read(DATA / "pending.json")
        formal = {}
        for row in records():
            for link in [row["source_url"], *(row["reference_urls"] or [])]:
                if link:
                    formal.setdefault(normalize_url(link), []).append(row["record_id"])
        config = read(ROOT / "sources" / "sources.json")
        rules = read(ROOT / "sources" / "keywords.json")
        selected = [item for item in config if item.get("enabled", True) and
                    (source_ids is None or item["id"] in source_ids)]
        if not selected or (source_ids and set(source_ids) - {item["id"] for item in selected}):
            raise ValueError("未找到指定的已启用来源")
        fetcher = fetcher or Fetcher()
        outcomes = []
        started = now()
        for source in selected:
            try:
                outcome = collect_source(source, fetcher, rules, formal,
                                         result["candidates"], max_articles)
            except (CrawlError, ValueError, OSError, ElementTree.ParseError) as exc:
                outcome = {"id": source["id"], "status": "failed", "inspected": 0, "changes": 0,
                           "errors": [{"url": source["url"], "reason": str(exc)[:180]}]}
            outcomes.append(outcome)
            print(source["id"], outcome["status"], outcome["inspected"], flush=True)
        counts = Counter(item["status"] for item in outcomes)
        status = "all_failed" if counts["failed"] == len(outcomes) else (
            "partial" if counts["failed"] or counts["partial"] else "ok")
        report = {"started_at": started, "finished_at": now(), "status": status, "probe": probe,
                  "new_candidates": len(result["candidates"].keys() - old["candidates"].keys()),
                  "changed_versions": sum(item["changes"] for item in outcomes), "sources": outcomes}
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
