/**
 * 配置模型、厂商预设与风格单一事实源（来自 shared_spec.js，与 Python 端 100% 同步）
 */

import { SHARED_PROMPTS } from "./shared_spec.js";

export const STORAGE_KEYS = {
  CONFIG: "dpe_config_v1",
  HISTORY: "dpe_history_v1",
  SITE_OFFSETS: "dpe_site_offsets_v1",
};

// 与 manifest.json 中内置 host_permissions 保持一致的白名单域名规则
export const BUILTIN_HOST_PATTERNS = [
  "https://dashscope.aliyuncs.com/*",
  "https://*.maas.aliyuncs.com/*",
  "https://ark.cn-beijing.volces.com/*",
  "https://api.deepseek.com/*",
  "https://open.bigmodel.cn/*",
  "http://localhost/*",
  "http://127.0.0.1/*",
];

export const MAX_PROFILE_LENGTH = 300;
export const MAX_HISTORY_ITEMS = 50;

export const PROVIDER_PRESETS = SHARED_PROMPTS.provider_presets.map((item) => ({
  id: item.id,
  name: item.name,
  baseUrl: item.base_url,
  model: item.model,
}));

export const STYLE_OPTIONS = SHARED_PROMPTS.style_options.map((item) => ({
  id: item.id,
  label: item.label,
  llmDesc: item.llm_desc,
  localHint: item.local_hint,
}));

export const VALID_STYLE_IDS = new Set(STYLE_OPTIONS.map((item) => item.id));

export const DEFAULT_CONFIG = {
  enabled: true,
  onlyDoubao: false,
  enableHotkeys: true,
  showFloatingButton: true,
  contextAwareEnabled: true,
  previewBeforeApply: true,
  onboardingCompleted: false,
  llmEnabled: true,
  apiKey: "",
  baseUrl: "https://dashscope.aliyuncs.com/compatible-mode/v1",
  model: "qwen-flash",
  timeoutSec: 5.0,
  maxTokens: 400,
  temperature: 0.7,
  style: "plain",
  profileEnabled: false,
  userProfile: "",
  breakerFailThreshold: 3,
  breakerCooldownSec: 60,
};

export function getStyleInfo(styleId) {
  const sid = String(styleId || "").trim().toLowerCase();
  return STYLE_OPTIONS.find((item) => item.id === sid) || STYLE_OPTIONS[0];
}

export function normalizeConfig(raw) {
  const cfg = { ...DEFAULT_CONFIG, ...(raw && typeof raw === "object" ? raw : {}) };

  cfg.enabled = Boolean(cfg.enabled);
  cfg.onlyDoubao = Boolean(cfg.onlyDoubao);
  cfg.enableHotkeys = Boolean(cfg.enableHotkeys);
  cfg.showFloatingButton = Boolean(cfg.showFloatingButton);
  cfg.contextAwareEnabled = Boolean(cfg.contextAwareEnabled);
  cfg.previewBeforeApply = Boolean(cfg.previewBeforeApply);
  cfg.onboardingCompleted = Boolean(cfg.onboardingCompleted);
  cfg.llmEnabled = Boolean(cfg.llmEnabled);

  cfg.apiKey = String(cfg.apiKey || "").trim();
  cfg.baseUrl = String(cfg.baseUrl || DEFAULT_CONFIG.baseUrl).trim();
  cfg.model = String(cfg.model || DEFAULT_CONFIG.model).trim();

  const parsedTimeout = Number(cfg.timeoutSec);
  cfg.timeoutSec = Number.isFinite(parsedTimeout)
    ? Math.max(1.5, Math.min(30.0, parsedTimeout))
    : DEFAULT_CONFIG.timeoutSec;

  const parsedMaxTokens = Number(cfg.maxTokens);
  cfg.maxTokens = Number.isFinite(parsedMaxTokens)
    ? Math.max(64, Math.min(2000, Math.round(parsedMaxTokens)))
    : DEFAULT_CONFIG.maxTokens;

  const parsedTemp = Number(cfg.temperature);
  cfg.temperature = Number.isFinite(parsedTemp)
    ? Math.max(0.0, Math.min(1.5, parsedTemp))
    : DEFAULT_CONFIG.temperature;

  const sid = String(cfg.style || "plain").trim().toLowerCase();
  cfg.style = VALID_STYLE_IDS.has(sid) ? sid : "plain";

  cfg.profileEnabled = Boolean(cfg.profileEnabled);
  cfg.userProfile = String(cfg.userProfile || "").trim().slice(0, MAX_PROFILE_LENGTH);

  const threshold = Number(cfg.breakerFailThreshold);
  cfg.breakerFailThreshold = Number.isFinite(threshold)
    ? Math.max(1, Math.min(10, Math.round(threshold)))
    : DEFAULT_CONFIG.breakerFailThreshold;

  const cooldown = Number(cfg.breakerCooldownSec);
  cfg.breakerCooldownSec = Number.isFinite(cooldown)
    ? Math.max(5, Math.min(600, Math.round(cooldown)))
    : DEFAULT_CONFIG.breakerCooldownSec;

  return cfg;
}

export function isLocalEndpoint(baseUrl) {
  const url = String(baseUrl || "").trim().toLowerCase();
  return (
    url.startsWith("http://localhost") ||
    url.startsWith("http://127.0.0.1") ||
    url.startsWith("http://[::1]")
  );
}

export function isDoubaoHost(hostname) {
  const host = String(hostname || "").trim().toLowerCase();
  return host === "doubao.com" || host === "www.doubao.com" || host.endsWith(".doubao.com");
}

/**
 * 将用户填写的 Base URL 规范化为 Chrome optional_host_permissions 所需的单域名 origin 模式（例如 https://api.example.com/*）。
 * 非法 URL 或不支持的协议返回空字符串。
 */
export function extractOriginPattern(baseUrl) {
  const raw = String(baseUrl || "").trim();
  if (!raw) return "";
  try {
    const parsed = new URL(raw);
    if (parsed.protocol !== "https:" && parsed.protocol !== "http:") {
      return "";
    }
    return `${parsed.protocol}//${parsed.hostname}/*`;
  } catch {
    return "";
  }
}

/**
 * 判断某个 Base URL 是否已由 manifest.json 内置 host_permissions 覆盖，无需额外弹窗授权。
 */
export function isBuiltInHostPermission(baseUrl) {
  const raw = String(baseUrl || "").trim();
  if (!raw) return false;
  try {
    const parsed = new URL(raw);
    const host = parsed.hostname.toLowerCase();
    if (parsed.protocol === "http:" && (host === "localhost" || host === "127.0.0.1")) {
      return true;
    }
    if (parsed.protocol !== "https:") {
      return false;
    }
    if (
      host === "dashscope.aliyuncs.com" ||
      host === "ark.cn-beijing.volces.com" ||
      host === "api.deepseek.com" ||
      host === "open.bigmodel.cn" ||
      host.endsWith(".maas.aliyuncs.com")
    ) {
      return true;
    }
    return false;
  } catch {
    return false;
  }
}

/**
 * 6.2 传输安全审计：禁止向非本机明文 http:// 地址发送 API Key，防止抓包泄露。
 */
export function validateEndpointSecurity(baseUrl, apiKey = "") {
  const raw = String(baseUrl || "").trim();
  if (!raw) {
    return { ok: false, error: "Base URL 不能为空" };
  }
  let parsed;
  try {
    parsed = new URL(raw);
  } catch {
    return { ok: false, error: "Base URL 格式无效" };
  }

  const host = parsed.hostname.toLowerCase();
  const isLoopback = host === "localhost" || host === "127.0.0.1" || host === "[::1]";
  if (parsed.protocol !== "https:" && parsed.protocol !== "http:") {
    return { ok: false, error: "Base URL 必须为有效的 http(s):// 地址" };
  }
  if (parsed.protocol === "http:" && !isLoopback) {
    if (String(apiKey || "").trim()) {
      return {
        ok: false,
        error: `安全拦截：禁止通过非 HTTPS 明文地址（${host}）发送 API Key，请改用 https:// 或本机 localhost`,
      };
    }
    return {
      ok: false,
      error: `安全拦截：远端接口 ${host} 必须使用 HTTPS 加密传输`,
    };
  }
  return { ok: true, error: "" };
}

/**
 * 返回当前配置的隐私与数据去向透明审计摘要。
 */
export function describePrivacyMode(cfg) {
  const norm = normalizeConfig(cfg);
  if (!norm.llmEnabled || (!norm.apiKey && !isLocalEndpoint(norm.baseUrl))) {
    return { level: "local", text: "🔒 纯本地离线规则 · 零数据外发" };
  }
  const sec = validateEndpointSecurity(norm.baseUrl, norm.apiKey);
  if (!sec.ok) {
    return { level: "warn", text: `⚠️ ${sec.error}` };
  }
  if (isLocalEndpoint(norm.baseUrl)) {
    return { level: "ollama", text: "🏠 本机 Ollama (localhost) · 数据不出本机" };
  }
  try {
    const host = new URL(norm.baseUrl).hostname;
    return { level: "cloud", text: `🛡️ PII 脱敏后经 HTTPS 发往 ${host}` };
  } catch {
    return { level: "cloud", text: "🛡️ PII 本地脱敏后经 HTTPS 加密发送" };
  }
}
