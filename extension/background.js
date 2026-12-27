/**
 * MV3 Service Worker：双引擎调度（L1 云端 AI -> L2 本地规则兜底）、配置与历史管理
 */

import {
  MAX_HISTORY_ITEMS,
  STORAGE_KEYS,
  normalizeConfig,
} from "./core/config_schema.js";
import { isFollowUpQuery, sanitizeContext } from "./core/context_detector.js";
import { buildEnhancedPrompt, shouldEnhance } from "./core/local_engine.js";
import {
  CircuitBreaker,
  isLLMConfigured,
  rewriteWithLLM,
  testConnection,
} from "./core/llm_client.js";

let breaker = new CircuitBreaker(3, 60);
let breakerSignature = "3:60";

function ensureBreaker(cfg) {
  const sig = `${cfg.breakerFailThreshold}:${cfg.breakerCooldownSec}`;
  if (sig !== breakerSignature) {
    breaker = new CircuitBreaker(cfg.breakerFailThreshold, cfg.breakerCooldownSec);
    breakerSignature = sig;
  }
  return breaker;
}

async function getStoredConfig() {
  const data = await chrome.storage.local.get(STORAGE_KEYS.CONFIG);
  return normalizeConfig(data[STORAGE_KEYS.CONFIG]);
}

async function saveStoredConfig(rawConfig) {
  const normalized = normalizeConfig(rawConfig);
  await chrome.storage.local.set({ [STORAGE_KEYS.CONFIG]: normalized });
  ensureBreaker(normalized);
  return normalized;
}

async function getHistory() {
  const data = await chrome.storage.local.get(STORAGE_KEYS.HISTORY);
  return Array.isArray(data[STORAGE_KEYS.HISTORY]) ? data[STORAGE_KEYS.HISTORY] : [];
}

async function appendHistory(entry) {
  const current = await getHistory();
  const next = [entry, ...current].slice(0, MAX_HISTORY_ITEMS);
  await chrome.storage.local.set({ [STORAGE_KEYS.HISTORY]: next });
  return next;
}

async function handleEnhanceText(payload) {
  const rawText = String(payload?.text || "").trim();
  const site = String(payload?.site || "").trim();
  const rawContext = String(payload?.recentContext || "").trim();
  const skipHistory = Boolean(payload?.skipHistory);
  const overrideConfig =
    payload?.overrideConfig && typeof payload.overrideConfig === "object"
      ? normalizeConfig({ ...(await getStoredConfig()), ...payload.overrideConfig })
      : null;
  const cfg = overrideConfig || (await getStoredConfig());

  if (!cfg.enabled && !skipHistory) {
    return { ok: false, skipped: true, reason: "扩展已暂停，请在右上角图标中重新启用" };
  }

  const guard = shouldEnhance(rawText);
  if (!guard.ok) {
    return { ok: false, skipped: true, reason: guard.reason };
  }

  // 多轮追问上下文感知：仅当开启开关且识别为指代/省略追问时才附带只读上文摘要
  let activeContext = "";
  if (cfg.contextAwareEnabled && rawContext) {
    const followUp = isFollowUpQuery(rawText);
    if (followUp.isFollowUp) {
      activeContext = sanitizeContext(rawContext, 140);
    }
  }

  const startedAt = Date.now();
  const localProfile = cfg.profileEnabled ? cfg.userProfile : "";
  const localRes = buildEnhancedPrompt(rawText, cfg.style, localProfile, activeContext);

  let finalText = localRes.enhancedText;
  let source = "local";
  let fallbackReason = "";
  let tokens = 0;
  let piiMaskedCount = 0;

  if (isLLMConfigured(cfg)) {
    try {
      const llmRes = await rewriteWithLLM({
        config: cfg,
        text: rawText,
        sceneId: localRes.sceneId,
        sceneName: localRes.sceneName,
        tags: localRes.tags,
        recentContext: activeContext,
        breaker: ensureBreaker(cfg),
      });
      if (!llmRes.meta.guardPassed && llmRes.meta.guardIssues?.includes("self_answer")) {
        fallbackReason = "AI 输出触发代答红线，已安全回退本地精简规则";
      } else {
        finalText = llmRes.content;
        source = "llm";
        tokens = llmRes.meta.totalTokens || 0;
        piiMaskedCount = llmRes.meta.piiMaskedCount || 0;
      }
    } catch (err) {
      fallbackReason = err instanceof Error ? err.message : String(err);
    }
  }

  const latencyMs = Date.now() - startedAt;

  if (!skipHistory) {
    const historyItem = {
      id: `${Date.now()}_${Math.random().toString(36).slice(2, 7)}`,
      timestamp: Date.now(),
      site,
      original: rawText,
      enhanced: finalText,
      source,
      sceneId: localRes.sceneId,
      sceneName: localRes.sceneName,
      tags: localRes.tags,
      style: cfg.style,
      usedContext: Boolean(activeContext),
      latencyMs,
      tokens,
    };

    try {
      await appendHistory(historyItem);
    } catch {
      // 历史落盘失败不影响本次改写返回
    }
  }

  return {
    ok: true,
    enhanced: finalText,
    source,
    sceneId: localRes.sceneId,
    sceneName: localRes.sceneName,
    tags: localRes.tags,
    style: cfg.style,
    usedContext: Boolean(activeContext),
    piiMaskedCount,
    latencyMs,
    tokens,
    fallbackReason,
  };
}

chrome.runtime.onInstalled.addListener(async () => {
  const existing = await chrome.storage.local.get(STORAGE_KEYS.CONFIG);
  if (!existing[STORAGE_KEYS.CONFIG]) {
    await saveStoredConfig({});
  }
});

chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  const type = message?.type;

  const run = async () => {
    if (type === "ENHANCE_TEXT") {
      return await handleEnhanceText(message.payload);
    }
    if (type === "GET_SETTINGS") {
      return { ok: true, config: await getStoredConfig() };
    }
    if (type === "SAVE_SETTINGS") {
      const saved = await saveStoredConfig(message.payload);
      return { ok: true, config: saved };
    }
    if (type === "TEST_CONNECTION") {
      const cfg = normalizeConfig(message.payload);
      const res = await testConnection(cfg);
      return {
        ok: true,
        sample: res.content,
        latencyMs: res.meta.latencyMs,
        totalTokens: res.meta.totalTokens,
      };
    }
    if (type === "GET_HISTORY") {
      return { ok: true, items: await getHistory() };
    }
    if (type === "CLEAR_HISTORY") {
      await chrome.storage.local.set({ [STORAGE_KEYS.HISTORY]: [] });
      return { ok: true };
    }
    if (type === "DELETE_HISTORY_ITEM") {
      const id = String(message.payload?.id || "");
      const current = await getHistory();
      const next = current.filter((item) => item.id !== id);
      await chrome.storage.local.set({ [STORAGE_KEYS.HISTORY]: next });
      return { ok: true, items: next };
    }
    return { ok: false, error: `未知消息类型: ${String(type)}` };
  };

  run()
    .then((result) => sendResponse(result))
    .catch((err) => {
      sendResponse({
        ok: false,
        error: err instanceof Error ? err.message : String(err),
      });
    });

  return true;
});
