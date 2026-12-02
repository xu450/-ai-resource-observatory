"""Search Tavily for public policy evidence without exposing credentials."""

from datetime import datetime, timedelta, timezone
import os
import time

import requests

URL = "https://api.tavily.com/search"


def search(query, depth="basic", days=None):
    key = os.environ.get("TAVILY_API_KEY")
    if not key:
        raise ValueError("TAVILY_API_KEY 未配置")
    payload = {"query": query, "search_depth": depth, "max_results": 10,
               "auto_parameters": False, "include_usage": True, "include_answer": False}
    if days:
        payload["start_date"] = (datetime.now(timezone.utc).date() - timedelta(days=days)).isoformat()
    headers = {"Authorization": "Bearer " + key, "Content-Type": "application/json"}
    response = requests.post(URL, json=payload, headers=headers, timeout=(10, 50), allow_redirects=False)
    if response.status_code != 200:
        raise ValueError(f"Tavily HTTP {response.status_code}")
    result = response.json()
    if not isinstance(result.get("results"), list):
        raise ValueError("Tavily 响应结构异常")
    return result


def benchmark():
    queries = [
        ("国内政府开放", "算力券 模型券 人工智能 补贴 政策 2026 申报"),
        ("国内高校开放", "高校 师生 免费 大模型 API 每周 Token 额度 2026"),
        ("复旦定向", "复旦大学 2026 11月 每周 1亿 Token 免费 API"),
        ("国外政府开放", "government AI compute credits grant public research 2026"),
        ("国外高校开放", "university students faculty free AI API credits access 2026"),
        ("德语开放", "Universität kostenlose KI Sprachmodelle Studierende Zugang"),
        ("日语开放", "大学 学生 教職員 生成AI 無料 利用 API"),
        ("西语开放", "universidad acceso gratuito inteligencia artificial estudiantes"),
    ]
    failures = 0
    for name, query in queries:
        started = time.monotonic()
        try:
            result = search(query)
            print(f"查询 {name} | 用时 {time.monotonic()-started:.2f} 秒 | 返回 {len(result['results'])} 条 | 用量 {result.get('usage', '未返回')}")
            for item in result["results"][:10]:
                url = item.get("url", "")
                if url.startswith(("https://", "http://")):
                    print("  ", str(item.get("title", ""))[:120].replace("\n", " "), url[:400])
        except (ValueError, requests.RequestException):
            print(f"查询 {name} | 请求失败")
            failures += 1
    return failures


if __name__ == "__main__":
    raise SystemExit(1 if benchmark() else 0)
