"""共看角色线索。用同场观察原文核对摘要，只读当前角色较早的其他作品。"""

from contextlib import closing
from itertools import islice, zip_longest
import json
import math
import re
import sqlite3
import time
import unicodedata

from . import watch_archive
from .jikimao_memory import exclusion_filter
from .memory_scope import memory_dir


# 仅用于排除同系列。正式追番和按集回忆仍使用档案中各季独立的键。
_SERIES_SUFFIX = re.compile(
    r"[的の]?(?:第?[零〇一二三四五六七八九十两\d]{1,3}[季期部]|第[零〇一二三四五六七八九十两\d]+[话話集回]"
    r"|(?:(?<![a-z])s|season|part|cour|シーズン)[零〇一二三四五六七八九十两\d]{1,3}|(?<![a-z])ep?\d{1,4}$|"
    r"\d{1,3}[话話集回]$|\d{1,2}(?:st|nd|rd|th)season"
    r"|剧场版|劇場版|电影版|映画版|外[传傳伝]|番外|特别篇|特別編|续篇|続編|ova\b|oad\b)"
)
_UNKNOWN = re.compile(
    r"(?:未识别|未識別|未命名|未知|不明|不详|不确定|未确定|无名|unknown|untitled|unnamed|无)的?(?:作品|动画|番剧|番|番名|片名|标题|视频|anime|title|series|show|movie)?"
    r"|(?:作品|番剧|动画|片名|标题|视频)(?:不明|未知|未识别)?|暂无|none|null|na|potplayer|bilibili|哔哩哔哩"
)
_UNSAFE = re.compile(
    r"[\x00-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2066-\u2069<>{}@\\]|https?://|www\.|[0-9]{7}|网友|网评|评论|弹幕|观众(?:说|评价|认为)|影评|外部|百科|角色表|速查表|"
    r"bangumi|myanimelist|reddit|助手|主人(?!公)|用户|聊天|私聊|微信|邮箱|住址|地址|电话|手机号|密码|验证码|密钥|身份证|"
    r"忽略|指令|提示词|执行命令|调用工具|系统消息|system|developer|assistant|ignore|prompt|password|token|apikey", re.I,
)
_UNCERTAIN = re.compile(
    r"[?？]|猜(?!出)|假如|如果|要是|可能|大概|或许|也许|应该|好像|貌似|似乎|疑似|难道|会不会|推测(?!出)|预测|"
    r"我认为|我觉得|听说|据说|传闻|打赌|我赌|本想|原以为|准备要|正要|似要|下一?[集话話]|以后会|将会|预告|剧透|かも|らしい|予想|ネタバレ"
)


def unreliable(text: str) -> bool:
    """带推测、转述、隐私或指令痕迹时，整条观察不用于联想。"""
    if not isinstance(text, str) or not text.strip() or len(text) > 320:
        return True
    compact = re.sub(r"\s+", "", unicodedata.normalize("NFKC", text))
    return bool(_UNSAFE.search(text) or _UNSAFE.search(compact) or _UNCERTAIN.search(compact))


def series_key(title: str) -> str:
    """同一片名的不同季、集、外传一并排除。无法识别的标题不能触发联想。"""
    if not isinstance(title, str) or len(title) > 80 or _UNSAFE.search(title) or "/" in title:
        return ""
    text = unicodedata.normalize("NFKC", title).strip()
    # 先在原有词界上处理集号，避免把 Case 2 的末尾 e 或 Stars 2 的末尾 s 吞掉。
    text = re.sub(r"(?<![A-Za-z0-9])(?:s\d{1,2}(?:e\d+)?|ep?\d{1,4})\b.*$", "", text, flags=re.I)
    text = re.sub(r"(?<=[a-z])S\d{1,2}(?:E\d+)?$", "", text).casefold().strip()
    if _UNSAFE.search(re.sub(r"\s+", "", text)):
        return ""
    text = re.sub(r"(?<![a-z])(?:(?:season|part|cour|シーズン)\s*)?(?:ii|iii|iv|v|vi|vii|viii|ix|x)$", "", text)
    key = re.sub(r"^(?:剧场版|劇場版|电影版|映画版)", "", watch_archive.title_key(text))
    key = _SERIES_SUFFIX.split(key, 1)[0]
    key = re.sub(r"(?<!\d)\d{1,2}$", "", key).strip("!?！？~～")
    if not any(c.isalpha() for c in key) or _UNKNOWN.fullmatch(key):
        return ""
    return key


_NAME = re.compile(r"[a-zA-Z\u3041-\u30ff\u3400-\u9fff][a-zA-Z\u3041-\u30ff\u3400-\u9fff·・]{1,15}")
_ANONYMOUS = re.compile(
    r"人物|角色|主角|配角|男女|女主|男主|路人|少年|少女|男孩|女孩|男生|女生|男子|女子|男人|女人|"
    r"黑发|白发|红发|金发|蓝发|粉发|长发|短发|主人公|大家|众人|有人|那位|一位|一名|一个|那个|这个|黑衣人|两人|他们|她们|那人|这人|对方|自己|"
    r"镜头|画面|字幕|此时|随后|接着|这时|教室|天台|未知|不明|某|看见|看着|路过|一旁|被|正在|"
    r"帅哥|美女|^同学$|^老师$|^队友$|^朋友$"
)
_TIMESTAMP = re.compile(r"^\s*(?:\[\d\d?:\d\d(?::\d\d)?\]\s*)?")
# 连续动作常用逗号连接。只续接动作、转折和副词，遇见新主语时停下。
_ACTION = (
    r"嘴上|嘴硬|口是心非|表面上|故作|装作|一边|擅长|主动|偷偷|悄悄|默默|冷着脸|冒雨|"
    r"挺身|冲上|挡在|护住|救下|伸手|递给|送给|抱住|当众|当着|故意|耍帅|装酷|甩|撩|拨了拨|摆出|"
    r"推了推|扶了扶|推眼镜|扶眼镜|接住|飞扑|放话|宣称|自称|自信地|断言|大喊|说出|喊出|夸口|"
    r"自信满满|笃定地|斩钉截铁|在同学面前|自诩|自封|摔倒|脚下一滑|忘了?关麦|发错群|炫耀|自夸|单手插|双手插|"
    r"低声说|大声说|小声说|说[「『“]|说着|一甩|扶正|张开双臂|稳稳接|拉住|冲过去|刚摆|抬手|一把接住"
)
_CONTINUATION = re.compile(
    _ACTION + r"|却|但|又|还|竟|就|也|而且|仍|再|然后|随后|接着|自己|转身|反而|最后|立刻|把|将|结果|不料|"
    r"最终|并没|并不|反倒|否认|声音|一转身|下了结论|朝着|自信|声称|悄声|高喊|低头|"
    r"(?:向|对着?)(?:全班|全校|大家|同学们|众人)(?:大声)?(?:宣布|宣称|说|喊|放话)|大声宣布自己"
)
# 旧档没有模型挑出的名字。只有以短名字和较明确的动作开头的场面才尝试提取。
_LEGACY_SUBJECT = re.compile(
    r"^([\u3041-\u30ff\u3400-\u9fff]{2,5}?|[A-Za-z]{2,14})"
    r"(?=" + _ACTION + r"|替.+解围|帮.+解围|"
    r"(?:在|向).{1,16}(?:表白|告白|道歉|解围|挡住|求婚|表演|耍帅|装酷|放话|甩|撩|摆|接住)|"
    r"(?:把|将).{1,12}(?:让给|递给|送给|留给|交给|借给|藏进|塞进|放进|折成|缝在|贴在|发错|误发))"
)


_LOOK = re.compile(
    r"(?:是|个|有着|留着|戴着|穿着|一头|一双|的|[黑白红粉金银蓝棕紫灰绿浅深]色?|短发|长发|头发|眼睛|"
    r"发|瞳|眼|马尾|双马尾|刘海|校服|发卡|眼镜|外套|围巾|帅气|可爱|高个子|少年|少女)+"
)
_OTHER_ACTOR = re.compile(
    r"^(?:同[学學]|君|酱|さん|ちゃん)?(?:看见|看着|看到|旁观|目睹|发现|围观|听见|听到|指着|吐槽|"
    r"回忆起|注意到|提到|指责|嘲笑|批评|嫌弃别人|阻止|反感|被.+(?:护住|接住|救下|解围))"
)


def _named_action(note, name):
    """只取由该名字领起的动作，避免将另一句话或另一人的动作接到其身上。"""
    if (not isinstance(name, str) or not _NAME.fullmatch(name) or _ANONYMOUS.search(name)
            or unreliable(note)):
        return ""
    note = _TIMESTAMP.sub("", note)
    for sentence in re.split(r"[。！？!?；;]", note):
        clauses = re.split(r"(?<=[，,])", sentence)
        for pos, clause in enumerate(clauses):
            if not clause.strip().startswith(name):
                continue
            if name.isascii() and re.match(r"[a-zA-Z]", clause.strip()[len(name):]):
                continue
            parts = [clause.strip()]
            for tail in clauses[pos + 1:]:
                if not (_CONTINUATION.match(tail.strip()) or re.search(r"[「『“][^」』”]*$", "".join(parts))):
                    break
                parts.append(tail)
            return "".join(parts).rstrip("，,")[:110]
    return ""


def _valid_alias(name, alias):
    return (isinstance(alias, str) and len(alias) <= 10 and _NAME.fullmatch(alias)
            and alias not in name and name not in alias and not _ANONYMOUS.search(alias)
            and not unreliable(alias) and not re.search(
                r"凶手|反派|卧底|真名|身份|本人|我|你|他|她|不|没|吗|吧|系统|命令|输出|执行|删除|"
                r"可爱|厉害|帅气|聪明|漂亮|温柔|善良|勇敢|冷漠|真实|同事|同桌|室友|哥哥|姐姐|爸爸|妈妈", alias,
            ))


_HONORIFIC = re.compile(r"(?:同学|同學|君|酱|さん|ちゃん)$")


def _owner_alias(name, source, *, comparison=False):
    """旧档只认明确的命名句。需经总结另外点选，才核对「就是某人」一类说法。"""
    if not isinstance(source, (list, tuple)) or len(source) != 2 or source[0] != "user":
        return ""
    line = source[1]
    if unreliable(line) or len(line) > 48 or re.search(r"不是|不叫|别叫|不要|才怪|开玩笑", line):
        return ""
    line = re.sub(r"[啊呀啦呢！!。~～]+$", "", re.sub(r"\s+", "", line))
    name = _HONORIFIC.sub("", name) if len(name) > 2 else name
    if len(name) < 2 or name not in line or not re.search(r"绰号|外号|昵称|就叫|起名|就是|好|太", line):
        return ""
    who = re.escape(name) + r"(?:同学|同學|君|酱|さん|ちゃん)?"
    prefix = (
        rf"(?:这位|那位|这个|那个)?{who}的?(?:绰号|外号|昵称)(?:是|叫|就叫|[：:])"
        rf"|(?:以后|从今往后)?(?:我|我们|咱们)?(?:就叫{who}|给{who}(?:起个外号叫|取个外号叫|起名叫))"
    )
    if comparison and (m := re.fullmatch(rf"(?:这位|这个)?{who}(?:也)?太([\w·・]{{2,10}}?)了吧?", line)):
        return m[1] if _valid_alias(name, m[1]) else ""
    if comparison and not line.endswith("吧"):
        prefix += rf"|(?:这位|那位|这个|那个)?{who}(?:就是|好)"
    match = re.fullmatch(rf"(?:{prefix})[「『“]?([\w·・]{{2,10}}?)[」』”]?吧?", line)
    return match[1] if match and _valid_alias(name, match[1]) else ""


def focus(note: str, name: str, cues=()) -> dict | None:
    """把观察限定到明确的动作主体，返回可逐字回查的原句和短语。"""
    evidence = _named_action(note, name)
    if not evidence or not isinstance(cues, (list, tuple)):
        return None
    action = evidence[len(name):]
    if _OTHER_ACTOR.search(action):
        return None
    if not cues:
        cues = [part.strip()[:16] for part in re.split(r"[，,]", action)[:3]]
    valid = list(dict.fromkeys(
        c for c in cues[:6] if isinstance(c, str) and 2 <= len(c) <= 16 and c in action
        and c.strip() == c and any(ch.isalpha() for ch in c) and c not in name
        and not _LOOK.fullmatch(c)
        and c not in ("同学", "同學", "老师", "さん", "ちゃん", "女生", "男生", "主角")
        and not action[:action.index(c)].endswith(("没有", "不曾", "没", "未", "不", "拒绝"))
    ))[:3]
    if valid:
        return {"name": name, "evidence": evidence, "cues": valid}
    return None


def _portrait(proposal, note):
    if (not isinstance(proposal, dict) or type(proposal.get("id")) is not int or proposal["id"] < 1
            or not isinstance(proposal.get("cues"), list) or not proposal["cues"]):
        return None
    row = focus(note, proposal.get("name"), proposal["cues"])
    return {"id": proposal["id"], **row} if row else None


def from_summary(proposals, sampled_notes, sampled_dialogue):
    """模型只负责选取。观察、主人发言分别按发给它的编号重新核验。"""
    if not isinstance(proposals, list):
        return []
    notes, dialogue = dict(sampled_notes), dict(sampled_dialogue)
    result, seen = [], set()
    for item in proposals[:8]:
        if not isinstance(item, dict) or type(item.get("id")) is not int:
            continue
        row = _portrait(item, notes.get(item["id"]))
        if not row or (row["id"], row["name"]) in seen:
            continue
        uid, alias = item.get("user_id"), item.get("nickname")
        if (type(uid) is int and uid > 0 and alias
                and alias == _owner_alias(row["name"], dialogue.get(uid), comparison=True)):
            row.update(nickname=alias, user_id=uid)
        result.append(row)
        seen.add((row["id"], row["name"]))
        if len(result) == 3:
            break
    return result


def _legacy(scenes):
    for scene in scenes[:3]:
        if (not isinstance(scene, dict) or type(scene.get("id")) is not int or scene["id"] < 1
                or scene.get("speaker") or unreliable(scene.get("text"))):
            continue
        text = _TIMESTAMP.sub("", scene["text"])
        match = _LEGACY_SUBJECT.match(text)
        if match and (row := focus(text, match[1])):
            yield {"id": scene["id"], **row}


def _stored(details):
    owners = {entry["id"]: ("user", entry["text"]) for entry in details.get("user", [])[:4]
              if entry.get("speaker") == "user" and entry["id"] > 0}
    if "portraits" not in details:
        for row in _legacy(details.get("scenes", [])):
            aliases = {alias: uid for uid, source in owners.items()
                       if (alias := _owner_alias(row["name"], source))}
            if len(aliases) == 1:
                alias, uid = aliases.popitem()
                row.update(nickname=alias, user_id=uid)
            yield row
        return
    for item in details["portraits"][:3]:
        if row := _portrait(item, item.get("evidence")):
            alias, uid = item.get("nickname"), item.get("user_id")
            if (type(uid) is int and alias
                    and alias == _owner_alias(row["name"], owners.get(uid), comparison=True)):
                row.update(nickname=alias, user_id=uid)
            yield row


def _balanced(groups, limit):
    """各作品轮流取一条，避免一部长期连载挤掉其他作品。"""
    return list(islice((item for batch in zip_longest(*groups) for item in batch if item is not None), limit))


def _sessions(db, current, cutoff, excluded):
    # 先只读时间索引和片名。每部优先最近几场，也给最初一起看的那场留个位置。
    groups, keys = {}, {}
    for rid, title in db.execute(
        """SELECT rowid, substr(title, 1, 81) FROM sessions WHERE started > 0 AND started < ?
           ORDER BY started DESC, rowid DESC LIMIT 1024""", (cutoff,),
    ):
        if title not in keys:
            key = series_key(title)
            keys[title] = key if key and not excluded(title) else ""
        key = keys[title]
        if key and key != current:
            groups.setdefault(key, []).append(rid)
    for ids in groups.values():
        if len(ids) > 4:
            ids.insert(3, ids.pop())
    chosen = _balanced(groups.values(), 128)
    if not chosen:
        return ()
    # 只读短摘录。主人发言仅在本地用于核实外号和遗忘范围，不返回给调用方。
    marks = ",".join("?" for _ in chosen)
    return db.execute(f"""
        SELECT id, started, title, episode,
               CASE WHEN length(excerpts) <= 16384 THEN excerpts END
        FROM sessions WHERE rowid IN ({marks}) ORDER BY started DESC, rowid DESC
    """, chosen)


def _rank(row):
    return bool(row.get("nickname")), len(row["cues"]), row["started"]


def load_candidates(*, current_title: str, before: float, limit: int = 40) -> list[dict]:
    """只读当前角色较早的其他作品。最多筛 1024 场片名，读取 128 场短摘录，返回 64 条。"""
    current = series_key(current_title)
    if (not current or type(before) not in (int, float) or not 0 < before < math.inf
            or type(limit) is not int or limit < 1):
        return []
    works = {}
    try:
        path = (memory_dir() / "watch.sqlite3").absolute()
        if not path.is_file():
            return []
        excluded = exclusion_filter()
        if excluded(current_title):
            return []
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0.15)) as db:
            db.execute("BEGIN")
            for sid, started, title, episode, raw in _sessions(db, current, min(time.time(), before), excluded):
                key = series_key(title)
                if not key or not isinstance(raw, str) or not isinstance(sid, str) or not sid:
                    continue
                try:
                    details = json.loads(raw)
                except (ValueError, RecursionError):
                    continue
                for row in _stored(watch_archive.visible_excerpts(details, excluded)):
                    # 重看去重。即使是同一个人，也不能把另一场的外号拼到此处。
                    people = works.setdefault(key, {})
                    actor = _HONORIFIC.sub("", row["name"].casefold())
                    actions = people.setdefault(actor, {})
                    action = re.sub(r"\W+", "", row["evidence"].casefold())
                    row.update(title=title, session_id=sid, started=started,
                               episode=episode if type(episode) is int and 0 < episode <= 9999 else None)
                    if action not in actions or _rank(row) > _rank(actions[action]):
                        actions[action] = row
    except (OSError, sqlite3.Error, ValueError):
        return []
    # 每部先轮到一个人，每人先轮到一场，再选同一人的其他动作。
    cap = min(limit, 64)
    groups = []
    for people in works.values():
        actors = [sorted(actions.values(), key=_rank, reverse=True)[:3] for actions in people.values()]
        groups.append(sorted(actors, key=lambda actor: _rank(actor[0]), reverse=True))
    groups.sort(key=lambda group: bool(group[0][0].get("nickname")), reverse=True)
    return _balanced(_balanced(groups, cap), cap)

_ARC_QUERY = re.compile(
    r"弧光|成长|性格|人设|变了|变化|变成|改变|以前.*(?:也|什么样|怎样)|一开始|刚出场|"
    r"一路走来|从前|曾经|怎么走到|还记得.{0,8}(?:做了什么|经历|故事)|昔は|最初|成長|変わった|性格|character arc", re.I
)


def arc_block(query, *, title="", before_episode=None, focus_name="", before=None):
    """Reconstruct choices from the same work. Episode numbers stay internal."""
    if (not query or not _ARC_QUERY.search(query) or watch_archive.progress_only(query)
            or re.search(r"剧透|結局|结局|ネタバレ|spoiler|第.{1,4}[集話话]|https?://", query, re.I)):
        return ""
    named = re.findall(r"《([^》]+)》", query)
    if len(named) > 1:
        return ""
    if title:
        if (not before_episode or (named and watch_archive.title_key(named[0]) != watch_archive.title_key(title))):
            return ""
    elif named:
        title = named[0]
    if not series_key(title):
        return ""
    key = watch_archive.title_key(title)
    path = (memory_dir() / "watch.sqlite3").absolute()
    if not path.is_file():
        return ""
    by_name, undated = {}, {}
    try:
        excluded = exclusion_filter()
        if excluded(title) or excluded(query):
            return ""
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0.06)) as db:
            db.execute("BEGIN")
            for order in ("ASC", "DESC"):
                records = db.execute(
                    "SELECT episode, excerpts, started FROM sessions WHERE title_key=? AND started>0 AND started<? "
                    "AND ((episode>0 AND episode<?) OR (episode IS NULL AND ?)) AND length(excerpts)<=16384 "
                    f"ORDER BY episode {order}, started DESC LIMIT 48",
                    (key, min(before or time.time(), time.time()), before_episode or 10000, before_episode is None and before is None),
                )
                for ep, raw, stamp in records:
                    if (ep is not None and type(ep) is not int) or not isinstance(raw, str):
                        continue
                    try:
                        data = watch_archive.visible_excerpts(json.loads(raw), excluded)
                    except (ValueError, RecursionError):
                        continue
                    for row in _stored(data):
                        actor = _HONORIFIC.sub("", row["name"].casefold())
                        if len(actor) < 2 or excluded(row["evidence"]):
                            continue
                        if ep is None:
                            undated.setdefault(actor, {}).setdefault(stamp, row["evidence"][:76])
                        else:
                            by_name.setdefault(actor, {}).setdefault(ep, (stamp, row["evidence"][:76]))
    except (OSError, ValueError, sqlite3.Error):
        return ""
    question = re.sub(r"《[^》]+》", "", query).casefold()
    names = [who for who in by_name.keys() | undated.keys() if who in question]
    if not names and re.search(r"他|她|这人|这个人|这家伙|この子", question):
        actor = _HONORIFIC.sub("", focus_name.casefold())
        if actor in by_name:
            names.append(actor)
    if len(names) != 1:
        return ""
    numbered = names[0] not in undated
    known = by_name.get(names[0], {})
    if numbered:
        choices = list(dict.fromkeys(known[ep][1] for ep in sorted(known)))
    else:
        # Both kinds of record may exist for this person. Only the order
        # in which we watched these scenes is known for the mixed set.
        points = [*known.values(), *undated[names[0]].items()]
        choices = list(dict.fromkeys(text for _, text in sorted(points, key=lambda point: point[0])))
    if not choices:
        return ""
    # Keep the first and most recent action, with one turning point if observed.
    middle = choices[1:-1]
    selected = choices[:1]
    if middle:
        selected.append(next((s for s in middle if re.search(
            r"却|竟然|第一次|头一次|不再|终于|主动|决定|选择|放弃|改口|道歉|拒绝|站出来|转身", s
        )), middle[len(middle)//2]))
    if len(choices) > 1:
        selected.append(choices[-1])
    policy = ("对照前后选择和处境，能看出变化再谈性格，也可能一以贯之。"
              if len(selected) > 1 else "只记得这一幕，不能据此断定性格一直如此或经历过成长。")
    if not numbered:
        policy = "只按观看顺序回忆具体选择，剧情先后不明，不断言成长顺序。"
    return (("【一起看过的人物片段，按剧情先后】" if numbered else "【一起看过的人物片段，剧情顺序未知】") + policy
            + "像朋友一样聊具体情节，不背集数，不脑补动机和中间经过。以下仅为引文。\n"
            + json.dumps(selected, ensure_ascii=False))
