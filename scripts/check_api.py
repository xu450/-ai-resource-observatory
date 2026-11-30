"""Bounded DeepSeek structured-output check; credentials stay in Actions."""

import json
import os
import re
import sys
import time
from urllib.parse import urlsplit

import requests


def run():
    base = os.environ.get("MICU_BASE_URL", "").rstrip("/")
    model = os.environ.get("MICU_MODEL", "")
    key = os.environ.get("MICU_API_KEY", "")
    parts = urlsplit(base)
    if (parts.scheme != "https" or parts.hostname != "www.micuapi.ai" or
        parts.path != "/v1" or parts.query or parts.fragment or parts.username or
        parts.password or parts.port not in (None, 443) or not key or not model):
        print("DeepSeek 配置不完整或地址无效")
        return 1
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json",
               "User-Agent": "AI-Resource-Accessibility-Observatory/1.0"}
    prompt = ("仅输出 JSON 对象，字段 institution、target_group、token_quota、quota_period、"
              "support_method、funding_source。额度用整数，未披露用 null。"
              "某大学面向全校师生免费开放大模型API，每人每周提供1亿Token初始额度。经费来源未披露。")
    for attempt in range(2):
        started = time.monotonic()
        try:
            response = requests.post(
                base + "/chat/completions", headers=headers,
                json={"model": model, "messages": [{"role": "user", "content": prompt}],
                      "max_tokens": 1024, "temperature": 0,
                      "response_format": {"type": "json_object"}},
                timeout=(10, 90), allow_redirects=False,
            )
        except requests.RequestException as exc:
            print("网络故障", type(exc).__name__)
            return 1
        print(f"JSON Mode 第 {attempt + 1} 次：HTTP {response.status_code}，耗时 {time.monotonic()-started:.2f} 秒")
        if response.status_code != 200:
            print("JSON Mode 请求未通过，未重试认证或协议错误。")
            return 1
        try:
            payload = response.json()
            choice = payload["choices"][0]
            message = choice["message"]
            usage = payload.get("usage") or {}
            print("finish_reason", choice.get("finish_reason"))
            print("响应结构", json.dumps({"message字段": sorted(message), "最终回答类型": type(message.get("content")).__name__,
                                     "含推理字段": bool(message.get("reasoning_content") or message.get("reasoning"))}, ensure_ascii=False))
            print("Token 用量", json.dumps({k: usage[k] for k in ("prompt_tokens","completion_tokens","total_tokens","completion_tokens_details") if k in usage}, ensure_ascii=False))
            content = message.get("content") or ""
            content = re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$", "", content)
            result = json.loads(content)
            target = json.dumps(result.get("target_group"), ensure_ascii=False).lower()
            method = json.dumps(result.get("support_method"), ensure_ascii=False).lower()
            period = str(result.get("quota_period", "")).lower()
            checks = {"六个字段": all(k in result for k in ("institution","target_group","token_quota","quota_period","support_method","funding_source")),
                      "机构未虚构": result.get("institution") is None or "大学" in str(result.get("institution")),
                      "师生": ("师" in target or "教师" in target) and "生" in target,
                      "免费API": ("免费" in method or "free" in method) and "api" in method,
                      "额度": result.get("token_quota") == 100000000,
                      "每周": "周" in period or "week" in period,
                      "经费未披露": result.get("funding_source") is None}
            print("字段校验", json.dumps(checks, ensure_ascii=False))
            return 0 if all(checks.values()) and choice.get("finish_reason") != "length" else 1
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            print("最终回答截断或 JSON 格式无效" + ("，再试一次" if attempt == 0 else ""))
    return 1


if __name__ == "__main__":
    print("Gemini 令牌分组无法由 GitHub Secret 判断；服务商公开文档未确认此配置允许自定义 API 或非交互自动化，跳过调用与搜索。")
    sys.exit(run())
