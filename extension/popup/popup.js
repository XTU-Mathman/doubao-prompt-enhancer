import {
  DEFAULT_CONFIG,
  MAX_PROFILE_LENGTH,
  PROVIDER_PRESETS,
  normalizeConfig,
} from "../core/config_schema.js";

let currentConfig = { ...DEFAULT_CONFIG };
let allHistory = [];
let profileSaveTimer = null;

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

function populatePresets() {
  const select = $("select-preset");
  select.textContent = "";
  for (const preset of PROVIDER_PRESETS) {
    const opt = document.createElement("option");
    opt.value = preset.id;
    opt.textContent = preset.name;
    select.appendChild(opt);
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
  $("toggle-floating").checked = currentConfig.showFloatingButton;
  $("toggle-hotkeys").checked = currentConfig.enableHotkeys;
  $("toggle-only-doubao").checked = currentConfig.onlyDoubao;
  $("toggle-profile").checked = currentConfig.profileEnabled;
  $("input-profile").value = currentConfig.userProfile;
  $("profile-count").textContent = `${currentConfig.userProfile.length} / ${MAX_PROFILE_LENGTH}`;

  document.querySelectorAll(".style-card").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.style === currentConfig.style);
  });

  $("toggle-llm").checked = currentConfig.llmEnabled;
  $("input-base-url").value = currentConfig.baseUrl;
  $("input-api-key").value = currentConfig.apiKey;
  $("input-model").value = currentConfig.model;
  $("input-timeout").value = String(currentConfig.timeoutSec);
  $("select-preset").value = matchPresetId(currentConfig.baseUrl);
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
    left.appendChild(document.createTextNode(item.sceneName || "日常解答"));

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
  document.querySelectorAll(".style-card").forEach((btn) => {
    btn.addEventListener("click", () => {
      persistPatch({ style: btn.dataset.style }, `已切换风格：${btn.querySelector(".style-name").textContent}`);
    });
  });

  // 交互开关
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

  // 保存 AI 配置
  $("btn-save-ai").addEventListener("click", async () => {
    await persistPatch(
      {
        llmEnabled: $("toggle-llm").checked,
        baseUrl: $("input-base-url").value.trim(),
        apiKey: $("input-api-key").value.trim(),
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
    box.textContent = "正在连接测试模型，请稍候...";

    const testCfg = {
      ...currentConfig,
      llmEnabled: true,
      baseUrl: $("input-base-url").value.trim(),
      apiKey: $("input-api-key").value.trim(),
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
}

async function init() {
  populatePresets();
  bindEvents();
  try {
    const resp = await sendMessage({ type: "GET_SETTINGS" });
    if (resp && resp.ok && resp.config) {
      renderConfig(resp.config);
    }
  } catch (err) {
    setFooterStatus(`加载配置失败：${err instanceof Error ? err.message : String(err)}`);
  }
}

init();
