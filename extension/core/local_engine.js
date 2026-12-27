/**
 * 本地多形态意图路由 + 动态上下文融合模块（完整对齐桌面端 templates.py）
 *
 * - 防误触与边界校验：长度校验、代码特征过滤、标点过滤、防重复增强拦截
 * - 12 种细分场景 × 差异化提问骨架
 * - 动态上下文抽取（人群对象 / 紧迫度 / 性价比 / 对比决策 / 委婉体面）
 */

import { getStyleInfo } from "./config_schema.js";
import { filterRelevantProfile } from "./profile_gate.js";
import { SHARED_RULES, SHARED_TEMPLATES } from "./shared_spec.js";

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

function renderTemplate(template, vars) {
  return String(template || "").replace(/\{([a-z_]+)\}/g, (_m, key) =>
    Object.prototype.hasOwnProperty.call(vars, key) ? String(vars[key]) : ""
  );
}

export function buildEnhancedPrompt(text, style = "plain", userProfile = "", recentContext = "") {
  const cleaned = String(text || "").trim();
  const { sceneId, sceneName } = classifyIntent(cleaned);
  const sig = detectSignals(cleaned);

  const aud = sig.audiencePhrase;
  const slots = SHARED_TEMPLATES.slots;
  const tpl = SHARED_TEMPLATES.scenes[sceneId] || SHARED_TEMPLATES.scenes.general;
  const who = aud && tpl.who_template ? renderTemplate(tpl.who_template, { aud }) : "";

  let body = renderTemplate(tpl.body, {
    who,
    text: cleaned,
    urgent_head: sig.isUrgent ? slots.urgent_head : "",
    compare_tail: sig.isCompare ? slots.compare_tail : "",
    tone_note: sig.isGentle ? slots.tone_gentle : slots.tone_default,
    online_tip: sig.isOnline ? slots.online_yes : slots.online_no,
    budget_tip: sig.isBudget
      ? sceneId === "shopping_compare"
        ? slots.budget_shopping
        : slots.budget_general
      : "",
  }).trim();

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
