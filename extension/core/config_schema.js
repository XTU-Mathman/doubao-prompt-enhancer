/**
 * 配置模型、厂商预设与风格单一事实源（与桌面端 config.py 保持一致）
 */

export const STORAGE_KEYS = {
  CONFIG: "dpe_config_v1",
  HISTORY: "dpe_history_v1",
};

export const MAX_PROFILE_LENGTH = 300;
export const MAX_HISTORY_ITEMS = 50;

export const PROVIDER_PRESETS = [
  {
    id: "bailian",
    name: "阿里云百炼（通义千问）",
    baseUrl: "https://dashscope.aliyuncs.com/compatible-mode/v1",
    model: "qwen-flash",
  },
  {
    id: "ark",
    name: "火山方舟（豆包 Lite）",
    baseUrl: "https://ark.cn-beijing.volces.com/api/v3",
    model: "doubao-1-5-lite-32k-250115",
  },
  {
    id: "deepseek",
    name: "DeepSeek",
    baseUrl: "https://api.deepseek.com/v1",
    model: "deepseek-chat",
  },
  {
    id: "zhipu",
    name: "智谱 AI（GLM Flash）",
    baseUrl: "https://open.bigmodel.cn/api/paas/v4",
    model: "glm-4-flash",
  },
  {
    id: "ollama",
    name: "本地 Ollama（离线免费）",
    baseUrl: "http://localhost:11434/v1",
    model: "qwen2.5:3b",
  },
  {
    id: "custom",
    name: "自定义（OpenAI 兼容）",
    baseUrl: "",
    model: "",
  },
];

export const STYLE_OPTIONS = [
  {
    id: "plain",
    label: "长辈大白话",
    llmDesc: "要求对方大白话、少术语、先给结论",
    localHint: "请全程用大白话、先给结论。",
  },
  {
    id: "concise",
    label: "精简高效",
    llmDesc: "要求对方简短精炼、直给要点",
    localHint: "请尽量简短精炼、直给要点。",
  },
  {
    id: "detailed",
    label: "详细步骤",
    llmDesc: "要求对方给详细步骤、条件和避坑点",
    localHint: "请给出详细分步说明和避坑提醒。",
  },
];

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
