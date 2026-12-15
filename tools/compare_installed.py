"""Offline comparison against an installed copy. All writes use isolated synthetic fixtures."""
import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
SERVER = Path("body/jikimao-server")
ROLE = "jikimao_001"


def configure(work, version):
    for key in list(os.environ):
        if key.startswith("JIKIMAO_") or key.endswith("API_KEY"):
            os.environ.pop(key, None)
    for item in ("TEMP", "TMP", "TMPDIR", "TORCH_HOME", "XDG_CACHE_HOME", "HF_HOME"):
        os.environ[item] = str(work)
    os.environ.update(JIKIMAO_MEMORY_DIR=str(work / "memory"), JIKIMAO_HISTORY_DIR=str(work / "chat_history"),
                      JIKIMAO_BUDGET_DB=str(work / "counts.sqlite3"), JIKIMAO_TAP_CACHE=str(work / "taps"),
                      JIKIMAO_DAILY_SUMMARY="0", JIKIMAO_TAP_WARMUP="0", LOGURU_LEVEL="CRITICAL",
                      HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
    if version == "installed":
        location = work / "primary"
        os.environ.update(JIKIMAO_MEMORY_FILE=str(location / "主人的事.md"),
                          JIKIMAO_ANIME_MEMORY_FILE=str(location / "一起看过的番.md"))
    os.chdir(work)


def make_fixture(work, old):
    configure(work, "development")
    sys.path.insert(0, str(ROOT / "tools"))
    import memory_lab
    from jikimao_server import chat_history_manager as history
    from jikimao_server.memory_scope import bind_role, facts_path

    with contextlib.redirect_stdout(io.StringIO()):
        samples = memory_lab.assemble()
    for role in (ROLE, "fish", "studio"):
        folders = old / "chat_history" / role
        folders.mkdir(parents=True)
        with bind_role(role):
            def size(item):
                return len(history.get_history(role, item["uid"]))
            sessions = history.get_history_list(role)
            if sessions:
                uid = max(sessions, key=size)["uid"]
                body = history.export_history_json(role, uid)
            else:
                body = json.dumps([{"role": "metadata"}])
            (folders / "reference.json").write_text(body, "utf-8")
            if role == "fish":
                # The installed app's other roles read the same global facts.
                continue
            location = old / ("primary" if role == ROLE else "third")
            location.mkdir()
            data = facts_path().read_text("utf-8")
            # Give the older implementation the same explicit address as a core fact.
            lines = data.splitlines()
            marker = next(i for i, line in enumerate(lines) if line.startswith("## 核心"))
            lines.insert(marker + 1, "- 主人的姓名是柚井，希望被称作小柚。")
            (location / "主人的事.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
            if role == ROLE:
                (location / "一起看过的番.md").write_text(
                    "# 一起看过的番\n\n- [2026-01-03] 《星灯》第3集，一只纸船飞向钟楼。"
                    "主人猜守门人会回到港口，桌宠猜他会留在月球。\n"
                    "- [2026-01-03] 《星灯外传》第3集，她把红伞送给邻居。\n", encoding="utf-8")
    cases = []
    for case, messages, ok in samples:
        if not ok:
            raise RuntimeError(f"Synthetic prompt failed before comparison: {case.title}")
        # Implementation-specific annotations are not part of the grading.
        checks = [t for t in case.evidence if t not in {"主人上一条发言", "桌宠上一条回复", "请勿拼接"}]
        cases.append(dict(name=case.title, role=case.role, question=case.question, must=checks,
                          absent=case.absent, blank=case.answer == "记不清",
                          positive=case.answer.split("|") if not case.evidence and case.answer != "记不清" else [],
                          system=messages[0]["content"].split("\n", 1)[0]))
        cases[-1]["development"] = score(cases[-1], messages)
    (old / "questions.json").write_text(json.dumps(cases, ensure_ascii=False), encoding="utf-8")
    return cases


def score(case, messages):
    text = json.dumps(messages, ensure_ascii=False)
    expected = case["must"] or case["positive"]
    return {"ok": all(t in text for t in expected) and not any(t in text for t in case["absent"]),
            "chars": len(text), "targets": all(t in text for t in expected),
            "clean": not any(t in text for t in case["absent"])}


def installed_prompts(work):
    from unittest.mock import Mock
    import jikimao_server
    from jikimao_server import jikimao_memory as facts, jikimao_anime_memory as watch
    from jikimao_server.agent.agents.basic_memory_agent import BasicMemoryAgent
    from jikimao_server.agent.input_types import BatchInput, TextData, TextSource

    assert not Path(jikimao_server.__file__).resolve().is_relative_to(ROOT)
    cases = json.loads((work / "questions.json").read_text("utf-8"))
    scores = []
    for case in cases:
        role = case["role"]
        location = work / ("third" if role == "studio" else "primary")
        facts.MEM_FILE = location / "主人的事.md"
        facts._cache["key"] = None
        watch.ANIME_FILE = location / "一起看过的番.md"
        watch.REVIEWS_FILE = location / ".anime_reviews.json"
        watch._cache["key"] = None
        agent = BasicMemoryAgent(llm=Mock(), system=case["system"], live2d_model=Mock())
        agent.set_memory_from_history(role, "reference")
        agent._refresh_long_term_memory()
        frame = BatchInput([TextData(TextSource.INPUT, case["question"])], metadata={"speaker": "owner"})
        messages = [{"role": "system", "content": agent._system}, *agent._to_messages(frame)]
        assert case["question"] in json.dumps(messages, ensure_ascii=False)
        scores.append(score(case, messages))
    return scores


def timings(work, is_old):
    from jikimao_server import chat_history_manager as db
    results = []
    for n in (24, 429, 10000):
        role = "bench" + str(n)
        folder = work / "chat_history" / role
        folder.mkdir(parents=True)
        uid = "synthetic"
        rows = [{"role": "metadata", "timestamp": "2026-02-01T12:00:00"}]
        rows.extend({"timestamp": "2026-02-01T12:00:00", "role": "human" if i % 2 == 0 else "ai",
                     "content": f"这是第{i}条合成聊天，我用温室的新标尺给小树苗量了高度。"} for i in range(n))
        source = folder / (uid + ".json")
        source.write_text(json.dumps(rows, ensure_ascii=False, indent=2), "utf-8")
        if not is_old:
            with db._database(role, write=True) as (cx, directory):
                db._session_for_update(cx, directory, uid)
        assert db.get_history(role, uid) == rows[1:]
        reads, writes = [], []
        for turn in range(16):
            t = perf_counter()
            if is_old:
                items = [r for r in db.get_history(role, uid) if r["role"] != "system" and r["content"].strip()][-24:]
            else:
                items = db.get_recent_history(role, uid, 24)
            r_ms = 1000 * (perf_counter() - t)
            assert len(items) == 24
            text = f"模拟对话，第{turn}次。"
            t = perf_counter()
            db.store_message(role, uid, "human", text)
            w_ms = 1000 * (perf_counter() - t)
            if turn:
                reads.append(r_ms)
                writes.append(w_ms)
        actual = db.get_history(role, uid)
        assert len(actual) == n + 16 and actual[-1]["content"] == text
        results.append(dict(messages=n, runs=15, read_ms=round(statistics.median(reads), 3),
                            append_ms=round(statistics.median(writes), 3)))
    return results


def installed_worker(source, work):
    configure(work, "installed")
    source = source.resolve(strict=True)
    sys.path[:0] = [str(source / SERVER / "src"), str(source / SERVER)]
    private = (source / "记忆", source / SERVER / "chat_history", source / SERVER / "conf.yaml",
               source / "brain", ROOT / "记忆", ROOT / SERVER / "chat_history")

    def offline(event, values):
        if event in {"socket.connect", "socket.getaddrinfo", "subprocess.Popen"}:
            raise PermissionError("Offline test")
        if event == "open" and isinstance(values[0], (str, bytes)):
            path = Path(os.fsdecode(values[0])).absolute()
            if any(path.is_relative_to(folder) for folder in private):
                raise PermissionError("Private data excluded")
            if values[2] & (os.O_CREAT | os.O_WRONLY | os.O_RDWR) and not path.is_relative_to(work):
                raise PermissionError("Writes outside fixture are disabled")

    sys.addaudithook(offline)
    scores = installed_prompts(work)
    timing = timings(work, True)
    (work / "result.json").write_text(json.dumps([scores, timing]), encoding="utf-8")


def compare(source):
    folder = ROOT / ".runtime/temp"
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder) as td:
        work = Path(td)
        installed, dev = work / "installed", work / "dev"
        dev.mkdir()
        installed.mkdir()
        try:
            cases = make_fixture(dev, installed)
            timings_dev = timings(dev, False)
            subprocess.run([sys.executable, "-B", "-I", __file__, str(source), "--worker"],
                           check=True, cwd=installed)
            baseline, timings_old = json.loads((installed / "result.json").read_text("utf-8"))
        finally:
            os.chdir(ROOT)
    assert len(cases) == len(baseline)
    rows = [{**case, "installed": old} for case, old in zip(cases, baseline)]
    results = {}
    for version in ("installed", "development"):
        by_kind = {}
        for group, select in (
            ("overall", lambda r: True),
            ("answerable", lambda r: not r["blank"]),
            ("leave_blank", lambda r: r["blank"]),
            ("same_role", lambda r: r["role"] == ROLE),
            ("other_role", lambda r: r["role"] == "fish"),
            ("dense", lambda r: r["role"] == "studio"),
        ):
            items = [r[version] for r in rows if select(r)]
            by_kind[group] = [sum(int(item["ok"]) for item in items), len(items)]
        results[version] = {"checks": by_kind, "history": timings_old if version == "installed" else timings_dev,
                            "median_chars": statistics.median(r[version]["chars"] for r in rows)}
    results["regressions"] = [r["name"] for r in rows if r["installed"]["ok"] and not r["development"]["ok"]]
    results["improvements"] = [r["name"] for r in rows if not r["installed"]["ok"] and r["development"]["ok"]]
    print(json.dumps(results, ensure_ascii=False))
    return int(bool(results["regressions"]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    src = args.source.resolve(strict=True)
    if src == ROOT or not (src / SERVER / "src/jikimao_server/jikimao_memory.py").is_file():
        parser.error("Provide the path to a separate trusted installation")
    if args.worker:
        work = Path.cwd().resolve()
        if work.name != "installed" or not work.is_relative_to(ROOT / ".runtime/temp"):
            parser.error("Invalid synthetic working directory")
        installed_worker(src, work)
        return 0
    return compare(src)


if __name__ == "__main__":
    raise SystemExit(main())
