/**
 * Content Script：在豆包等网页 AI 输入框旁挂载 Shadow DOM 悬浮胶囊按钮与轻量 Toast
 *
 * 特点：
 * - 零样式污染：按钮与 Toast 全程渲染在隔离 Shadow DOM 中
 * - 零剪贴板触碰：直接读写 DOM 输入框，保留用户原始剪贴板
 * - 支持一键撤回（点击「↩ 撤回」或按 Alt+Z）
 * - 防错覆写守卫：若等待 AI 返回期间用户已改动或发送输入框内容，不强行覆盖
 */
(function initDoubaoContentScript() {
  "use strict";

  if (window.__dpeContentLoaded) return;
  window.__dpeContentLoaded = true;

  const adapter = globalThis.DoubaoDomAdapter;
  if (!adapter) return;

  const STORAGE_CONFIG_KEY = "dpe_config_v1";
  const HOST_ID = "dpe-shadow-host";

  const state = {
    config: {
      enabled: true,
      onlyDoubao: false,
      enableHotkeys: true,
      showFloatingButton: true,
      style: "plain",
    },
    activeInput: null,
    isEnhancing: false,
    lastUndo: null, // { el, originalText, enhancedText, timestamp }
    toastTimer: null,
    repositionRaf: 0,
  };

  let hostEl = null;
  let shadowRoot = null;
  let barEl = null;
  let enhanceBtn = null;
  let undoBtn = null;
  let toastEl = null;

  function isDoubaoSite() {
    const host = String(window.location.hostname || "").toLowerCase();
    return host === "doubao.com" || host === "www.doubao.com" || host.endsWith(".doubao.com");
  }

  function isSiteAllowed() {
    if (!state.config.enabled) return false;
    if (state.config.onlyDoubao && !isDoubaoSite()) return false;
    return true;
  }

  function ensureShadowUI() {
    if (hostEl && document.documentElement.contains(hostEl)) return;

    hostEl = document.createElement("div");
    hostEl.id = HOST_ID;
    hostEl.style.position = "fixed";
    hostEl.style.top = "0";
    hostEl.style.left = "0";
    hostEl.style.width = "0";
    hostEl.style.height = "0";
    hostEl.style.zIndex = "2147483640";
    hostEl.style.pointerEvents = "none";

    shadowRoot = hostEl.attachShadow({ mode: "open" });

    const styleEl = document.createElement("style");
    styleEl.textContent = `
      :host {
        all: initial;
        font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
      }
      .dpe-bar {
        position: fixed;
        display: none;
        align-items: center;
        gap: 6px;
        pointer-events: auto;
        z-index: 2147483641;
        transition: opacity 0.16s ease, transform 0.16s ease;
      }
      .dpe-bar.visible {
        display: inline-flex;
      }
      .dpe-btn {
        appearance: none;
        border: 1px solid rgba(37, 99, 235, 0.25);
        background: linear-gradient(135deg, #2563eb 0%, #1d4ed8 100%);
        color: #ffffff;
        font-size: 12px;
        font-weight: 600;
        line-height: 1;
        padding: 7px 12px;
        border-radius: 999px;
        cursor: pointer;
        display: inline-flex;
        align-items: center;
        gap: 5px;
        box-shadow: 0 4px 12px rgba(37, 99, 235, 0.28);
        transition: transform 0.14s ease, box-shadow 0.14s ease, opacity 0.14s ease, background 0.14s ease;
        user-select: none;
        white-space: nowrap;
      }
      .dpe-btn:hover:not(:disabled) {
        transform: translateY(-1px);
        box-shadow: 0 6px 16px rgba(37, 99, 235, 0.38);
      }
      .dpe-btn:active:not(:disabled) {
        transform: translateY(0);
      }
      .dpe-btn:disabled {
        opacity: 0.78;
        cursor: wait;
      }
      .dpe-btn-undo {
        background: #ffffff;
        color: #1e293b;
        border: 1px solid rgba(15, 23, 42, 0.16);
        box-shadow: 0 4px 12px rgba(15, 23, 42, 0.12);
        display: none;
      }
      .dpe-btn-undo.visible {
        display: inline-flex;
      }
      .dpe-btn-undo:hover {
        background: #f8fafc;
        box-shadow: 0 6px 14px rgba(15, 23, 42, 0.16);
      }
      .dpe-spinner {
        width: 11px;
        height: 11px;
        border: 2px solid rgba(255, 255, 255, 0.35);
        border-top-color: #ffffff;
        border-radius: 50%;
        animation: dpe-spin 0.75s linear infinite;
      }
      @keyframes dpe-spin {
        to { transform: rotate(360deg); }
      }
      .dpe-toast {
        position: fixed;
        top: 20px;
        right: 20px;
        max-width: 340px;
        padding: 10px 14px;
        border-radius: 12px;
        background: rgba(15, 23, 42, 0.92);
        color: #f8fafc;
        font-size: 13px;
        line-height: 1.45;
        box-shadow: 0 10px 28px rgba(15, 23, 42, 0.28);
        border: 1px solid rgba(255, 255, 255, 0.12);
        opacity: 0;
        transform: translateY(-8px);
        transition: opacity 0.2s ease, transform 0.2s ease;
        pointer-events: none;
        z-index: 2147483645;
        word-break: break-word;
      }
      .dpe-toast.visible {
        opacity: 1;
        transform: translateY(0);
      }
      .dpe-toast.success {
        border-left: 4px solid #3b82f6;
      }
      .dpe-toast.warn {
        border-left: 4px solid #f59e0b;
      }
      .dpe-toast.error {
        border-left: 4px solid #ef4444;
      }
    `;

    barEl = document.createElement("div");
    barEl.className = "dpe-bar";

    enhanceBtn = document.createElement("button");
    enhanceBtn.type = "button";
    enhanceBtn.className = "dpe-btn";
    enhanceBtn.title = "一键将大白话优化为结构清晰的好提问（快捷键 Alt+Q）";
    enhanceBtn.textContent = "✨ 一键优化";

    // 防止点击悬浮按钮抢走输入框焦点（特别是 contenteditable 选区）
    enhanceBtn.addEventListener("mousedown", (e) => e.preventDefault());
    enhanceBtn.addEventListener("click", (e) => {
      e.preventDefault();
      e.stopPropagation();
      triggerEnhance();
    });

    undoBtn = document.createElement("button");
    undoBtn.type = "button";
    undoBtn.className = "dpe-btn dpe-btn-undo";
    undoBtn.title = "还原为优化前的原始短句（快捷键 Alt+Z）";
    undoBtn.textContent = "↩ 撤回";
    undoBtn.addEventListener("mousedown", (e) => e.preventDefault());
    undoBtn.addEventListener("click", (e) => {
      e.preventDefault();
      e.stopPropagation();
      triggerUndo();
    });

    toastEl = document.createElement("div");
    toastEl.className = "dpe-toast";

    barEl.appendChild(enhanceBtn);
    barEl.appendChild(undoBtn);
    shadowRoot.appendChild(styleEl);
    shadowRoot.appendChild(barEl);
    shadowRoot.appendChild(toastEl);

    document.documentElement.appendChild(hostEl);
  }

  function showToast(message, level = "success", durationMs = 2400) {
    ensureShadowUI();
    toastEl.className = `dpe-toast visible ${level}`;
    toastEl.textContent = message;
    if (state.toastTimer) {
      clearTimeout(state.toastTimer);
    }
    state.toastTimer = setTimeout(() => {
      if (toastEl) toastEl.classList.remove("visible");
    }, durationMs);
  }

  function setButtonLoading(loading) {
    ensureShadowUI();
    state.isEnhancing = loading;
    enhanceBtn.disabled = loading;
    enhanceBtn.textContent = "";
    if (loading) {
      const spinner = document.createElement("span");
      spinner.className = "dpe-spinner";
      const label = document.createElement("span");
      label.textContent = "优化中...";
      enhanceBtn.appendChild(spinner);
      enhanceBtn.appendChild(label);
    } else {
      enhanceBtn.textContent = "✨ 一键优化";
    }
  }

  function refreshUndoVisibility() {
    if (!undoBtn) return;
    const canUndo =
      Boolean(state.lastUndo) &&
      state.lastUndo.el === state.activeInput &&
      Date.now() - state.lastUndo.timestamp < 5 * 60 * 1000;
    undoBtn.classList.toggle("visible", canUndo);
  }

  function positionFloatingBar() {
    if (!barEl) return;
    if (!isSiteAllowed() || !state.config.showFloatingButton) {
      barEl.classList.remove("visible");
      return;
    }

    if (!state.activeInput || !document.contains(state.activeInput) || !adapter.isElementVisible(state.activeInput, window)) {
      state.activeInput = adapter.findPrimaryChatInput(document, window);
    }

    if (!state.activeInput) {
      barEl.classList.remove("visible");
      return;
    }

    const rect = state.activeInput.getBoundingClientRect();
    if (rect.width < 120 || rect.height < 20 || rect.bottom < 0 || rect.top > window.innerHeight) {
      barEl.classList.remove("visible");
      return;
    }

    refreshUndoVisibility();
    barEl.classList.add("visible");

    const barRect = barEl.getBoundingClientRect();
    const barW = barRect.width || 110;
    const barH = barRect.height || 30;

    // 贴合输入框右上方外侧，不遮挡内部文字和右下角发送按钮
    let top = rect.top - barH - 8;
    if (top < 8) {
      top = Math.min(window.innerHeight - barH - 8, rect.bottom + 8);
    }
    let left = rect.right - barW;
    left = Math.max(8, Math.min(window.innerWidth - barW - 8, left));

    barEl.style.top = `${Math.round(top)}px`;
    barEl.style.left = `${Math.round(left)}px`;
  }

  function scheduleReposition() {
    if (state.repositionRaf) return;
    state.repositionRaf = requestAnimationFrame(() => {
      state.repositionRaf = 0;
      positionFloatingBar();
    });
  }

  function sendRuntimeMessage(message) {
    return new Promise((resolve, reject) => {
      try {
        chrome.runtime.sendMessage(message, (response) => {
          if (chrome.runtime.lastError) {
            reject(new Error(chrome.runtime.lastError.message));
            return;
          }
          resolve(response);
        });
      } catch (err) {
        reject(err);
      }
    });
  }

  async function triggerEnhance() {
    if (state.isEnhancing) return;
    if (!isSiteAllowed()) return;

    const target =
      (state.activeInput && document.contains(state.activeInput) && adapter.isElementVisible(state.activeInput, window)
        ? state.activeInput
        : adapter.findPrimaryChatInput(document, window));

    if (!target) {
      showToast("未找到当前聊天输入框，请先点击输入框再试", "warn");
      return;
    }

    state.activeInput = target;
    const originalText = adapter.readInputText(target).trim();
    if (!originalText) {
      showToast("请先输入一句大白话再点击优化", "warn");
      return;
    }

    setButtonLoading(true);
    try {
      const resp = await sendRuntimeMessage({
        type: "ENHANCE_TEXT",
        payload: {
          text: originalText,
          site: window.location.hostname,
        },
      });

      if (!resp || !resp.ok) {
        if (resp && resp.skipped) {
          showToast(resp.reason || "当前文本跳过优化", "warn");
        } else {
          showToast(`优化失败：${(resp && resp.error) || "未知错误"}`, "error", 3200);
        }
        return;
      }

      // 防错覆写守卫：若等待期间用户已经改写或清空/发送了原内容，不强行覆盖
      const currentAfterAwait = document.contains(target) ? adapter.readInputText(target).trim() : "";
      if (!document.contains(target) || currentAfterAwait !== originalText) {
        showToast("检测到输入框内容已变化，未覆盖当前内容（结果已存至右上角历史）", "warn", 3500);
        return;
      }

      const written = adapter.writeInputText(target, resp.enhanced, document, window);
      if (!written) {
        showToast("当前页面输入框受限，优化结果已保存在右上角插件历史中可一键复制", "warn", 3600);
        return;
      }

      state.lastUndo = {
        el: target,
        originalText,
        enhancedText: resp.enhanced,
        timestamp: Date.now(),
      };
      scheduleReposition();

      const engineTag = resp.source === "llm" ? "AI 改写" : "本地规则";
      const sceneTag = resp.sceneName ? ` · ${resp.sceneName}` : "";
      const fallbackNote = resp.fallbackReason ? `（AI 暂不可用，已自动本地兜底）` : "";
      showToast(`✨ ${engineTag}${sceneTag}（${resp.latencyMs}ms）${fallbackNote}`, "success", 2800);
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      showToast(`扩展通信异常：${msg}`, "error", 3200);
    } finally {
      setButtonLoading(false);
      scheduleReposition();
    }
  }

  function triggerUndo() {
    if (!state.lastUndo) {
      showToast("暂无可撤回的改写记录", "warn", 1800);
      return;
    }
    const { el, originalText } = state.lastUndo;
    if (!el || !document.contains(el)) {
      state.lastUndo = null;
      scheduleReposition();
      showToast("原输入框已刷新，请从右上角历史记录复制原文", "warn", 2500);
      return;
    }

    const ok = adapter.writeInputText(el, originalText, document, window);
    if (ok) {
      state.lastUndo = null;
      scheduleReposition();
      showToast("↩ 已还原为原始短句", "success", 1800);
    } else {
      showToast("还原失败，请手动 Ctrl+Z 撤回", "warn", 2200);
    }
  }

  function handleKeydown(event) {
    if (!state.config.enableHotkeys || !isSiteAllowed()) return;
    if (!event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;

    const key = String(event.key || "").toLowerCase();
    if (key !== "q" && key !== "z") return;

    const focusedInput = adapter.resolveEditableAncestor(event.target, window);
    const target = focusedInput || state.activeInput;
    if (!target) return;

    event.preventDefault();
    event.stopPropagation();
    state.activeInput = target;

    if (key === "q") {
      triggerEnhance();
    } else if (key === "z") {
      triggerUndo();
    }
  }

  async function loadInitialConfig() {
    try {
      const resp = await sendRuntimeMessage({ type: "GET_SETTINGS" });
      if (resp && resp.ok && resp.config) {
        state.config = { ...state.config, ...resp.config };
      }
    } catch {
      // ignore initial load error
    }
    ensureShadowUI();
    scheduleReposition();
  }

  function bindObservers() {
    document.addEventListener(
      "focusin",
      (event) => {
        const editable = adapter.resolveEditableAncestor(event.target, window);
        if (editable) {
          state.activeInput = editable;
          scheduleReposition();
        }
      },
      true
    );

    document.addEventListener("keydown", handleKeydown, true);
    window.addEventListener("resize", scheduleReposition, { passive: true });
    window.addEventListener("scroll", scheduleReposition, { passive: true, capture: true });

    const observer = new MutationObserver(() => {
      scheduleReposition();
    });
    observer.observe(document.documentElement, {
      childList: true,
      subtree: true,
    });

    if (chrome.storage && chrome.storage.onChanged) {
      chrome.storage.onChanged.addListener((changes, areaName) => {
        if (areaName === "local" && changes[STORAGE_CONFIG_KEY]) {
          state.config = { ...state.config, ...(changes[STORAGE_CONFIG_KEY].newValue || {}) };
          scheduleReposition();
        }
      });
    }
  }

  bindObservers();
  loadInitialConfig();
})();
