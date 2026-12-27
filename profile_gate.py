"""
结构化画像前置相关性门控模块（v3.6）

核心思路：
- 兼容现有自由文本 user_profile（按换行/分号自动拆条并归类为 location / health / preference / other）
- 在发送给小模型前，依据当前场景 scene_id 与原句语义做确定性前置门控：
  * 地域/城市项：仅政务办事、医保/政策、出行/本地相关提问才放行
  * 家人健康/慢病项：仅健康类场景，或明确给老人/家人选吃/送营养品时才放行；
    像“红烧肉怎么做好吃不腻”这类普通菜谱若未提老人/控糖，直接物理过滤掉，根治串味
  * 回答偏好项（简短/大白话/分点）：全局安全放行，不带来事实串味
"""

import re
from typing import List, Tuple

_LOCATION_RE = re.compile(
    r"(?:所在城市|居住|住在|坐标|常住|城市[：:]|省份|北京|上海|广州|深圳|长沙|杭州|成都|武汉|南京|重庆|西安|天津|苏州|郑州|青岛|省|市)"
)
_HEALTH_RE = re.compile(
    r"(?:血糖|高血糖|糖尿病|血压|高血压|血脂|痛风|尿酸|忌口|过敏|心脏|肾|肝|结节|怀孕|哺乳|慢性病|骨质疏松|胃病|控糖|低糖|三高)"
)
_PREF_RE = re.compile(
    r"(?:回答|回复|风格|简短|详细|大白话|分点|直白|通俗|少术语|不要太长|口语|精炼|简洁)"
)

_LOCATION_SCENES = frozenset({"process_guide"})
_LOCATION_QUERY_RE = re.compile(
    r"(?:医保|报销|异地就医|备案|社保|退休|公积金|补办|身份证|过户|补贴|政策|落户|挂号|医院|天气|旅游|景点|郊游|特产|这边|本地|哪里办|在哪办|养老金|电费|水费|供暖)"
)

_HEALTH_SCENES = frozenset({"health_diet", "health_report", "health_symptom"})
_NON_HEALTH_SCENES = frozenset(
    {"process_guide", "practical_doc", "blessing_post", "scam_check", "howto_device", "social_reply", "concept_explain"}
)
_ELDER_OR_FAMILY_RE = re.compile(r"(?:老人|长辈|老年人|我妈|妈妈|我爸|爸爸|爷爷|奶奶|外公|外婆|家里人|爸妈|父母)")
_FOOD_OR_GIFT_RE = re.compile(
    r"(?:水果|吃|喝|月饼|零食|保健品|营养品|补钙|滋补|进补|补品|汤|牛奶|酸奶|坚果|甜食|点心|糖果|药|体检|血压计|血糖仪|食谱|买什么|买啥|送什么|送啥)"
)
_HEALTH_QUERY_RE = re.compile(r"(?:血糖|血压|痛风|尿酸|糖尿病|高血压|控糖|低糖|忌口|降糖|降压|养生|三高)")


def parse_profile_items(user_profile: str) -> List[Tuple[str, str]]:
    """将自由文本画像拆分为 [(category, text), ...]。"""
    raw = str(user_profile or "").strip()
    if not raw:
        return []
    parts = [p.strip() for p in re.split(r"[\r\n;；]+", raw) if p.strip()]
    items: List[Tuple[str, str]] = []
    for part in parts:
        if _HEALTH_RE.search(part):
            cat = "health"
        elif _LOCATION_RE.search(part):
            cat = "location"
        elif _PREF_RE.search(part):
            cat = "preference"
        else:
            cat = "other"
        items.append((cat, part))
    return items


def _has_keyword_overlap(item_text: str, query: str) -> bool:
    tokens = re.findall(r"[\u4e00-\u9fff]{2,}|[A-Za-z0-9]{2,}", item_text)
    for tok in tokens:
        if tok in query:
            return True
    return False


def filter_relevant_profile(
    user_profile: str,
    scene_id: str,
    text: str,
) -> Tuple[str, List[str], List[str]]:
    """
    按当前场景与原句执行前置相关性门控。
    返回：(过滤后的背景文本, 保留项列表, 拦截项列表)
    """
    items = parse_profile_items(user_profile)
    if not items:
        return "", [], []

    q = str(text or "").strip()
    sid = str(scene_id or "general").strip()

    allow_location = sid in _LOCATION_SCENES or bool(_LOCATION_QUERY_RE.search(q))
    allow_health = (
        sid not in _NON_HEALTH_SCENES
        and (
            sid in _HEALTH_SCENES
            or bool(_HEALTH_QUERY_RE.search(q))
            or (bool(_ELDER_OR_FAMILY_RE.search(q)) and bool(_FOOD_OR_GIFT_RE.search(q)))
        )
    )

    kept: List[str] = []
    dropped: List[str] = []

    for cat, content in items:
        if cat == "preference":
            kept.append(content)
        elif cat == "location":
            if allow_location:
                kept.append(content)
            else:
                dropped.append(content)
        elif cat == "health":
            if allow_health:
                kept.append(content)
            else:
                dropped.append(content)
        else:
            if _has_keyword_overlap(content, q):
                kept.append(content)
            else:
                dropped.append(content)

    return "；".join(kept), kept, dropped
