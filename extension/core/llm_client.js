/**
 * 云端 / 本地兼容 LLM 改写引擎（与桌面端 v2.5 精简 SYSTEM_PROMPT 保持一致）
 *
 * - 零外部依赖，使用原生 fetch + AbortController 超时控制
 * - 支持任意 OpenAI 兼容 /chat/completions 接口（含本地 Ollama 免 Key 调用）
 * - 内置连续失败熔断器，故障期间快速回落至本地规则引擎
 */

import {
  getStyleInfo,
  isLocalEndpoint,
  normalizeConfig,
  validateEndpointSecurity,
} from "./config_schema.js";
import { buildCorrectionHint, validateRewrite } from "./output_guard.js";
import { maskPII, restorePII } from "./pii_guard.js";
import { filterRelevantProfile } from "./profile_gate.js";
import { SHARED_PROMPTS, SHARED_RULES } from "./shared_spec.js";

export const SYSTEM_PROMPT = SHARED_PROMPTS.system_prompt;
export const SCENE_DIRECTIVES = SHARED_PROMPTS.scene_directives || {};

const NAME_TO_SCENE_ID = Object.fromEntries(
  Object.entries(SHARED_RULES.scene_names || {}).map(([k, v]) => [v, k])
);

export class CircuitBreaker {
  constructor(failThreshold = 3, cooldownSec = 60, nowFn = () => Date.now()) {
    this.failThreshold = Math.max(1, Number(failThreshold) || 3);
    this.cooldownMs = Math.max(1000, (Number(cooldownSec) || 60) * 1000);
    this._now = nowFn;
    this._fails = 0;
    this._openUntil = 0;
  }

  allow() {
    return this._now() >= this._openUntil;
  }

  remainingSec() {
    return Math.max(0, Math.ceil((this._openUntil - this._now()) / 1000));
  }

  recordSuccess() {
    this._fails = 0;
    this._openUntil = 0;
  }

  recordFailure() {
    this._fails += 1;
    if (this._fails >= this.failThreshold) {
      this._openUntil = this._now() + this.cooldownMs;
      this._fails = 0;
    }
  }
}

export function buildUserMessage({
  text,
  sceneName = "",
  sceneId = "",
  tags = [],
  style = "plain",
  userProfile = "",
  recentContext = "",
  correctionHint = "",
}) {
  const parts = [];
  const hints = [];

  const resolvedSid = sceneId || NAME_TO_SCENE_ID[sceneName] || "";
  if (sceneName && sceneName !== "日常贴心解答") {
    hints.push(sceneName);
  }
  if (Array.isArray(tags) && tags.length > 0) {
    hints.push(tags.join("、"));
  }
  if (hints.length > 0) {
    parts.push(`提示:${hints.join("；")}`);
  }

  const directive = SCENE_DIRECTIVES[resolvedSid] || "";
  if (directive) {
    parts.push(`建议侧重:${directive}`);
  }

  const styleInfo = getStyleInfo(style);
  parts.push(`风格:${styleInfo.label}(${styleInfo.llmDesc})`);

  const cleanProfile = String(userProfile || "").trim();
  if (cleanProfile) {
    const compact = cleanProfile
      .split(/\r?\n/)
      .map((line) => line.trim())
      .filter(Boolean)
      .join("；");
    if (compact) {
      parts.push(`背景(仅相关时融入):${compact}`);
    }
  }

  const cleanCtx = String(recentContext || "").trim();
  if (cleanCtx) {
    parts.push(`上文(仅补全代词指代，勿复述回答):${cleanCtx.slice(0, 140)}`);
  }

  if (correctionHint) {
    parts.push(`纠偏要求:${correctionHint}`);
  }

  parts.push(`原句:${String(text || "").trim()}`);
  return parts.join("\n");
}

export function stripWrappingQuotes(text) {
  return String(text || "")
    .trim()
    .replace(/^["'“”「」]+/, "")
    .replace(/["'“”「」]+$/, "")
    .trim();
}

export function isLLMConfigured(config) {
  const cfg = normalizeConfig(config);
  if (!cfg.llmEnabled || !cfg.baseUrl || !cfg.model) {
    return false;
  }
  return Boolean(cfg.apiKey) || isLocalEndpoint(cfg.baseUrl);
}

export async function callChatCompletion({
  config,
  messages,
  timeoutSec,
  maxTokens,
  temperature,
  fetchImpl = globalThis.fetch,
}) {
  const cfg = normalizeConfig(config);
  if (!cfg.baseUrl || !cfg.model) {
    throw new Error("请先填写 Base URL 和模型名称");
  }
  if (!cfg.apiKey && !isLocalEndpoint(cfg.baseUrl)) {
    throw new Error("未配置 API Key");
  }
  const sec = validateEndpointSecurity(cfg.baseUrl, cfg.apiKey);
  if (!sec.ok) {
    throw new Error(sec.error);
  }

  const endpoint = `${cfg.baseUrl.replace(/\/+$/, "")}/chat/completions`;
  const controller = new AbortController();
  const timeoutMs = Math.round((timeoutSec ?? cfg.timeoutSec) * 1000);
  const timer = setTimeout(() => controller.abort(), timeoutMs);

  const headers = {
    "Content-Type": "application/json",
  };
  if (cfg.apiKey) {
    headers.Authorization = `Bearer ${cfg.apiKey}`;
  }

  const startedAt = Date.now();
  try {
    const response = await fetchImpl(endpoint, {
      method: "POST",
      headers,
      signal: controller.signal,
      body: JSON.stringify({
        model: cfg.model,
        messages,
        temperature: temperature ?? cfg.temperature,
        max_tokens: maxTokens ?? cfg.maxTokens,
        stream: false,
      }),
    });

    const latencyMs = Date.now() - startedAt;
    if (!response.ok) {
      let detail = "";
      try {
        const errBody = await response.json();
        detail = errBody?.error?.message || "";
      } catch {
        // ignore JSON parse failure on error response
      }
      const suffix = detail ? `：${detail.slice(0, 80)}` : "（请检查 API Key / Model / Base URL）";
      throw new Error(`HTTP ${response.status}${suffix}`);
    }

    const data = await response.json();
    const rawContent = data?.choices?.[0]?.message?.content;
    const content = stripWrappingQuotes(rawContent);
    if (!content) {
      throw new Error("模型返回内容为空");
    }

    const usage = data?.usage || {};
    const promptTokens = Number(usage.prompt_tokens || 0);
    const completionTokens = Number(usage.completion_tokens || 0);
    const totalTokens = Number(usage.total_tokens || promptTokens + completionTokens);

    return {
      content,
      meta: {
        latencyMs,
        promptTokens,
        completionTokens,
        totalTokens,
        model: cfg.model,
      },
    };
  } catch (err) {
    if (err && err.name === "AbortError") {
      throw new Error(`请求超时（>${(timeoutMs / 1000).toFixed(1)}s）`);
    }
    throw err;
  } finally {
    clearTimeout(timer);
  }
}

export async function rewriteWithLLM({
  config,
  text,
  sceneName = "",
  sceneId = "",
  tags = [],
  recentContext = "",
  breaker = null,
  enableGuardRetry = true,
  fetchImpl = globalThis.fetch,
}) {
  const cfg = normalizeConfig(config);
  if (!isLLMConfigured(cfg)) {
    throw new Error("未配置 API Key");
  }
  if (breaker && !breaker.allow()) {
    throw new Error(`熔断冷却中（剩余 ${breaker.remainingSec()}s）`);
  }

  const rawProfile = cfg.profileEnabled ? cfg.userProfile : "";
  const resolvedSid = sceneId || NAME_TO_SCENE_ID[sceneName] || "general";
  const { filtered: gatedProfile } = filterRelevantProfile(rawProfile, resolvedSid, text);

  // 6.1 发往云端前本地脱敏 PII，返回后本地无损还原
  const p1 = maskPII(text);
  const p2 = recentContext ? maskPII(recentContext, p1.mapping) : { masked: "", mapping: p1.mapping };
  const p3 = gatedProfile ? maskPII(gatedProfile, p2.mapping) : { masked: "", mapping: p2.mapping };
  const piiMapping = p3.mapping;
  const piiMaskedCount = Object.keys(piiMapping).length;

  const userMessage = buildUserMessage({
    text: p1.masked,
    sceneName,
    sceneId: resolvedSid,
    tags,
    style: cfg.style,
    userProfile: p3.masked,
    recentContext: p2.masked,
  });

  try {
    const res = await callChatCompletion({
      config: cfg,
      messages: [
        { role: "system", content: SYSTEM_PROMPT },
        { role: "user", content: userMessage },
      ],
      fetchImpl,
    });

    let finalContent = restorePII(res.content, piiMapping);
    let guardCheck = validateRewrite(text, finalContent);
    let guardRetried = false;
    let totalLatency = res.meta.latencyMs;
    let totalTokens = res.meta.totalTokens;

    if (!guardCheck.ok && enableGuardRetry) {
      guardRetried = true;
      const retryMessage = buildUserMessage({
        text: p1.masked,
        sceneName,
        sceneId: resolvedSid,
        tags,
        style: cfg.style,
        userProfile: p3.masked,
        recentContext: p2.masked,
        correctionHint: buildCorrectionHint(guardCheck.issues),
      });
      try {
        const retryRes = await callChatCompletion({
          config: cfg,
          messages: [
            { role: "system", content: SYSTEM_PROMPT },
            { role: "user", content: retryMessage },
          ],
          temperature: Math.min(cfg.temperature, 0.2),
          fetchImpl,
        });
        totalLatency += retryRes.meta.latencyMs;
        totalTokens += retryRes.meta.totalTokens;
        const cand = restorePII(retryRes.content, piiMapping);
        const check2 = validateRewrite(text, cand);
        if (check2.ok || check2.issues.length < guardCheck.issues.length) {
          finalContent = cand;
          guardCheck = check2;
        }
      } catch {
        // ignore retry error and keep first result
      }
    }

    if (breaker) breaker.recordSuccess();
    return {
      content: finalContent,
      meta: {
        ...res.meta,
        latencyMs: totalLatency,
        totalTokens,
        piiMaskedCount,
        guardPassed: guardCheck.ok,
        guardRetried,
        guardIssues: guardCheck.issues,
      },
    };
  } catch (err) {
    if (breaker) breaker.recordFailure();
    throw err;
  }
}

export async function testConnection(config, fetchImpl = globalThis.fetch) {
  const cfg = normalizeConfig(config);
  const res = await callChatCompletion({
    config: cfg,
    messages: [
      { role: "system", content: SYSTEM_PROMPT },
      { role: "user", content: "风格:长辈大白话(要求对方大白话、少术语、先给结论)\n原句:血糖高能吃西瓜吗" },
    ],
    timeoutSec: Math.max(cfg.timeoutSec, 8.0),
    maxTokens: 160,
    temperature: 0.3,
    fetchImpl,
  });
  return res;
}
