"""Shared project paths, data I/O and provenance helpers."""

import contextlib
import csv
import fcntl
import hashlib
import json
import os
import re
import tempfile
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from zoneinfo import ZoneInfo


ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
LOCAL = ROOT / ".local"
CHINA = ZoneInfo("Asia/Shanghai")
CATEGORIES = {
    "cn-government": "国内政府政策资料",
    "cn-university": "国内高校实践",
    "world-government": "国外政府政策与实践",
    "world-university": "国外高校及科研机构实践",
}
VERIFIED = "已核验"
HISTORICAL = "历史政策"
IMPORTED = "已有资料导入"
SOURCE_TYPES = {"官方原文", "全文转发", "机构公告", "权威媒体报道", "其他公开来源", "来源待补充"}


def now():
    return datetime.now(CHINA).isoformat(timespec="seconds")


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def dump(value):
    return json.dumps(value, ensure_ascii=False, indent=2) + "\n"


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, delete=False
    ) as output:
        temporary = Path(output.name)
        try:
            output.write(dump(value))
            output.flush()
            os.fsync(output.fileno())
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


@contextlib.contextmanager
def update_lock():
    LOCAL.mkdir(exist_ok=True)
    with (LOCAL / "database.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def clip(text, limit):
    return text[:limit]


def normalize_url(url):
    parts = urlsplit(url.strip())
    if parts.scheme not in {"http", "https"} or not parts.hostname or parts.username or parts.password:
        raise ValueError("链接必须为无凭据的公开 HTTP(S) URL")
    if parts.port not in {None, 80, 443}:
        raise ValueError("仅支持标准 HTTP(S) 端口")
    query = sorted((key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True)
                   if not key.lower().startswith("utm_") and key.lower() not in {"fbclid", "gclid"})
    return urlunsplit((parts.scheme, parts.hostname.lower(), parts.path or "/", urlencode(query), ""))


def fields():
    with (DATA / "dictionary.csv").open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def records():
    return [ordered_record(row) for name in ("policies.json", "practices.json") for row in read(DATA / name)]


def ordered_record(values):
    names = [field["field"] for field in fields()]
    extras = values.keys() - set(names)
    if extras:
        raise ValueError(f"数据字典未定义字段 {sorted(extras)}")
    return {name: values.get(name) for name in names}


def safe_csv_cell(value):
    if isinstance(value, (dict, list)):
        value = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    if isinstance(value, str) and (re.match(r"^[\s\ufeff]*[=+@\-＝＋＠－]", value) or value.startswith(("\t", "\r", "\n"))):
        return "'" + value
    return value
