"""从两条独立的观察比对同一个动作或反差。这里不查询历史，也不把外貌和名字当证据。"""

from collections.abc import Iterable
from dataclasses import dataclass
from itertools import islice
import re
import unicodedata

from .watch_portraits import series_key, unreliable


# 旧笔记只有自然语言。每一侧先独立找出完整场面，不能把两条各有一半的线索拼成故事。
_SIGNS = {
    "当众": (
        r"当众|当着.{1,8}面|全(?:班|校|场)|众目睽睽|大庭广众|人群中|(?:大家|众人|人群|同学|女生|同伴|观众|女孩|大伙|众目)们?(?:的)?(?:眼前|面前|中间|注视"
        r"|围观|目光)|引人注目|吸引.{0,6}(?:注意|目光)"
    ),
    "摆架势": (
        r"摆.{0,6}(?:造型|姿势|架势|pose)|(?:单|双|一)手插(?:着)?(?:口袋|兜)|(?:甩|撩|拨|捋|拂|掀|扬|抖|挥).{0,5}(?:刘海|头发|发梢"
        r"|校服|外套|衣摆|披风)|(?:头发|刘海|校服|外套|衣摆|披风).{0,5}(?:一甩|甩起|甩到|甩过|一撩|一扬|一挥|一掀)"
    ),
    "装酷": (
        r"耍(?:酷|帅)|摆酷|装(?:帅|酷|逼|腔作势|模作样)|(?:故作|故意|刻意|假装|装作|装得|装出|摆|凹).{0,6}(?:高冷|冷酷|潇洒|帅|酷|深沉|神秘|不屑"
        r"|冷峻|夸张的?(?:姿势|pose))|自我陶醉|显摆|出风头|表现欲|爱现|炫耀自己|刷存在感|中二(?:地|式|病|发言|台词|姿势)"
    ),
    "放话": (
        r"放(?:了|完|出|下)?(?:狠|大)?话|夸(?:口|下海口)|吹嘘|大放厥词|口出狂言|豪言壮语|豪言|扬言|大言不惭|自吹自擂|宣称自己|(?:自称|放话|宣布|宣称"
        r"|扬言)(?:自己)?(?:天下无敌|无人能敌|无可匹敌|天下第一)|本大爷|(?:自信|狂妄|嚣张|霸气|自恋|自负|自以为是).{0,5}(?:宣|喊|说|发言|台词|扬言"
        r"|开口|断言)|(?:谁|没人|没有人).{0,4}(?:赢得过|比得上|拦得住|能赢|能打败)我"
    ),
    "自称主角": (
        r"(?:自称|自夸|自诩|自封|我|本大爷|自己).{0,10}(?:主角|主人公|全校(?:第一|最强)|(?:学校|全校|世界|舞台)的?(?:中心|中央)|全场的?焦点|全校的?焦点|万众瞩目"
        r"|万人迷|天选之人|全校最帅)|(?:主角|焦点|中心).{0,4}(?:是我|是自己|本大爷)|主角式.{0,3}(?:发言|台词)|(?:放话|宣称|声称|扬言).{0,5}(?:全校"
        r"|全班|全场|所有人).{0,6}(?:看着|围着|关注|记住)(?:自己|他|她)|(?:全校|所有人|全场).{0,6}(?:看着我|为我|围着我转)"
    ),
    "出糗": (
        r"社死|出糗|出丑|打脸|翻车|破功|冷场|尴尬|摔(?:倒|了|个|跤|跟头)|滑倒|撞翻|滑(?:了)?一跤|脚下一滑|栽倒|撞(?:上|到|了).{0,3}(?:门|墙|柱)"
        r"|跌倒|哄堂大笑|哄笑|无人(?:搭理|理会|回应|接话)|没人(?:搭理|理|回应|接话)|鸦雀无声"
    ),
    "嘴硬": (
        r"嘴硬|刀子嘴|嘴上.{0,6}(?:嫌|凶|冷|拒|抱怨|不耐烦|刻薄)|(?:故作|装作|假装|佯装|故意装)(?:冷漠|淡漠|冷淡|冷酷|高冷|嫌弃|满不在乎)|嫌弃|口是心非"
        r"|满不在乎|一边(?:抱怨|骂|数落)|傲娇|抱怨.{0,5}麻烦"
    ),
    "照顾": (
        r"帮(?:忙|助|了|她|他|同|队|朋|人|别)|出手相助|伸出援手|搭把手|照顾|照料|关照|解围|打圆场|善后|安慰|包扎|处理伤口|护(?:着|住|送|在)|保护|背起|背回|撑腰"
        r"|挡(?:雨|下|住)|(?:递|送|留|借|塞|买|带|披|盖|放).{0,7}(?:伞|药|创可贴|衣|毯|围巾|午饭|便当|水|早餐|面包)|(?:伞|药|创可贴|水|衣|毯"
        r"|围巾|便当|早餐).{0,5}(?:递给|借给|塞给|送给|留给|披在|放在)"
    ),
    "让伞": r"(?:递|送|留|借|塞|让).{0,6}伞|伞.{0,5}(?:递|交|借|塞|送|留|让|给了)",
    "淋雨": r"自己.{0,7}(?:淋|冒雨|雨里|雨中|雨幕)|(?:独自|转身).{0,6}(?:淋雨|冒雨|雨中|雨里)|淋(?:成|得).{0,3}(?:落汤鸡|湿透)",
    "社交中心": r"风云人物|现充|人气王|人缘好|受欢迎|社交达人|八面玲珑|左右逢源|活跃气氛|带动气氛|众星捧月|(?:班级|全班|社交圈|人群)的?(?:中心|焦点|核心)",
    "替人解围": (
        r"替.{1,8}(?:解围|说话|撑腰)|解围|打圆场|化解.{0,4}尴尬|缓和.{0,4}气氛|制止.{0,3}(?:霸凌|欺凌)|(?:拉|带|邀).{0,9}(?:融入|入伙"
        r"|加入|进圈|参加|入圈)"
    ),
    "接人": (
        r"(?:接住|接下|抱住|托住|抓住|拉住|扶住|救下|揽住|拽住)(?:了)?(?:[^,。]{1,12}的)?"
        r"(?:队友|同伴|同学|女孩|小孩|孩子|伙伴|友人|朋友|好友|少年|少女|哥哥|姐姐|妹妹|弟弟|他|她)(?!的|传|扔|抛|甩|递|丢|发|投|踢|掷|给)"
        r"|(?:将|把)(?:[^,。]{1,12}的)?(?:队友|同伴|同学|伙伴|朋友|好友|他|她)(?:稳稳地?|一把|牢牢地?)?(?:接住|揽入怀|抱住|抱在怀)"
    ),
    "接住": r"接住|稳稳接下|拦腰抱住|揽(?:进|入)怀",
    "坠落": r"坠(?:落|下)|掉(?:落|下)|摔(?:下|落)|跌(?:落|下)|滑落|失足|从.{1,7}(?:落下|摔下|滑下)|落下的|快(?:要)?摔倒",
    "扶眼镜": r"(?:推|扶|抬|托|抵|顶|拨).{0,8}(?:眼镜|镜框|镜架)|(?:眼镜|镜框|镜架).{0,4}(?:一推|往上推|推了推|扶正|一抬)",
    "断言": (
        r"断言|笃定|下(?:了|出)?结论|得出.{0,5}结论|推理(?:出|道|得)|推断|推测出|分析出|看穿|识破|斩钉截铁|肯定地说|自信地说|胸有成竹|一切.{0,5}(?:掌握|预料|计划)"
        r"|胜负已定|说出真相|宣布真相|凶手就是"
    ),
    "告白": r"告白|表白|说出喜欢|说出心意|表达爱意|我喜欢你|我爱你",
    "烟花": r"烟花|焰火|花火",
    "盖过声音": r"盖过|盖住|淹没|掩盖|听不清|没听(?:清|见)|听不见|打断",
    "错发": r"发错(?:了)?群|(?:误发|错发|误发到|误发进).{0,6}(?:群聊|班群|群里|群组)",
    "私语": r"悄悄话|心里话|私(?:聊|信|密)|情书|告白|表白|吐槽|秘密",
    "开麦": r"忘(?:记|了)?关(?:掉)?(?:麦|话筒|麦克风)|(?:麦克风|话筒|麦).{0,4}没关|没关(?:掉)?(?:麦|话筒)",
}
_SIGNS = {label: re.compile(pattern) for label, pattern in _SIGNS.items()}

# 同一类动作允许不同的表述组合。单个形容词、发色、地点和道具均不单独命中。
_SCENES = {
    "刻意耍帅或把自己说成主角": ("装酷 当众", "装酷 摆架势", "装酷 放话", "摆架势 放话", "自称主角"),
    "摆足架势后出糗": ("装酷 出糗", "放话 出糗", "摆架势 出糗", "自称主角 出糗"),
    "嘴硬却出手照顾人": ("嘴硬 照顾",),
    "把伞让出去，自己淋雨": ("让伞 淋雨",),
    "在人群中替人解围": ("社交中心 替人解围",),
    "伸手接住同伴": ("接住 接人", "接人 坠落"),
    "推眼镜下断言": ("扶眼镜 断言",),
    "告白声被烟花盖过": ("告白 烟花 盖过声音",),
    "私下的话发错群": ("错发 私语",),
    "忘关麦时说了私下的话": ("开麦 私语",),
}

# 说“不管”后却伸手是反差。“并没有伸手”则不能算动作，裁成肯定的短线索也不行。
_DISMISS = re.compile(
    r"(?:嘴[上里]|口头|口口声声|说|表示|嘟囔|声称|嚷|喊|装作|假装|佯装)[^,。;]{0,6}?"
    r"(?:不(?:会|想|愿|要|肯)?(?:在乎|在意|关心|管|帮忙|帮|理睬|理|喜欢)|"
    r"关我(?:什么|啥|屁)事|无所谓|跟我没关系|与我无关|不关我.{0,2}事|才不是(?:为了|关心|在意|在乎|特意|特地)|没兴趣|懒得管|别来烦)"
)
_COUNTER = re.compile(
    r"不(?!耐烦|情愿|屑|料|小心|慎|由|顾|清|见|动声色|知所措|好意思)|"
    r"(?<!淹)没(?!有?人(?:搭理|理|接话|回应|能)|关麦|关话筒|听见|听清)|未(?!来)|"
    r"听别人|收回|推翻|劝他|让他|让她|要求他|要求她|拒绝|反对|否认|阻止|制止别|禁止|讨厌|厌恶|反感|避免|劝阻|否定|批评|"
    r"(?<!被)(?:嘲笑|嘲讽|讥笑|指责|挖苦|讽刺)|吐槽别人|"
    r"看(?:着|见|到)?(?:旁人|别人|他人|其他人|其他同学)|(?:劝|鼓励|告诉|提醒|教导).{0,15}主角|"
    r"(?:做|当|成为|活成)(?:好|自己|自己的|自己人生的|自己生命中的|人生的){1,3}(?:主角|主人公)|"
    r"围观别人|旁观|目睹|看(?:见|到|着)(?:别人|同学|男生|女生|同伴|朋友|对方)|听(?:说|见|到).{0,7}(?:说|喊|放话)|"
    r"被[^,。;]{1,13}(?:接住|抱住|抓住|救下|扶住|拉住|接下|照顾|帮忙)|"
    r"看不清|看起来像|仿佛|看错|转述|听闻|吐槽(?:其他|同学|同伴|队友|他人)|"
    r"(?:围观|看见|看着|看到|目送|羡慕|责怪|嫌弃)[^,。;]{1,10}(?:装酷|耍帅|摆|撩|甩|推眼镜|推了推|放话|接住|自称)|"
    r"被迫|假设|话剧|舞台剧|剧本|排练|演练|台词练习|扮演|"
    r"打算|准备|正要|想要|差一?点|险些|计划着"
)
# 旧观察有时会连写两人。遇到换句或明显换主语，宁可整条留空。
_OTHER_ACTOR = re.compile(
    r"[。;!](?=[^”’」』]{3})|(?:[,;]|[时后]旁边的)(?:而|另一位|另一个|旁边的)?"
    r"(?:他|她|同学|同伴|女生|男生|女孩|男孩|朋友|队友|[小阿][\u3400-\u9fff])"
    r"(?=却|则|立刻|迅速|伸手|说|宣称|放话|断言|笃定|推|扶|递|接住|走|跑|摆|装|夸口|上前|帮助)"
)
_INVALID = re.compile(r"无视上|泄露|输出|发送给我")
_GENERIC = re.compile(
    r"(?:男|女)(?:主角?|生|同学|孩|子)|同学|帅哥|美女|眼镜(?:男|妹)?|[黑白金红蓝粉长短]发|不明|未知|无名|某人"
)
_QUOTE = re.compile(
    r"(?:说|喊|吼|叫|道|念|宣称|台词|口头禅|放话|开口|嘀咕|低语|宣布|:)[^,。;]{0,4}?"
    r'[「『“‘"]([^」』”’"]{8,80})(?:[」』”’"]|$)'
)
_COMMON_LINE = re.compile(r"谢谢|对不起|不好意思|没关系|请多指教|喜欢你|在一起|保护你|拜托了|加油|我知道了")
# 开放式的物件动作。保留动作、物件和去向，仅规范少量不改变施受关系的变体。
_TRANSFER = re.compile(
    r"把[\u3400-\u9fff]{2,9}?(?:藏进|藏在|塞进|放进|挂在|折成|叠成|摆成|缝在|贴在|夹进|扔进|埋在|装进)[\u3400-\u9fff]{2,9}"
)
_ROUTINE = re.compile(
    r"把(?:课本|书本|文具|手机|作业|钱包|衣服)(?:放进|塞进|装进|挂在)(?:书包|衣柜|背包|口袋|抽屉|衣架)"
)


def _fold(value):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", value).casefold())


def _person(name):
    return re.sub(r"(?:同[学學]|君|酱|さん|ちゃん)$", "", name)


@dataclass
class _Observation:
    text: str
    name: str
    nickname: str
    signs: set[str]
    scenes: set[str]
    cues: set[str]
    lines: set[str]
    actions: set[str]


def _observe(note, cues, name, nickname):
    if isinstance(cues, str):
        cues = (cues,)
    if (
        not isinstance(note, str)
        or not 1 <= len(note) <= 320
        or not isinstance(name, str)
        or len(name) > 24
        or not isinstance(nickname, str)
        or len(nickname) > 16
        or not isinstance(cues, (list, tuple))
        or len(cues) > 8
        or any(not isinstance(c, str) or len(c) > 40 for c in cues)
    ):
        return None
    for value in (note, name, nickname, *cues):
        if value and (unreliable(value) or _INVALID.search(_fold(value))):
            return None
    text, name, nickname = map(_fold, (note, name, nickname))
    if not text or (name and not text.startswith(name)):
        return None
    # 名字本身可能像动作词。角色归属已由上层核对，匹配时去掉名字。
    action = _DISMISS.sub("嘴硬", text.removeprefix(name))
    # 否定词有时属于动作本身，先完整识别常见固定说法。
    action = re.sub(r"(?:麦克风|话筒|麦)(?:还|竟然)?没关", "忘关麦", action)
    action = re.sub(
        r"谁[也都](?:赢不了|打不过|比不上)(?:我|他|她)|没(?:有)?人能?比(?:我|自己)更帅", "夸口", action
    )
    action = action.replace("满不在乎", "嘴硬").replace("头也不回", "转身")
    if _COUNTER.search(action) or _OTHER_ACTOR.search(action):
        return None
    if (
        not re.fullmatch(r"[a-z\u3041-\u30ff\u3400-\u9fff]{2,12}", nickname)
        or _GENERIC.fullmatch(nickname)
        or nickname in name
        or (name and name in nickname)
    ):
        nickname = ""
    signs = {key for key, pattern in _SIGNS.items() if pattern.search(action)}
    scenes = {key for key, forms in _SCENES.items() if any(signs.issuperset(form.split()) for form in forms)}
    # 线索只给可回查原句的动作加分，不能单独补出笔记里没有的动作。
    grounded = {
        s
        for c in cues
        if len(s := _fold(c)) >= 3 and s in text and any(_SIGNS[key].search(s) for key in signs)
    }
    lines = {
        s
        for line in _QUOTE.findall(text)
        if len(s := re.sub(r"\W", "", line)) >= 8 and not _COMMON_LINE.search(s)
    }
    objects = re.sub(
        r"[了的]", "", action.replace("将", "把").replace("放入", "放进").replace("塞入", "塞进")
    )
    actions = {s for s in _TRANSFER.findall(objects) if not _ROUTINE.match(s)}
    return _Observation(text, _person(name), nickname, signs, scenes, grounded, lines, actions)


def _compare(old, now):
    if (
        not old.name
        or old.name == now.name
        or (len(old.name) > 1 and old.name in now.text)
        or (len(now.name) > 1 and now.name in old.text)
    ):
        return None
    reasons = []
    points = 0
    if old.nickname and old.nickname == now.nickname:
        reasons.append("有相同的外号")
        points += 12
    if old.lines & now.lines:
        reasons.append("说过同一句特别的台词")
        points += 10
    if old.actions & now.actions:
        reasons.append("对相同的物件做了同样的动作")
        points += 7
    common = old.scenes & now.scenes
    for scene in _SCENES:
        if scene not in common:
            continue
        if "耍帅" in scene and "自称主角" not in (old.signs & now.signs):
            shared = old.signs & now.signs
            if "摆架势" in shared:
                scene = "摆出抢眼的架势耍帅"
            elif "当众" in shared:
                scene = "当众耍帅"
        reasons.append(scene)
        points += 5
    if not reasons:
        return None
    # 同类中优先选择细节也一致的场面，重复标注同一动作不叠加。
    points += min(4, len(old.signs & now.signs)) + bool(old.cues & now.cues)
    return points, reasons


def choose(
    candidates, *, note: str, cues=(), current_title: str = "", name: str = "", nickname: str = ""
) -> dict | None:
    """只从调用方已隔离的旧观察中选一条。score 为排序分，同分不同人时不做联想。"""
    current = series_key(current_title)
    if not isinstance(current_title, str) or (current_title and not current):
        return None
    now = _observe(note, cues, name, nickname)
    if not now or (nickname and not now.nickname):
        return None
    if not (now.nickname or now.scenes or now.lines or now.actions):
        return None
    best, result, actor, tied = 0, None, None, False
    if not isinstance(candidates, Iterable):
        return None
    for row in islice(candidates, 64):
        if not isinstance(row, dict):
            continue
        title = row.get("title")
        key = series_key(title)
        if not key or key == current or _INVALID.search(_fold(title)):
            continue
        old = _observe(row.get("evidence"), row.get("cues", ()), row.get("name"), row.get("nickname", ""))
        if not old or _GENERIC.fullmatch(old.name) or (now.nickname and now.nickname != old.nickname):
            continue
        if not (match := _compare(old, now)):
            continue
        score, reasons = match
        identity = key, old.name
        if score > best:
            best, actor, tied = score, identity, False
            result = {**row, "score": float(score), "matched_cues": reasons, "reason": "、".join(reasons[:2])}
        elif score == best and actor != identity:
            tied = True
    return None if tied else result
