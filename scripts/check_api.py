"""Run two bounded Micu DeepSeek checks without exposing credentials."""

import json
import os
import sys
import time
from urllib.parse import urlsplit

import requests

PROMPTS = [
    ("基础连通性", "请仅回复 API_OK。"),
    ("结构化提取", """提取下列文字，只输出一个JSON对象，字段为 institution、target_group、token_quota、quota_period、support_method、funding_source。未披露值用null，token_quota用整数。
某大学面向全校师生免费开放大模型API，每人每周提供1亿Token初始额度。经费来源未披露。"""),
]


def run():
    base = os.environ.get("MICU_BASE_URL", "").rstrip("/")
    model = os.environ.get("MICU_MODEL", "")
    key = os.environ.get("MICU_API_KEY", "")
    parts = urlsplit(base)
    if parts.scheme != "https" or parts.hostname != "www.micuapi.ai" or parts.path != "/v1" or parts.query or parts.fragment or parts.username or parts.password or parts.port not in (None, 443):
        print("配置错误：MICU_BASE_URL 应为米醋官方 HTTPS 地址并以 /v1 结尾。")
        return 1
    if not key or not model:
        print("配置错误：MICU_API_KEY 或 MICU_MODEL 缺失。")
        return 1
    # Never follow redirects with credentials.
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json",
               "User-Agent": "AI-Resource-Accessibility-Observatory/1.0"}
    print(f"DeepSeek 模型配置：{model}")
    ok = True
    for label, prompt in PROMPTS:
        started = time.monotonic()
        try:
            response = requests.post(
                base + "/chat/completions", headers=headers,
                json={"model": model, "messages": [{"role": "user", "content": prompt}],
                      "max_tokens": 180, "temperature": 0},
                timeout=(10, 60), allow_redirects=False,
            )
        except requests.RequestException as exc:
            print(f"{label}：网络请求失败（{type(exc).__name__}），耗时 {time.monotonic()-started:.2f} 秒")
            ok = False
            continue
        print(f"{label}：HTTP {response.status_code}，耗时 {time.monotonic()-started:.2f} 秒")
        if response.status_code != 200:
            print("请求未成功。请检查认证、模型名称、分组及服务端状态。")
            ok = False
            continue
        try:
            payload = response.json()
            content = payload["choices"][0]["message"]["content"]
            usage = payload.get("usage") or {}
            print("Token 用量：", json.dumps({k: usage[k] for k in ("prompt_tokens", "completion_tokens", "total_tokens") if isinstance(usage.get(k), int)}, ensure_ascii=False))
            if label == "基础连通性":
                passed = isinstance(content, str) and content.strip() == "API_OK"
                print("响应内容：", "API_OK" if passed else "未精确返回 API_OK")
            else:
                text = content.strip()
                if text.startswith("```"):
                    text = text.split("\n", 1)[1].rsplit("```", 1)[0].strip()
                result = json.loads(text)
                quota = result.get("token_quota")
                period = str(result.get("quota_period", "")).lower()
                funding = result.get("funding_source")
                passed = quota == 100000000 and any(x in period for x in ("周", "week")) and funding is None
                print("字段校验：", json.dumps({
                    "包含六个字段": all(k in result for k in ("institution", "target_group", "token_quota", "quota_period", "support_method", "funding_source")),
                    "Token额度正确": quota == 100000000,
                    "周期为每周": any(x in period for x in ("周", "week")),
                    "经费来源为空": funding is None,
                }, ensure_ascii=False))
                passed = passed and all(k in result for k in ("institution", "target_group", "support_method"))
            ok = ok and passed
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            print("响应无法解析为预期格式。")
            ok = False
    print("Gemini：文档将 vip_3_anti 限定于 Antigravity 官方客户端及 Gemini CLI，自定义程序测试已跳过。")
    print("联网搜索：当前接口未确认支持并允许本程序使用搜索工具，已跳过。")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(run())
