"""Synthetic local fact storage and recall timings. Does not call any model."""
import os
from pathlib import Path
from statistics import median
import sys
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "body/jikimao-server/src"))


def evaluate(folder):
    from jikimao_server import jikimao_memory as facts
    from jikimao_server.memory_scope import bind_role
    os.environ.update(JIKIMAO_MEMORY_FILE="", JIKIMAO_MEMORY_DIR=folder, JIKIMAO_MEM_PROFILE_CHARS="400")
    a = [f"测试编号 EV-{k:04} 用的标签是琥珀色" for k in range(240)]
    for name in ("individual", "batch"):
        with bind_role(name):
            begin = perf_counter()
            if name == "individual":
                for item in a:
                    facts.add_fact(item, tag="2025-01-01")
            else:
                facts.append_facts(a, "2025-01-01")
            elapsed = round(1000 * (perf_counter() - begin), 2)
            assert facts.load_facts() == a
            print(name, len(a), "writes ms", elapsed)
    for n in (1000, 10000):
        with bind_role("subjects_" + str(n)):
            records = [f"道具代号 RX-{k:05} 放进第{k + 7:05}号隔间" for k in range(n)]
            begin = perf_counter()
            facts.append_facts(records, "2025-01-01")
            written = perf_counter()
            facts.memory_block()
            ready = perf_counter()
            ms = []
            for i in range(200):
                k = (i * 197) % (n - 160)
                query = f"之前说过 RX-{k:05} 放哪了？"
                start = perf_counter()
                block = facts.memory_block(query)
                ms.append(1000 * (perf_counter() - start))
                assert records[k] in block
            print(n, "cards, 200/200 correct, batch_ms", round(1000 * (written - begin), 2),
                  "build_ms", round(1000 * (ready - written), 2), "median_ms", round(median(ms), 3),
                  "p95_ms", round(sorted(ms)[189], 3))


if __name__ == "__main__":
    base = ROOT / ".runtime/temp"
    base.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=base) as temp, patch.dict(os.environ):
        for name in tuple(os.environ):
            if name.startswith("JIKIMAO_"):
                del os.environ[name]
        evaluate(temp)
