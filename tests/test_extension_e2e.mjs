/**
 * 真实浏览器（Chromium / Edge CDP）端到端测试（v3.7）
 *
 * 零外部 npm 依赖：基于 Node.js 22+ 原生 WebSocket + 本机 Chrome/Edge headless=new。
 * 直接在真实浏览器排版引擎中注入 extension/content/{site_profiles,dom_adapter,content}.js，验证：
 * 1. Shadow DOM 悬浮胶囊精准挂载在主聊天框上方（避开顶部搜索栏）
 * 2. 点击「✨ 一键优化」弹出真实预览气泡（原句/改写对照）
 * 3. 按 Enter / 确认替换写入受控 <textarea> 并派发 input/change 事件，同步展开「↩ 撤回」
 * 4. 点击「↩ 撤回」无损还原原始短句
 * 5. contenteditable="true" 富文本编辑器直读直写
 * 6. AI 流式吐字 100 次高频 DOM 变动下，浮标零多余重定位（验证防 Forced Reflow 优化）
 */

import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import fs from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const PROJECT_ROOT = path.resolve(__dirname, "..");
const EXT_CONTENT_DIR = path.join(PROJECT_ROOT, "extension", "content");

function findBrowserExecutable() {
  const candidates = [
    "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
    "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe",
    "C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe",
    "/usr/bin/google-chrome",
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
  ];
  for (const p of candidates) {
    if (fs.existsSync(p)) return p;
  }
  return null;
}

const TEST_HTML = `<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <title>Doubao Mock Chat Page</title>
  <style>
    body { margin: 0; font-family: sans-serif; height: 100vh; display: flex; flex-direction: column; }
    header { padding: 12px; background: #f1f5f9; }
    #search-box { width: 220px; height: 32px; }
    #stream-box { flex: 1; padding: 16px; overflow-y: auto; }
    .chat-footer { padding: 24px 120px 32px; background: #fff; border-top: 1px solid #e2e8f0; }
    #chat-input { width: 100%; height: 84px; box-sizing: border-box; font-size: 14px; }
    #rich-editor { width: 100%; min-height: 60px; border: 1px solid #cbd5e1; padding: 8px; display: none; }
  </style>
</head>
<body>
  <header>
    <textarea id="search-box" placeholder="搜索历史对话"></textarea>
  </header>
  <main id="stream-box">
    <div data-message-author-role="user">上一轮问题：护眼台灯怎么选性价比高</div>
    <div data-message-author-role="assistant" id="ai-stream">推荐关注显色指数 Ra&gt;95 和国AA级照度。</div>
  </main>
  <footer class="chat-footer">
    <textarea id="chat-input" placeholder="发消息给豆包，输入任何问题..."></textarea>
    <div id="rich-editor" contenteditable="true" role="textbox"></div>
  </footer>
  <script>
    window.__inputEvents = [];
    window.__changeEvents = [];
    document.getElementById("chat-input").addEventListener("input", () => window.__inputEvents.push(Date.now()));
    document.getElementById("chat-input").addEventListener("change", () => window.__changeEvents.push(Date.now()));
  </script>
</body>
</html>`;

const CHROME_SHIM_JS = `
  window.__dpeMessages = [];
  window.__dpeStorage = {
    dpe_config_v1: {
      enabled: true,
      onlyDoubao: false,
      enableHotkeys: true,
      showFloatingButton: true,
      contextAwareEnabled: true,
      previewBeforeApply: true,
      style: "plain",
    },
    dpe_site_offsets_v1: {},
  };
  window.chrome = {
    runtime: {
      lastError: null,
      sendMessage(msg, cb) {
        window.__dpeMessages.push(msg);
        setTimeout(() => {
          if (msg.type === "GET_SETTINGS") {
            cb({ ok: true, config: window.__dpeStorage.dpe_config_v1 });
          } else if (msg.type === "ENHANCE_TEXT") {
            cb({
              ok: true,
              enhanced: "请问" + msg.payload.text + "？请先给明确结论，再用大白话分点说明。",
              source: "llm",
              sceneName: "饮食忌口",
              usedContext: Boolean(msg.payload.recentContext),
              piiMaskedCount: 0,
              latencyMs: 120,
            });
          } else {
            cb({ ok: true });
          }
        }, 10);
      },
    },
    storage: {
      local: {
        async get(key) {
          return key ? { [key]: window.__dpeStorage[key] } : { ...window.__dpeStorage };
        },
        async set(obj) {
          Object.assign(window.__dpeStorage, obj);
        },
        async remove(key) {
          delete window.__dpeStorage[key];
        },
      },
      onChanged: {
        addListener() {},
      },
    },
  };
`;

class CDPClient {
  constructor(wsUrl) {
    this.ws = new WebSocket(wsUrl);
    this.nextId = 1;
    this.pending = new Map();
    this.ws.addEventListener("message", (event) => {
      const msg = JSON.parse(String(event.data));
      if (msg.id && this.pending.has(msg.id)) {
        const { resolve, reject } = this.pending.get(msg.id);
        this.pending.delete(msg.id);
        if (msg.error) reject(new Error(msg.error.message));
        else resolve(msg.result);
      }
    });
  }

  async waitOpen() {
    if (this.ws.readyState === WebSocket.OPEN) return;
    await new Promise((resolve, reject) => {
      this.ws.addEventListener("open", resolve, { once: true });
      this.ws.addEventListener("error", reject, { once: true });
    });
  }

  send(method, params = {}) {
    const id = this.nextId++;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.ws.send(JSON.stringify({ id, method, params }));
    });
  }

  async eval(expression) {
    const res = await this.send("Runtime.evaluate", {
      expression,
      awaitPromise: true,
      returnByValue: true,
    });
    if (res.exceptionDetails) {
      const detail =
        (res.exceptionDetails.exception && res.exceptionDetails.exception.description) ||
        res.exceptionDetails.text;
      throw new Error(`页面脚本异常: ${detail}`);
    }
    return res.result ? res.result.value : undefined;
  }

  close() {
    try {
      this.ws.close();
    } catch {
      // ignore
    }
  }
}

async function waitForDevToolsPort(proc, timeoutMs = 10000) {
  return await new Promise((resolve, reject) => {
    let stderrBuf = "";
    const timer = setTimeout(() => reject(new Error(`等待浏览器调试端口超时: ${stderrBuf}`)), timeoutMs);
    const onData = (chunk) => {
      stderrBuf += String(chunk);
      const match = stderrBuf.match(/DevTools listening on (ws:\/\/[^\s]+)/);
      if (match) {
        clearTimeout(timer);
        resolve(match[1]);
      }
    };
    proc.stderr.on("data", onData);
    proc.on("exit", (code) => {
      clearTimeout(timer);
      reject(new Error(`浏览器提前退出 code=${code}: ${stderrBuf}`));
    });
  });
}

async function sleep(ms) {
  await new Promise((r) => setTimeout(r, ms));
}

async function waitForCondition(client, expression, label, timeoutMs = 8000) {
  const deadline = Date.now() + timeoutMs;
  let lastVal = null;
  while (Date.now() < deadline) {
    lastVal = await client.eval(expression);
    if (lastVal) return lastVal;
    await sleep(50);
  }
  throw new Error(`等待条件超时 (${label}): last=${JSON.stringify(lastVal)}`);
}

test("真实浏览器 (Chrome/Edge) Shadow DOM 悬浮按钮、预览气泡、撤回与流式零重排 E2E", async (t) => {
  const browserPath = findBrowserExecutable();
  if (!browserPath) {
    t.skip("当前环境未找到 Chrome / Edge 可执行文件");
    return;
  }

  const server = http.createServer((_req, res) => {
    res.writeHead(200, { "Content-Type": "text/html; charset=utf-8" });
    res.end(TEST_HTML);
  });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const { port } = server.address();
  const pageUrl = `http://127.0.0.1:${port}/`;

  const userDataDir = fs.mkdtempSync(path.join(os.tmpdir(), "dpe-cdp-e2e-"));
  const proc = spawn(
    browserPath,
    [
      "--headless=new",
      "--no-sandbox",
      "--disable-gpu",
      "--disable-dev-shm-usage",
      "--window-size=1280,800",
      "--remote-debugging-port=0",
      `--user-data-dir=${userDataDir}`,
      pageUrl,
    ],
    { stdio: ["ignore", "pipe", "pipe"] }
  );

  let client = null;
  try {
    const browserWsUrl = await waitForDevToolsPort(proc);
    const portMatch = browserWsUrl.match(/:(\d+)\//);
    const debugPort = portMatch[1];

    // 等待目标页面出现在 /json/list
    let pageTarget = null;
    for (let i = 0; i < 30; i += 1) {
      const resp = await fetch(`http://127.0.0.1:${debugPort}/json/list`);
      const targets = await resp.json();
      pageTarget = targets.find((item) => item.type === "page" && item.url.startsWith(pageUrl));
      if (pageTarget) break;
      await sleep(100);
    }
    assert.ok(pageTarget, "未能连接到测试页面 Target");

    client = new CDPClient(pageTarget.webSocketDebuggerUrl);
    await client.waitOpen();
    await client.send("Runtime.enable");
    await client.send("Page.enable");

    // 等待测试页面真正加载解析完成（避免慢速 CI 上 /json/list 提前命中导致 #chat-input 尚未挂载）
    await waitForCondition(
      client,
      `document.readyState === "complete" && Boolean(document.getElementById("chat-input")) && Boolean(document.getElementById("ai-stream"))`,
      "测试页面 DOM 加载完成"
    );

    // 注入 chrome shim + 真实的 site_profiles.js / dom_adapter.js / content.js
    const siteProfilesJs = fs.readFileSync(path.join(EXT_CONTENT_DIR, "site_profiles.js"), "utf-8");
    const domAdapterJs = fs.readFileSync(path.join(EXT_CONTENT_DIR, "dom_adapter.js"), "utf-8");
    const contentJs = fs.readFileSync(path.join(EXT_CONTENT_DIR, "content.js"), "utf-8");

    await client.eval(CHROME_SHIM_JS);
    await client.eval(siteProfilesJs);
    await client.eval(domAdapterJs);
    await client.eval(contentJs);

    // 等待 Shadow DOM 浮标完成挂载并显形
    await waitForCondition(
      client,
      `(() => {
        const host = document.getElementById("dpe-shadow-host");
        const bar = host && host.shadowRoot && host.shadowRoot.querySelector(".dpe-bar");
        return Boolean(bar && bar.classList.contains("visible"));
      })()`,
      "Shadow DOM 浮标挂载并可见"
    );

    // 1. 验证 Shadow DOM 浮标挂载且位于底部主输入框上方（非顶部搜索栏）
    const mountCheck = await client.eval(`(() => {
      const host = document.getElementById("dpe-shadow-host");
      const bar = host && host.shadowRoot && host.shadowRoot.querySelector(".dpe-bar");
      const chatRect = document.getElementById("chat-input").getBoundingClientRect();
      const barRect = bar && bar.getBoundingClientRect();
      return {
        hasHost: Boolean(host),
        hasShadow: Boolean(host && host.shadowRoot),
        barVisible: Boolean(bar && bar.classList.contains("visible")),
        barBottom: barRect ? barRect.bottom : -1,
        chatTop: chatRect.top,
        barRight: barRect ? barRect.right : -1,
        chatRight: chatRect.right,
      };
    })()`);
    assert.equal(mountCheck.hasHost, true);
    assert.equal(mountCheck.hasShadow, true);
    assert.equal(mountCheck.barVisible, true);
    assert.ok(mountCheck.barBottom <= mountCheck.chatTop + 2, "浮标应位于主聊天框上方，而非顶部搜索栏");
    assert.ok(Math.abs(mountCheck.barRight - mountCheck.chatRight) < 40, "浮标应贴合主聊天框右侧");

    // 2. 在主聊天框输入大白话并点击「✨ 一键优化」，验证真实预览气泡弹出
    await client.eval(`(() => {
      const inp = document.getElementById("chat-input");
      inp.focus();
      inp.value = "我妈血糖高能吃西瓜吗";
      const btn = document.getElementById("dpe-shadow-host").shadowRoot.querySelector(".dpe-btn");
      btn.click();
    })()`);
    await waitForCondition(
      client,
      `(() => {
        const host = document.getElementById("dpe-shadow-host");
        const pv = host && host.shadowRoot && host.shadowRoot.querySelector(".dpe-preview");
        return Boolean(pv && pv.classList.contains("visible"));
      })()`,
      "预览气泡弹出"
    );

    const previewCheck = await client.eval(`(() => {
      const sr = document.getElementById("dpe-shadow-host").shadowRoot;
      const pv = sr.querySelector(".dpe-preview");
      const toast = sr.querySelector(".dpe-toast");
      return {
        visible: pv.classList.contains("visible"),
        orig: sr.querySelector(".dpe-preview-orig").textContent,
        body: sr.querySelector(".dpe-preview-body").textContent,
        toastText: toast ? toast.textContent : "",
        messages: window.__dpeMessages,
      };
    })()`);
    assert.equal(previewCheck.visible, true, JSON.stringify(previewCheck));
    assert.ok(previewCheck.orig.includes("我妈血糖高能吃西瓜吗"));
    assert.ok(previewCheck.body.includes("请问我妈血糖高能吃西瓜吗"));

    // 3. 点击「✓ 确认替换」，验证写入 <textarea>、派发 input/change 且展开「↩ 撤回」
    const applyCheck = await client.eval(`(async () => {
      const sr = document.getElementById("dpe-shadow-host").shadowRoot;
      sr.querySelector(".dpe-pbtn-primary").click();
      await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
      return {
        value: document.getElementById("chat-input").value,
        inputCount: window.__inputEvents.length,
        changeCount: window.__changeEvents.length,
        undoVisible: sr.querySelector(".dpe-btn-undo").classList.contains("visible"),
        previewClosed: !sr.querySelector(".dpe-preview").classList.contains("visible"),
      };
    })()`);
    assert.ok(applyCheck.value.includes("请问我妈血糖高能吃西瓜吗"));
    assert.ok(applyCheck.inputCount >= 1);
    assert.ok(applyCheck.changeCount >= 1);
    assert.equal(applyCheck.undoVisible, true);
    assert.equal(applyCheck.previewClosed, true);

    // 4. 点击「↩ 撤回」，验证无损还原原句
    const undoCheck = await client.eval(`(async () => {
      const sr = document.getElementById("dpe-shadow-host").shadowRoot;
      sr.querySelector(".dpe-btn-undo").click();
      await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
      return {
        value: document.getElementById("chat-input").value,
        undoHidden: !sr.querySelector(".dpe-btn-undo").classList.contains("visible"),
      };
    })()`);
    assert.equal(undoCheck.value, "我妈血糖高能吃西瓜吗");
    assert.equal(undoCheck.undoHidden, true);

    // 5. 流式吐字 100 次 DOM 变动，验证零多余重定位（不反复改写 bar.style.top/left）
    const perfCheck = await client.eval(`(async () => {
      const bar = document.getElementById("dpe-shadow-host").shadowRoot.querySelector(".dpe-bar");
      let styleWrites = 0;
      const mo = new MutationObserver(() => { styleWrites += 1; });
      mo.observe(bar, { attributes: true, attributeFilter: ["style"] });
      const stream = document.getElementById("ai-stream");
      for (let i = 0; i < 100; i += 1) {
        const span = document.createElement("span");
        span.textContent = "流式词" + i + " ";
        stream.appendChild(span);
      }
      await new Promise((r) => setTimeout(r, 380));
      mo.disconnect();
      return { styleWrites };
    })()`);
    assert.equal(perfCheck.styleWrites, 0, "流式吐字期间不应触发浮标 style 重写");

    // 6. 验证 contenteditable 富文本编辑框读写
    const richCheck = await client.eval(`(() => {
      const rich = document.getElementById("rich-editor");
      rich.style.display = "block";
      rich.textContent = "亲戚借钱怎么回";
      const ok = window.DoubaoDomAdapter.writeInputText(rich, "请问亲戚借钱怎么委婉拒绝？", document, window);
      return { ok, text: window.DoubaoDomAdapter.readInputText(rich) };
    })()`);
    assert.equal(richCheck.ok, true);
    assert.equal(richCheck.text, "请问亲戚借钱怎么委婉拒绝？");
  } finally {
    if (client) client.close();
    proc.kill();
    server.close();
    try {
      fs.rmSync(userDataDir, { recursive: true, force: true });
    } catch {
      // ignore temp cleanup lock on Windows
    }
  }
});
