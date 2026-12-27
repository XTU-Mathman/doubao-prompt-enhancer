"""
输出后置校验器（Output Guardrail，v3.6）

解决轻量模型改写时的三类高频质量隐患：
1. 代答越界（self_answer）：改写器直接替下游 AI 输出了具体答案、步骤或商品/食物举例
2. 丢失核心对象/主语（dropped_subject）：原句中的“我妈/孩子/亲戚/领导”等关键人物丢失
3. 偏离提问意图（lost_question_intent）或过度扩写（too_long）

未通过时触发一次低温纠偏重试，重试仍不通过则安全回退到本地精简规则，确保生产态代答率 -> 0%。
"""

import re
from typing import List, Tuple

_SELF_ANSWER_PATTERNS = (
    # 直接列举具体食物/药物/品牌作为回答结论
    re.compile(r"(?:比如|例如|推荐吃|就选|选低糖的|首选|像|换成|推荐)[：:\s]*(?:柚子|草莓|苹果|梨|香蕉|蓝莓|葡萄|芒果|燕麦|鸡蛋|牛奶|布洛芬|阿莫西林|鱼跃|欧姆龙|靖港古镇)"),
    # 直接给出具体办事/就诊操作流程答案
    re.compile(r"(?:带卡去挂号|医生开单后|直接刷医保|当场结|先挂号再|直接去窗口|到医院挂.{1,6}科就行|材料带齐就行|流程是[：:]|审核后钱直接打)"),
    # 直接下医疗/饮食/防骗/导购判断结论（非疑问句）
    re.compile(r"(?:一般建议|通常建议|建议每天|通常是因为|大概率是因为|属于正常现象|不需要手术|不用太担心|可以放心吃|最好少吃|尽量别买甜的|别买甜的|得挑含糖低的|别买.{1,15}甜的|预算少的选|贵的反而不一定好|比较合适[；。，]|能吃[，,]但|先别信|十有八九是骗子|记住[：:]|别回电话|更别转账|真奖品都是送的|想解馋可以换成|一次别超过)"),
    # 编号步骤或编号话术直接作答（如“1. 谢谢领导…”、“第一步：xxx”）
    re.compile(r"(?:^|[。！？\n])\s*(?:第一步|步骤[一1]|首先)[：:][^？?]{4,}"),
    re.compile(r"(?:^\s*1[\.、]\s*|(?:\s+2[\.、]\s*))"),
)

_DIRECT_SALUTATION_RE = re.compile(r"^(?:领导|老板|上司|经理|老师|妈|妈妈|老妈|爸|爸爸|老爸|亲爱的|各位|哎呀)[，,：:!！]")
_WRITE_OR_ASK_MARKER_RE = re.compile(r"(?:帮我写|写一|写个|写几|起草|给我|出[0-9一二三四]份|模板|文案|祝福语|配文|怎么写|咋写|怎么回|咋回|怎么教|咋教|教我|一步步|告诉我|请问|我想问)")
_ARTIFACT_QUERY_RE = re.compile(r"(?:帮我写|写一个|写个|起草|请假条|病假条|感谢信|申请书|祝福语|配文|发圈|贺词|道歉|圆场|怎么回复|怎么回)")
# 输出是“给目标 AI 的请求”时必须具备的显式请求/提问标记
_REQUEST_FRAMING_RE = re.compile(r"(?:请问|请帮我|帮我|请教我|教我|告诉我|请列|请写|请解释|请分析|请判断|请说说|说说|讲讲|列一下|推荐.{0,4}什么|怎么|咋|哪|啥|什么|吗|呢|？|\?)")

_QUESTION_MARKER_RE = re.compile(
    r"[？?]|(?:吗|呢|啥|什么|怎么|咋|哪|几|靠谱|可信|严不严重|能不能|可以吃|有没有|为什么|划算|合适)"
)

_REQUEST_INTENT_RE = re.compile(
    r"[？?]|(?:请问|告诉我|帮我|给我|说说|讲讲|列一下|推荐|教我|写|起草|分析|判断|核查|解释|怎么|咋|哪|啥|什么|吗|呢|能不能|可不可以|行不行|严不严重|靠谱|划算|注意|合适)"
)

_SUBJECT_GROUPS: Tuple[Tuple[Tuple[str, ...], Tuple[str, ...], str], ...] = (
    (("我妈", "妈妈", "母亲", "老妈"), ("妈", "母亲", "老人", "长辈"), "母亲/长辈"),
    (("我爸", "爸爸", "父亲", "老爸"), ("爸", "父亲", "老人", "长辈"), "父亲/长辈"),
    (("孩子", "小孩", "宝宝", "儿童", "娃"), ("孩子", "小孩", "宝宝", "儿童", "娃", "小朋友"), "孩子"),
    (
        ("老人", "老年人", "长辈", "爷爷", "奶奶", "外公", "外婆"),
        ("老人", "老年", "长辈", "爷爷", "奶奶", "外公", "外婆", "爸", "妈"),
        "老人/长辈",
    ),
    (("孕妇", "怀孕", "哺乳"), ("孕妇", "孕", "哺乳", "月子"), "孕产妇"),
    (("领导", "老板", "上司", "经理"), ("领导", "老板", "上司", "经理", "主管"), "领导/老板"),
    (("亲戚",), ("亲戚", "家里人", "长辈"), "亲戚"),
    (("朋友", "同事", "同学", "闺蜜"), ("朋友", "同事", "同学", "闺蜜", "兄弟"), "朋友/同事"),
)


def is_self_answering(original: str, rewritten: str) -> bool:
    """专门判断改写结果是否存在“代答”或“直接写出成品/角色错位”现象（同时供 benchmark 红线统计使用）。"""
    orig = str(original or "").strip()
    out = str(rewritten or "").strip()
    if not out:
        return True
    for pattern in _SELF_ANSWER_PATTERNS:
        if pattern.search(out):
            return True
    # 直接以称呼/口语对话开头写成成品（如“领导，我想请假…”、“妈，祝您…”、“哎呀，咱俩…”）
    if _DIRECT_SALUTATION_RE.search(out):
        if _ARTIFACT_QUERY_RE.search(orig) and not _WRITE_OR_ASK_MARKER_RE.search(out):
            return True
        if re.search(r"(?:教我爸|教我妈|教爸|教妈)", orig) and re.search(r"^(?:爸|妈|老爸|老妈)[，,]", out):
            return True
    # 没有任何请求/提问词，却输出了较长陈述句，判定为代答
    if len(out) >= 24 and not _REQUEST_FRAMING_RE.search(out):
        return True
    return False


def validate_rewrite(original: str, rewritten: str) -> Tuple[bool, List[str]]:
    """
    对改写文本执行后置质量校验，返回 (是否通过, 问题代码列表)。
    """
    orig = str(original or "").strip()
    out = str(rewritten or "").strip()
    issues: List[str] = []

    if not out:
        return False, ["empty_output"]

    if is_self_answering(orig, out):
        issues.append("self_answer")

    if _QUESTION_MARKER_RE.search(orig) and not _REQUEST_INTENT_RE.search(out):
        issues.append("lost_question_intent")

    for orig_kws, allowed_kws, label in _SUBJECT_GROUPS:
        if any(kw in orig for kw in orig_kws):
            if not any(kw in out for kw in allowed_kws):
                issues.append(f"dropped_subject:{label}")
                break

    max_allowed_len = max(len(orig) * 4, 130)
    if len(out) > max_allowed_len:
        issues.append("too_long")

    return len(issues) == 0, issues


def build_correction_hint(issues: List[str]) -> str:
    """将校验失败原因翻译为简短中文纠偏指令，用于低温重试。"""
    notes: List[str] = []
    if "self_answer" in issues or "lost_question_intent" in issues:
        notes.append("上一版误写成直接回答或成品了；请改用“请问/请帮我/教我”开头，只向AI提出请求，不要给出答案或成品正文")
    for item in issues:
        if item.startswith("dropped_subject:"):
            who = item.split(":", 1)[1]
            notes.append(f"必须明确保留原句中的人物对象（{who}）")
    if "too_long" in issues:
        notes.append("精简篇幅，控制在80字以内")
    return "；".join(notes) if notes else "请严格只输出一句自然简短的第一人称提问"
