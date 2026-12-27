/**
 * 本地多形态意图路由 + 动态上下文融合模块（完整对齐桌面端 templates.py）
 *
 * - 防误触与边界校验：长度校验、代码特征过滤、标点过滤、防重复增强拦截
 * - 12 种细分场景 × 差异化提问骨架
 * - 动态上下文抽取（人群对象 / 紧迫度 / 性价比 / 对比决策 / 委婉体面）
 */

import { getStyleInfo } from "./config_schema.js";
import { filterRelevantProfile } from "./profile_gate.js";
import { SHARED_RULES } from "./shared_spec.js";

export const TEMPLATE_MARKER = SHARED_RULES.template_marker;
export const MIN_TEXT_LENGTH = SHARED_RULES.min_text_length;
export const MAX_TEXT_LENGTH = SHARED_RULES.max_text_length;

const CODE_KEYWORDS = SHARED_RULES.code_keywords;

const CODE_PATTERNS = [
  /\{\s*\}|\{[^}\n]{2,}\}/,
  /<\/?[a-zA-Z][^>\n]*>/,
  /==|!=|=>|->|&&|\|\|/,
];

export const SCENE_NAMES = SHARED_RULES.scene_names;
const SCENE_KEYWORDS = SHARED_RULES.scene_keywords;
const AUDIENCE_RULES = SHARED_RULES.audience_rules;
const SIGNAL_KEYWORDS = SHARED_RULES.signal_keywords;

function includesAny(text, keywords) {
  return keywords.some((kw) => text.includes(kw));
}

export function detectSignals(text) {
  let audienceTag = "";
  let audiencePhrase = "";
  for (const [keywords, tag, phrase] of AUDIENCE_RULES) {
    if (includesAny(text, keywords)) {
      audienceTag = tag;
      audiencePhrase = phrase;
      break;
    }
  }

  const isUrgent = includesAny(text, SIGNAL_KEYWORDS.urgent);
  const isBudget = includesAny(text, SIGNAL_KEYWORDS.budget);
  const isCompare = includesAny(text, SIGNAL_KEYWORDS.compare);
  const isOnline = includesAny(text, SIGNAL_KEYWORDS.online);
  const isGentle = includesAny(text, SIGNAL_KEYWORDS.gentle);

  const tags = [];
  if (audienceTag) tags.push(audienceTag);
  if (isUrgent) tags.push("紧急");
  if (isBudget) tags.push("看重性价比");
  if (isCompare) tags.push("对比决策");
  if (isGentle) tags.push("委婉体面");

  return {
    audienceTag,
    audiencePhrase,
    isUrgent,
    isBudget,
    isCompare,
    isOnline,
    isGentle,
    tags,
  };
}

export function shouldEnhance(text) {
  if (!text || !String(text).trim()) {
    return { ok: false, reason: "输入框为空或未抓取到有效文本" };
  }

  const cleaned = String(text).trim();

  if (
    cleaned.includes(TEMPLATE_MARKER) ||
    cleaned.includes("【我的原始需求】") ||
    cleaned.includes("（原始问题：")
  ) {
    return { ok: false, reason: "检测到内容已增强过，防止重复套娃" };
  }

  if (!/[\u4e00-\u9fffA-Za-z0-9]/.test(cleaned)) {
    return { ok: false, reason: "仅包含标点或符号，无有效文本内容，跳过增强" };
  }

  const length = cleaned.length;
  if (length < MIN_TEXT_LENGTH) {
    return { ok: false, reason: `文本过短（${length} 字 < ${MIN_TEXT_LENGTH} 字），跳过增强` };
  }
  if (length > MAX_TEXT_LENGTH) {
    return {
      ok: false,
      reason: `文本过长（${length} 字 > ${MAX_TEXT_LENGTH} 字，疑似长文或完整指令），跳过增强`,
    };
  }

  const lowerText = cleaned.toLowerCase();
  for (const kw of CODE_KEYWORDS) {
    if (lowerText.includes(kw)) {
      return { ok: false, reason: `检测到代码关键字 \`${kw.trim()}\`，跳过增强以防破坏代码` };
    }
  }

  for (const pattern of CODE_PATTERNS) {
    if (pattern.test(cleaned)) {
      return { ok: false, reason: "检测到编程符号/标签特征，跳过增强以防破坏代码" };
    }
  }

  return { ok: true, reason: "" };
}

export function classifyIntent(text) {
  const cleaned = String(text || "").trim();
  let bestScene = "general";
  let bestScore = 0;

  for (const [sceneId, keywordWeights] of Object.entries(SCENE_KEYWORDS)) {
    let score = 0;
    for (const [keyword, weight] of keywordWeights) {
      if (cleaned.includes(keyword)) {
        score += weight;
      }
    }
    if (score > bestScore) {
      bestScore = score;
      bestScene = sceneId;
    }
  }

  if (bestScore <= 0) {
    return { sceneId: "general", sceneName: SCENE_NAMES.general, score: 0 };
  }

  return { sceneId: bestScene, sceneName: SCENE_NAMES[bestScene], score: bestScore };
}

export function buildEnhancedPrompt(text, style = "plain", userProfile = "", recentContext = "") {
  const cleaned = String(text || "").trim();
  const { sceneId, sceneName } = classifyIntent(cleaned);
  const sig = detectSignals(cleaned);

  const aud = sig.audiencePhrase;
  const urgentHead = sig.isUrgent ? "我现在比较急，请把立刻要做的放最前面。" : "";
  const compareTail = sig.isCompare ? "多选项请用简明对比列出优缺点。" : "";

  let body = "";

  if (sceneId === "health_diet") {
    const who = aud ? `给${aud}吃，` : "";
    body =
      `${who}关于「${cleaned}」，请用大白话直接告诉我（仅供参考）：` +
      "能不能吃、每次最多吃多少、什么搭配要避雷，以及更安全的替代选择。";
  } else if (sceneId === "health_report") {
    const who = aud ? `这是${aud}的体检情况：` : "";
    body =
      `${who}「${cleaned}」。请用通俗例子讲明白：严不严重、常见原因是什么、` +
      "需要复查还是挂【什么科】看医生，以及饮食作息最该改哪 2 点。（提示非医疗诊断即可）";
  } else if (sceneId === "health_symptom") {
    const who = aud ? `${aud}遇到：` : "";
    body =
      `${urgentHead}${who}「${cleaned}」。请按轻重分三档说清（仅供参考）：` +
      "居家如何安全缓解、什么情况该去医院挂【什么科】、出现哪几种危险信号必须立刻急诊。";
  } else if (sceneId === "social_reply") {
    const who = aud ? `对方是${aud}，` : "";
    const toneNote = sig.isGentle ? "把面子给足、不伤和气。" : "像真人发微信一样自然。";
    body =
      `${who}遇到「${cleaned}」。${toneNote}` +
      "别讲道理，直接给 3 条能复制发微信的短回复：温和兜底版、礼貌划边界版、对方追问时的收尾话术。";
  } else if (sceneId === "practical_doc") {
    const who = aud ? `发给${aud}，` : "";
    body =
      `${who}帮我写「${cleaned}」。直接出 2 份成品：` +
      "① 正式书面版（姓名/日期用【】留空）；② 微信精简版（三五句话发手机）。";
  } else if (sceneId === "blessing_post") {
    const who = aud ? `面向${aud}，` : "";
    body =
      `${who}想发「${cleaned}」。直接给 4 条 50 字内不俗气的短文案，` +
      "涵盖真诚走心、轻松俏皮、大气简短、微幽默，不要解释直接列正文。";
  } else if (sceneId === "process_guide") {
    const who = aud ? `帮${aud}办：` : "";
    const onlineTip = sig.isOnline
      ? "优先说清在哪个微信/支付宝政务小程序办，"
      : "先说能不能手机线上办，";
    body =
      `${urgentHead}${who}「${cleaned}」。${onlineTip}` +
      "列出必备材料清单、一步步办理流程和最容易白跑的避坑点（各地不同先按通用做法讲）。";
  } else if (sceneId === "scam_check") {
    const who = aud ? `${aud}碰到：` : "";
    body =
      `${urgentHead}${who}「${cleaned}」。请按防骗视角把关：` +
      "先判正规还是骗局、拆解常见套路风险，并给 2 条立刻能核验真假的办法与绝对底线。";
  } else if (sceneId === "concept_explain") {
    body = (
      `「${cleaned}」没太搞懂，请别照搬百科：先用一句大白话说清它是啥，` +
      `再拿日常生活打个比方，最后说明跟普通人钱包或生活有什么关系。${compareTail}`
    ).trim();
  } else if (sceneId === "shopping_compare") {
    const who = aud ? `给${aud}买，` : "";
    const budgetTip = sig.isBudget ? "看重性价比不想花冤枉钱。" : "";
    body = (
      `${who}想搞懂「${cleaned}」。${budgetTip}` +
      `请只说最关键的 2~3 个硬指标、按入门/主流/一步到位分档推荐，并点出最易踩的 2 个坑。${compareTail}`
    ).trim();
  } else if (sceneId === "howto_device") {
    const who = aud ? `教${aud}操作：` : "";
    body =
      `${urgentHead}${who}「${cleaned}」。请一步一个动作写清点屏幕哪个位置和图标；` +
      "若是设备故障，按由简到繁给 3 个常见排查动作。";
  } else if (sceneId === "cooking_recipe") {
    const who = aud ? `做给${aud}吃，` : "";
    body =
      `${who}想做「${cleaned}」。直接给厨房速查：主料调料精确到几勺/几克、` +
      "火候和大概几分钟，以及防腥防翻车最关键的 1 个细节。";
  } else {
    const who = aud ? `关于${aud}：` : "";
    const budgetTip = sig.isBudget ? "优先给省钱实惠的做法。" : "";
    body = (
      `${urgentHead}${who}「${cleaned}」。${budgetTip}` +
      `请第一句先给结论，再用 1、2、3 分点写清具体做法。${compareTail}` +
      "缺前提先按常见情况答，最后可问我 1~2 个补充信息。"
    ).trim();
  }

  const styleInfo = getStyleInfo(style);
  const extraLines = [];
  if (styleInfo.id === "concise" || styleInfo.id === "detailed") {
    extraLines.push(styleInfo.localHint);
  }

  const { filtered } = filterRelevantProfile(userProfile, sceneId, cleaned);
  if (filtered) {
    const compact =
      filtered.length > 120
        ? filtered.slice(0, 120).replace(/[；，,\s]+$/, "") + "..."
        : filtered;
    extraLines.push(`补充背景：${compact}。`);
  }

  const cleanCtx = String(recentContext || "").trim();
  if (cleanCtx) {
    const shortCtx = cleanCtx.length > 80 ? cleanCtx.slice(0, 80) + "…" : cleanCtx;
    body = `承接上一轮对话（「${shortCtx}」），${body}`;
  }

  if (extraLines.length > 0) {
    body = `${body}\n${extraLines.join("\n")}`;
  }

  return {
    enhancedText: `${body}\n${TEMPLATE_MARKER}${cleaned}]`,
    sceneId,
    sceneName,
    tags: sig.tags,
  };
}
