import {
  DEFAULT_CONFIG,
  MAX_PROFILE_LENGTH,
  PROVIDER_PRESETS,
  STORAGE_KEYS,
  describePrivacyMode,
  extractOriginPattern,
  isBuiltInHostPermission,
  normalizeConfig,
  validateEndpointSecurity,
} from "../core/config_schema.js";

let currentConfig = { ...DEFAULT_CONFIG };
let allHistory = [];
let profileSaveTimer = null;
let onboardingStep = 1;
let obDraftStyle = "plain";

const $ = (id) => document.getElementById(id);

function setFooterStatus(text) {
  const el = $("status-bar");
  if (el) el.textContent = text;
}

function sendMessage(message) {
  return new Promise((resolve, reject) => {
    chrome.runtime.sendMessage(message, (resp) => {
      if (chrome.runtime.lastError) {
        reject(new Error(chrome.runtime.lastError.message));
        return;
      }
      resolve(resp);
    });
  });
}

function populateSelectPresets(selectEl) {
  selectEl.textContent = "";
  for (const preset of PROVIDER_PRESETS) {
    const opt = document.createElement("option");
    opt.value = preset.id;
    opt.textContent = preset.name;
    selectEl.appendChild(opt);
  }
}

function matchPresetId(baseUrl) {
  const clean = String(baseUrl || "").trim().replace(/\/+$/, "");
  const matched = PROVIDER_PRESETS.find(
    (p) => p.baseUrl && p.baseUrl.replace(/\/+$/, "") === clean
  );
  return matched ? matched.id : "custom";
}

function renderConfig(cfg) {
  currentConfig = normalizeConfig(cfg);

  $("toggle-enabled").checked = currentConfig.enabled;
  $("toggle-preview").checked = currentConfig.previewBeforeApply;
  $("toggle-context").checked = currentConfig.contextAwareEnabled;
  $("toggle-floating").checked = currentConfig.showFloatingButton;
  $("toggle-hotkeys").checked = currentConfig.enableHotkeys;
  $("toggle-only-doubao").checked = currentConfig.onlyDoubao;
  $("toggle-profile").checked = currentConfig.profileEnabled;
  $("input-profile").value = currentConfig.userProfile;
  $("profile-count").textContent = `${currentConfig.userProfile.length} / ${MAX_PROFILE_LENGTH}`;

  document.querySelectorAll("#style-grid .style-card").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.style === currentConfig.style);
  });

  $("toggle-llm").checked = currentConfig.llmEnabled;
  $("input-base-url").value = currentConfig.baseUrl;
  $("input-api-key").value = currentConfig.apiKey;
  $("input-model").value = currentConfig.model;
  $("input-timeout").value = String(currentConfig.timeoutSec);
  $("select-preset").value = matchPresetId(currentConfig.baseUrl);
  const priv = describePrivacyMode(currentConfig);
  setFooterStatus(priv.text);
}

async function ensureHostPermission(baseUrl) {
  if (!baseUrl || isBuiltInHostPermission(baseUrl)) {
    return { granted: true, origin: "" };
  }
  const origin = extractOriginPattern(baseUrl);
  if (!origin) {
    return { granted: false, origin: "", error: "Base URL 格式无效，请填写 http(s):// 开头的地址" };
  }
  if (!chrome.permissions || typeof chrome.permissions.contains !== "function") {
    return { granted: true, origin };
  }
  try {
    const already = await chrome.permissions.contains({ origins: [origin] });
    if (already) return { granted: true, origin };
    const granted = await chrome.permissions.request({ origins: [origin] });
    if (!granted) {
      return {
        granted: false,
        origin,
        error: `未授予自定义接口域名权限 (${origin})，浏览器将拦截该接口请求`,
      };
    }
    return { granted: true, origin };
  } catch (err) {
    return {
      granted: false,
      origin,
      error: `申请域名权限失败：${err instanceof Error ? err.message : String(err)}`,
    };
  }
}

async function persistPatch(patch, statusMsg = "已保存并立即生效") {
  const merged = normalizeConfig({ ...currentConfig, ...patch });
  const resp = await sendMessage({ type: "SAVE_SETTINGS", payload: merged });
  if (resp && resp.ok) {
    renderConfig(resp.config);
    setFooterStatus(statusMsg);
  } else {
    setFooterStatus(`保存失败：${(resp && resp.error) || "未知错误"}`);
  }
}

// ------------------------------------------------------------------
// 1.1 3 步快速引导向导
// ------------------------------------------------------------------
function setOnboardingVisible(visible) {
  $("onboarding-view").hidden = !visible;
  $("main-shell").hidden = visible;
  if (visible) {
    obDraftStyle = currentConfig.style || "plain";
    syncOnboardingUI();
    showOnboardingStep(1);
  }
}

function syncOnboardingUI() {
  document.querySelectorAll(".ob-style").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.style === obDraftStyle);
  });
  const useLlm = Boolean(currentConfig.llmEnabled && currentConfig.apiKey);
  $("ob-mode-llm").checked = useLlm;
  $("ob-mode-local").checked = !useLlm;
  $("ob-key-box").hidden = !useLlm;
  $("ob-preset").value = matchPresetId(currentConfig.baseUrl);
  $("ob-api-key").value = currentConfig.apiKey || "";
}

function collectOnboardingDraft() {
  const useLlm = $("ob-mode-llm").checked;
  const preset = PROVIDER_PRESETS.find((p) => p.id === $("ob-preset").value);
  return {
    style: obDraftStyle,
    llmEnabled: useLlm,
    baseUrl: useLlm && preset && preset.baseUrl ? preset.baseUrl : currentConfig.baseUrl,
    model: useLlm && preset && preset.model ? preset.model : currentConfig.model,
    apiKey: useLlm ? $("ob-api-key").value.trim() : currentConfig.apiKey,
  };
}

async function runOnboardingTry() {
  const text = $("ob-try-input").value.trim();
  if (!text) return;
  const metaEl = $("ob-try-meta");
  const outEl = $("ob-try-output");
  metaEl.textContent = "⏳ 正在试改写...";
  outEl.textContent = "请稍候...";

  try {
    const draft = collectOnboardingDraft();
    const resp = await sendMessage({
      type: "ENHANCE_TEXT",
      payload: {
        text,
        site: "onboarding-demo",
        skipHistory: true,
        overrideConfig: draft,
      },
    });
    if (resp && resp.ok) {
      const engine = resp.source === "llm" ? "AI 改写" : "本地免费规则";
      metaEl.textContent = `✓ ${engine} · ${resp.sceneName}（${resp.latencyMs}ms）`;
      outEl.textContent = resp.enhanced;
    } else {
      metaEl.textContent = "提示";
      outEl.textContent = (resp && (resp.reason || resp.error)) || "请尝试输入完整一句大白话";
    }
  } catch (err) {
    metaEl.textContent = "试改写失败";
    outEl.textContent = err instanceof Error ? err.message : String(err);
  }
}

function showOnboardingStep(step) {
  onboardingStep = Math.max(1, Math.min(3, step));
  $("ob-step-badge").textContent = `快速上手 ${onboardingStep} / 3`;
  for (let i = 1; i <= 3; i += 1) {
    $(`ob-step-${i}`).classList.toggle("active", i === onboardingStep);
  }
  $("btn-ob-prev").disabled = onboardingStep === 1;
  $("btn-ob-next").textContent = onboardingStep === 3 ? "完成并开始使用 ✓" : "下一步 →";
  if (onboardingStep === 3) {
    runOnboardingTry();
  }
}

async function finishOnboarding(applyDraft) {
  const patch = applyDraft
    ? { ...collectOnboardingDraft(), onboardingCompleted: true }
    : { onboardingCompleted: true };
  await persistPatch(patch, "引导已完成，去豆包网页版试试「✨ 一键优化」吧！");
  setOnboardingVisible(false);
}

// ------------------------------------------------------------------
// 历史记录渲染
// ------------------------------------------------------------------
function formatTime(ts) {
  if (!ts) return "";
  const d = new Date(ts);
  const pad = (n) => String(n).padStart(2, "0");
  return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function renderHistory(keyword = "") {
  const listEl = $("history-list");
  listEl.textContent = "";

  const q = String(keyword || "").trim().toLowerCase();
  const filtered = allHistory.filter((item) => {
    if (!q) return true;
    return (
      String(item.original || "").toLowerCase().includes(q) ||
      String(item.enhanced || "").toLowerCase().includes(q) ||
      String(item.sceneName || "").toLowerCase().includes(q)
    );
  });

  if (filtered.length === 0) {
    const empty = document.createElement("div");
    empty.className = "history-empty";
    empty.textContent = q ? "没有匹配的改写记录" : "暂无改写历史。去豆包网页版输入一句大白话试试「✨ 一键优化」吧！";
    listEl.appendChild(empty);
    return;
  }

  for (const item of filtered) {
    const card = document.createElement("div");
    card.className = "history-item";

    const meta = document.createElement("div");
    meta.className = "history-meta";

    const left = document.createElement("span");
    const badge = document.createElement("span");
    badge.className = `badge ${item.source === "llm" ? "badge-llm" : "badge-local"}`;
    badge.textContent = item.source === "llm" ? "AI" : "本地";
    left.appendChild(badge);
    left.appendChild(document.createTextNode(`${item.sceneName || "日常解答"}${item.usedContext ? " · 含上文" : ""}`));

    const right = document.createElement("span");
    right.textContent = `${formatTime(item.timestamp)} · ${item.latencyMs || 0}ms`;

    meta.appendChild(left);
    meta.appendChild(right);

    const orig = document.createElement("div");
    orig.className = "history-orig";
    orig.textContent = `原话：${item.original}`;

    const enh = document.createElement("div");
    enh.className = "history-enh";
    enh.textContent = item.enhanced;

    const actions = document.createElement("div");
    actions.className = "history-actions";

    const copyBtn = document.createElement("button");
    copyBtn.type = "button";
    copyBtn.className = "mini-btn";
    copyBtn.textContent = "复制结果";
    copyBtn.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(item.enhanced);
        setFooterStatus("已复制改写结果到剪贴板");
      } catch {
        setFooterStatus("复制失败，请手动选中复制");
      }
    });

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "mini-btn danger";
    delBtn.textContent = "删除";
    delBtn.addEventListener("click", async () => {
      const resp = await sendMessage({ type: "DELETE_HISTORY_ITEM", payload: { id: item.id } });
      if (resp && resp.ok) {
        allHistory = resp.items || [];
        renderHistory($("history-search").value);
        setFooterStatus("已删除该条记录");
      }
    });

    actions.appendChild(copyBtn);
    actions.appendChild(delBtn);

    card.appendChild(meta);
    card.appendChild(orig);
    card.appendChild(enh);
    card.appendChild(actions);
    listEl.appendChild(card);
  }
}

async function loadHistory() {
  const resp = await sendMessage({ type: "GET_HISTORY" });
  allHistory = resp && resp.ok && Array.isArray(resp.items) ? resp.items : [];
  renderHistory($("history-search").value);
}

function bindEvents() {
  // Tab 切换
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".tab-btn").forEach((b) => b.classList.remove("active"));
      document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
      btn.classList.add("active");
      $(`tab-${btn.dataset.tab}`).classList.add("active");
      if (btn.dataset.tab === "history") {
        loadHistory();
      }
    });
  });

  // 顶部总开关
  $("toggle-enabled").addEventListener("change", (e) => {
    persistPatch({ enabled: e.target.checked }, e.target.checked ? "已启用插件" : "已暂停插件");
  });

  // 风格卡片
  document.querySelectorAll("#style-grid .style-card").forEach((btn) => {
    btn.addEventListener("click", () => {
      persistPatch({ style: btn.dataset.style }, `已切换风格：${btn.querySelector(".style-name").textContent}`);
    });
  });

  // 交互与智能开关
  $("toggle-preview").addEventListener("change", (e) => {
    persistPatch({ previewBeforeApply: e.target.checked });
  });
  $("toggle-context").addEventListener("change", (e) => {
    persistPatch({ contextAwareEnabled: e.target.checked });
  });
  $("toggle-floating").addEventListener("change", (e) => {
    persistPatch({ showFloatingButton: e.target.checked });
  });
  $("toggle-hotkeys").addEventListener("change", (e) => {
    persistPatch({ enableHotkeys: e.target.checked });
  });
  $("toggle-only-doubao").addEventListener("change", (e) => {
    persistPatch({ onlyDoubao: e.target.checked });
  });
  $("toggle-profile").addEventListener("change", (e) => {
    persistPatch({ profileEnabled: e.target.checked });
  });

  // 个人画像防抖自动保存
  $("input-profile").addEventListener("input", (e) => {
    const val = e.target.value.slice(0, MAX_PROFILE_LENGTH);
    $("profile-count").textContent = `${val.length} / ${MAX_PROFILE_LENGTH}`;
    if (profileSaveTimer) clearTimeout(profileSaveTimer);
    profileSaveTimer = setTimeout(() => {
      persistPatch({ userProfile: val }, "已保存个人背景记忆");
    }, 450);
  });

  // 厂商预设
  $("select-preset").addEventListener("change", (e) => {
    const preset = PROVIDER_PRESETS.find((p) => p.id === e.target.value);
    if (preset && preset.id !== "custom") {
      $("input-base-url").value = preset.baseUrl;
      $("input-model").value = preset.model;
    }
  });

  // API Key 显隐切换
  $("btn-toggle-key").addEventListener("click", () => {
    const input = $("input-api-key");
    const isHidden = input.type === "password";
    input.type = isHidden ? "text" : "password";
    $("btn-toggle-key").textContent = isHidden ? "隐藏" : "显示";
  });

  // 重置各站点拖拽浮标位置
  $("btn-reset-offsets").addEventListener("click", async () => {
    try {
      await chrome.storage.local.remove(STORAGE_KEYS.SITE_OFFSETS);
      setFooterStatus("已恢复所有站点的默认浮标位置");
    } catch {
      setFooterStatus("重置浮标位置失败");
    }
  });

  // 保存 AI 配置（HTTPS 传输安全审计 + 自定义域名按需精准申请单域名权限）
  $("btn-save-ai").addEventListener("click", async () => {
    const llmEnabled = $("toggle-llm").checked;
    const baseUrl = $("input-base-url").value.trim();
    const apiKey = $("input-api-key").value.trim();
    if (llmEnabled && (apiKey || baseUrl)) {
      const sec = validateEndpointSecurity(baseUrl, apiKey);
      if (!sec.ok) {
        const box = $("test-result");
        box.hidden = false;
        box.className = "status-box err";
        box.textContent = sec.error;
        setFooterStatus("传输安全拦截：禁止非 HTTPS 明文发 Key");
        return;
      }
      const perm = await ensureHostPermission(baseUrl);
      if (!perm.granted) {
        const box = $("test-result");
        box.hidden = false;
        box.className = "status-box err";
        box.textContent = perm.error || "请授予自定义域名访问权限";
        setFooterStatus("未授予自定义接口域名权限");
        return;
      }
    }
    await persistPatch(
      {
        llmEnabled,
        baseUrl,
        apiKey,
        model: $("input-model").value.trim(),
        timeoutSec: Number($("input-timeout").value) || 5.0,
      },
      "AI 接口配置已保存"
    );
  });

  // 测试连接
  $("btn-test").addEventListener("click", async () => {
    const box = $("test-result");
    box.hidden = false;
    box.className = "status-box";

    const baseUrl = $("input-base-url").value.trim();
    const apiKey = $("input-api-key").value.trim();
    const sec = validateEndpointSecurity(baseUrl, apiKey);
    if (!sec.ok) {
      box.className = "status-box err";
      box.textContent = sec.error;
      return;
    }
    const perm = await ensureHostPermission(baseUrl);
    if (!perm.granted) {
      box.className = "status-box err";
      box.textContent = perm.error || "请授予自定义域名访问权限";
      return;
    }

    box.textContent = "正在连接测试模型，请稍候...";

    const testCfg = {
      ...currentConfig,
      llmEnabled: true,
      baseUrl,
      apiKey,
      model: $("input-model").value.trim(),
      timeoutSec: Number($("input-timeout").value) || 5.0,
    };

    try {
      const resp = await sendMessage({ type: "TEST_CONNECTION", payload: testCfg });
      if (resp && resp.ok) {
        box.className = "status-box ok";
        box.textContent = `连接成功（${resp.latencyMs}ms，${resp.totalTokens || 0} tokens）\n示例改写：${resp.sample}`;
      } else {
        box.className = "status-box err";
        box.textContent = `连接失败：${(resp && resp.error) || "请检查接口配置"}`;
      }
    } catch (err) {
      box.className = "status-box err";
      box.textContent = `连接失败：${err instanceof Error ? err.message : String(err)}`;
    }
  });

  // 历史搜索 & 清空
  $("history-search").addEventListener("input", (e) => {
    renderHistory(e.target.value);
  });

  $("btn-clear-history").addEventListener("click", async () => {
    const resp = await sendMessage({ type: "CLEAR_HISTORY" });
    if (resp && resp.ok) {
      allHistory = [];
      renderHistory("");
      setFooterStatus("已清空全部改写历史");
    }
  });

  // 1.1 新手引导事件
  document.querySelectorAll(".ob-style").forEach((btn) => {
    btn.addEventListener("click", () => {
      obDraftStyle = btn.dataset.style;
      document.querySelectorAll(".ob-style").forEach((b) => {
        b.classList.toggle("active", b.dataset.style === obDraftStyle);
      });
    });
  });

  $("ob-mode-local").addEventListener("change", () => {
    $("ob-key-box").hidden = true;
  });
  $("ob-mode-llm").addEventListener("change", () => {
    $("ob-key-box").hidden = false;
  });

  document.querySelectorAll(".chip-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      $("ob-try-input").value = btn.dataset.sample || "";
      runOnboardingTry();
    });
  });

  $("btn-ob-try").addEventListener("click", runOnboardingTry);
  $("btn-ob-prev").addEventListener("click", () => showOnboardingStep(onboardingStep - 1));
  $("btn-ob-next").addEventListener("click", () => {
    if (onboardingStep < 3) {
      showOnboardingStep(onboardingStep + 1);
    } else {
      finishOnboarding(true);
    }
  });
  $("btn-ob-skip").addEventListener("click", () => finishOnboarding(false));
  $("btn-reopen-ob").addEventListener("click", () => setOnboardingVisible(true));
}

async function init() {
  populateSelectPresets($("select-preset"));
  populateSelectPresets($("ob-preset"));
  bindEvents();
  try {
    const resp = await sendMessage({ type: "GET_SETTINGS" });
    if (resp && resp.ok && resp.config) {
      renderConfig(resp.config);
      if (!resp.config.onboardingCompleted) {
        setOnboardingVisible(true);
      }
    }
  } catch (err) {
    setFooterStatus(`加载配置失败：${err instanceof Error ? err.message : String(err)}`);
  }
}

init();
