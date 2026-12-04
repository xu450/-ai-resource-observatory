import copy
from datetime import date
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

from openpyxl import load_workbook

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import crawl
import enrich
import review
import auto_publish
from monitor_status import due, effective
from build import package
from db import DATA, ROOT, digest, normalize_url, read, records, safe_csv_cell, write
from import_seed import import_seed
from validate import validate


class PublicSourceFixture:
    listing = "https://whsj.wuhan.gov.cn/tzgg_93641/"
    document = listing + "fixture.shtml"

    def __init__(self, body="初次观察", fail=False):
        self.body = body
        self.fail = fail

    def get(self, url, allowed_hosts):
        if self.fail:
            raise crawl.CrawlError("模拟网络故障")
        if url == self.listing:
            page = '<html><main><a href="fixture.shtml">算力券申领公告</a></main></html>'
        elif url == self.document:
            page = (f'<html><head><meta charset=utf-8></head><main><h1>算力券申领公告</h1><p>'
                    f'2026年10月10日 财政支持政策。符合资格的企业可以申领算力券，'
                    f'平台收件后按程序核验资格并提交结果。{self.body}</p></main></html>')
        else:
            raise AssertionError(url)
        return url, "text/html", page.encode()


class DataTests(unittest.TestCase):
    def test_legacy_input_is_only_local(self):
        seed = ROOT / "全国算力券补贴政策全景 · 95条 · 31省区市.html"
        official = records()
        self.assertFalse(any("未检索到" in row["title"] for row in official))
        if seed.is_file():
            audit = import_seed(seed)
            self.assertEqual((audit["count"], audit["policy_leads"], audit["coverage_only"]), (95, 85, 10))
            self.assertEqual(len(audit["province_counts"]), 31)
            self.assertEqual(sum(len(item["mapped_records"]) for item in audit["records"]),
                             sum(len(row["seed_ids"] or []) for row in official))

    def test_reject_unverified_and_duplicated_formal_record(self):
        data = records()
        invalid = copy.deepcopy(data)
        invalid[0]["source_type"] = "媒体"
        with self.assertRaises(ValueError):
            validate(official=invalid)
        with self.assertRaises(ValueError):
            validate(official=data + [data[0]])
        invalid = copy.deepcopy(data)
        invalid[0]["budget_type"] = None
        if invalid[0]["budget_amount"]:
            with self.assertRaises(ValueError):
                validate(official=invalid)

    def test_url_and_formula_cells(self):
        self.assertEqual(normalize_url("https://WWW.EXAMPLE.ORG/?b=2&utm_source=x&a=1#anchor"),
                         "https://www.example.org/?a=1&b=2")
        for value in ("=2+2", "  @SUM()", "\tdata", "＝2", "\nabc"):
            self.assertTrue(safe_csv_cell(value).startswith("'"))
        self.assertEqual(safe_csv_cell(34), 34)

    def test_public_build_matches_database(self):
        with tempfile.TemporaryDirectory() as directory:
            dist = Path(directory) / "dist"
            package(dist, None, None)
            self.assertEqual(read(dist / "downloads" / "records.json"), records())
            self.assertEqual(read(dist / "observatory.json")["records"], records())
            book = load_workbook(dist / "downloads" / "records.xlsx")
            self.assertEqual(book["政策与实践"].max_row, len(records()) + 1)
            self.assertIn("数据字典", book.sheetnames)
            self.assertFalse(any(path.suffix == ".zip" for path in dist.rglob("*")))
            package(dist, None, None)

    def test_crawl_dedupe_faults_and_restore(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "pending.json"
            write(target, {"candidates": {}})
            with patch.object(crawl, "DATA", root), patch.object(crawl, "LOCAL", root), patch("db.LOCAL", root):
                run = lambda fixture: crawl.crawl(["wuhan-notices"], fetcher=fixture)
                first = run(PublicSourceFixture())
                self.assertEqual((first["status"], first["new_candidates"], first["changed_versions"]), ("ok", 1, 1))
                saved = target.read_bytes()
                duplicate = run(PublicSourceFixture())
                self.assertEqual(duplicate["changed_versions"], 0)
                self.assertEqual(target.read_bytes(), saved)
                fault = run(PublicSourceFixture(fail=True))
                self.assertEqual(fault["status"], "all_failed")
                self.assertEqual(target.read_bytes(), saved)
                revision = run(PublicSourceFixture("修订申领要求"))
                self.assertEqual((revision["new_candidates"], revision["changed_versions"]), (0, 1))
                item, = read(target)["candidates"].values()
                self.assertEqual(len(item["versions"]), 2)
                backup = next(p for p in (root / "backups").glob("pending-*.json") if p.read_bytes() == saved)
                shutil.copyfile(backup, target)
                self.assertEqual(target.read_bytes(), saved)

    def test_public_import_and_coverage_are_distinct(self):
        data = records()
        imported = [row for row in data if row["verification_status"] == "已有资料导入"]
        coverage = read(DATA / "coverage.json")
        self.assertTrue(imported)
        self.assertFalse(any(row["last_checked_at"] for row in imported))
        self.assertEqual(len(coverage), 10)
        self.assertEqual(len({seed for row in data for seed in row["seed_ids"] or []}), 85)
        self.assertTrue(any(row["source_url"] is None for row in imported))

    def test_unlisted_official_source_can_be_added_without_duplicate_search_items(self):
        host = "agency.gov.br"
        link = f"https://{host}/artigo"
        listing = f"https://{host}/noticias"
        article = ('<html><head><meta charset="utf-8"></head><nav><a href="/noticias">News</a></nav>'
                   '<main><h1>AI compute funding</h1><p>Public compute credits for researchers. '
                   'Eligible applicants: universities and institutes. Funding of $100,000 for AI access.</p></main></html>')
        responses = {
            link: article,
            listing: '<html><main><a href="/recursos">Public compute access</a></main></html>',
        }

        class OpenSearchFixture:
            def get(self, url, allowed_hosts):
                if url.startswith(crawl.GDELT):
                    body = json.dumps({"articles": [
                        {"url": link, "title": "AI compute funding", "sourcecountry": "Brazil"},
                        {"url": "http://127.0.0.1/path", "title": "AI compute funding"}
                    ]})
                else:
                    if allowed_hosts != {host}:
                        raise AssertionError(allowed_hosts)
                    body = responses[url]
                return url, "text/html", body.encode()

        state = {"candidates": {}}
        rules = read(ROOT / "sources" / "keywords.json")
        report = crawl.scan_global(OpenSearchFixture(), [], rules, {}, state, 1)
        self.assertEqual((report["new"], report["activated"], len(state["source_candidates"])), (1, 1, 1))
        observed = state["candidates"][digest(link)[:24]]
        self.assertEqual(observed["country"], "巴西")
        self.assertIn("资金额度", observed["versions"][0]["field_signals"])
        self.assertEqual(crawl.scan_global(OpenSearchFixture(), [], rules, {}, state, 1)["changes"], 0)
        validate(pending=state)


    def test_fallback_index_survives_primary_timeout(self):
        class FallbackFixture:
            def get(self, url, allowed_hosts):
                if url.startswith(crawl.GDELT):
                    raise crawl.CrawlError("ReadTimeout")
                self.hosts = allowed_hosts
                return url, "application/json", json.dumps({"hits": [
                    {"url": "https://example.org/program", "title": "ChatGPT Edu access"}
                ]}).encode()

        fixture = FallbackFixture()
        state = {"candidates": {}}
        result = crawl.scan_global(fixture, [], read(ROOT / "sources" / "keywords.json"), {}, state,
                                   date(2026, 11, 29).toordinal())
        self.assertEqual((result["provider"], result["status"], result["new"]),
                         ("Algolia Hacker News", "partial", 1))
        self.assertEqual(fixture.hosts, {"hn.algolia.com"})
        self.assertEqual(len(result["errors"]), 1)
        validate(pending=state)

    def test_ai_extraction_requires_verbatim_evidence(self):
        class Response:
            status_code = 200
            def json(self):
                return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps({
                    "relevant": True, "fields": {
                        "token_quota": {"value": "100万", "evidence": "每周100万Token"},
                        "budget": {"value": "500万元", "evidence": "财政预算500万元"},
                    }})}}], "usage": {"total_tokens": 50}}

        with patch("enrich.requests.post", return_value=Response()):
            relevant, fields, usage = enrich.extract("学校每周100万Token免费提供给师生。",
                                                      "https://www.micuapi.ai/v1", "test", "secret")
        self.assertTrue(relevant)
        self.assertEqual(set(fields), {"token_quota"})
        self.assertEqual(usage["total_tokens"], 50)

    def test_article_uses_readable_fallback_and_metadata(self):
        class Fixture:
            def get(self, url, allowed_hosts):
                page = ('<html><head><title>服务说明</title></head><body>'
                        '<div>简</div><p>短</p></body></html>')
                return url, "text/html", page.encode()

        class Readability:
            @staticmethod
            def extract(raw, **options):
                assert options["include_tables"] is True
                assert options["favor_recall"] is True
                return "校级算力服务向师生提供免费额度。 " * 12

            @staticmethod
            def load_html(raw):
                return raw

            @staticmethod
            def extract_metadata(text, **options):
                return type("Metadata", (), {"date": "2026-11-17"})()

        with patch.object(crawl, "trafilatura", Readability):
            resolved, title, published, body, _, _ = crawl.article(
                Fixture(), "https://example.edu/service", {"example.edu"}, "备用标题")
        self.assertEqual(title, "服务说明")
        self.assertEqual(published, "2026-11-17")
        self.assertIn("免费额度", body)
        self.assertGreater(len(body), 200)

    def test_ai_error_diagnostics_only_log_known_reasons(self):
        truncated = ValueError("模型回答未完整结束 (length)")
        self.assertEqual(enrich.safe_error(truncated), str(truncated))
        self.assertEqual(enrich.safe_error(ValueError("provider response")), "ValueError")

    def test_backup_uses_last_effective_crawl_even_without_new_records(self):
        previous = "2026-12-04T08:15:00+08:00"
        self.assertFalse(due("2026-12-04T11:45:00+08:00", previous))
        self.assertTrue(due("2026-12-04T14:15:00+08:00", previous))
        report = {"status": "partial", "new_candidates": 0,
                  "sources": [{"status": "ok"}], "history": []}
        self.assertTrue(effective(report))
        report["sources"][0]["status"] = "failed"
        self.assertFalse(effective(report))

    def test_global_discovery_requires_independent_identity_and_context(self):
        evidence = "Example State University provides a free token quota to every student."
        item = {
            "source_url": "https://www.example.edu/ai-access",
            "source_id": "global-discovery",
            "category": "world-university",
            "country": "美国",
            "related_record_ids": [],
            "first_seen_at": "2026-12-04T08:00:00+08:00",
            "versions": [{
                "publication_date": "2026-11-20",
                "ai_analysis": {"relevant": True, "fields": {
                    "title": {"value": "Free token quota for students",
                              "evidence": "Free token quota for students"},
                    "institution": {"value": "Example State University",
                                    "evidence": "Example State University"},
                    "target_group": {"value": "student", "evidence": "every student"},
                    "support_method": {"value": "free token quota",
                                       "evidence": "free token quota"},
                    "instrument_type": {"value": "token quota",
                                        "evidence": "token quota"},
                }},
            }],
        }
        self.assertIsNone(auto_publish.build_record(item, {}, []))
        verified = {"institution": "Example State University", "country": "美国",
                    "category": "world-university", "source_type": "官方原文",
                    "verification_status": auto_publish.VERIFIED,
                    "title": "Prior verified service", "reference_urls": [],
                    "source_url": "https://www.example.edu/old"}
        row = auto_publish.build_record(item, {}, [verified])
        self.assertEqual(row["verification_status"], "自动提取")
        self.assertEqual(row["category"], "world-university")
        self.assertEqual(row["country"], "美国")
        self.assertEqual(row["evidence_excerpt"], "free token quota")
        mismatch = copy.deepcopy(item)
        mismatch["category"] = "cn-government"
        self.assertIsNone(auto_publish.build_record(mismatch, {}, records()))

    def test_gemini_extraction_requires_verbatim_evidence(self):
        body = "学校每周向师生免费提供100万Token。"

        class Response:
            status_code = 200
            def json(self):
                return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps({
                    "relevant": True, "fields": {
                        "token_quota": {"value": "100万", "evidence": "每周向师生免费提供100万Token"},
                        "budget": {"value": "500万元", "evidence": "财政预算500万元"},
                    }})}}], "usage": {"total_tokens": 42}}

        with patch("enrich.requests.post", return_value=Response()) as post:
            relevant, fields, usage = enrich.extract_gemini(body, "https://api.oairoute.com/v1", "gemini-2.5-flash", "test-key")
        self.assertTrue(relevant)
        self.assertEqual(set(fields), {"token_quota"})
        self.assertEqual(usage["total_tokens"], 42)
        self.assertTrue(post.call_args.args[0].startswith(
            "https://api.oairoute.com/v1/chat/completions"))

    def test_manual_revision_retains_first_seen_and_backup(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for filename in ("policies.json", "practices.json"):
                shutil.copyfile(DATA / filename, root / filename)
            original = read(root / "policies.json")
            policy = dict(original[0], summary=original[0]["summary"] + " 补充原文核验。")
            path = root / "review.json"
            write(path, policy)
            with patch.object(review, "DATA", root), patch.object(review, "LOCAL", root), patch("db.LOCAL", root):
                self.assertTrue(review.save_review(path))
                self.assertEqual(read(root / "policies.json")[0], policy)
                self.assertEqual(read(next((root / "backups").glob("policies-*.json"))), original)
                self.assertFalse(review.save_review(path))
                write(path, dict(policy, first_seen_at="2025-01-01"))
                with self.assertRaises(ValueError):
                    review.save_review(path)


if __name__ == "__main__":
    unittest.main()
