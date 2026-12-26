/**
 * Content Script（v3.4）：
 * - Shadow DOM 悬浮胶囊（拖拽把手 + ✨ 一键优化 + ↩ 撤回）与可预测对比预览气泡
 * - 5.1 极致流式输出性能优化：ResizeObserver + IntersectionObserver + 坐标缓存 + 滚动容器过滤 + 后台标签页暂停
 * - 5.2 主流站点精准避让适配表 + 可拖拽悬浮胶囊并按站点持久化记住自定义偏移（双击重置）
 * - 支持多轮追问上下文感知（自动抓取最近只读上文供改写器补全指代）
 */
(function initDoubaoContentScript() {
  "use strict";

  if (window.__dpeContentLoaded) return;
  window.__dpeContentLoaded = true;

  const adapter = globalThis.DoubaoDomAdapter;
  const profilesApi = globalThis.DoubaoSiteProfiles;
  if (!adapter) return;

  const STORAGE_CONFIG_KEY = "dpe_config_v1";
  const STORAGE_OFFSETS_KEY = "dpe_site_offsets_v1";
  const HOST_ID = "dpe-shadow-host";
  const CURRENT_HOST = String(window.location.hostname || "").toLowerCase();
  const SITE_PROFILE = profilesApi
    ? profilesApi.getSiteProfile(CURRENT_HOST)
    : { id: "generic", defaultOffset: { dx: 0, dy: -8 } };

  const state = {
    config: {
      enabled: true,
      onlyDoubao: false,
      enableHotkeys: true,
      showFloatingButton: true,
      contextAwareEnabled: true,
      previewBeforeApply: true,
      style: "plain",
    },
    customOffset: null, // { dx, dy } 覆盖站点默认偏移
    activeInput: null,
    observedInput: null,
    inputInViewport: true,
    lastBarPos: { top: null, left: null },
    isDragging: false,
    isEnhancing: false,
    lastUndo: null,
    pendingPreview: null,
    toastTimer: null,
    repositionRaf: 0,
    mutationTimer: null,
  };

  let hostEl = null;
  let shadowRoot = null;
  let barEl = null;
  let dragHandleEl = null;
  let enhanceBtn = null;
  let undoBtn = null;
  let previewEl = null;
  let previewMetaEl = null;
  let previewOrigEl = null;
  let previewTextEl = null;
  let previewApplyBtn = null;
  let previewRetryBtn = null;
  let previewCancelBtn = null;
  let toastEl = null;
  let inputResizeObserver = null;
  let inputIntersectionObserver = null;

  function isDoubaoSite() {
    return (
      CURRENT_HOST === "doubao.com" ||
      CURRENT_HOST === "www.doubao.com" ||
      CURRENT_HOST.endsWith(".doubao.com")
    );
  }

  function isSiteAllowed() {
    if (!state.config.enabled) return false;
    if (state.config.onlyDoubao && !isDoubaoSite()) return false;
    return true;
  }

  function getActiveOffset() {
    if (
      state.customOffset &&
      Number.isFinite(state.customOffset.dx) &&
      Number.isFinite(state.customOffset.dy)
    ) {
      return state.customOffset;
    }
    return SITE_PROFILE.defaultOffset || { dx: 0, dy: -8 };
  }

  async function saveCustomOffset(offset) {
    state.customOffset = offset;
    try {
      const stored = await chrome.storage.local.get(STORAGE_OFFSETS_KEY);
      const map =
        stored && typeof stored[STORAGE_OFFSETS_KEY] === "object" && stored[STORAGE_OFFSETS_KEY]
          ? { ...stored[STORAGE_OFFSETS_KEY] }
          : {};
      if (offset) {
        map[CURRENT_HOST] = offset;
      } else {
        delete map[CURRENT_HOST];
      }
      await chrome.storage.local.set({ [STORAGE_OFFSETS_KEY]: map });
    } catch {
      // ignore storage failure
    }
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
        gap: 5px;
        pointer-events: auto;
        z-index: 2147483641;
        transition: opacity 0.16s ease;
      }
      .dpe-bar.visible {
        display: inline-flex;
      }
      .dpe-bar.dragging {
        opacity: 0.92;
      }
      .dpe-drag {
        appearance: none;
        border: 1px solid rgba(15, 23, 42, 0.14);
        background: rgba(255, 255, 255, 0.94);
        color: #64748b;
        font-size: 11px;
        line-height: 1;
        padding: 6px 5px;
        border-radius: 999px;
        cursor: grab;
        box-shadow: 0 3px 10px rgba(15, 23, 42, 0.12);
        user-select: none;
        touch-action: none;
      }
      .dpe-drag:hover {
        color: #1d4ed8;
        background: #ffffff;
      }
      .dpe-drag:active {
        cursor: grabbing;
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
        transition: transform 0.14s ease, box-shadow 0.14s ease, opacity 0.14s ease;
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
      .dpe-preview {
        position: fixed;
        display: none;
        flex-direction: column;
        width: 390px;
        max-width: calc(100vw - 24px);
        background: #ffffff;
        color: #0f172a;
        border: 1px solid rgba(37, 99, 235, 0.22);
        border-radius: 14px;
        box-shadow: 0 16px 40px rgba(15, 23, 42, 0.22);
        padding: 12px 14px;
        pointer-events: auto;
        z-index: 2147483644;
      }
      .dpe-preview.visible {
        display: flex;
      }
      .dpe-preview-head {
        display: flex;
        align-items: center;
        justify-content: space-between;
        gap: 8px;
        margin-bottom: 6px;
      }
      .dpe-preview-title {
        font-size: 12px;
        font-weight: 700;
        color: #1d4ed8;
        display: inline-flex;
        align-items: center;
        gap: 6px;
        flex-wrap: wrap;
      }
      .dpe-badge {
        display: inline-block;
        padding: 2px 6px;
        border-radius: 999px;
        font-size: 10px;
        font-weight: 600;
        background: #dbeafe;
        color: #1d4ed8;
      }
      .dpe-badge-ctx {
        background: #dcfce7;
        color: #15803d;
      }
      .dpe-preview-orig {
        font-size: 11px;
        color: #64748b;
        white-space: nowrap;
        overflow: hidden;
        text-overflow: ellipsis;
        margin-bottom: 6px;
      }
      .dpe-preview-body {
        font-size: 13px;
        line-height: 1.5;
        color: #0f172a;
        background: #f8fafc;
        border: 1px solid #e2e8f0;
        border-radius: 8px;
        padding: 9px 10px;
        max-height: 148px;
        overflow-y: auto;
        white-space: pre-wrap;
        word-break: break-word;
      }
      .dpe-preview-actions {
        display: flex;
        align-items: center;
        justify-content: flex-end;
        gap: 6px;
        margin-top: 10px;
      }
      .dpe-preview-hint {
        margin-right: auto;
        font-size: 10px;
        color: #94a3b8;
      }
      .dpe-pbtn {
        appearance: none;
        border-radius: 8px;
        padding: 6px 11px;
        font-size: 12px;
        font-weight: 600;
        cursor: pointer;
        border: 1px solid #cbd5e1;
        background: #ffffff;
        color: #334155;
        transition: background 0.14s ease, border-color 0.14s ease;
      }
      .dpe-pbtn:hover {
        background: #f1f5f9;
      }
      .dpe-pbtn-primary {
        background: #2563eb;
        border-color: #2563eb;
        color: #ffffff;
      }
      .dpe-pbtn-primary:hover {
        background: #1d4ed8;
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

    dragHandleEl = document.createElement("button");
    dragHandleEl.type = "button";
    dragHandleEl.className = "dpe-drag";
    dragHandleEl.title = "拖动调整浮标位置，双击恢复站点默认位置";
    dragHandleEl.textContent = "⋮⋮";
    bindDragBehavior(dragHandleEl);

    enhanceBtn = document.createElement("button");
    enhanceBtn.type = "button";
    enhanceBtn.className = "dpe-btn";
    enhanceBtn.title = "一键将大白话优化为结构清晰的好提问（快捷键 Alt+Q）";
    enhanceBtn.textContent = "✨ 一键优化";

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

    barEl.appendChild(dragHandleEl);
    barEl.appendChild(enhanceBtn);
    barEl.appendChild(undoBtn);

    // 1.3 低打扰可预测预览气泡
    previewEl = document.createElement("div");
    previewEl.className = "dpe-preview";

    const headEl = document.createElement("div");
    headEl.className = "dpe-preview-head";
    previewMetaEl = document.createElement("div");
    previewMetaEl.className = "dpe-preview-title";
    headEl.appendChild(previewMetaEl);

    previewOrigEl = document.createElement("div");
    previewOrigEl.className = "dpe-preview-orig";

    previewTextEl = document.createElement("div");
    previewTextEl.className = "dpe-preview-body";

    const actionsEl = document.createElement("div");
    actionsEl.className = "dpe-preview-actions";

    const hintEl = document.createElement("span");
    hintEl.className = "dpe-preview-hint";
    hintEl.textContent = "Enter 确认 · Esc 取消";

    previewCancelBtn = document.createElement("button");
    previewCancelBtn.type = "button";
    previewCancelBtn.className = "dpe-pbtn";
    previewCancelBtn.textContent = "保持原话";
    previewCancelBtn.addEventListener("mousedown", (e) => e.preventDefault());
    previewCancelBtn.addEventListener("click", (e) => {
      e.preventDefault();
      e.stopPropagation();
      closePreview();
    });

    previewRetryBtn = document.createElement("button");
    previewRetryBtn.type = "button";
    previewRetryBtn.className = "dpe-pbtn";
    previewRetryBtn.textContent = "↻ 换个说法";
    previewRetryBtn.addEventListener("mousedown", (e) => e.preventDefault());
    previewRetryBtn.addEventListener("click", (e) => {
      e.preventDefault();
      e.stopPropagation();
      closePreview();
      triggerEnhance();
    });

    previewApplyBtn = document.createElement("button");
    previewApplyBtn.type = "button";
    previewApplyBtn.className = "dpe-pbtn dpe-pbtn-primary";
    previewApplyBtn.textContent = "✓ 确认替换";
    previewApplyBtn.addEventListener("mousedown", (e) => e.preventDefault());
    previewApplyBtn.addEventListener("click", (e) => {
      e.preventDefault();
      e.stopPropagation();
      confirmPreviewApply();
    });

    actionsEl.appendChild(hintEl);
    actionsEl.appendChild(previewCancelBtn);
    actionsEl.appendChild(previewRetryBtn);
    actionsEl.appendChild(previewApplyBtn);

    previewEl.appendChild(headEl);
    previewEl.appendChild(previewOrigEl);
    previewEl.appendChild(previewTextEl);
    previewEl.appendChild(actionsEl);

    toastEl = document.createElement("div");
    toastEl.className = "dpe-toast";

    shadowRoot.appendChild(styleEl);
    shadowRoot.appendChild(barEl);
    shadowRoot.appendChild(previewEl);
    shadowRoot.appendChild(toastEl);

    document.documentElement.appendChild(hostEl);
  }

  function bindDragBehavior(handle) {
    let startX = 0;
    let startY = 0;
    let origLeft = 0;
    let origTop = 0;
    let moved = false;

    handle.addEventListener("mousedown", (e) => e.preventDefault());
    handle.addEventListener("dblclick", (e) => {
      e.preventDefault();
      e.stopPropagation();
      saveCustomOffset(null);
      state.lastBarPos = { top: null, left: null };
      scheduleReposition();
      showToast("已恢复当前站点默认浮标位置", "success", 1800);
    });

    handle.addEventListener("pointerdown", (e) => {
      if (e.button !== 0 || !barEl) return;
      e.preventDefault();
      e.stopPropagation();
      const rect = barEl.getBoundingClientRect();
      startX = e.clientX;
      startY = e.clientY;
      origLeft = rect.left;
      origTop = rect.top;
      moved = false;
      state.isDragging = true;
      barEl.classList.add("dragging");
      try {
        handle.setPointerCapture(e.pointerId);
      } catch {
        // ignore
      }
    });

    handle.addEventListener("pointermove", (e) => {
      if (!state.isDragging || !barEl) return;
      const dx = e.clientX - startX;
      const dy = e.clientY - startY;
      if (!moved && Math.hypot(dx, dy) < 4) return;
      moved = true;

      const barRect = barEl.getBoundingClientRect();
      const nextLeft = Math.max(8, Math.min(window.innerWidth - barRect.width - 8, Math.round(origLeft + dx)));
      const nextTop = Math.max(8, Math.min(window.innerHeight - barRect.height - 8, Math.round(origTop + dy)));
      barEl.style.left = `${nextLeft}px`;
      barEl.style.top = `${nextTop}px`;
      state.lastBarPos = { top: nextTop, left: nextLeft };
    });

    const finishDrag = (e) => {
      if (!state.isDragging || !barEl) return;
      state.isDragging = false;
      barEl.classList.remove("dragging");
      try {
        handle.releasePointerCapture(e.pointerId);
      } catch {
        // ignore
      }

      if (moved && state.activeInput && document.contains(state.activeInput)) {
        const inputRect = state.activeInput.getBoundingClientRect();
        const barRect = barEl.getBoundingClientRect();
        const relDx = Math.round(barRect.right - inputRect.right);
        const relDy = Math.round(barRect.bottom - inputRect.top);
        saveCustomOffset({ dx: relDx, dy: relDy });
        showToast("已记住当前站点浮标位置（双击 ⋮⋮ 可重置）", "success", 2000);
      }
    };

    handle.addEventListener("pointerup", finishDrag);
    handle.addEventListener("pointercancel", finishDrag);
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

  function closePreview() {
    state.pendingPreview = null;
    if (previewEl) {
      previewEl.classList.remove("visible");
    }
  }

  function positionPreviewCard(anchorRect) {
    if (!previewEl || !state.pendingPreview || !anchorRect) return;
    const cardW = Math.min(390, window.innerWidth - 24);
    const cardH = previewEl.offsetHeight || 190;
    let top = anchorRect.top - cardH - 46;
    if (top < 12) {
      top = Math.min(window.innerHeight - cardH - 12, anchorRect.bottom + 10);
    }
    let left = anchorRect.right - cardW;
    left = Math.max(12, Math.min(window.innerWidth - cardW - 12, left));
    previewEl.style.top = `${Math.round(top)}px`;
    previewEl.style.left = `${Math.round(left)}px`;
  }

  function openPreview(target, originalText, resp) {
    ensureShadowUI();
    state.pendingPreview = { el: target, originalText, resp };

    previewMetaEl.textContent = "";
    const titleSpan = document.createElement("span");
    titleSpan.textContent = "✨ 改写预览";
    previewMetaEl.appendChild(titleSpan);

    const engineBadge = document.createElement("span");
    engineBadge.className = "dpe-badge";
    engineBadge.textContent = `${resp.source === "llm" ? "AI" : "本地"} · ${resp.sceneName || "日常解答"} · ${resp.latencyMs}ms`;
    previewMetaEl.appendChild(engineBadge);

    if (resp.usedContext) {
      const ctxBadge = document.createElement("span");
      ctxBadge.className = "dpe-badge dpe-badge-ctx";
      ctxBadge.textContent = "🔗 已衔接上文";
      previewMetaEl.appendChild(ctxBadge);
    }
    if (resp.piiMaskedCount > 0) {
      const piiBadge = document.createElement("span");
      piiBadge.className = "dpe-badge dpe-badge-ctx";
      piiBadge.textContent = `🛡️ 已脱敏 ${resp.piiMaskedCount} 项`;
      previewMetaEl.appendChild(piiBadge);
    }

    previewOrigEl.textContent = `原话：${originalText}`;
    previewTextEl.textContent = resp.enhanced;
    previewEl.classList.add("visible");

    positionPreviewCard(target.getBoundingClientRect());
  }

  function applyEnhancedText(target, originalText, resp) {
    const currentAfterAwait = document.contains(target) ? adapter.readInputText(target).trim() : "";
    if (!document.contains(target) || currentAfterAwait !== originalText) {
      showToast("检测到输入框内容已变化，未覆盖当前内容（结果已存至右上角历史）", "warn", 3500);
      return false;
    }

    const written = adapter.writeInputText(target, resp.enhanced, document, window);
    if (!written) {
      showToast("当前页面输入框受限，优化结果已保存在右上角插件历史中可一键复制", "warn", 3600);
      return false;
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
    const ctxTag = resp.usedContext ? " · 含上文" : "";
    const piiTag = resp.piiMaskedCount > 0 ? ` · 🛡️已脱敏${resp.piiMaskedCount}项` : "";
    const fallbackNote = resp.fallbackReason ? "（AI 暂不可用，已自动本地兜底）" : "";
    showToast(`✨ ${engineTag}${sceneTag}${ctxTag}${piiTag}（${resp.latencyMs}ms）${fallbackNote}`, "success", 2800);
    return true;
  }

  function confirmPreviewApply() {
    if (!state.pendingPreview) return;
    const { el, originalText, resp } = state.pendingPreview;
    closePreview();
    applyEnhancedText(el, originalText, resp);
  }

  function refreshUndoVisibility() {
    if (!undoBtn) return;
    const canUndo =
      Boolean(state.lastUndo) &&
      state.lastUndo.el === state.activeInput &&
      Date.now() - state.lastUndo.timestamp < 5 * 60 * 1000;
    undoBtn.classList.toggle("visible", canUndo);
  }

  function observeActiveInput(el) {
    if (state.observedInput === el) return;
    if (inputResizeObserver) {
      inputResizeObserver.disconnect();
      inputResizeObserver = null;
    }
    if (inputIntersectionObserver) {
      inputIntersectionObserver.disconnect();
      inputIntersectionObserver = null;
    }
    state.observedInput = el;
    state.inputInViewport = true;

    if (!el) return;
    if (typeof ResizeObserver === "function") {
      inputResizeObserver = new ResizeObserver(() => scheduleReposition());
      inputResizeObserver.observe(el);
    }
    if (typeof IntersectionObserver === "function") {
      inputIntersectionObserver = new IntersectionObserver(
        (entries) => {
          const entry = entries[0];
          if (!entry) return;
          state.inputInViewport = entry.isIntersecting;
          scheduleReposition();
        },
        { threshold: 0.05 }
      );
      inputIntersectionObserver.observe(el);
    }
  }

  function positionFloatingBar() {
    if (!barEl || state.isDragging || document.hidden) return;
    if (!isSiteAllowed() || !state.config.showFloatingButton) {
      barEl.classList.remove("visible");
      closePreview();
      return;
    }

    if (
      !state.activeInput ||
      !document.contains(state.activeInput) ||
      !adapter.isElementVisible(state.activeInput, window)
    ) {
      state.activeInput = adapter.findPrimaryChatInput(document, window, SITE_PROFILE);
    }

    observeActiveInput(state.activeInput);

    if (!state.activeInput || !state.inputInViewport) {
      barEl.classList.remove("visible");
      if (!state.activeInput) closePreview();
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
    const barW = barRect.width || 132;
    const barH = barRect.height || 30;
    const offset = getActiveOffset();

    let top = rect.top - barH + offset.dy;
    if (top < 8) {
      top = Math.min(window.innerHeight - barH - 8, rect.bottom + 8);
    }
    let left = rect.right - barW + offset.dx;
    left = Math.max(8, Math.min(window.innerWidth - barW - 8, left));

    const roundedTop = Math.round(top);
    const roundedLeft = Math.round(left);
    if (state.lastBarPos.top !== roundedTop || state.lastBarPos.left !== roundedLeft) {
      barEl.style.top = `${roundedTop}px`;
      barEl.style.left = `${roundedLeft}px`;
      state.lastBarPos = { top: roundedTop, left: roundedLeft };
    }

    if (state.pendingPreview) {
      positionPreviewCard(rect);
    }
  }

  function scheduleReposition() {
    if (state.repositionRaf || document.hidden || state.isDragging) return;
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

    closePreview();

    const target =
      state.activeInput && document.contains(state.activeInput) && adapter.isElementVisible(state.activeInput, window)
        ? state.activeInput
        : adapter.findPrimaryChatInput(document, window, SITE_PROFILE);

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

    const recentContext =
      state.config.contextAwareEnabled && typeof adapter.extractRecentContext === "function"
        ? adapter.extractRecentContext(document, target, 140, SITE_PROFILE)
        : "";

    setButtonLoading(true);
    try {
      const resp = await sendRuntimeMessage({
        type: "ENHANCE_TEXT",
        payload: {
          text: originalText,
          site: CURRENT_HOST,
          recentContext,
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

      if (state.config.previewBeforeApply) {
        const currentAfterAwait = document.contains(target) ? adapter.readInputText(target).trim() : "";
        if (!document.contains(target) || currentAfterAwait !== originalText) {
          showToast("输入框内容已变化，预览已取消（结果已存至右上角历史）", "warn", 3200);
          return;
        }
        openPreview(target, originalText, resp);
      } else {
        applyEnhancedText(target, originalText, resp);
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      showToast(`扩展通信异常：${msg}`, "error", 3200);
    } finally {
      setButtonLoading(false);
      scheduleReposition();
    }
  }

  function triggerUndo() {
    closePreview();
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
    if (state.pendingPreview) {
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        closePreview();
        return;
      }
      if (event.key === "Enter" && !event.shiftKey && !event.ctrlKey && !event.altKey && !event.metaKey) {
        event.preventDefault();
        event.stopPropagation();
        confirmPreviewApply();
        return;
      }
    }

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

  async function loadInitialState() {
    try {
      const resp = await sendRuntimeMessage({ type: "GET_SETTINGS" });
      if (resp && resp.ok && resp.config) {
        state.config = { ...state.config, ...resp.config };
      }
      const offData = await chrome.storage.local.get(STORAGE_OFFSETS_KEY);
      const map = offData && offData[STORAGE_OFFSETS_KEY];
      if (map && map[CURRENT_HOST]) {
        state.customOffset = map[CURRENT_HOST];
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

    document.addEventListener(
      "mousedown",
      (event) => {
        if (!state.pendingPreview) return;
        const path = typeof event.composedPath === "function" ? event.composedPath() : [];
        if (hostEl && path.includes(hostEl)) return;
        closePreview();
      },
      true
    );

    document.addEventListener("keydown", handleKeydown, true);
    document.addEventListener("visibilitychange", () => {
      if (!document.hidden) scheduleReposition();
    });
    window.addEventListener("resize", scheduleReposition, { passive: true });

    // 仅当滚动容器是文档根或包含当前输入框时才重定位，忽略聊天记录列表内部滚动
    window.addEventListener(
      "scroll",
      (event) => {
        if (!state.activeInput) return;
        const t = event.target;
        if (t === document || t === document.documentElement || t === document.body) {
          scheduleReposition();
          return;
        }
        if (t && typeof t.contains === "function" && t.contains(state.activeInput)) {
          scheduleReposition();
        }
      },
      { passive: true, capture: true }
    );

    // 仅在尚未找到有效输入框或 SPA 切页导致旧输入框卸载时低频重探测，彻底避免流式吐字重排
    const observer = new MutationObserver(() => {
      if (
        document.hidden ||
        (state.activeInput &&
          document.contains(state.activeInput) &&
          adapter.isElementVisible(state.activeInput, window))
      ) {
        return;
      }
      if (state.mutationTimer) return;
      state.mutationTimer = setTimeout(() => {
        state.mutationTimer = null;
        scheduleReposition();
      }, 300);
    });
    observer.observe(document.documentElement, {
      childList: true,
      subtree: true,
    });

    if (chrome.storage && chrome.storage.onChanged) {
      chrome.storage.onChanged.addListener((changes, areaName) => {
        if (areaName !== "local") return;
        if (changes[STORAGE_CONFIG_KEY]) {
          state.config = { ...state.config, ...(changes[STORAGE_CONFIG_KEY].newValue || {}) };
          scheduleReposition();
        }
        if (changes[STORAGE_OFFSETS_KEY]) {
          const map = changes[STORAGE_OFFSETS_KEY].newValue || {};
          state.customOffset = map[CURRENT_HOST] || null;
          state.lastBarPos = { top: null, left: null };
          scheduleReposition();
        }
      });
    }
  }

  bindObservers();
  loadInitialState();
})();
