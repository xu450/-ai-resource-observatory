import re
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
    expect(page.locator(".metric")).to_have_count(4)
    page.screenshot(path=".local/desktop-preview.png", full_page=True)
    for route in ("cn-government","cn-university","world-government","world-university","updates","statistics","downloads","methods"):
        page.goto(f"{base}#{route}")
        expect(page.locator("main h1")).to_be_visible()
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
    expect(mobile.locator(".metric")).to_have_count(4)
    mobile.screenshot(path=".local/mobile-preview.png", full_page=True)
    for route in ("home", "cn-government", "updates", "statistics"):
        mobile.goto(f"{base}#{route}")
        expect(mobile.locator("main h1")).to_be_visible()
        assert mobile.evaluate("document.documentElement.scrollWidth === window.innerWidth"), route
    assert not errors, errors
    assert not http_errors, http_errors
    browser.close()
print("Chromium 桌面和移动验收通过：九栏目、子路径、筛选、分组、排序、详情、全部下载和控制台")
