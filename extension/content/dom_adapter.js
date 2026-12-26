/**
 * 网页 AI 聊天输入框智能探测与读写适配器
 *
 * 兼容：
 * - 原生 <textarea>（豆包 / DeepSeek / 通义千问等 React/Vue 受控组件）
 * - contenteditable="true" 富文本编辑器（ProseMirror / Lexical / Slate / Draft.js，如 ChatGPT / Claude / Gemini / Kimi 等）
 */
(function initDoubaoDomAdapter(root) {
  "use strict";

  const EXCLUDED_HINT_RE = /(search|搜索|查找|filter|筛选|验证码|captcha|email|phone|手机|密码|password|title|标题|rename|重命名)/i;

  function isElementVisible(el, win) {
    if (!el || typeof el.getBoundingClientRect !== "function") return false;
    const view = win || (typeof window !== "undefined" ? window : null);
    if (view && typeof view.getComputedStyle === "function") {
      const style = view.getComputedStyle(el);
      if (style.display === "none" || style.visibility === "hidden" || Number(style.opacity) === 0) {
        return false;
      }
    }
    const rect = el.getBoundingClientRect();
    return rect.width >= 120 && rect.height >= 24;
  }

  function isEditableCandidate(el, win) {
    if (!el || el.nodeType !== 1) return false;
    if (el.disabled || el.readOnly) return false;
    if (el.getAttribute && el.getAttribute("aria-disabled") === "true") return false;
    if (el.closest && el.closest("#dpe-shadow-host")) return false;

    const tag = String(el.tagName || "").toUpperCase();
    const isTextarea = tag === "TEXTAREA";
    const isContentEditable =
      el.isContentEditable === true ||
      (el.getAttribute &&
        (el.getAttribute("contenteditable") === "true" ||
          el.getAttribute("contenteditable") === "" ||
          el.getAttribute("contenteditable") === "plaintext-only"));

    if (!isTextarea && !isContentEditable) return false;

    // 避免选中嵌套在 contenteditable 内部的子段落
    if (isContentEditable && el.parentElement) {
      const parentEditable =
        el.parentElement.isContentEditable === true ||
        (el.parentElement.getAttribute &&
          (el.parentElement.getAttribute("contenteditable") === "true" ||
            el.parentElement.getAttribute("contenteditable") === "" ||
            el.parentElement.getAttribute("contenteditable") === "plaintext-only"));
      if (parentEditable) return false;
    }

    const hintText = [
      el.getAttribute ? el.getAttribute("placeholder") : "",
      el.getAttribute ? el.getAttribute("aria-label") : "",
      el.getAttribute ? el.getAttribute("name") : "",
      el.getAttribute ? el.getAttribute("data-testid") : "",
      el.id || "",
    ]
      .filter(Boolean)
      .join(" ");

    if (EXCLUDED_HINT_RE.test(hintText)) {
      return false;
    }

    return isElementVisible(el, win);
  }

  function scoreChatInput(el, win) {
    const rect = el.getBoundingClientRect();
    const viewHeight = (win && win.innerHeight) || 800;
    const viewWidth = (win && win.innerWidth) || 1280;
    let score = 0;

    // 宽度越接近主聊天气泡区得分越高
    score += Math.min(rect.width, 800) * 0.08;
    // 主聊天输入框通常位于页面中下部
    if (rect.top > viewHeight * 0.35) {
      score += 40;
    }
    if (rect.bottom > viewHeight * 0.55) {
      score += 30;
    }
    // 水平居中区域加分
    const centerX = rect.left + rect.width / 2;
    if (Math.abs(centerX - viewWidth / 2) < viewWidth * 0.35) {
      score += 20;
    }

    const tag = String(el.tagName || "").toUpperCase();
    if (tag === "TEXTAREA") score += 15;

    const hint = [
      el.getAttribute ? el.getAttribute("placeholder") : "",
      el.getAttribute ? el.getAttribute("aria-label") : "",
      el.getAttribute ? el.getAttribute("data-testid") : "",
    ]
      .filter(Boolean)
      .join(" ");

    if (/(问|输入|发消息|发给|豆包|对话|prompt|message|chat|ask|anything|anything|提问)/i.test(hint)) {
      score += 50;
    }
    if (el.getAttribute && el.getAttribute("role") === "textbox") {
      score += 15;
    }

    return score;
  }

  function resolveEditableAncestor(node, win) {
    let cur = node && node.nodeType === 3 ? node.parentElement : node;
    while (cur && cur.nodeType === 1) {
      if (isEditableCandidate(cur, win)) {
        return cur;
      }
      cur = cur.parentElement;
    }
    return null;
  }

  function findPrimaryChatInput(doc, win, siteProfile) {
    const d = doc || (typeof document !== "undefined" ? document : null);
    const w = win || (typeof window !== "undefined" ? window : null);
    if (!d) return null;

    if (d.activeElement) {
      const focused = resolveEditableAncestor(d.activeElement, w);
      if (focused) return focused;
    }

    // 优先尝试站点专属精准选择器（豆包 / ChatGPT / DeepSeek / Claude / Kimi / Gemini 等）
    const profile =
      siteProfile ||
      (root.DoubaoSiteProfiles && w && w.location
        ? root.DoubaoSiteProfiles.getSiteProfile(w.location.hostname)
        : null);
    if (profile && Array.isArray(profile.inputSelectors) && profile.inputSelectors.length > 0) {
      for (const selector of profile.inputSelectors) {
        try {
          const matched = Array.from(d.querySelectorAll(selector)).filter((el) =>
            isEditableCandidate(el, w)
          );
          if (matched.length > 0) {
            matched.sort((a, b) => scoreChatInput(b, w) - scoreChatInput(a, w));
            return matched[0];
          }
        } catch {
          // ignore unsupported selector in older browsers
        }
      }
    }

    const selectors = [
      "textarea",
      '[contenteditable="true"]',
      '[contenteditable=""]',
      '[contenteditable="plaintext-only"]',
      '[role="textbox"][contenteditable]',
    ];
    const nodes = Array.from(d.querySelectorAll(selectors.join(",")));
    const candidates = nodes.filter((el) => isEditableCandidate(el, w));
    if (candidates.length === 0) return null;

    candidates.sort((a, b) => scoreChatInput(b, w) - scoreChatInput(a, w));
    return candidates[0];
  }

  function readInputText(el) {
    if (!el) return "";
    const tag = String(el.tagName || "").toUpperCase();
    if (tag === "TEXTAREA" || tag === "INPUT") {
      return String(el.value || "");
    }
    const raw = typeof el.innerText === "string" ? el.innerText : el.textContent || "";
    return String(raw).replace(/\u200B/g, "").replace(/\r\n/g, "\n");
  }

  function setNativeValue(el, value, win) {
    const view = win || (typeof window !== "undefined" ? window : null);
    const tag = String(el.tagName || "").toUpperCase();
    const proto =
      tag === "TEXTAREA"
        ? view && view.HTMLTextAreaElement && view.HTMLTextAreaElement.prototype
        : view && view.HTMLInputElement && view.HTMLInputElement.prototype;

    const descriptor = proto ? Object.getOwnPropertyDescriptor(proto, "value") : null;
    if (descriptor && typeof descriptor.set === "function") {
      descriptor.set.call(el, value);
    } else {
      el.value = value;
    }
  }

  function dispatchInputEvents(el, text, win) {
    const view = win || (typeof window !== "undefined" ? window : null);
    const InputEventCtor = view && view.InputEvent ? view.InputEvent : typeof InputEvent !== "undefined" ? InputEvent : null;
    const EventCtor = view && view.Event ? view.Event : typeof Event !== "undefined" ? Event : null;

    if (InputEventCtor) {
      try {
        el.dispatchEvent(
          new InputEventCtor("input", {
            bubbles: true,
            cancelable: true,
            inputType: "insertReplacementText",
            data: text,
          })
        );
      } catch {
        if (EventCtor) {
          el.dispatchEvent(new EventCtor("input", { bubbles: true }));
        }
      }
    } else if (EventCtor) {
      el.dispatchEvent(new EventCtor("input", { bubbles: true }));
    }

    if (EventCtor) {
      el.dispatchEvent(new EventCtor("change", { bubbles: true }));
    }
  }

  function placeCaretAtEnd(el, doc, win) {
    const tag = String(el.tagName || "").toUpperCase();
    if (tag === "TEXTAREA" || tag === "INPUT") {
      const len = String(el.value || "").length;
      if (typeof el.setSelectionRange === "function") {
        try {
          el.setSelectionRange(len, len);
        } catch {
          // ignore
        }
      }
      return;
    }

    const d = doc || (el && el.ownerDocument) || (typeof document !== "undefined" ? document : null);
    const w = win || (d && d.defaultView) || (typeof window !== "undefined" ? window : null);
    if (!d || !w || typeof w.getSelection !== "function") return;

    try {
      const range = d.createRange();
      range.selectNodeContents(el);
      range.collapse(false);
      const sel = w.getSelection();
      if (sel) {
        sel.removeAllRanges();
        sel.addRange(range);
      }
    } catch {
      // ignore selection error
    }
  }

  function writeInputText(el, nextText, doc, win) {
    if (!el) return false;
    const text = String(nextText ?? "");
    const tag = String(el.tagName || "").toUpperCase();
    const d = doc || (el && el.ownerDocument) || (typeof document !== "undefined" ? document : null);
    const w = win || (d && d.defaultView) || (typeof window !== "undefined" ? window : null);

    if (typeof el.focus === "function") {
      el.focus();
    }

    if (tag === "TEXTAREA" || tag === "INPUT") {
      setNativeValue(el, text, w);
      dispatchInputEvents(el, text, w);
      placeCaretAtEnd(el, d, w);
      return readInputText(el).trim() === text.trim();
    }

    // contenteditable：优先通过 Selection + execCommand("insertText") 保证 ProseMirror / Lexical / Slate 内部状态同步
    let insertedByCommand = false;
    if (d && w && typeof w.getSelection === "function" && typeof d.execCommand === "function") {
      try {
        const range = d.createRange();
        range.selectNodeContents(el);
        const sel = w.getSelection();
        if (sel) {
          sel.removeAllRanges();
          sel.addRange(range);
        }
        insertedByCommand = Boolean(d.execCommand("insertText", false, text));
      } catch {
        insertedByCommand = false;
      }
    }

    // 校验写后结果；若未生效，直接替换 textContent 并派发输入事件
    const afterCmd = readInputText(el).trim();
    if (!insertedByCommand || afterCmd !== text.trim()) {
      el.textContent = text;
      dispatchInputEvents(el, text, w);
    }

    placeCaretAtEnd(el, d, w);
    return readInputText(el).trim() === text.trim();
  }

  const MESSAGE_SELECTORS = [
    "[data-message-author-role]",
    '[data-testid*="message"]',
    '[data-testid*="chat_item"]',
    '[data-testid*="conversation-turn"]',
    '[class*="message-content"]',
    '[class*="markdown-body"]',
    '[class*="prose"]',
    "article",
  ];

  function extractRecentContext(doc, inputEl, maxChars = 140, siteProfile = null) {
    const d = doc || (typeof document !== "undefined" ? document : null);
    if (!d || typeof d.querySelectorAll !== "function") return "";

    const profile =
      siteProfile ||
      (root.DoubaoSiteProfiles && typeof window !== "undefined" && window.location
        ? root.DoubaoSiteProfiles.getSiteProfile(window.location.hostname)
        : null);
    const mergedSelectors =
      profile && Array.isArray(profile.messageSelectors) && profile.messageSelectors.length > 0
        ? [...profile.messageSelectors, ...MESSAGE_SELECTORS]
        : MESSAGE_SELECTORS;

    const nodes = Array.from(d.querySelectorAll(mergedSelectors.join(",")));
    const snippets = [];

    for (let i = nodes.length - 1; i >= 0 && snippets.length < 2; i -= 1) {
      const node = nodes[i];
      if (!node || node === inputEl) continue;
      if (inputEl && typeof node.contains === "function" && node.contains(inputEl)) continue;
      if (node.closest && node.closest("nav, aside, header, footer, form, #dpe-shadow-host")) continue;

      const raw = typeof node.innerText === "string" ? node.innerText : node.textContent || "";
      const clean = String(raw).replace(/\u200B/g, "").replace(/\s+/g, " ").trim();
      if (clean.length < 4) continue;
      if (snippets.some((existing) => existing.includes(clean) || clean.includes(existing))) continue;

      snippets.unshift(clean.slice(0, 100));
    }

    const joined = snippets.join(" | ").trim();
    if (!joined) return "";
    if (joined.length <= maxChars) return joined;
    return joined.slice(0, Math.max(20, maxChars - 1)).trim() + "…";
  }

  const api = {
    isElementVisible,
    isEditableCandidate,
    scoreChatInput,
    resolveEditableAncestor,
    findPrimaryChatInput,
    readInputText,
    writeInputText,
    placeCaretAtEnd,
    extractRecentContext,
  };

  root.DoubaoDomAdapter = api;
  if (typeof module !== "undefined" && module.exports) {
    module.exports = api;
  }
})(typeof globalThis !== "undefined" ? globalThis : window);
