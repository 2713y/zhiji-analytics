import { mkdir, writeFile } from "node:fs/promises"
import path from "node:path"

const baseUrl = process.argv[2] ?? "http://127.0.0.1:8000"
const outputDir = process.argv[3] ?? ".runtime/p12/evidence/pages"
const debuggerUrl = process.argv[4] ?? "http://127.0.0.1:9222"
await mkdir(outputDir, { recursive: true })

const target = await fetch(`${debuggerUrl}/json/new?about:blank`, { method: "PUT" }).then((response) => {
  if (!response.ok) throw new Error(`创建 Edge 标签页失败：${response.status}`)
  return response.json()
})
const socket = new WebSocket(target.webSocketDebuggerUrl)
await new Promise((resolve, reject) => {
  socket.addEventListener("open", resolve, { once: true })
  socket.addEventListener("error", reject, { once: true })
})

let sequence = 0
const pending = new Map()
const listeners = new Map()
socket.addEventListener("message", (event) => {
  const message = JSON.parse(event.data)
  if (message.id) {
    const request = pending.get(message.id)
    if (!request) return
    pending.delete(message.id)
    if (message.error) request.reject(new Error(JSON.stringify(message.error)))
    else request.resolve(message.result)
    return
  }
  for (const callback of listeners.get(message.method) ?? []) callback(message.params)
})

function send(method, params = {}) {
  const id = ++sequence
  return new Promise((resolve, reject) => {
    pending.set(id, { resolve, reject })
    socket.send(JSON.stringify({ id, method, params }))
  })
}

function on(method, callback) {
  const callbacks = listeners.get(method) ?? []
  callbacks.push(callback)
  listeners.set(method, callbacks)
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

async function evaluate(expression) {
  const result = await send("Runtime.evaluate", {
    expression,
    returnByValue: true,
    awaitPromise: true,
  })
  if (result.exceptionDetails) throw new Error(JSON.stringify(result.exceptionDetails))
  return result.result.value
}

await send("Page.enable")
await send("Runtime.enable")
await send("Network.enable")
await send("Log.enable")
await send("Emulation.setDeviceMetricsOverride", {
  width: 1440,
  height: 1000,
  deviceScaleFactor: 1,
  mobile: false,
})

const routes = [
  { path: "/", name: "dashboard", expected: "综合驾驶舱", waitMs: 5000 },
  { path: "/orders", name: "orders", expected: "订单中心", waitMs: 3500 },
  { path: "/garments", name: "garments", expected: "服装档案", waitMs: 3500 },
  { path: "/insights", name: "insights", expected: "智能分析", waitMs: 10000 },
  { path: "/assistant", name: "assistant", expected: "中文分析助手", waitMs: 3500 },
  { path: "/scan", name: "scan", expected: "扫码", waitMs: 3500 },
]
const report = {
  base_url: baseUrl,
  executed_at: new Date().toISOString(),
  browser: "Microsoft Edge headless",
  production_pages: [],
}

for (const route of routes) {
  const responses = []
  const errors = []
  const failedRequests = []
  const responseListener = (params) => {
    if (params.response.url.startsWith(baseUrl)) {
      responses.push({
        url: params.response.url,
        status: params.response.status,
        type: params.type,
      })
    }
  }
  const exceptionListener = (params) => errors.push(params.exceptionDetails)
  const logListener = (params) => {
    if (params.entry.level === "error") errors.push(params.entry)
  }
  const failedListener = (params) => {
    if (params.type !== "EventSource") failedRequests.push(params)
  }
  on("Network.responseReceived", responseListener)
  on("Runtime.exceptionThrown", exceptionListener)
  on("Log.entryAdded", logListener)
  on("Network.loadingFailed", failedListener)

  await send("Page.navigate", { url: `${baseUrl}${route.path}` })
  await sleep(route.waitMs)
  const dom = await evaluate(`(() => ({
    title: document.title,
    text: document.body.innerText,
    mockMode: document.body.innerText.includes('Mock 开发模式'),
    metricCards: document.querySelectorAll('.metric-card').length,
    terrainPolygons: document.querySelectorAll('svg polygon').length,
    canvases: document.querySelectorAll('canvas').length,
    tables: document.querySelectorAll('.el-table').length,
    hasExpectedContent: document.body.innerText.includes(${JSON.stringify(route.expected)})
  }))()`)
  const screenshot = await send("Page.captureScreenshot", {
    format: "png",
    captureBeyondViewport: true,
  })
  await writeFile(path.join(outputDir, `${route.name}.png`), Buffer.from(screenshot.data, "base64"))
  const pageResult = {
    route: route.path,
    expected_text: route.expected,
    title: dom.title,
    has_expected_content: dom.hasExpectedContent,
    mock_mode: dom.mockMode,
    metric_cards: dom.metricCards,
    terrain_polygons: dom.terrainPolygons,
    canvases: dom.canvases,
    tables: dom.tables,
    text_excerpt: dom.text.slice(0, 1200),
    responses,
    errors,
    failed_requests: failedRequests,
  }
  report.production_pages.push(pageResult)
  listeners.set("Network.responseReceived", (listeners.get("Network.responseReceived") ?? []).filter((item) => item !== responseListener))
  listeners.set("Runtime.exceptionThrown", (listeners.get("Runtime.exceptionThrown") ?? []).filter((item) => item !== exceptionListener))
  listeners.set("Log.entryAdded", (listeners.get("Log.entryAdded") ?? []).filter((item) => item !== logListener))
  listeners.set("Network.loadingFailed", (listeners.get("Network.loadingFailed") ?? []).filter((item) => item !== failedListener))
}

report.passed = report.production_pages.every((page) =>
  page.has_expected_content &&
  !page.mock_mode &&
  page.errors.length === 0 &&
  page.failed_requests.length === 0 &&
  page.responses.some((response) => response.type === "Document" && response.status === 200) &&
  page.responses.filter((response) => response.url.includes("/api/")).every((response) => response.status >= 200 && response.status < 300)
)
await writeFile(path.join(outputDir, "production-pages.json"), JSON.stringify(report, null, 2))
console.log(JSON.stringify(report, null, 2))
await send("Page.close")
socket.close()
if (!report.passed) process.exitCode = 1
