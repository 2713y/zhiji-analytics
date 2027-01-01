#!/usr/bin/env node
// 无头浏览器冒烟：真实 Chromium 打开每个页面，采集控制台错误、异常、失败网络与截图。
// 依赖为零（Node >= 22 自带 WebSocket / fetch），通过 CDP 直连 Chrome。
//
// 用法：
//   docker compose up -d            # 或本地 uvicorn 起在 8100
//   node scripts/smoke_browser.mjs --base http://127.0.0.1:8100 --out docs/screenshots
//
// 退出码：0 = 无 error；1 = 至少一个页面出现控制台错误/异常/失败请求。

import { spawn } from "node:child_process";
import { mkdir, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";

const argv = process.argv.slice(2);
const opt = (name, fallback) => {
  const i = argv.indexOf(`--${name}`);
  return i >= 0 && argv[i + 1] ? argv[i + 1] : fallback;
};

const CHROME =
  process.env.CHROME_PATH ??
  (process.platform === "win32"
    ? "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe"
    : "google-chrome");
const BASE = opt("base", "http://127.0.0.1:8100").replace(/\/$/, "");
const OUT_DIR = opt("out", "docs/screenshots");
const PORT = Number(opt("port", "9333"));
const SETTLE_MS = Number(opt("settle", "3800"));
const VIEWPORT = opt("viewport", "1440,900");

const ROUTES = [
  ["dashboard", "/", "contains('订单量') && contains('租赁收入')"],
  ["orders", "/orders", "rows > 0"],
  ["garments", "/garments", "rows > 0"],
  ["insights", "/insights", "contains('Holt-Winters')"],
  ["assistant", "/assistant", "inputs > 0"],
  ["scan", "/scan", "contains('选择业务操作')"],
];

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function http(path, init) {
  const res = await fetch(`http://127.0.0.1:${PORT}${path}`, init);
  if (!res.ok) throw new Error(`${path} -> HTTP ${res.status}`);
  return path.startsWith("/json/version") ? res.json() : res.json();
}

async function waitForDevtools(timeoutMs = 15_000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      return await http("/json/version");
    } catch {
      await sleep(250);
    }
  }
  throw new Error("Chrome DevTools endpoint did not come up");
}

function connect(wsUrl) {
  const ws = new WebSocket(wsUrl);
  let nextId = 1;
  const pending = new Map();
  const listeners = [];
  ws.addEventListener("message", (event) => {
    const msg = JSON.parse(event.data);
    if (msg.id && pending.has(msg.id)) {
      const { resolve, reject } = pending.get(msg.id);
      pending.delete(msg.id);
      msg.error ? reject(new Error(msg.error.message)) : resolve(msg.result);
      return;
    }
    for (const listener of listeners) listener(msg);
  });
  const ready = new Promise((resolve, reject) => {
    ws.addEventListener("open", resolve, { once: true });
    ws.addEventListener("error", () => reject(new Error("WebSocket error")), { once: true });
  });
  const send = (method, params = {}) =>
    new Promise((resolve, reject) => {
      const id = nextId++;
      pending.set(id, { resolve, reject });
      ws.send(JSON.stringify({ id, method, params }));
    });
  return { ready, send, on: (fn) => listeners.push(fn), close: () => ws.close() };
}

/** 轮询直到页面断言通过（SPA 首屏是异步渲染，不能只看固定延时） */
async function waitForPass(cdp, assertion, timeoutMs = 12_000) {
  const deadline = Date.now() + timeoutMs;
  let last;
  while (Date.now() < deadline) {
    last = await cdp.send("Runtime.evaluate", {
      returnByValue: true,
      awaitPromise: true,
      expression: `(() => {
        const text = document.body.innerText;
        const contains = (s) => text.includes(s);
        const rows = document.querySelectorAll('.el-table__row').length;
        const inputs = document.querySelectorAll('input, textarea').length;
        const canvases = document.querySelectorAll('canvas').length;
        return JSON.stringify({
          url: location.href,
          title: document.title,
          route: (document.querySelector('#app')?.__vue_app__?.config.globalProperties.$route ?? {}).fullPath ?? null,
          textLen: text.trim().length,
          rows,
          inputs,
          canvases,
          pass: (${assertion}),
        });
      })()`,
    });
    if (last.exceptionDetails) {
      throw new Error(`页面断言执行失败: ${last.exceptionDetails.exception?.description ?? last.exceptionDetails.text}`);
    }
    const info = JSON.parse(last.result.value);
    if (info.pass) return info;
    await sleep(400);
  }
  return JSON.parse(last.result.value);
}

async function auditRoute(name, path, assertion) {
  // 新版 Chrome 的 /json/new 会忽略 url 参数，统一先开空白页再用 Page.navigate 跳转
  const target = await http("/json/new", { method: "PUT" });
  const cdp = connect(target.webSocketDebuggerUrl);
  const errors = [];
  const warnings = [];
  const failedRequests = [];

  cdp.on((msg) => {
    if (msg.method === "Runtime.exceptionThrown") {
      const d = msg.params.exceptionDetails;
      errors.push(`exception: ${d.exception?.description ?? d.text}`);
    }
    if (msg.method === "Runtime.consoleAPICalled") {
      const text = msg.params.args
        .map((a) => a.value ?? a.description ?? a.unserializableValue ?? "")
        .join(" ");
      if (msg.params.type === "error") errors.push(`console.error: ${text}`);
      if (msg.params.type === "warning") warnings.push(`console.warn: ${text}`);
    }
    if (msg.method === "Log.entryAdded" && msg.params.entry.level === "error") {
      errors.push(`log: ${msg.params.entry.text}`);
    }
    if (msg.method === "Network.loadingFailed") {
      const { errorText, type } = msg.params;
      if (type !== "Other" && !/ERR_ABORTED/.test(errorText)) failedRequests.push(`${type}: ${errorText}`);
    }
    if (msg.method === "Network.responseReceived") {
      const r = msg.params.response;
      if (r.status >= 400) failedRequests.push(`${r.status} ${r.url.replace(BASE, "")}`);
    }
  });

  try {
    await cdp.ready;
    await Promise.all([
      cdp.send("Runtime.enable"),
      cdp.send("Log.enable"),
      cdp.send("Network.enable"),
      cdp.send("Page.enable"),
      cdp.send("Emulation.setDeviceMetricsOverride", {
        width: Number(VIEWPORT.split(",")[0]),
        height: Number(VIEWPORT.split(",")[1]),
        deviceScaleFactor: 1,
        mobile: false,
      }),
    ]);
    const loaded = new Promise((resolve) => {
      const unsubscribe = (msg) => {
        if (msg.method === "Page.loadEventFired") resolve();
      };
      cdp.on(unsubscribe);
      setTimeout(resolve, 8000);
    });
    await cdp.send("Page.navigate", { url: BASE + path });
    await loaded;
    await sleep(600);
    const info = await waitForPass(cdp, assertion);
    await sleep(SETTLE_MS);

    const shot = await cdp.send("Page.captureScreenshot", { format: "png", captureBeyondViewport: false });
    await mkdir(OUT_DIR, { recursive: true });
    const file = join(OUT_DIR, `${name}.png`);
    await writeFile(file, Buffer.from(shot.data, "base64"));

    return { name, path, ...info, screenshot: file, errors, warnings, failedRequests };
  } finally {
    cdp.close();
    await fetch(`http://127.0.0.1:${PORT}/json/close/${target.id}`).catch(() => {});
  }
}

const profileDir = join(tmpdir(), `zhiji-smoke-${Date.now()}`);
const chrome = spawn(
  CHROME,
  [
    "--headless=new",
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-gpu",
    "--hide-scrollbars",
    "--disable-extensions",
    "--disable-component-extensions-with-background-pages",
    "--disable-background-networking",
    "--disable-features=Translate,MediaRouter",
    "--mute-audio",
    `--remote-debugging-port=${PORT}`,
    `--user-data-dir=${profileDir}`,
    "about:blank",
  ],
  { stdio: "ignore" },
);

let exitCode = 0;
try {
  await waitForDevtools();
  const results = [];
  for (const [name, path, assertion] of ROUTES) {
    results.push(await auditRoute(name, path, assertion));
  }

  const problems = results.flatMap((r) => [
    ...r.errors.map((message) => ({ page: r.name, kind: "console", message })),
    ...r.failedRequests.map((message) => ({ page: r.name, kind: "network", message })),
    ...(r.pass ? [] : [{ page: r.name, kind: "assert", message: "页面内容断言未通过" }]),
  ]);

  for (const r of results) {
    const flag = r.pass && r.errors.length === 0 && r.failedRequests.length === 0 ? "ok  " : "FAIL";
    console.log(
      `${flag} ${r.name.padEnd(9)} ${String(r.textLen).padStart(5)} chars  ` +
        `rows=${r.rows} canvas=${r.canvases}  errors=${r.errors.length} net=${r.failedRequests.length}  ${r.screenshot}`,
    );
  }
  console.log(
    `\n控制台错误 ${results.reduce((n, r) => n + r.errors.length, 0)} 条，` +
      `失败请求 ${results.reduce((n, r) => n + r.failedRequests.length, 0)} 条，` +
      `告警 ${results.reduce((n, r) => n + r.warnings.length, 0)} 条`,
  );
  if (problems.length > 0) {
    exitCode = 1;
    for (const p of problems) console.log(`  [${p.page}/${p.kind}] ${p.message}`);
  }
} finally {
  chrome.kill("SIGKILL");
  await rm(profileDir, { recursive: true, force: true }).catch(() => {});
}

process.exit(exitCode);
