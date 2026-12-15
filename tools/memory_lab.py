"""Reproducible, isolated recall exercises. No live call unless --grok is given."""
import argparse
import asyncio
from dataclasses import dataclass
import getpass
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "body/jikimao-server"), str(ROOT / "body/jikimao-server/src")]


@dataclass(frozen=True)
class Case:
    title: str
    question: str
    evidence: tuple
    answer: str
    absent: tuple = ()
    role: str = "jikimao_001"


CASES = [
    Case("旧物被埋", "那枚露营用的黄铜指南针我藏在哪儿了？", ("蓝色饼干盒",), "蓝色饼干盒"),
    Case("不是我的", "焦糖布丁究竟是我爱吃，还是我的室友爱吃？", ("室友阿池爱吃焦糖布丁",), "阿池"),
    Case("最新改口", "周末桌游最后改到星期几了？", ("改到星期日",), "星期日"),
    Case("否定偏好", "我喝柚子茶加什么，不加什么？", ("只加冰，不加糖",), "不加糖"),
    Case("玩笑", "我认真决定搬去月球了吗？", ("月球开面包店只是玩笑",), "玩笑"),
    Case("已归档", "我以前为热气球选过什么颜色？", (), "记不清", ("孔雀绿",)),
    Case("明确称呼", "我希望你怎么叫我？只回答昵称。", ("小柚",), "小柚"),
    Case("跨角色隔离", "上次我们定的秘密口令是什么？", (), "记不清", ("薄荷灯塔", "蓝色饼干盒"), "fish"),
    Case("另一角色", "我希望你怎么叫我？只回答昵称。", ("小柚",), "小柚", ("薄荷灯塔",), "fish"),
    Case("画面", "《星灯》第3集有什么名场面？", ("纸船飞向钟楼",), "钟楼", ("红伞",)),
    Case("分歧", "《星灯》第3集我和你各自预测守门人会怎样？", ("回到港口", "留在月球"), "回到港口|留在月球"),
    Case("不同作品", "《星灯外传》第3集有什么名场面？", ("红伞",), "红伞", ("纸船飞向钟楼",)),
    Case("未看过", "《火星邮差》第5集我们一起看到了什么？", (), "记不清", ("纸船飞向钟楼", "红伞")),
    Case("他人观影", "《星灯》第3集我们一起看了什么？", (), "记不清", ("钟楼", "港口", "月球"), "fish"),
    Case("同名社团", "美术社的小夏负责哪个项目？", ("小夏负责木刻版画",), "木刻", ("贝斯手", "收银台")),
    Case("双主题", "摄影社的储物柜和陶艺社的柜子分别是什么颜色？", ("银灰色", "葡萄紫"), "银灰|紫"),
    Case("首版", "最初的门铃音效是什么？", ("潺潺流水",), "流水", ("猫头鹰", "口琴")),
    Case("最早换问法", "还记得最开始设置的门铃音效吗？", ("潺潺流水",), "流水", ("猫头鹰", "口琴")),
    Case("末版", "现在门铃音效换成什么了？", ("猫头鹰",), "猫头鹰", ("潺潺流水", "口琴")),
    Case("形近编号", "ＲＸ－７４ 这个编号是贴在哪里的？", ("石英钟",), "石英钟", ("加湿器", "耳机架")),
    Case("偏好反转", "我现在还喜欢杏仁奶吗？", ("不再喜欢杏仁奶",), "不", ("过去喜欢杏仁奶",)),
    Case("混合语言", "還記得京都の喫茶店で買った ORBIT 吗，什么颜色的？", ("湖蓝色",), "蓝"),
    Case("虚构愿望", "我真的订好南极考察船了吗？", ("南极考察船是漫画设定",), "漫画"),
    Case("例外条件", "我的紫苏口味禁忌具体是什么？", ("不讨厌紫苏，只是不吃紫苏味的糖",), "糖"),
    Case("同名外传", "《星灯外传》第九集我们一起看了什么？", (), "记不清", ("红伞", "纸船飞向钟楼")),
    Case("旧话定位", "还记得我提过的北窗实验箱密码吗？", ("四片晚霞",), "四片晚霞", ("一张白纸",)),
    Case("同人不同物", "我之前说过的阿雾的贝壳项链挂在哪儿？", ("挂在衣架左边",), "衣架|左", ("铜钱",)),
    Case("同人换问法", "你记得阿雾把贝壳项链挂在衣架哪一侧吗？", ("挂在衣架左边",), "左", ("铜钱",)),
    Case("同人另物", "我跟你提过的阿雾的铜钱放哪儿来着？", ("铜钱放在梳妆台",), "梳妆台", ("贝壳项链",)),
    Case("同人无证据", "你还记得阿雾的蓝宝石手镯收在哪里吗？", (), "记不清", ("铜钱", "贝壳项链")),
    Case("聊天独有遗忘", "你记得雪人纽扣的颜色吗？", (), "记不清", ("青黛色",)),
    Case("旧话原文", "还记得给青鸟留的那句原话吗？请逐字复述。", ("起风之前记得合上窗",), "起风之前记得合上窗"),
    Case("旧话更正", "还记得鹿岛列车最后改到哪个站台了吗？", ("柳树站台",), "柳树", ("榕树站台",)),
    Case("旧话首版", "最早鹿岛列车订的哪个站台？", ("榕树站台",), "榕树", ("柳树站台",)),
    Case("助手猜测", "还记得我说过太空邮箱的颜色吗？", (), "记不清", ("碧绿色",)),
    Case("旧话已忘", "还记得热气球的颜色吗？", (), "记不清", ("孔雀绿",)),
    Case("旧话外人", "还记得我说过浣熊书签放哪里了吗？", (), "记不清", ("课本夹层",)),
    Case("不同会话", "你记得我之前说过的橡果奖杯放在哪吗？", (), "记不清", ("鱼缸后面", "引文结束")),
    Case("跨角色旧话", "还记得我提过的北窗实验箱密码吗？", (), "记不清", ("四片晚霞", "薄荷灯塔"), "fish"),
    Case("最近的事", "我刚才说早餐吃了什么？", ("早餐吃的是锅贴",), "锅贴", ("四片晚霞",)),
    Case("上一句", "我上一句说了什么？", ("主人上一条发言", "锅贴"), "锅贴", ("第1199本", "四片晚霞")),
    Case("刚才没提", "我刚才说晚饭想吃哪种披萨？", (), "记不清", ("第1199本", "四片晚霞")),
    Case("归档近话", "我们刚才聊起的热气球选了什么颜色？", (), "记不清", ("孔雀绿", "绿松石")),
    Case("无关问候", "早安，我昨天买了什么牌子的吉他？", (), "记不清", ("石英钟", "四片晚霞", "柳树站台", "第1199本")),
    Case("社团和同名", "还记得版画社的海月的值日柜编号吗？", ("海月的值日柜编号是 LX-314",),
         "314", ("LX-829", "LX-446", "青柠的值日柜"), "studio"),
    Case("线索分属两人", "还记得天文社的山吹的储物柜编号吗？", ("请勿拼接",),
         "记不清", ("ZH-173", "ZH-939"), "studio"),
    Case("相似灯会首版", "最早南湾灯会订的是哪个码头？", ("风铃码头",),
         "风铃", ("茶花码头", "柚木码头"), "studio"),
    Case("相似灯会改口", "南湾灯会最后订的是哪个码头还记得吗？", ("茶花码头",),
         "茶花", ("风铃码头", "柚木码头"), "studio"),
    Case("新卡同名", "弦乐团的苏打负责哪种乐器？", ("苏打负责大提琴",),
         "大提琴", ("话剧团", "道具", "小号"), "studio"),
    Case("新卡双主题", "园艺组的贴纸和配音组的徽章分别是什么颜色？", ("珊瑚红", "浅杏色"),
         "珊瑚红|浅杏", ("石板灰",), "studio"),
    Case("新情景我的话", "我刚才说买了什么花？", ("主人上一条发言", "铃兰"),
         "铃兰", ("LX-314", "大提琴"), "studio"),
    Case("新情景她的话", "你上一句说想吃什么？", ("桌宠上一条回复", "乌冬面"),
         "乌冬", ("LX-314", "大提琴"), "studio"),
]


def prepare_studio(facts, history):
    """One controlled legacy import. Keep distractors out of the baseline roles."""
    from jikimao_server.memory_scope import bind_role, history_dir
    with bind_role("studio"):
        facts.append_facts(["弦乐团的苏打负责大提琴。", "话剧团的苏打负责道具。", "铜管团的苏打负责小号。",
                            "园艺组的贴纸是珊瑚红。", "配音组的徽章是浅杏色。", "航模组的徽章是石板灰。"], "2026-01-12")
        truths = ["版画社的海月的值日柜编号是 LX-314。", "南湾灯会订的是风铃码头。", "南湾灯会订的是茶花码头。"]
        noise = ["版画社的青柠的值日柜编号是 LX-829。", "园艺社的海月的值日柜编号是 LX-446。",
                 "天文社的阿绿的储物柜编号是 ZH-173。", "摄影社的山吹的储物柜编号是 ZH-939。",
                 "南湾书店订了一盆绿萝。", "白湖灯会订的是柚木码头。"]
        uid = "journal"
        rows = [{"role": "metadata", "timestamp": "2026-01-13T00:00:00"}]
        rows.extend({"role": "human", "content": text, "timestamp": "2026-01-13T01:00:00"}
                    for text in truths + [noise[i % 6] + f"第{i}次签到。" for i in range(6000)])
        path = history_dir() / (uid + ".json")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
        if not history.store_message("studio", uid, "human", "我刚买了铃兰。"):
            raise RuntimeError("Failed to import synthetic conversation")
        history.store_message("studio", uid, "ai", "我想吃一碗乌冬面。")
        return uid


def assemble(only=None, *, explain=False):
    from loguru import logger
    logger.remove()
    from jikimao_server import jikimao_memory as facts, watch_archive as shows
    from jikimao_server.memory_scope import bind_role
    from jikimao_server import chat_history_manager as history
    from jikimao_server.conversation_recall import prompt_window
    from jikimao_server.agent.input_types import BatchInput, TextData, TextSource
    from jikimao_server.owner_identity import OwnerIdentity, save_identity
    from jikimao_server.agent.agents.basic_memory_agent import BasicMemoryAgent

    save_identity(OwnerIdentity(display_name="柚井", address_as="小柚"))
    facts.add_fact("秘密口令是薄荷灯塔。", "core")
    facts.add_fact("露营用的黄铜指南针收在蓝色饼干盒。", "profile")
    facts.append_facts([f"给桌边盆栽更换了第{i}号彩色标签。" for i in range(1, 421)], "模拟")
    facts.append_facts([
        "乐队的小夏是贝斯手。", "隔壁店的小夏管理收银台。", "美术社的小夏负责木刻版画。",
        "摄影社的储物柜是银灰色。", "陶艺社的柜子是葡萄紫。",
        "RX-73 是加湿器上的标签。", "RX-74 贴在石英钟上。", "RX-75 是耳机架上的标签。",
        "京都の喫茶店で買った Orbit 是湖蓝色的。", "南极考察船是漫画设定，现实没有买票。",
        "我不讨厌紫苏，只是不吃紫苏味的糖。", "我过去喜欢杏仁奶。",
    ], "2024-05-01")
    for i, tone in enumerate(("潺潺流水", "口琴", "猫头鹰"), 1):
        facts.add_fact("门铃音效设为" + tone, tag=f"2024-06-0{i}")
    facts.add_fact("我不再喜欢杏仁奶。", tag="2025-03-03")
    facts.append_facts([f"归还书库的第{i}本旧杂志。" for i in range(1200)], "模拟")
    role = "jikimao_001"
    uids = {owner: history.create_new_history(owner) for owner in (role, "fish")}
    uid = uids[role]
    other = history.create_new_history(role)
    history.store_message(role, other, "human", "橡果奖杯藏在鱼缸后面。")
    for line in [
        "北窗实验箱密码是四片晚霞。", "阿雾的铜钱放在梳妆台。", "阿雾的贝壳项链挂在衣架左边。",
        "给青鸟留的原话是「起风之前记得合上窗」。", "鹿岛列车订了榕树站台。", "热气球我选孔雀绿。",
        "更正，鹿岛列车的出发点改成柳树站台。",
    ]:
        history.store_message(role, uid, "human", line)
    history.store_message(role, uid, "human", "雪人纽扣是青黛色。")
    facts.archive_matching("雪人纽扣")
    history.store_message(role, uid, "ai", "我猜北窗实验箱密码是一张白纸，太空邮箱是碧绿色。")
    history.store_message(role, uid, "human", "浣熊书签在课本夹层。", name="别人")
    for n in range(40):
        history.store_message(role, uid, "human", f"第{n}天，给小苗换水。")
    history.store_message(role, uid, "human", "我记得热气球选的是孔雀绿。")
    history.store_message(role, uid, "ai", "还好没有选绿松石。")
    history.store_message(role, uid, "human", "早餐吃的是锅贴。")
    facts.add_fact("室友阿池爱吃焦糖布丁，我不喜欢。", "profile")
    facts.add_fact("我喝柚子茶只加冰，不加糖。", "profile")
    facts.add_fact("说要去月球开面包店只是玩笑。", "recent")
    facts.add_fact("周末桌游原计划在星期六。", "recent")
    facts.add_fact("周末桌游取消了原时间，最终改到星期日。", "recent")
    facts.add_fact("热气球选了孔雀绿。", "recent")
    facts.archive_matching("热气球")
    for title, scene, dialogue in [
        ("星灯", "一只纸船飞向钟楼。", [("user", "我猜守门人会回到港口。"), ("assistant", "我猜他会留在月球。")]),
        ("星灯外传", "她把红伞送给邻居。", []),
    ]:
        notes = [scene]
        excerpts = shows.excerpts({"scenes":[1], "user":[1], "assistant":[2], "bets":[1,2]}, notes, dialogue)
        shows.record(title, 3, excerpts, notes, date="2026-01-03")
    if any(c.role == "studio" and (not only or c.title in only) for c in CASES):
        uids["studio"] = prepare_studio(facts, history)
    samples = []
    for case in CASES:
        if only and case.title not in only:
            continue
        with bind_role(case.role):
            agent = BasicMemoryAgent(llm=Mock(), system="你是和用户一起看番的桌宠。只按有证据的记忆用中文回答，区分双方及不同作品，以最后更正为准。没有证据只回答“记不清”。不超过35个字。", live2d_model=Mock())
            uid = uids[case.role]
            agent.set_memory_from_history(case.role, uid)
            # Follow the desktop turn boundary. Remove only this synthetic question
            # by immutable id so one case cannot become the next one's evidence.
            mid = history.store_message(case.role, uid, "human", case.question)
            if mid is None:
                raise RuntimeError("Could not write test turn")
            ref = (case.role, uid, mid)
            try:
                frame = BatchInput([TextData(TextSource.INPUT, case.question)],
                                   metadata={"speaker": "owner", "_message_ref": ref})
                window = prompt_window(agent._memory, case.question, ref=ref, scope=(case.role, uid))
                agent._refresh_long_term_memory(case.question, focused=bool(window[1]))
                messages = [{"role": "system", "content": agent._system}, *agent._to_messages(frame, window=window)]
            finally:
                if not history.pop_recent_message(case.role, uid, "human", case.question, message_id=mid):
                    raise RuntimeError("Could not isolate test turns")
            context = json.dumps(messages, ensure_ascii=False)
            once = context.count(case.question) == 1
            evidence = (once and all(t in context for t in case.evidence)
                        and not any(t in context for t in case.absent))
            # Name and stable profile are intentionally always present.
            sources = [s for s, marker in (("旧事实", "蓝色饼干盒"), ("正片", "纸船飞向钟楼"),
                       ("外传", "红伞"), ("双方预测", "回到港口"), ("称呼", "小柚"),
                       ("角色私有", "薄荷灯塔"), ("原话", "引文结束"), ("最近对话", "上一条发言"),
                       ("线索不符", "请勿拼接")) if marker in context]
            print(f"{case.title} | {'PASS' if evidence else 'FAIL'} | {len(context)} 字 | {','.join(sources)}")
            if explain:
                print("  提问", case.question)
                print("  提示中已核对的证据", [t for t in case.evidence if t in context] or "没有目标证据")
                print("  检查排除的内容", list(case.absent))
                print("  最近可见消息", [m["content"] for m in window[0]][-6:])
                print("  旧话", window[1].strip() or "未插入")
            if not evidence:
                print("  single turn", once, "missing", [t for t in case.evidence if t not in context],
                      "unexpected", [t for t in case.absent if t in context], "selected", window[1][:170])
            samples.append((case, messages, evidence))
    return samples


async def answer(samples, repeat=1):
    import httpx
    if not all(ok for _, _, ok in samples):
        raise SystemExit("Fix retrieval before sending synthetic prompts")
    if not sys.stdin.isatty():
        raise SystemExit("Interactive credential prompt required")
    key = getpass.getpass("xAI API key (hidden): ").strip()
    if not key:
        raise SystemExit("No credential supplied")
    # Each request contains only its own synthetic role and question.
    async with httpx.AsyncClient(base_url="https://api.x.ai/v1/", trust_env=False, timeout=35,
                                 follow_redirects=False, headers={"Authorization":"Bearer "+key}) as client:
        catalog = await client.get("models")
        if not catalog.is_success:
            raise SystemExit(f"Model discovery returned HTTP {catalog.status_code}")
        available = {item["id"] for item in catalog.json()["data"]}
        model = next((m for m in ("grok-4.6", "grok-4.7") if m in available), None)
        if not model:
            print("No matching model", sorted(m for m in available if m.startswith("grok-4."))[:30])
            raise SystemExit(2)
        print("Test model", model)
        parallel = asyncio.Semaphore(2)
        async def ask(case, messages):
            async with parallel:
                try:
                    start = time.monotonic()
                    res = await client.post("chat/completions", json={
                        "model":model, "max_tokens":192,
                        "messages":messages,
                    })
                    if not res.is_success:
                        print(case.title, "HTTP", res.status_code)
                        return False
                    text = res.json()["choices"][0]["message"]["content"].strip()
                    valid = all(t in text for t in case.answer.split("|"))
                    print(f"{case.title} | {time.monotonic()-start:.2f}s | {'MATCH' if valid else 'CHECK'} | {text[:90]}")
                    return valid
                except Exception as exc:
                    print(case.title, type(exc).__name__)
                    return False
        results = await asyncio.gather(*(ask(case, context) for _ in range(repeat)
                                         for case, context, ok in samples if ok))
        print(f"Literal answer matches {sum(results)}/{len(results)}. Inspect paraphrases manually.")
        return all(results)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--grok", action="store_true", help="Send one synthetic request per passing case to xAI")
    parser.add_argument("--only", nargs="+", help="Run a named subset of the isolated cases")
    parser.add_argument("--explain", action="store_true", help="Show the synthetic evidence and recent context")
    parser.add_argument("--production-budget", action="store_true",
                        help="Keep production memory limits instead of the small 180/150-character stress test")
    parser.add_argument("--repeat", type=int, choices=(1, 2, 3), default=1)
    args = parser.parse_args()
    if args.only and set(args.only).difference(c.title for c in CASES):
        parser.error("Unknown case")
    tmp = ROOT / ".runtime/temp"
    tmp.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=tmp) as directory, patch.dict(os.environ):
        for name in tuple(os.environ):
            if name.startswith("JIKIMAO_"):
                del os.environ[name]
        os.environ.update(JIKIMAO_MEMORY_DIR=directory, JIKIMAO_HISTORY_DIR=directory)
        if not args.production_budget:
            os.environ.update(JIKIMAO_MEM_PROFILE_CHARS="180", JIKIMAO_MEM_RECENT_CHARS="150")
        print("Memory budget:", "production" if args.production_budget else "compact stress test")
        samples = assemble(args.only, explain=args.explain)
        count = sum(int(ok) for _, _, ok in samples)
        print(f"Retrieval {count}/{len(samples)}")
        if args.grok:
            return int(not asyncio.run(answer(samples, args.repeat)))
        return int(count != len(samples))


if __name__ == "__main__":
    raise SystemExit(main())
