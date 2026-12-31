import { mkdir, writeFile } from "node:fs/promises"
import path from "node:path"

const baseUrl = process.argv[2] ?? "http://127.0.0.1:8000"
const outputDir = process.argv[3] ?? ".runtime/p12/evidence/e2e"
const debuggerUrl = process.argv[4] ?? "http://127.0.0.1:9222"
await mkdir(outputDir, { recursive: true })
const report = {
  executed_at: new Date().toISOString(),
  base_url: baseUrl,
  redmi_real_device_executed: false,
  qr_payload_from_real_label_api: true,
  steps: [],
  api_calls: [],
  errors: [],
}

async function api(name, method, url, body, expected = 200) {
  const started = performance.now()
  const response = await fetch(`${baseUrl}${url}`, {
    method,
    headers: body === undefined ? undefined : { "content-type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  const contentType = response.headers.get("content-type") ?? ""
  const data = contentType.includes("json") ? await response.json() : await response.arrayBuffer()
  const record = {
    name,
    method,
    url,
    status: response.status,
    elapsed_ms: Math.round((performance.now() - started) * 1000) / 1000,
    response: data instanceof ArrayBuffer ? { bytes: data.byteLength } : data,
  }
  report.api_calls.push(record)
  if (response.status !== expected) throw new Error(`${name} 返回 ${response.status}: ${JSON.stringify(data)}`)
  return data
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

async function waitFor(callback, description, timeoutMs = 45000) {
  const deadline = Date.now() + timeoutMs
  let lastError
  while (Date.now() < deadline) {
    try {
      const value = await callback()
      if (value) return value
    } catch (error) {
      lastError = error
    }
    await sleep(400)
  }
  throw new Error(`等待超时：${description}${lastError ? `；${lastError}` : ""}`)
}

const target = await fetch(`${debuggerUrl}/json/new?about:blank`, { method: "PUT" }).then((response) => response.json())
const socket = new WebSocket(target.webSocketDebuggerUrl)
await new Promise((resolve, reject) => {
  socket.addEventListener("open", resolve, { once: true })
  socket.addEventListener("error", reject, { once: true })
})
let sequence = 0
const pending = new Map()
socket.addEventListener("message", (event) => {
  const message = JSON.parse(event.data)
  if (!message.id) {
    if (message.method === "Runtime.exceptionThrown") report.errors.push(message.params.exceptionDetails)
    if (message.method === "Log.entryAdded" && message.params.entry.level === "error") report.errors.push(message.params.entry)
    return
  }
  const request = pending.get(message.id)
  if (!request) return
  pending.delete(message.id)
  if (message.error) request.reject(new Error(JSON.stringify(message.error)))
  else request.resolve(message.result)
})

function send(method, params = {}) {
  const id = ++sequence
  return new Promise((resolve, reject) => {
    pending.set(id, { resolve, reject })
    socket.send(JSON.stringify({ id, method, params }))
  })
}

async function evaluate(expression) {
  const result = await send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true })
  if (result.exceptionDetails) throw new Error(JSON.stringify(result.exceptionDetails))
  return result.result.value
}

async function screenshot(name) {
  const result = await send("Page.captureScreenshot", { format: "png", captureBeyondViewport: true })
  await writeFile(path.join(outputDir, `${name}.png`), Buffer.from(result.data, "base64"))
}

async function navigate(route, waitMs = 4500) {
  await send("Page.navigate", { url: `${baseUrl}${route}` })
  await sleep(waitMs)
}

async function installEventRecorder() {
  await evaluate(`(() => {
    window.__p12Events = []
    window.__p12EventSource = new EventSource('/api/v1/events/stream')
    for (const name of ['data.changed', 'analysis.ready', 'analysis.failed']) {
      window.__p12EventSource.addEventListener(name, event => {
        window.__p12Events.push({ name, data: JSON.parse(event.data), received_at: new Date().toISOString() })
      })
    }
    window.__p12TerrainMutations = 0
    window.__p12TerrainObserver = new MutationObserver(records => {
      window.__p12TerrainMutations += records.length
    })
    const svg = document.querySelector('.terrain-svg')
    if (svg) window.__p12TerrainObserver.observe(svg, { attributes: true, subtree: true, attributeFilter: ['points'] })
    return true
  })()`)
}

async function dashboardState() {
  const [summary, terrain, dom] = await Promise.all([
    api("dashboard_state", "GET", "/api/v1/dashboard/summary?start=2026-06-01&end=2026-06-30"),
    api("terrain_state", "GET", "/api/v1/analytics/terrain?days=7&metric=rental_count"),
    evaluate(`(() => ({
      text: document.body.innerText,
      metricCards: Array.from(document.querySelectorAll('.metric-card')).map(node => node.innerText),
      polygonCount: document.querySelectorAll('svg polygon').length,
      terrainMutations: window.__p12TerrainMutations ?? 0,
      events: window.__p12Events ?? []
    }))()`),
  ])
  return {
    summary,
    terrain_rental_count_sum: terrain.metrics.rental_count.flat().reduce((sum, value) => sum + value, 0),
    metric_cards: dom.metricCards,
    polygon_count: dom.polygonCount,
    terrain_mutations: dom.terrainMutations,
    events: dom.events,
  }
}

async function ask(question) {
  await evaluate(`(() => {
    const input = document.querySelector('.composer input')
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set
    setter.call(input, ${JSON.stringify(question)})
    input.dispatchEvent(new Event('input', { bubbles: true }))
    document.querySelector('.composer button').click()
    return true
  })()`)
  await waitFor(async () => {
    const pending = await evaluate(`document.body.innerText.includes('正在检索经营数据并生成分析结论')`)
    const answers = await evaluate(`document.querySelectorAll('.answer-text').length`)
    return !pending && answers >= 2
  }, `助手回答：${question}`, 60000)
  await evaluate(`(() => {
    const toggles = document.querySelectorAll('.trace-toggle')
    toggles[toggles.length - 1].click()
    return true
  })()`)
  await sleep(300)
  return evaluate(`(() => {
    const panels = document.querySelectorAll('.trace-panel')
    return { answer: document.querySelectorAll('.answer-text')[document.querySelectorAll('.answer-text').length - 1].innerText, trace: panels[panels.length - 1].innerText }
  })()`)
}

await send("Page.enable")
await send("Runtime.enable")
await send("Log.enable")
await send("Emulation.setDeviceMetricsOverride", { width: 1440, height: 1000, deviceScaleFactor: 1, mobile: false })

const existingDemo = await api("find_existing_demo_garment", "GET", "/api/v1/garments?keyword=g00001201&page_size=1")
const garment = existingDemo.items.length > 0 ? existingDemo.items[0] : await api("demo_create_garment", "POST", "/api/v1/garments", {
  type_id: 1,
  size: "M",
  color: "P12演示藏青",
  purchase_date: "2026-12-24",
}, 201)
const garmentLabel = await api("demo_garment_label", "POST", "/api/v1/garments/labels", { garment_ids: [garment.garment_id] })
const garmentCode = garmentLabel.items[0].qr_payload
await writeFile(path.join(outputDir, "demo-garment.png"), Buffer.from(garmentLabel.items[0].qr_data_url.split(",")[1], "base64"))
const stockIn = await api("demo_stock_in", "POST", "/api/v1/scan-events", {
  event_id: crypto.randomUUID(),
  code: garmentCode,
  action: "STOCK_IN",
  occurred_at: new Date().toISOString(),
})
const available = await api("available_for_demo_order", "GET", "/api/v1/garments?status=AVAILABLE&type_id=2&page_size=1")
const initialExisting = available.items.find((item) => item.garment_id !== garment.garment_id)
const now = new Date()
const order = await api("demo_create_order", "POST", "/api/v1/orders", {
  customer_name: "P12毕业考试演示客户",
  phone: "P12-DEMO-20261224",
  rented_at: now.toISOString(),
  due_at: new Date(now.getTime() + 3 * 86400000).toISOString(),
  garment_ids: [garment.garment_id, initialExisting.garment_id],
}, 201)
report.demo_records = { garment, stock_in: stockIn, order }
const expectedSetupRevision = stockIn.revision + 1
await waitFor(async () => {
  for (let runId = 1; runId <= 12; runId += 1) {
    const response = await fetch(`${baseUrl}/api/v1/analysis-runs/${runId}`)
    if (response.status !== 200) continue
    const run = await response.json()
    if (run.revision === expectedSetupRevision && run.status === "COMPLETED") return run
    if (run.revision === expectedSetupRevision && run.status === "FAILED") throw new Error(`演示初始化分析失败：${runId}`)
  }
  return null
}, "演示初始化后台分析")

await navigate("/", 5500)
await installEventRecorder()
const initial = await dashboardState()
await screenshot("01-dashboard-before")
report.steps.push({ step: 1, name: "历史数据驾驶舱", state: initial })

const appendTarget = (await api("available_for_checkout", "GET", `/api/v1/garments?status=AVAILABLE&type_id=${garment.type_id}&page_size=20`)).items
  .find((item) => ![garment.garment_id, initialExisting.garment_id].includes(item.garment_id))
const checkoutLabel = await api("checkout_real_qr_label", "POST", "/api/v1/garments/labels", { garment_ids: [appendTarget.garment_id] })
const checkoutCode = checkoutLabel.items[0].qr_payload
await writeFile(path.join(outputDir, "checkout-real-qr.png"), Buffer.from(checkoutLabel.items[0].qr_data_url.split(",")[1], "base64"))
const checkout = await api("checkout_with_real_qr_payload", "POST", "/api/v1/scan-events", {
  event_id: crypto.randomUUID(),
  code: checkoutCode,
  action: "CHECK_OUT",
  order_id: order.order_id,
  occurred_at: new Date().toISOString(),
})
await waitFor(async () => {
  const events = await evaluate(`window.__p12Events`)
  return events.some((event) => event.name === "data.changed" && event.data.revision >= checkout.revision)
}, "出租后的 data.changed")
await sleep(1600)
const afterCheckout = await dashboardState()
await screenshot("02-dashboard-after-checkout")
report.steps.push({ step: 2, name: "真实二维码 payload 出租追加", response: checkout })
report.steps.push({ step: 3, name: "PC 收到 data.changed 并更新", state: afterCheckout })

const analysisReady = await waitFor(async () => {
  const events = await evaluate(`window.__p12Events`)
  return events.find((event) => event.name === "analysis.ready" && event.data.revision >= checkout.revision)
}, "出租后的 analysis.ready", 60000)
const analysisRun = await api("analysis_run_after_checkout", "GET", `/api/v1/analysis-runs/${analysisReady.data.run_id}`)
report.steps.push({ step: 4, name: "后台分析完成", event: analysisReady, run: analysisRun })

await navigate("/insights", 10000)
await screenshot("03-insights-forecast-shortage")
await evaluate(`Array.from(document.querySelectorAll('.el-tabs__item')).find(node => node.innerText.includes('服装搭配关联规则')).click()`)
await sleep(1200)
await screenshot("04-insights-associations")
await evaluate(`Array.from(document.querySelectorAll('.el-tabs__item')).find(node => node.innerText.includes('稳健异常检测')).click()`)
await sleep(1200)
await screenshot("05-insights-anomalies")
report.steps.push({ step: 5, name: "预测、库存缺口、关联搭配和异常页面", text: await evaluate(`document.body.innerText`) })

await navigate("/assistant", 3000)
const forecastAnswer = await ask("未来四周哪些品类可能紧张")
const associationAnswer = await ask("哪些品类经常一起出租")
await screenshot("06-assistant-routing")
const forecastApi = await api("graduation_assistant_forecast", "POST", "/api/v1/assistant/query", { question: "未来四周哪些品类可能紧张" })
const associationApi = await api("graduation_assistant_associations", "POST", "/api/v1/assistant/query", { question: "哪些品类经常一起出租" })
report.steps.push({ step: 6, name: "中文提问与路由依据", forecast: forecastAnswer, associations: associationAnswer, api: { forecast: forecastApi, associations: associationApi } })

await navigate("/", 5500)
await installEventRecorder()
const beforeReturn = await dashboardState()
const returned = await api("return_with_real_qr_payload", "POST", "/api/v1/scan-events", {
  event_id: crypto.randomUUID(),
  code: checkoutCode,
  action: "RETURN",
  order_id: order.order_id,
  occurred_at: new Date().toISOString(),
})
await waitFor(async () => {
  const events = await evaluate(`window.__p12Events`)
  return events.some((event) => event.name === "data.changed" && event.data.revision >= returned.revision)
}, "归还后的 data.changed")
await sleep(1600)
const afterReturn = await dashboardState()
await screenshot("07-dashboard-after-return")
await waitFor(async () => {
  const events = await evaluate(`window.__p12Events`)
  return events.some((event) => event.name === "analysis.ready" && event.data.revision >= returned.revision)
}, "归还后的 analysis.ready", 60000)
report.steps.push({ step: 7, name: "手机归还对应的二维码 API 与 PC 再次更新", response: returned, before: beforeReturn, after: afterReturn })

const exportResponse = await fetch(`${baseUrl}/api/v1/exports/orders.xlsx?start=2026-06-01&end=2026-06-30`)
if (!exportResponse.ok) throw new Error(`导出失败：${exportResponse.status}`)
const exportBytes = Buffer.from(await exportResponse.arrayBuffer())
const exportPath = path.join(outputDir, "orders_2026-06-01_2026-06-30.xlsx")
await writeFile(exportPath, exportBytes)
report.steps.push({ step: 8, name: "导出订单 Excel", path: exportPath, bytes: exportBytes.length, content_type: exportResponse.headers.get("content-type"), content_disposition: exportResponse.headers.get("content-disposition") })

report.assertions = {
  checkout_rented: checkout.status === "RENTED" && checkout.order_id === order.order_id,
  return_cleaning: returned.status === "CLEANING" && returned.order_id === order.order_id,
  checkout_kpi_updated: afterCheckout.summary.active_rentals === initial.summary.active_rentals + 1 && afterCheckout.summary.available_garments === initial.summary.available_garments - 1,
  checkout_terrain_updated: afterCheckout.terrain_rental_count_sum === initial.terrain_rental_count_sum + 1,
  terrain_animated: afterCheckout.terrain_mutations > 0,
  analysis_completed: analysisRun.status === "COMPLETED",
  assistant_forecast_route: forecastApi.intent === "forecast" && forecastAnswer.trace.includes("forecast"),
  assistant_association_route: associationApi.intent === "associations" && associationAnswer.trace.includes("associations"),
  return_kpi_updated: afterReturn.summary.active_rentals === beforeReturn.summary.active_rentals - 1,
  export_downloaded: exportBytes.length > 10000,
  no_browser_errors: report.errors.length === 0,
}
report.passed = Object.values(report.assertions).every(Boolean)
await writeFile(path.join(outputDir, "graduation-e2e.json"), JSON.stringify(report, null, 2))
console.log(JSON.stringify({ passed: report.passed, assertions: report.assertions, demo: { garment_id: garment.garment_id, order_id: order.order_id, checkout_garment_id: appendTarget.garment_id }, errors: report.errors }, null, 2))
await send("Page.close")
socket.close()
if (!report.passed) process.exitCode = 1
