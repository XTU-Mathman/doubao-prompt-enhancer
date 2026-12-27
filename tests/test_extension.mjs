import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

import {
  DEFAULT_CONFIG,
  describePrivacyMode,
  extractOriginPattern,
  isBuiltInHostPermission,
  isDoubaoHost,
  isLocalEndpoint,
  normalizeConfig,
  validateEndpointSecurity,
} from "../extension/core/config_schema.js";
import {
  isFollowUpQuery,
  sanitizeContext,
} from "../extension/core/context_detector.js";
import { maskPII, restorePII } from "../extension/core/pii_guard.js";
import { isSelfAnswering, validateRewrite } from "../extension/core/output_guard.js";
import { filterRelevantProfile } from "../extension/core/profile_gate.js";
import {
  TEMPLATE_MARKER,
  buildEnhancedPrompt,
  classifyIntent,
  shouldEnhance,
} from "../extension/core/local_engine.js";
import {
  CircuitBreaker,
  buildUserMessage,
  isLLMConfigured,
  rewriteWithLLM,
  stripWrappingQuotes,
  testConnection,
} from "../extension/core/llm_client.js";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const PROJECT_ROOT = path.resolve(__dirname, "..");
const EXTENSION_DIR = path.join(PROJECT_ROOT, "extension");
const require = createRequire(import.meta.url);

test("Manifest V3 结构与所有引用资源文件完整存在", () => {
  const manifestPath = path.join(EXTENSION_DIR, "manifest.json");
  const manifest = JSON.parse(fs.readFileSync(manifestPath, "utf-8"));

  assert.equal(manifest.manifest_version, 3);
  assert.match(manifest.version, /^\d+\.\d+\.\d+$/);
  assert.equal(manifest.background.type, "module");

  // 最小权限检查：不申请剪贴板或 tabs 等多余权限，且 host_permissions 不包含全网通配符
  assert.deepEqual(manifest.permissions, ["storage"]);
  assert.ok(!manifest.host_permissions.includes("https://*/*"), "host_permissions 不应申请全网通配符");
  assert.ok(!manifest.host_permissions.includes("http://*/*"), "host_permissions 不应申请全网通配符");
  assert.ok(Array.isArray(manifest.optional_host_permissions) && manifest.optional_host_permissions.length > 0);

  // 检查图标文件存在且非空
  for (const relPath of Object.values(manifest.icons)) {
    const abs = path.join(EXTENSION_DIR, relPath);
    assert.ok(fs.existsSync(abs), `缺少图标文件: ${relPath}`);
    assert.ok(fs.statSync(abs).size > 100, `图标文件异常过小: ${relPath}`);
  }

  // 检查 popup / background / content scripts 全部存在
  assert.ok(fs.existsSync(path.join(EXTENSION_DIR, manifest.action.default_popup)));
  assert.ok(fs.existsSync(path.join(EXTENSION_DIR, manifest.background.service_worker)));
  for (const cs of manifest.content_scripts) {
    assert.ok(Array.isArray(cs.matches) && cs.matches.length > 0);
    for (const jsFile of cs.js) {
      assert.ok(fs.existsSync(path.join(EXTENSION_DIR, jsFile)), `缺少脚本: ${jsFile}`);
    }
  }
});

test("配置规范化、本地 Ollama 端点识别与豆包域名判断", () => {
  const cfg = normalizeConfig({
    timeoutSec: 999,
    style: "UNKNOWN_STYLE",
    userProfile: "a".repeat(500),
    breakerFailThreshold: 0,
  });

  assert.equal(cfg.timeoutSec, 30);
  assert.equal(cfg.style, "plain");
  assert.equal(cfg.userProfile.length, 300);
  assert.equal(cfg.breakerFailThreshold, 1);

  assert.equal(isLocalEndpoint("http://localhost:11434/v1"), true);
  assert.equal(isLocalEndpoint("http://127.0.0.1:11434/v1"), true);
  assert.equal(isLocalEndpoint("https://api.deepseek.com/v1"), false);

  assert.equal(isLLMConfigured({ ...DEFAULT_CONFIG, apiKey: "", baseUrl: "http://localhost:11434/v1" }), true);
  assert.equal(isLLMConfigured({ ...DEFAULT_CONFIG, apiKey: "", baseUrl: "https://api.deepseek.com/v1" }), false);

  assert.equal(isDoubaoHost("www.doubao.com"), true);
  assert.equal(isDoubaoHost("doubao.com"), true);
  assert.equal(isDoubaoHost("chatgpt.com"), false);
  assert.equal(cfg.contextAwareEnabled, true);
  assert.equal(cfg.previewBeforeApply, true);
  assert.equal(cfg.onboardingCompleted, false);

  // 5.3 内置域名白名单与单域名动态权限解析校验
  assert.equal(isBuiltInHostPermission("https://dashscope.aliyuncs.com/compatible-mode/v1"), true);
  assert.equal(isBuiltInHostPermission("https://demo.cn-beijing.maas.aliyuncs.com/compatible-mode/v1"), true);
  assert.equal(isBuiltInHostPermission("https://api.deepseek.com/v1"), true);
  assert.equal(isBuiltInHostPermission("http://localhost:11434/v1"), true);
  assert.equal(isBuiltInHostPermission("https://openrouter.ai/api/v1"), false);
  assert.equal(isBuiltInHostPermission("http://evil.example.com/v1"), false);

  assert.equal(extractOriginPattern("https://openrouter.ai/api/v1"), "https://openrouter.ai/*");
  assert.equal(extractOriginPattern("http://192.168.1.5:8000/v1"), "http://192.168.1.5/*");
  assert.equal(extractOriginPattern("javascript:alert(1)"), "");
});

test("主流 AI 站点精准适配表（豆包 / DeepSeek / ChatGPT / Claude / Kimi / Gemini）", () => {
  const { getSiteProfile } = require(path.join(EXTENSION_DIR, "content", "site_profiles.js"));
  const adapter = require(path.join(EXTENSION_DIR, "content", "dom_adapter.js"));

  const doubao = getSiteProfile("www.doubao.com");
  assert.equal(doubao.id, "doubao");
  assert.ok(doubao.inputSelectors.length > 0);
  assert.ok(doubao.messageSelectors.length > 0);
  assert.equal(typeof doubao.defaultOffset.dx, "number");
  assert.equal(typeof doubao.defaultOffset.dy, "number");

  assert.equal(getSiteProfile("chat.deepseek.com").id, "deepseek");
  assert.equal(getSiteProfile("chatgpt.com").id, "chatgpt");
  assert.equal(getSiteProfile("claude.ai").id, "claude");
  assert.equal(getSiteProfile("kimi.moonshot.cn").id, "kimi");
  assert.equal(getSiteProfile("gemini.google.com").id, "gemini");
  assert.equal(getSiteProfile("unknown.example.com").id, "generic");

  // 验证站点专属选择器优先命中
  const specialInput = {
    nodeType: 1,
    tagName: "TEXTAREA",
    value: "测试",
    disabled: false,
    readOnly: false,
    parentElement: null,
    id: "",
    getAttribute: (k) => (k === "data-testid" ? "chat_input_input" : null),
    getBoundingClientRect: () => ({ left: 200, top: 600, width: 600, height: 60, right: 800, bottom: 660 }),
  };
  const mockWin = {
    innerWidth: 1280,
    innerHeight: 800,
    getComputedStyle: () => ({ display: "block", visibility: "visible", opacity: "1" }),
  };
  const mockDoc = {
    activeElement: null,
    querySelectorAll: (sel) => (sel === '[data-testid="chat_input_input"]' ? [specialInput] : []),
  };
  assert.equal(adapter.findPrimaryChatInput(mockDoc, mockWin, doubao), specialInput);
});

test("多轮追问上下文感知：精准识别指代追问并过滤噪音，完整独立句不误带历史", () => {
  for (const followUp of [
    "那它多少钱",
    "换老人能吃吗",
    "上面第二步看不懂",
    "有副作用吗",
    "这个怎么买",
    "具体点",
  ]) {
    const res = isFollowUpQuery(followUp);
    assert.equal(res.isFollowUp, true, `应识别为多轮追问: ${followUp}`);
  }

  for (const standalone of [
    "我妈血糖高能吃西瓜吗",
    "异地就医备案在手机上怎么办理",
    "亲戚找我借钱怎么委婉拒绝",
    "我想了解一下今年居民医保报销比例和门诊统筹具体怎么计算才最划算",
  ]) {
    const res = isFollowUpQuery(standalone);
    assert.equal(res.isFollowUp, false, `独立完整提问不应误判为追问: ${standalone}`);
  }

  const cleaned = sanitizeContext("复制\n点赞\n鱼跃血压计常规款约 200 元\n重新生成\n", 140);
  assert.equal(cleaned, "鱼跃血压计常规款约 200 元");

  const truncated = sanitizeContext("这是一段非常长的对话上文".repeat(20), 40);
  assert.ok(truncated.length <= 40);
  assert.ok(truncated.endsWith("…"));

  // 验证本地引擎与 LLM userMessage 正确携带上文
  const localWithCtx = buildEnhancedPrompt("那它多少钱", "plain", "", "鱼跃电子血压计推荐型号");
  assert.ok(localWithCtx.enhancedText.includes("承接上一轮对话"));
  assert.ok(localWithCtx.enhancedText.includes("鱼跃电子血压计推荐型号"));

  const llmMsgWithCtx = buildUserMessage({
    text: "那它多少钱",
    style: "plain",
    recentContext: "鱼跃电子血压计推荐型号",
  });
  assert.ok(llmMsgWithCtx.includes("上文(仅补全代词指代，勿复述回答):鱼跃电子血压计推荐型号"));
});

test("JS 本地引擎与 eval/dataset.json 跨语言一致性回归（58 条边界守卫 + 30 条标准路由）", () => {
  const datasetPath = path.join(PROJECT_ROOT, "eval", "dataset.json");
  const dataset = JSON.parse(fs.readFileSync(datasetPath, "utf-8"));
  assert.ok(dataset.length >= 58);

  let guardPassed = 0;
  let stdTotal = 0;
  let stdHit = 0;
  let advTotal = 0;
  let advHit = 0;

  for (const item of dataset) {
    const guard = shouldEnhance(item.text);
    if (guard.ok === Boolean(item.should_enhance)) {
      guardPassed += 1;
    }

    if (item.should_enhance && item.group === "standard") {
      stdTotal += 1;
      const { sceneId } = classifyIntent(item.text);
      if (sceneId === item.expected_scene) {
        stdHit += 1;
      }
    } else if (item.should_enhance && item.group === "adversarial") {
      advTotal += 1;
      const { sceneId } = classifyIntent(item.text);
      if (sceneId === item.expected_scene) {
        advHit += 1;
      }
    }
  }

  assert.equal(guardPassed, dataset.length, "边界守卫应 100% 命中全量数据集");
  assert.equal(stdTotal, 30);
  assert.equal(stdHit, stdTotal, "标准 30 条场景路由应 100% 与桌面端对齐");
  assert.equal(advTotal, 18);
  assert.equal(advHit, advTotal, `对抗用例路由应 18/18 (100%) 命中，实际 ${advHit}/${advTotal}`);

  // 验证防重复套娃标记与风格/画像拼接
  const res = buildEnhancedPrompt("我妈血糖高能吃西瓜吗", "detailed", "家里有老人血糖高");
  assert.equal(res.sceneId, "health_diet");
  assert.ok(res.enhancedText.includes(TEMPLATE_MARKER));
  assert.ok(res.enhancedText.includes("家里有老人血糖高"));
  assert.equal(shouldEnhance(res.enhancedText).ok, false);
});

test("LLM 客户端改写、引号清理、熔断器冷却与测试连接", async () => {
  assert.equal(stripWrappingQuotes("「请问血糖高能吃西瓜吗？」"), "请问血糖高能吃西瓜吗？");

  const msg = buildUserMessage({
    text: "我妈血糖高能吃西瓜吗",
    sceneName: "饮食忌口",
    tags: ["长辈/老人"],
    style: "plain",
    userProfile: "杭州\n家里老人65岁",
  });
  assert.ok(msg.includes("提示:饮食忌口；长辈/老人"));
  assert.ok(msg.includes("背景(仅相关时融入):杭州；家里老人65岁"));

  let now = 1_000_000;
  const breaker = new CircuitBreaker(2, 30, () => now);

  // 成功调用
  const okFetch = async (url, opts) => {
    assert.ok(url.endsWith("/chat/completions"));
    const body = JSON.parse(opts.body);
    assert.equal(body.model, "qwen-flash");
    return {
      ok: true,
      status: 200,
      async json() {
        return {
          choices: [{ message: { content: "“我妈血糖高，能吃西瓜吗？请先给结论并说明每次吃多少。”" } }],
          usage: { prompt_tokens: 180, completion_tokens: 32, total_tokens: 212 },
        };
      },
    };
  };

  const res = await rewriteWithLLM({
    config: { ...DEFAULT_CONFIG, apiKey: "test-key", model: "qwen-flash" },
    text: "我妈血糖高能吃西瓜吗",
    sceneName: "饮食忌口",
    tags: ["长辈/老人"],
    breaker,
    fetchImpl: okFetch,
  });
  assert.equal(res.content, "我妈血糖高，能吃西瓜吗？请先给结论并说明每次吃多少。");
  assert.equal(res.meta.totalTokens, 212);

  // 连续两次失败触发熔断
  const failFetch = async () => ({
    ok: false,
    status: 401,
    async json() {
      return { error: { message: "Invalid API key" } };
    },
  });

  await assert.rejects(
    () =>
      rewriteWithLLM({
        config: { ...DEFAULT_CONFIG, apiKey: "bad-key" },
        text: "测试问题",
        breaker,
        fetchImpl: failFetch,
      }),
    /HTTP 401/
  );
  assert.equal(breaker.allow(), true);

  await assert.rejects(
    () =>
      rewriteWithLLM({
        config: { ...DEFAULT_CONFIG, apiKey: "bad-key" },
        text: "测试问题",
        breaker,
        fetchImpl: failFetch,
      }),
    /HTTP 401/
  );
  assert.equal(breaker.allow(), false);

  await assert.rejects(
    () =>
      rewriteWithLLM({
        config: { ...DEFAULT_CONFIG, apiKey: "bad-key" },
        text: "测试问题",
        breaker,
        fetchImpl: okFetch,
      }),
    /熔断冷却中/
  );

  // 超过冷却期自动恢复
  now += 31_000;
  assert.equal(breaker.allow(), true);

  // 本地 Ollama 测试连接不应携带 Authorization 头
  const ollamaFetch = async (_url, opts) => {
    assert.equal(opts.headers.Authorization, undefined);
    return {
      ok: true,
      status: 200,
      async json() {
        return {
          choices: [{ message: { content: "血糖高可以吃西瓜吗？请用大白话先给结论。" } }],
          usage: { total_tokens: 120 },
        };
      },
    };
  };
  const testRes = await testConnection(
    {
      ...DEFAULT_CONFIG,
      apiKey: "",
      baseUrl: "http://localhost:11434/v1",
      model: "qwen2.5:3b",
    },
    ollamaFetch
  );
  assert.ok(testRes.content.includes("西瓜"));
});

test("6.1 & 6.2 本地 PII 脱敏还原与非 HTTPS 明文远端强拦截", async () => {
  const raw = "我爸手机13912345678身份证11010119550812345X银行卡6222 0202 1234 5678邮箱foo@bar.com异地就医怎么备案";
  const { masked, mapping, count } = maskPII(raw);
  assert.equal(count, 4);
  assert.ok(!masked.includes("13912345678"));
  assert.ok(!masked.includes("11010119550812345X"));
  assert.ok(!masked.includes("6222 0202 1234 5678"));
  assert.ok(!masked.includes("foo@bar.com"));
  assert.equal(restorePII(masked, mapping), raw);

  // 验证 rewriteWithLLM 发往云端的 payload 已脱敏，且返回结果已还原
  let sentBody = "";
  const piiFetch = async (_url, opts) => {
    sentBody = opts.body;
    return {
      ok: true,
      status: 200,
      async json() {
        return {
          choices: [{ message: { content: "请问手机[手机号1]和身份证[证件号1]如何办异地就医备案？" } }],
          usage: { total_tokens: 150 },
        };
      },
    };
  };
  const piiRes = await rewriteWithLLM({
    config: { ...DEFAULT_CONFIG, apiKey: "sk-test", baseUrl: "https://api.deepseek.com/v1" },
    text: "我爸手机13912345678身份证11010119550812345X异地就医备案",
    fetchImpl: piiFetch,
  });
  assert.ok(!sentBody.includes("13912345678"));
  assert.ok(!sentBody.includes("11010119550812345X"));
  assert.ok(piiRes.content.includes("13912345678"));
  assert.ok(piiRes.content.includes("11010119550812345X"));
  assert.equal(piiRes.meta.piiMaskedCount, 2);

  // 验证非 HTTPS 远端地址强拦截与隐私模式审计
  assert.equal(validateEndpointSecurity("http://remote.example.com/v1", "sk-secret").ok, false);
  assert.equal(validateEndpointSecurity("http://localhost:11434/v1", "").ok, true);
  assert.equal(validateEndpointSecurity("https://api.deepseek.com/v1", "sk-secret").ok, true);

  await assert.rejects(
    () =>
      rewriteWithLLM({
        config: { ...DEFAULT_CONFIG, apiKey: "sk-secret", baseUrl: "http://remote.example.com/v1" },
        text: "测试问题",
        fetchImpl: piiFetch,
      }),
    /安全拦截/
  );

  assert.equal(describePrivacyMode({ ...DEFAULT_CONFIG, llmEnabled: false }).level, "local");
  assert.equal(
    describePrivacyMode({ ...DEFAULT_CONFIG, apiKey: "", baseUrl: "http://localhost:11434/v1" }).level,
    "ollama"
  );
  assert.equal(
    describePrivacyMode({ ...DEFAULT_CONFIG, apiKey: "sk-1", baseUrl: "https://api.deepseek.com/v1" }).level,
    "cloud"
  );
  assert.equal(
    describePrivacyMode({ ...DEFAULT_CONFIG, apiKey: "sk-1", baseUrl: "http://remote.example.com/v1" }).level,
    "warn"
  );
});

test("v3.6 输出后置校验、低温纠偏重试与结构化画像前置门控", async () => {
  // 代答检测
  const bad = "长沙这边看门诊，医保怎么报？带卡去挂号，医生开单后直接刷医保，当场结。";
  assert.equal(isSelfAnswering("门诊医保报销流程是什么", bad), true);
  assert.equal(validateRewrite("门诊医保报销流程是什么", bad).ok, false);

  // 丢主语检测
  const dropped = validateRewrite("我妈血糖高能吃西瓜吗", "血糖高能吃西瓜吗？请先给结论。");
  assert.equal(dropped.ok, false);
  assert.ok(dropped.issues.some((x) => x.startsWith("dropped_subject:")));

  // 结构化画像前置门控：红烧肉必须过滤掉高血糖和长沙
  const profile = "所在城市：长沙\n家里老人有高血糖\n回答尽量简短大白话";
  const cookGate = filterRelevantProfile(profile, "cooking_recipe", "红烧肉怎么做好吃不腻");
  assert.ok(!cookGate.filtered.includes("高血糖"));
  assert.ok(!cookGate.filtered.includes("长沙"));
  assert.ok(cookGate.filtered.includes("回答尽量简短大白话"));

  const procGate = filterRelevantProfile(profile, "process_guide", "异地就医备案在手机上怎么办理");
  assert.ok(procGate.filtered.includes("长沙"));
  assert.ok(!procGate.filtered.includes("高血糖"));

  // 实测回归：“补办”不得误命中健康，“领导，我…”直接代写必须拦截
  const idGate = filterRelevantProfile(profile, "process_guide", "老人身份证丢了补办需要带什么材料");
  assert.ok(idGate.filtered.includes("长沙"));
  assert.ok(!idGate.filtered.includes("高血糖"));
  assert.equal(isSelfAnswering("帮我写一个给领导的病假请假条", "领导，我身体不太舒服，想请个假休息几天，您看行不？"), true);
  assert.equal(isSelfAnswering("给妈妈过六十大寿的祝福语", "妈，您六十岁了，愿您天天开心！"), true);
  assert.equal(isSelfAnswering("帮我写一个给领导的病假请假条", "请帮我写一份给领导的病假请假条，附正式版和微信版。"), false);

  // 验证 rewriteWithLLM 首次代答触发低温重试并注入场景侧重指令
  const calls = [];
  const replies = [
    "长沙这边看门诊医保怎么报？带卡去挂号，医生开单后直接刷医保。",
    "在长沙看门诊，医保报销流程怎么走？请说清能否线上办、材料和步骤。",
  ];
  const retryFetch = async (_url, opts) => {
    calls.push(JSON.parse(opts.body));
    return {
      ok: true,
      status: 200,
      async json() {
        return {
          choices: [{ message: { content: replies.shift() } }],
          usage: { total_tokens: 135 },
        };
      },
    };
  };
  const res = await rewriteWithLLM({
    config: {
      ...DEFAULT_CONFIG,
      apiKey: "sk-test",
      baseUrl: "https://api.deepseek.com/v1",
      profileEnabled: true,
      userProfile: profile,
    },
    text: "门诊医保报销流程是什么",
    sceneId: "process_guide",
    sceneName: "办事流程攻略",
    fetchImpl: retryFetch,
  });
  assert.equal(calls.length, 2);
  assert.equal(res.meta.guardRetried, true);
  assert.equal(res.meta.guardPassed, true);
  assert.ok(calls[0].messages[1].content.includes("建议侧重:"));
  assert.ok(calls[0].messages[1].content.includes("长沙"));
  assert.ok(!calls[0].messages[1].content.includes("高血糖"));
  assert.ok(calls[1].temperature <= 0.2);
  assert.ok(calls[1].messages[1].content.includes("纠偏要求:"));
});

test("DOM 适配器精准探测主聊天输入框并兼容 textarea / contenteditable 读写", () => {
  const adapter = require(path.join(EXTENSION_DIR, "content", "dom_adapter.js"));

  function makeEl({
    tagName = "TEXTAREA",
    value = "",
    textContent = "",
    attrs = {},
    rect = { left: 200, top: 600, width: 640, height: 80, right: 840, bottom: 680 },
    isContentEditable = false,
  }) {
    const events = [];
    return {
      nodeType: 1,
      tagName,
      value,
      textContent,
      isContentEditable,
      disabled: false,
      readOnly: false,
      parentElement: null,
      id: attrs.id || "",
      _events: events,
      getAttribute(name) {
        return Object.prototype.hasOwnProperty.call(attrs, name) ? attrs[name] : null;
      },
      getBoundingClientRect() {
        return rect;
      },
      focus() {},
      dispatchEvent(evt) {
        events.push(evt.type);
        return true;
      },
      setSelectionRange() {},
    };
  }

  const searchBox = makeEl({
    tagName: "TEXTAREA",
    attrs: { placeholder: "搜索历史对话" },
    rect: { left: 20, top: 20, width: 220, height: 36, right: 240, bottom: 56 },
  });
  const chatBox = makeEl({
    tagName: "TEXTAREA",
    value: "我妈血糖高能吃西瓜吗",
    attrs: { placeholder: "发消息给豆包，输入问题..." },
    rect: { left: 300, top: 620, width: 680, height: 86, right: 980, bottom: 706 },
  });

  const mockWin = {
    innerWidth: 1280,
    innerHeight: 800,
    getComputedStyle: () => ({ display: "block", visibility: "visible", opacity: "1" }),
    Event: class MockEvent {
      constructor(type) {
        this.type = type;
      }
    },
  };

  const mockDoc = {
    activeElement: null,
    querySelectorAll: () => [searchBox, chatBox],
  };

  const picked = adapter.findPrimaryChatInput(mockDoc, mockWin);
  assert.equal(picked, chatBox, "应跳过顶部搜索框，选中底部主聊天框");

  assert.equal(adapter.readInputText(chatBox), "我妈血糖高能吃西瓜吗");
  const okTextarea = adapter.writeInputText(chatBox, "改写后的提问内容", mockDoc, mockWin);
  assert.equal(okTextarea, true);
  assert.equal(chatBox.value, "改写后的提问内容");
  assert.ok(chatBox._events.includes("input"));
  assert.ok(chatBox._events.includes("change"));

  // contenteditable 写回与零宽字符清理测试
  const richBox = makeEl({
    tagName: "DIV",
    textContent: "\u200B亲戚借钱怎么回",
    isContentEditable: true,
    attrs: { contenteditable: "true", role: "textbox" },
  });
  assert.equal(adapter.readInputText(richBox), "亲戚借钱怎么回");
  const okRich = adapter.writeInputText(richBox, "亲戚找我借钱怎么委婉拒绝？", mockDoc, mockWin);
  assert.equal(okRich, true);
  assert.equal(richBox.textContent, "亲戚找我借钱怎么委婉拒绝？");
  assert.ok(richBox._events.includes("input"));

  // 多轮对话上下文提取测试：排除导航栏与输入框自身，抓取最近对话气泡
  const navNode = {
    innerText: "历史对话列表",
    closest: (sel) => (sel.includes("nav") ? {} : null),
    contains: () => false,
  };
  const msg1 = {
    innerText: "护眼台灯怎么选性价比高",
    closest: () => null,
    contains: () => false,
  };
  const msg2 = {
    innerText: "推荐关注显色指数 Ra>95 和国AA级照度，主流价位在 200~400 元。",
    closest: () => null,
    contains: () => false,
  };
  const ctxDoc = {
    querySelectorAll: () => [navNode, msg1, msg2, chatBox],
  };
  const extracted = adapter.extractRecentContext(ctxDoc, chatBox, 120);
  assert.ok(extracted.includes("护眼台灯"));
  assert.ok(extracted.includes("显色指数"));
  assert.ok(!extracted.includes("历史对话列表"));
});
