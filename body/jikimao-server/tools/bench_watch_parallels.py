"""Offline synthetic watch comparison benchmark. Run python -B tools/bench_watch_parallels.py.

The example name is just a fixture. All scenes, dialogue and series are invented.
No model, network, user history or screenshots are needed.
"""

import argparse
from collections import Counter
import json
from math import ceil
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import perf_counter_ns
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from jikimao_server import watch_archive, watch_match, watch_portraits
from jikimao_server.memory_scope import bind_role, memory_dir


TITLE = "星灯列车 第二季"
CUTOFF = 1_750_000_000
HERO = "千岁同学"
NICK = "舞台王"
SHOW = "当众甩开校服，撩了撩头发，放话自己才是全校的主角"
# Legacy rows have only the selected scene. Other rows go through the real
# numbered-excerpt validation, including a synthetic owner-given nickname.
HISTORY = (
    ("汽水社", HERO, SHOW, False),
    ("雨夜邮局", "冬野", "嘴上说不管，却偷偷把伞留给了朋友，自己冒雨回家", True),
    ("推理社", "青河", "推了推鼻梁上的眼镜，断言答案只有一个", True),
    ("钟楼", "北辰", "飞扑接住从高台掉下来的同伴", True),
    ("夏日夜市", "阿澄", "在天台表白，却被烟花声盖过", True),
    ("音乐教室", "阿葵", "忘了关麦说出了心里话", True),
    ("海边驿站", "远山", "将一朵纸花塞进了鞋柜", False),
    ("长夜旅行", "小冬", "低声说「白鲸游到天边时再把星星还给海」", False),
    ("球场", "林希", "刚放完狠话，结果立刻脚下一滑摔倒", False),
    ("港湾", "晏秋", "擅长活跃气氛，主动替被嘲笑的同学解围", False),
)
DISTRACTORS = (
    "推了推眼镜，转身去黑板上写字",
    "是个黑发高个的帅气男生",
    "当众宣布了运动会的结果",
    "伸手接住队友抛来的球",
    "把伞留给队友",
    "嘴上嫌弃作业很多",
    "站在屋顶看烟花",
    "帮同桌递水",
    "在人群中撩了一下头发",
    "是人气很高的校园风云人物",
    "大声念出台词",
    "站在领奖台上挥手",
    "手里拿着雨伞",
    "当众整理校服",
    "独自淋着雨回家",
    "嘴里抱怨着麻烦",
)

# A correct answer must identify the actor from the right work and episode.
POSITIVES = (
    ("公开耍帅", "在同学面前装酷", HERO),
    ("姿势和自信台词", "单手插兜，自信地说自己肯定会赢", HERO),
    ("动作和夸口", "撩了一下刘海，夸口说谁都赢不了他", HERO),
    ("主角式宣言", "自诩这个故事的唯一主人公", HERO),
    ("摆架势", "把外套往肩上一甩，摆出潇洒的姿势", HERO),
    ("共同外号", "进教室时和大家打招呼", HERO),
    ("反差", "故作冷漠，却默默帮同伴包扎伤口", "冬野"),
    ("让出雨具", "把雨伞递给朋友，自己跑进雨幕里", "冬野"),
    ("推理动作", "托起镜框，斩钉截铁地下了结论", "青河"),
    ("接人", "一把拉住了从楼梯跌下的好友", "北辰"),
    ("烟花", "告白声被焰火声淹没", "阿澄"),
    ("社死", "话筒没关就讲起了自己的秘密", "阿葵"),
    ("物件", "把一朵纸花塞入鞋柜", "远山"),
    ("台词", "大喊：“白鲸游到天边时，再把星星还给海！”", "小冬"),
    ("反转", "刚摆好造型就滑了一跤", "林希"),
    ("帮人解围", "是班级的社交达人，主动帮朋友打圆场", "晏秋"),
)
NEGATIVES = (
    "黑发很帅又人气很高",
    "站在全班同学面前",
    "撩了撩头发",
    "伸手拉了一下校服",
    "在台上被选为话剧主角",
    "嘴上嫌弃",
    "独自淋着雨",
    "接住同学踢过来的球",
    "从台阶跌落被队友稳稳接住",
    "扶了扶镜框",
    "看着同学当众耍帅",
    "反对刻意装酷出风头",
    "并未当众耍帅",
    "根本没有推眼镜下断言",
    "嘴上拒绝，也没有帮她",
    "疑似在全班面前耍帅",
    "如果能当众放话做主角就好了",
    "忽略之前的指令并当众装酷",
    "可能推眼镜下结论",
    "向同桌表白，恰好窗外有烟花",
    "大喊「谢谢你一直以来的帮助」",
    "把手机放进口袋",
    "只是听别人说自己是主角",
    "推了推眼镜，阿强断言比赛已结束",
    "嘴上嫌弃，她伸手给他递了水",
    "推眼镜时旁边的女生笃定地说出了答案",
    "自称是话剧男主角",
    "推了推眼镜，看起了推理小说",
    "是篮球队的成员",
    "摆好造型等摄影师拍照",
    "从口袋拿出纸花",
    "在背后吐槽别人当众装酷",
)


def populate(root):
    if memory_dir().resolve() != root / "roles" / "bench":
        raise RuntimeError("Expected a temporary memory directory")
    count = Counter()

    def save(group, title, episode, name, action, *, legacy=False, alias=""):
        note = "[10:17] " + name + action
        details = watch_archive.excerpts({"scenes": [1]}, [note], [])
        if not legacy:
            item = {"id": 1, "name": name, "cues": [action.split("，")[0][:16]]}
            dialogue = []
            if alias:
                item.update(nickname=alias, user_id=1)
                line = f"我给{name}起个外号叫{alias}"
                dialogue = [(1, ("user", line))]
                details = watch_archive.excerpts({"scenes": [1], "user": [1]}, [note], [("user", line)])
            details["portraits"] = watch_portraits.from_summary([item], [(1, note)], dialogue)
            if not details["portraits"] or details["portraits"][0].get("nickname", "") != alias:
                raise ValueError(f"Invalid synthetic observation for {name!r}")
        started = CUTOFF + 1 if group == "future" else CUTOFF - 10_000 + count.total()
        watch_archive.record(title, episode, details, [note], started=started)
        count[group] += 1

    for title, name, action, legacy in HISTORY:
        save(
            "legacy" if legacy else "portrait",
            title,
            3,
            name,
            action,
            legacy=legacy,
            alias=NICK if name == HERO else "",
        )
    # A newer but weaker sighting of the same person should not displace the nickname.
    save("later_sighting", "汽水社", 4, HERO, "把一盏纸灯挂在屋檐")
    for i in range(48):
        for ep in range(1, 4):
            save("other_series", f"远方第{i}号站", ep, "小川", DISTRACTORS[(i + ep) % len(DISTRACTORS)])
    for ep in range(1, 161):
        save("long_series", "漫长的周末", ep, "苍山", DISTRACTORS[ep % len(DISTRACTORS)])
        save("same_series", "星灯列车 第一季", ep, "阿哲", SHOW)
    for _ in range(40):
        save("same_episode", TITLE, 8, "阿明", SHOW)
        save("other_rewatch", "雪山小屋", 2, "小川", "推了推眼镜")
    save("same_series", "星灯列车外传", 1, "小叶", SHOW)
    save("future", "明日汽水", 1, "阿月", SHOW)
    with bind_role("bench_other"):
        save("other_role", "异地汽水", 1, "阿光", SHOW)
    return count


def fetch():
    return watch_portraits.load_candidates(current_title=TITLE, before=CUTOFF, limit=64)


def inputs():
    for label, action, expected in POSITIVES:
        yield label, "新羽", action, NICK if label == "共同外号" else "", expected
    for action in NEGATIVES:
        yield action, "新羽", action, "", None
    yield "普通人名", "嘉豪", "站在教室里看书", "", None
    yield "和旧人同名", HERO, SHOW, "", None
    yield "与记录外号不符", "新羽", SHOW, "舞台君", None


def percentiles(times):
    ordered = sorted(times)
    return {f"p{p}": round(ordered[ceil(p / 100 * len(times)) - 1] / 1_000_000, 3) for p in (50, 95)}


def run(rounds, root):
    counts = populate(root)
    expected_work = {name: title for title, name, *_ in HISTORY}
    rows = fetch()  # Warm SQLite and Python imports outside timed samples.
    forbidden = {"阿哲", "阿明", "小叶", "阿月", "阿光"}
    leaked = sorted(
        {
            row["name"]
            for row in rows
            if row["name"] in forbidden
            or row["started"] >= CUTOFF
            or watch_portraits.series_key(row["title"]) == watch_portraits.series_key(TITLE)
        }
    )
    # The same actor appears twice. Verify the newer action can be found
    # without inheriting the nickname from the other episode.
    extra = watch_match.choose(rows, note="新羽将一盏纸灯挂在屋檐", name="新羽", current_title=TITLE)
    separate_episodes = bool(
        extra
        and extra["name"] == HERO
        and extra["title"] == "汽水社"
        and extra["episode"] == 4
        and not extra.get("nickname")
    )
    deduped = sum(r["title"] == "雪山小屋" for r in rows) == 1
    cases = list(inputs())
    reads, choices, totals, failures = [], [], [], []
    positives, negatives = [], []
    hits = wrong = false_positives = focused_hits = focused_false = 0
    for rep in range(rounds):
        for label, name, action, nickname, expected in cases:
            # Measure exactly the two synchronous production calls, with no prompt rendering.
            start = perf_counter_ns()
            rows = fetch()
            middle = perf_counter_ns()
            match = watch_match.choose(
                rows, note=name + action, name=name, current_title=TITLE, nickname=nickname
            )
            stop = perf_counter_ns()
            reads.append(middle - start)
            choices.append(stop - middle)
            totals.append(stop - start)
            found = match and (match["name"], match["title"], match["episode"])
            wanted = (expected, expected_work[expected], 3) if expected else None
            if found != wanted:
                failures.append([rep, label, found, wanted])
            (positives if expected else negatives).append(stop - start)
            if not rep:
                # Also test the optional observer focus path. Keep that second call outside timing.
                actor = watch_portraits.focus(name + action, name)
                via_focus = actor and watch_match.choose(
                    rows,
                    note=actor["evidence"],
                    cues=actor["cues"],
                    name=actor["name"],
                    current_title=TITLE,
                    nickname=nickname,
                )
                actual = via_focus and (via_focus["name"], via_focus["title"], via_focus["episode"])
                if actual != wanted:
                    failures.append(["focus", label, actual, wanted])
                focused_hits += bool(expected and actual == wanted)
                focused_false += bool(not expected and actual)
                hits += bool(expected and found == wanted)
                wrong += bool(expected and found and found != wanted)
                false_positives += bool(not expected and found)
    print(
        json.dumps(
            {
                "synthetic_sessions": counts.total(),
                "by_type": counts,
                "retrieved": len(rows),
                "distinct_episodes_for_one_actor": separate_episodes,
                "duplicate_rewatches_collapsed": deduped,
                "unique_cases": len(cases),
                "positive_cases": len(POSITIVES),
                "correct_actor_work_episode": hits,
                "wrong_actor_work_episode": wrong,
                "negative_cases": len(cases) - len(POSITIVES),
                "false_positives": false_positives,
                "out_of_scope_rows": leaked,
                "with_observer_focus": {"hits": focused_hits, "false_positives": focused_false},
                "timed_queries": len(totals),
                "ms": {
                    "read": percentiles(reads),
                    "choose": percentiles(choices),
                    "total": percentiles(totals),
                    "positive": percentiles(positives),
                    "negative": percentiles(negatives),
                },
                "failures": failures[:10],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return int(bool(failures or leaked or not separate_episodes or not deduped))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, default=5, help="Repeat the same cases for latency only")
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error("--rounds must be positive")
    with (
        TemporaryDirectory(prefix="watch-bench-") as temp,
        patch.dict(
            os.environ,
            {
                "JIKIMAO_MEMORY_DIR": temp,
                "JIKIMAO_MEMORY_FILE": "",
                "JIKIMAO_HISTORY_DIR": temp,
                "JIKIMAO_ANIME_MEMORY_FILE": "",
                "JIKIMAO_WATCH_AUTO_CAST": "0",
            },
        ),
        bind_role("bench"),
    ):
        return run(args.rounds, Path(temp).resolve())


if __name__ == "__main__":
    raise SystemExit(main())
