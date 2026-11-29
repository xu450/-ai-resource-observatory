"""Save one or more records independently reviewed against primary sources."""

import argparse
from pathlib import Path
from uuid import uuid4

from db import DATA, LOCAL, now, ordered_record, read, update_lock, write
from validate import validate


def save_review(path):
    supplied = read(path)
    supplied = supplied if isinstance(supplied, list) else [supplied]
    if not supplied:
        raise ValueError("没有需要保存的正式记录")
    with update_lock():
        current = {name: read(DATA / (name + ".json")) for name in ("policies", "practices")}
        replacement = {}
        bucket = None
        for entry in supplied:
            record = ordered_record(entry)
            if record["record_id"] in replacement:
                raise ValueError("同一批校订不能重复提交记录编号")
            replacement[record["record_id"]] = record
            wanted = "policies" if (record["category"] or "").endswith("-government") else "practices"
            if bucket and bucket != wanted:
                raise ValueError("政府和高校文件分别校订，确保每次保存可原子完成")
            bucket = wanted
        old = current[bucket]
        keep = {row["record_id"]: row for row in old}
        for key, row in replacement.items():
            if key in keep and keep[key]["first_seen_at"] != row["first_seen_at"]:
                raise ValueError(f"{key} 首次发现日期必须保留")
        updated = list((keep | replacement).values())
        other = current["practices" if bucket == "policies" else "policies"]
        validate(official=other + updated)
        if updated == old:
            return False
        stamp = now().replace(":", "-")
        write(LOCAL / "backups" / f"{bucket}-{stamp}-{uuid4().hex[:8]}.json", old)
        write(DATA / (bucket + ".json"), updated)
    return True


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reviewed_file", type=Path)
    args = parser.parse_args()
    try:
        print("已校验并保存正式数据库" if save_review(args.reviewed_file) else "没有数据变化")
    except (ValueError, KeyError, TypeError, OSError) as exc:
        raise SystemExit(f"校订失败：{exc}") from exc
