"""Compare the old JSON read/append loop with production history APIs, using synthetic data only."""
import argparse
from datetime import date, datetime
import json
import math
import os
from pathlib import Path
from statistics import median
import sys
import tempfile
from time import perf_counter_ns
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "body" / "jikimao-server" / "src"))
from jikimao_server import chat_history_manager as chat  # noqa: E402
from jikimao_server.memory_scope import atomic_write, history_dir, write_lock  # noqa: E402


def measured(fn, runs):
    costs = []
    for _ in range(runs):
        start = perf_counter_ns()
        fn()
        costs.append((perf_counter_ns() - start) / 1e6)
    return {"median_ms": round(median(costs), 3), "p95_ms": round(sorted(costs)[math.ceil(runs * .95) - 1], 3)}


def legacy_append(path):
    # Reproduce the previous write lock, full parse, pretty dump and fsync/replace.
    with write_lock(path):
        data = json.loads(path.read_text("utf-8"))
        data.append({"role": "human", "timestamp": datetime.now().isoformat(timespec="seconds"), "content": "接着看吧。"})
        atomic_write(path, json.dumps(data, ensure_ascii=False, indent=2))


def legacy_tail(path):
    return [msg for msg in json.loads(path.read_text("utf-8")) if msg["role"] != "metadata"][-24:]


def benchmark(count, runs):
    role, uid = f"test-{count}", "fiction"
    directory = history_dir(role)
    directory.mkdir(parents=True)
    rows = [{"role": "metadata", "timestamp": "2026-02-01T01:20:00"}]
    for i in range(count):
        rows.append({
            "role": "human" if i % 2 == 0 else "ai",
            "name": "小柚" if i % 2 == 0 else "桌宠",
            "timestamp": f"2026-02-{i // 1440 % 28 + 1:02d}T{i // 60 % 24:02d}:{i % 60:02d}:00",
            "content": "蓝色饼干盒里有一枚黄铜指南针。" if i == 1 else f"第{i}句，今天看到路边的花开了，我们回来的时候可以一起去看看。",
        })
    source = json.dumps(rows, ensure_ascii=False, indent=2)
    path = directory.parent / f"baseline-{count}.json"
    old = directory / f"{uid}.json"
    path.write_text(source, "utf-8")
    old.write_text(source, "utf-8")

    def append():
        result = chat.store_message(role, uid, "human", "接着看吧。")
        if result is None:
            raise RuntimeError("append failed")

    copied = measured(append, 1)["median_ms"]
    legacy_append(path)
    assert chat.get_recent_history(role, uid) == rows[-23:] + [chat.get_history(role, uid)[-1]]
    results = {
        "messages": count,
        "runs": runs,
        "fts5": chat.history_search.AVAILABLE,
        "copy_legacy_once_ms": copied,
        "old_append": measured(lambda: legacy_append(path), runs),
        "new_append": measured(append, runs),
        "old_last24": measured(lambda: legacy_tail(path), runs),
        "new_last24": measured(lambda: chat.get_recent_history(role, uid, 24), runs),
        "list": measured(lambda: chat.get_history_list(role), runs),
    }
    assert [r["content"] for r in chat.get_recent_history(role, uid)] == [r["content"] for r in legacy_tail(path)]
    assert len(chat.get_history(role, uid)) == count + runs + 1
    assert old.read_text("utf-8") == source
    assert len(chat.get_history_list(role)) == 1
    if count > 24:
        def match():
            hits = chat.get_matching_history(role, uid, ["黄铜", "指南", "饼干", "石碑", "微光", "牌匾", "竹林", "火车"])
            assert hits == [rows[2]]

        results["older_match_8_terms"] = measured(match, runs)
        if chat.history_search.AVAILABLE:
            with patch.object(chat.history_search, "AVAILABLE", False):
                results["scan_match_8_terms"] = measured(match, runs)
    results["indexed_day"] = measured(
        lambda: chat.get_history_between(role, date(2026, 2, 1), date(2026, 2, 2)), runs,
    )
    results["json_bytes"] = path.stat().st_size
    results["sqlite_bytes"] = (directory / "history.sqlite3").stat().st_size
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sizes", nargs="+", type=int, default=[24, 1024, 10000])
    parser.add_argument("--runs", type=int, default=25)
    args = parser.parse_args()
    if args.runs <= 0 or any(n < 24 for n in args.sizes):
        parser.error("Use sizes >= 24 and at least one run")
    temp = ROOT / ".runtime" / "temp"
    temp.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=temp) as folder, patch.dict(os.environ, {"JIKIMAO_HISTORY_DIR": folder}):
        for size in dict.fromkeys(args.sizes):
            print(json.dumps(benchmark(size, args.runs)), flush=True)


if __name__ == "__main__":
    main()
