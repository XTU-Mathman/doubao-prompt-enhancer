/**
 * 主流网页 AI 站点精准适配表（v3.4）
 *
 * 为豆包、DeepSeek、ChatGPT、Claude、Kimi、通义千问、文心一言、Gemini 提供：
 * - 优先主输入框选择器（未命中时自动回落至通用评分器）
 * - 优先消息气泡选择器（提升多轮追问上文抓取准确度）
 * - 默认悬浮胶囊避让偏移（避开各站点的上传/联网/深度思考等工具栏按钮）
 */
(function initDoubaoSiteProfiles(root) {
  "use strict";

  const SITE_PROFILES = [
    {
      id: "doubao",
      name: "豆包网页版",
      hosts: ["doubao.com", "www.doubao.com"],
      inputSelectors: [
        '[data-testid="chat_input_input"]',
        'textarea[data-testid*="chat_input"]',
        'textarea[placeholder*="问"]',
        'textarea[placeholder*="发消息"]',
        '[contenteditable="true"][data-testid*="chat"]',
      ],
      messageSelectors: [
        '[data-testid="message_text_content"]',
        '[data-testid*="message_content"]',
        '[class*="message-block-container"]',
      ],
      defaultOffset: { dx: -8, dy: -10 },
    },
    {
      id: "deepseek",
      name: "DeepSeek",
      hosts: ["chat.deepseek.com"],
      inputSelectors: [
        "#chat-input",
        'textarea[placeholder*="DeepSeek"]',
        'textarea[placeholder*="发消息"]',
      ],
      messageSelectors: [".ds-markdown", '[class*="ds-message"]'],
      defaultOffset: { dx: -6, dy: -10 },
    },
    {
      id: "chatgpt",
      name: "ChatGPT",
      hosts: ["chatgpt.com", "www.chatgpt.com"],
      inputSelectors: [
        "#prompt-textarea",
        'div[id="prompt-textarea"][contenteditable="true"]',
      ],
      messageSelectors: ["[data-message-author-role]"],
      defaultOffset: { dx: -8, dy: -12 },
    },
    {
      id: "claude",
      name: "Claude",
      hosts: ["claude.ai", "www.claude.ai"],
      inputSelectors: [
        '.ProseMirror[contenteditable="true"]',
        'div[contenteditable="true"][aria-label*="Claude"]',
      ],
      messageSelectors: ['[data-testid*="user-message"]', ".font-claude-message"],
      defaultOffset: { dx: -8, dy: -12 },
    },
    {
      id: "kimi",
      name: "Kimi",
      hosts: ["kimi.moonshot.cn", "kimi.com", "www.kimi.com"],
      inputSelectors: [
        '[data-testid="msh-chatinput-editor"]',
        'div[contenteditable="true"][role="textbox"]',
      ],
      messageSelectors: ['[class*="segment-content"]', '[class*="markdown"]'],
      defaultOffset: { dx: -8, dy: -10 },
    },
    {
      id: "tongyi",
      name: "通义千问",
      hosts: ["tongyi.aliyun.com", "qianwen.aliyun.com"],
      inputSelectors: [
        'textarea[placeholder*="通义"]',
        'textarea[placeholder*="问"]',
        'textarea[class*="ant-input"]',
      ],
      messageSelectors: ['[class*="answerItem"]', '[class*="markdown"]'],
      defaultOffset: { dx: -6, dy: -10 },
    },
    {
      id: "yiyan",
      name: "文心一言",
      hosts: ["yiyan.baidu.com"],
      inputSelectors: [
        'div[contenteditable="true"][class*="yc-editor"]',
        'textarea[placeholder*="问"]',
      ],
      messageSelectors: ['[class*="custom-html"]', '[class*="dialogue"]'],
      defaultOffset: { dx: -6, dy: -10 },
    },
    {
      id: "gemini",
      name: "Gemini",
      hosts: ["gemini.google.com"],
      inputSelectors: [
        'rich-textarea .ql-editor[contenteditable="true"]',
        '.ql-editor[contenteditable="true"]',
        'div[contenteditable="true"][role="textbox"]',
      ],
      messageSelectors: ["message-content", ".model-response-text", ".query-text"],
      defaultOffset: { dx: -8, dy: -12 },
    },
  ];

  const DEFAULT_PROFILE = {
    id: "generic",
    name: "通用网页 AI",
    hosts: [],
    inputSelectors: [],
    messageSelectors: [],
    defaultOffset: { dx: 0, dy: -8 },
  };

  function getSiteProfile(hostname) {
    const host = String(hostname || "").trim().toLowerCase();
    if (!host) return DEFAULT_PROFILE;
    for (const profile of SITE_PROFILES) {
      if (profile.hosts.some((h) => host === h || host.endsWith(`.${h}`))) {
        return profile;
      }
    }
    return DEFAULT_PROFILE;
  }

  const api = {
    SITE_PROFILES,
    DEFAULT_PROFILE,
    getSiteProfile,
  };

  root.DoubaoSiteProfiles = api;
  if (typeof module !== "undefined" && module.exports) {
    module.exports = api;
  }
})(typeof globalThis !== "undefined" ? globalThis : window);
