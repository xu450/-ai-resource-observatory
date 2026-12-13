import re
from collections import Counter
import json
import tempfile
import sys
from pathlib import Path

from openpyxl import load_workbook
from playwright.sync_api import sync_playwright, expect

base = sys.argv[1].rstrip("/") + "/" if len(sys.argv) > 1 else "http://127.0.0.1:8765/"
Path(".local").mkdir(exist_ok=True)
errors = []
http_errors = []
with sync_playwright() as playwright, tempfile.TemporaryDirectory() as folder:
    browser = playwright.chromium.launch()
    page = browser.new_page(accept_downloads=True, viewport={"width": 1440, "height": 1000})
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("console", lambda message: errors.append(message.text) if message.type == "error" else None)
    page.on("response", lambda response: http_errors.append(response.url) if response.status >= 400 else None)
    page.goto(base, wait_until="networkidle")
    expect(page.locator(".metric")).to_have_count(6)
    page.screenshot(path=".local/desktop-preview.png", full_page=True)
    for route in ("cn-government","cn-university","world-government","world-university","updates","statistics","downloads","methods"):
        page.goto(f"{base}#{route}")
        expect(page.locator("main h1")).to_be_visible()
    records = page.request.get(f"{base}downloads/records.json").json()
    categories = page.request.get(f"{base}observatory.json").json()["categories"]
    for category, name in categories.items():
        page.goto(f"{base}#{category}")
        expected = sum(row["category"] == category for row in records)
        expect(page.locator("#results tbody tr")).to_have_count(expected)
        unit = "份政策资料" if category == "cn-government" else "条资料"
        expect(page.locator("#result-count")).to_have_text(f"{expected} {unit}")
    page.goto(f"{base}#home")
    expect(page.locator(".metric").filter(has_text="正式收录").locator("strong")).to_have_text(str(len(records)))
    routing = page.request.get(f"{base}downloads/monitoring.json").json()["routing"]
    for label, value in [("监测线索", len({d["url"] for d in routing})),
                         ("待人工复核", sum(d["route"] == "待人工复核" for d in routing))]:
        card = page.locator(".metric").filter(has=page.get_by_text(label, exact=True))
        expect(card.locator("strong")).to_have_text(str(value))
    page.goto(f"{base}#statistics")
    chart = page.locator("section.panel").filter(has=page.get_by_role("heading", name="四大专题", exact=True))
    for category, name in categories.items():
        expected = sum(row["category"] == category for row in records)
        expect(chart.locator("li").filter(has_text=name).locator(".value")).to_have_text(str(expected))
    domestic = [row for row in records if row["category"] == "cn-government"]
    for title, expected in (
        ("省际政策覆盖", Counter(row["province"] for row in domestic if row["province"])),
        ("政策工具结构", Counter(tool for row in records for tool in set(row["instrument_type"]))),
    ):
        panel = page.locator("section.panel").filter(has=page.get_by_role("heading", name=title, exact=True))
        actual = dict(zip(panel.locator("li > span:first-child").all_text_contents(),
                          map(int, panel.locator(".value").all_text_contents())))
        assert actual == expected, title
    page.goto(f"{base}#cn-government")
    for level, expected in Counter(row["level"] for row in domestic).items():
        page.locator("select[name=level]").select_option(level)
        expect(page.locator("#result-count")).to_have_text(f"{expected} 份政策资料")
    page.locator("select[name=level]").select_option("")
    page.get_by_role("link", name="国内政府政策").click()
    expect(page.locator("#results tbody tr").first).to_be_visible()
    page.locator("select[name=region]").select_option("上海市")
    page.get_by_role("searchbox").fill("模塑申城")
    page.locator("select[name=instrument]").select_option("模型券")
    expect(page.locator("#results tbody tr")).to_have_count(1)
    page.locator("[name=group]").check()
    expect(page.locator(".group h3")).to_have_text("上海市")
    sort = page.get_by_role("button", name="发布日期")
    sort.click()
    expect(sort.locator("..")).to_have_attribute("aria-sort", "ascending")
    page.get_by_role("button", name="2026年度上海市").click()
    expect(page.get_by_role("dialog")).to_be_visible()
    expect(page.get_by_role("dialog").get_by_text("同一政策的文件与版本")).to_be_visible()
    expect(page.get_by_role("dialog").get_by_role("link", name="官方原文")).to_have_attribute("href", re.compile(r"^https://www\.shanghai\.gov\.cn"))
    page.keyboard.press("Escape")
    expect(page.get_by_role("dialog")).not_to_be_visible()
    for label, ext in (("CSV", "csv"), ("Excel", "xlsx"), ("JSON", "json")):
        with page.expect_download() as event:
            page.get_by_role("button", name=f"导出 {label}").click()
        path = Path(folder) / f"filtered.{ext}"
        event.value.save_as(path)
        if ext == "csv":
            assert len(path.read_text(encoding="utf-8-sig").splitlines()) == 2
        elif ext == "json":
            assert json.loads(path.read_text())[0]["record_id"] == "shanghai-2026-248"
        else:
            book = load_workbook(path)
            assert book.active["A2"].value == "shanghai-2026-248"
            assert len(list(book.active.values)) == 2
    page.get_by_role("link", name="下载数据").click()
    for label in ("下载 CSV", "下载 Excel", "下载 JSON", "下载数据字典"):
        with page.expect_download() as event:
            page.get_by_role("link", name=label, exact=True).click()
        assert not event.value.failure()
    mobile = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
    mobile.on("pageerror", lambda error: errors.append(str(error)))
    mobile.goto(base, wait_until="networkidle")
    expect(mobile.locator(".metric")).to_have_count(6)
    mobile.screenshot(path=".local/mobile-preview.png", full_page=True)
    for route in ("home", "cn-government", "updates", "statistics"):
        mobile.goto(f"{base}#{route}")
        expect(mobile.locator("main h1")).to_be_visible()
        assert mobile.evaluate("document.documentElement.scrollWidth === window.innerWidth"), route
    assert not errors, errors
    assert not http_errors, http_errors
    browser.close()
print("Chromium 桌面和移动验收通过：九栏目、子路径、筛选、分组、排序、详情、全部下载和控制台")
