/**
 * 结构化画像前置相关性门控模块（v3.6，对齐 profile_gate.py）
 */

const LOCATION_RE =
  /(?:所在城市|居住|住在|坐标|常住|城市[：:]|省份|北京|上海|广州|深圳|长沙|杭州|成都|武汉|南京|重庆|西安|天津|苏州|郑州|青岛|省|市)/;
const HEALTH_RE =
  /(?:血糖|高血糖|糖尿病|血压|高血压|血脂|痛风|尿酸|忌口|过敏|心脏|肾|肝|结节|怀孕|哺乳|慢性病|骨质疏松|胃病|控糖|低糖|三高)/;
const PREF_RE =
  /(?:回答|回复|风格|简短|详细|大白话|分点|直白|通俗|少术语|不要太长|口语|精炼|简洁)/;

const LOCATION_SCENES = new Set(["process_guide"]);
const LOCATION_QUERY_RE =
  /(?:医保|报销|异地就医|备案|社保|退休|公积金|补办|身份证|过户|补贴|政策|落户|挂号|医院|天气|旅游|景点|郊游|特产|这边|本地|哪里办|在哪办|养老金|电费|水费|供暖)/;

const HEALTH_SCENES = new Set(["health_diet", "health_report", "health_symptom"]);
const NON_HEALTH_SCENES = new Set([
  "process_guide",
  "practical_doc",
  "blessing_post",
  "scam_check",
  "howto_device",
  "social_reply",
  "concept_explain",
]);
const ELDER_OR_FAMILY_RE =
  /(?:老人|长辈|老年人|我妈|妈妈|我爸|爸爸|爷爷|奶奶|外公|外婆|家里人|爸妈|父母)/;
const FOOD_OR_GIFT_RE =
  /(?:水果|吃|喝|月饼|零食|保健品|营养品|补钙|滋补|进补|补品|汤|牛奶|酸奶|坚果|甜食|点心|糖果|药|体检|血压计|血糖仪|食谱|买什么|买啥|送什么|送啥)/;
const HEALTH_QUERY_RE =
  /(?:血糖|血压|痛风|尿酸|糖尿病|高血压|控糖|低糖|忌口|降糖|降压|养生|三高)/;

export function parseProfileItems(userProfile) {
  const raw = String(userProfile || "").trim();
  if (!raw) return [];
  const parts = raw
    .split(/[\r\n;；]+/)
    .map((p) => p.trim())
    .filter(Boolean);

  return parts.map((part) => {
    if (HEALTH_RE.test(part)) return { category: "health", text: part };
    if (LOCATION_RE.test(part)) return { category: "location", text: part };
    if (PREF_RE.test(part)) return { category: "preference", text: part };
    return { category: "other", text: part };
  });
}

function hasKeywordOverlap(itemText, query) {
  const tokens = itemText.match(/[\u4e00-\u9fff]{2,}|[A-Za-z0-9]{2,}/g) || [];
  return tokens.some((tok) => query.includes(tok));
}

export function filterRelevantProfile(userProfile, sceneId, text) {
  const items = parseProfileItems(userProfile);
  if (items.length === 0) {
    return { filtered: "", kept: [], dropped: [] };
  }

  const q = String(text || "").trim();
  const sid = String(sceneId || "general").trim();

  const allowLocation = LOCATION_SCENES.has(sid) || LOCATION_QUERY_RE.test(q);
  const allowHealth =
    !NON_HEALTH_SCENES.has(sid) &&
    (HEALTH_SCENES.has(sid) ||
      HEALTH_QUERY_RE.test(q) ||
      (ELDER_OR_FAMILY_RE.test(q) && FOOD_OR_GIFT_RE.test(q)));

  const kept = [];
  const dropped = [];

  for (const item of items) {
    if (item.category === "preference") {
      kept.push(item.text);
    } else if (item.category === "location") {
      (allowLocation ? kept : dropped).push(item.text);
    } else if (item.category === "health") {
      (allowHealth ? kept : dropped).push(item.text);
    } else {
      (hasKeywordOverlap(item.text, q) ? kept : dropped).push(item.text);
    }
  }

  return {
    filtered: kept.join("；"),
    kept,
    dropped,
  };
}
