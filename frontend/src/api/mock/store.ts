import { ApiClientError } from "@/api/client"
import { dispatchAnalysisReady, dispatchDataChanged } from "@/composables/useRealtime"
import { DEFAULT_GARMENT_TYPES } from "@/stores/data"
import type {
  AnalysisRunStatus,
  AnomalyItem,
  AnomalyResponse,
  AssistantResponse,
  AssociationResponse,
  AssociationRule,
  CategoryRankItem,
  CategoryRankResponse,
  DashboardSummary,
  ForecastResponse,
  Garment,
  GarmentCreateRequest,
  GarmentLabel,
  GarmentLabelResponse,
  GarmentSize,
  GarmentStatus,
  Granularity,
  InventoryEvent,
  Metric,
  Order,
  OrderCreateRequest,
  OrderItem,
  OrderStatus,
  Page,
  ScanAction,
  ScanEventRequest,
  ScanEventResponse,
  TerrainData,
  TerrainMetric,
  TrendPoint,
  TrendResponse,
  UtilizationItem,
} from "@/types/api"
import { toShanghaiISO } from "@/utils/format"

const BASE_END_DATE = "2026-06-30"

let currentRevision = 18
let nextOrderId = 10001
let nextOrderItemId = 30001
let nextGarmentId = 1201
let nextEventId = 120229
let nextRunId = 201

const processedScanEvents = new Map<string, ScanEventResponse>()

function seededNoise(seed: number): number {
  const x = Math.sin(seed * 12.9898 + 78.233) * 43758.5453
  return x - Math.floor(x)
}

function buildQrSvgDataUrl(payload: string): string {
  // 生成具有真实二维码视觉结构的轻量 SVG Data URL（仅用于 Mock 展示，真实环境由后端签发）
  const size = 21
  let rects = ""
  let hash = 2166136261
  for (let i = 0; i < payload.length; i++) {
    hash ^= payload.charCodeAt(i)
    hash = Math.imul(hash, 16777619)
  }

  const isFinder = (r: number, c: number) =>
    (r < 7 && c < 7) || (r < 7 && c >= size - 7) || (r >= size - 7 && c < 7)

  for (let r = 0; r < size; r++) {
    for (let c = 0; c < size; c++) {
      let dark = false
      if (isFinder(r, c)) {
        const lr = r < 7 ? r : r - (size - 7)
        const lc = c < 7 ? c : c - (size - 7)
        dark =
          lr === 0 ||
          lr === 6 ||
          lc === 0 ||
          lc === 6 ||
          (lr >= 2 && lr <= 4 && lc >= 2 && lc <= 4)
      } else {
        const bitSeed = (hash ^ (r * 37 + c * 91)) >>> 0
        dark = bitSeed % 11 < 5
      }
      if (dark) {
        rects += `<rect x="${c + 2}" y="${r + 2}" width="1" height="1" fill="#2F2321"/>`
      }
    }
  }

  const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${size + 4} ${size + 4}" shape-rendering="crispEdges"><rect width="${size + 4}" height="${size + 4}" fill="#FFFCF8"/>${rects}</svg>`
  return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`
}

const SAMPLE_COLORS: Record<number, string[]> = {
  1: ["月白", "绛红", "松石绿", "竹青", "鹅黄"],
  2: ["香槟金", "酒红", "象牙白", "墨黑"],
  3: ["炭黑", "藏青", "深灰", "米白"],
  4: ["孔雀蓝", "正红", "鎏金", "雪白"],
  5: ["流光金", "烈焰红", "星曜黑", "青瓷绿"],
  6: ["明黄", "珊瑚粉", "晴空蓝", "奶白"],
  7: ["棕熊褐", "蜜桃粉", "活力橙"],
  8: ["军绿", "灰蓝", "卡其"],
  9: ["鎏金", "古铜", "珍珠白", "翡翠绿"],
  10: ["原木色", "朱红", "玄黑", "竹青"],
}

const SAMPLE_SIZES: Record<number, GarmentSize[]> = {
  1: ["XS", "S", "M", "L", "XL"],
  2: ["XS", "S", "M", "L", "XL"],
  3: ["S", "M", "L", "XL", "XXL"],
  4: ["XS", "S", "M", "L", "XL"],
  5: ["XS", "S", "M", "L", "XL", "XXL"],
  6: ["XS", "S", "M", "L"],
  7: ["FREE"],
  8: ["S", "M", "L", "XL", "XXL"],
  9: ["FREE"],
  10: ["FREE"],
}

const SAMPLE_CUSTOMERS = [
  "星澜剧社",
  "青云艺术团",
  "梧桐中学文艺部",
  "锦瑟汉服社",
  "听松合唱团",
  "墨韵舞团",
  "朝露传媒工作室",
  "晴川实验中学文艺组",
  "林先生",
  "周女士",
  "陈导演",
  "张老师",
  "栖霞礼仪策划部",
  "南山青少宫演出队",
]

function buildInitialGarments(): Garment[] {
  const list: Garment[] = []
  const statusPool: GarmentStatus[] = [
    "AVAILABLE",
    "AVAILABLE",
    "AVAILABLE",
    "AVAILABLE",
    "AVAILABLE",
    "RENTED",
    "RENTED",
    "CLEANING",
    "MAINTENANCE",
    "PENDING",
    "RETIRED",
  ]
  let gid = 1
  for (const gt of DEFAULT_GARMENT_TYPES) {
    const count = 12
    const sizes = SAMPLE_SIZES[gt.type_id]
    const colors = SAMPLE_COLORS[gt.type_id]
    for (let i = 1; i <= count; i++) {
      const status = statusPool[(gid * 3 + i) % statusPool.length]
      const purchaseDay = String(((gid * 7) % 25) + 1).padStart(2, "0")
      const purchaseMonth = String(((gid * 5) % 12) + 1).padStart(2, "0")
      const purchaseYear = gid % 3 === 0 ? "2024" : "2023"
      list.push({
        garment_id: gid,
        garment_code: `${gt.type_code}-${String(i).padStart(6, "0")}`,
        public_id: `g${String(gid).padStart(8, "0")}`,
        type_id: gt.type_id,
        type_name: gt.type_name,
        size: sizes[(gid + i) % sizes.length],
        color: colors[(gid + i) % colors.length],
        status,
        purchase_date: `${purchaseYear}-${purchaseMonth}-${purchaseDay}`,
        created_at: `${purchaseYear}-${purchaseMonth}-${purchaseDay}T10:15:00+08:00`,
      })
      gid++
    }
  }
  return list
}

const mockGarments: Garment[] = buildInitialGarments()
const mockHistoryByGarment = new Map<number, InventoryEvent[]>()

function ensureGarmentHistory(garment: Garment): InventoryEvent[] {
  const existing = mockHistoryByGarment.get(garment.garment_id)
  if (existing) return existing
  const events: InventoryEvent[] = [
    {
      event_id: garment.garment_id * 10 + 1,
      garment_id: garment.garment_id,
      order_id: null,
      event_type: "STOCK_IN",
      occurred_at: garment.created_at,
      detail_json: { source: "purchase", garment_code: garment.garment_code },
    },
    {
      event_id: garment.garment_id * 10 + 2,
      garment_id: garment.garment_id,
      order_id: 9800 + (garment.garment_id % 120),
      event_type: "CHECK_OUT",
      occurred_at: "2026-06-12T10:30:00+08:00",
      detail_json: { order_no: `ZJ20260612000${String(garment.garment_id % 99).padStart(3, "0")}` },
    },
    {
      event_id: garment.garment_id * 10 + 3,
      garment_id: garment.garment_id,
      order_id: 9800 + (garment.garment_id % 120),
      event_type: "RETURN",
      occurred_at: "2026-06-15T16:20:00+08:00",
      detail_json: { overdue: false },
    },
    {
      event_id: garment.garment_id * 10 + 4,
      garment_id: garment.garment_id,
      order_id: 9800 + (garment.garment_id % 120),
      event_type: "CLEAN",
      occurred_at: "2026-06-15T17:10:00+08:00",
      detail_json: { clean_days: 2 },
    },
    {
      event_id: garment.garment_id * 10 + 5,
      garment_id: garment.garment_id,
      order_id: 9800 + (garment.garment_id % 120),
      event_type: "CLEAN_DONE",
      occurred_at: "2026-06-17T16:20:00+08:00",
      detail_json: { result: "passed" },
    },
  ]

  if (garment.status === "RENTED") {
    events.push({
      event_id: garment.garment_id * 10 + 6,
      garment_id: garment.garment_id,
      order_id: 9990,
      event_type: "CHECK_OUT",
      occurred_at: "2026-06-28T14:00:00+08:00",
      detail_json: { order_no: "ZJ20260628000012" },
    })
  } else if (garment.status === "CLEANING") {
    events.push({
      event_id: garment.garment_id * 10 + 6,
      garment_id: garment.garment_id,
      order_id: 9985,
      event_type: "CLEAN",
      occurred_at: "2026-06-29T18:10:00+08:00",
      detail_json: { clean_days: 2 },
    })
  } else if (garment.status === "MAINTENANCE") {
    events.push({
      event_id: garment.garment_id * 10 + 6,
      garment_id: garment.garment_id,
      order_id: null,
      event_type: "MAINTENANCE",
      occurred_at: "2026-06-29T11:30:00+08:00",
      detail_json: { reason: "刺绣修补与拉链加固" },
    })
  } else if (garment.status === "RETIRED") {
    events.push({
      event_id: garment.garment_id * 10 + 6,
      garment_id: garment.garment_id,
      order_id: null,
      event_type: "RETIRE",
      occurred_at: "2026-06-20T15:00:00+08:00",
      detail_json: { reason: "面料自然磨损" },
    })
  }

  mockHistoryByGarment.set(garment.garment_id, events)
  return events
}

function buildInitialOrders(): Order[] {
  const list: Order[] = []
  let oiid = 29700
  const baseDate = new Date("2026-06-30T18:00:00+08:00")

  for (let i = 0; i < 64; i++) {
    const orderId = 10000 - i
    const daysAgo = Math.floor(i / 2.2)
    const rented = new Date(baseDate.getTime() - daysAgo * 86400_000 - (i % 5) * 3600_000)
    const rentalDays = [1, 2, 3, 3, 4, 5][i % 6]
    const due = new Date(rented.getTime() + rentalDays * 86400_000)

    let status: OrderStatus = "COMPLETED"
    let returned: Date | null = new Date(due.getTime() - 7200_000)
    if (i < 6) {
      status = "ACTIVE"
      returned = null
    } else if (i < 13) {
      status = "OVERDUE"
      returned = null
    } else if (i % 7 === 0) {
      // 历史逾期归还但已完成
      returned = new Date(due.getTime() + 2 * 86400_000)
    }

    const itemCount = (i % 4) + 2
    const items: OrderItem[] = []
    let totalCents = 0
    for (let k = 0; k < itemCount; k++) {
      const g = mockGarments[(i * 5 + k * 13) % mockGarments.length]
      const gt = DEFAULT_GARMENT_TYPES.find((t) => t.type_id === g.type_id) ?? DEFAULT_GARMENT_TYPES[0]
      const dailyRent = gt.daily_rent_cents
      const subtotal = dailyRent * rentalDays
      totalCents += subtotal
      items.push({
        order_item_id: oiid++,
        order_id: orderId,
        garment_id: g.garment_id,
        garment_code: g.garment_code,
        type_name: g.type_name,
        daily_rent_cents: dailyRent,
        rental_days: rentalDays,
        subtotal_cents: subtotal,
      })
    }

    const y = rented.getFullYear()
    const m = String(rented.getMonth() + 1).padStart(2, "0")
    const d = String(rented.getDate()).padStart(2, "0")
    const created = new Date(rented.getTime() - 3600_000)

    list.push({
      order_id: orderId,
      order_no: `ZJ${y}${m}${d}${String((i % 18) + 1).padStart(6, "0")}`,
      customer_id: (i % 200) + 1,
      customer_name: SAMPLE_CUSTOMERS[i % SAMPLE_CUSTOMERS.length],
      status,
      rented_at: toShanghaiISO(rented),
      due_at: toShanghaiISO(due),
      returned_at: returned ? toShanghaiISO(returned) : null,
      total_cents: totalCents,
      created_at: toShanghaiISO(created),
      items,
    })
  }
  return list
}

const mockOrders: Order[] = buildInitialOrders()

// 供 Mock 地形图实时动画使用的偏移增量
const terrainDynamicBoost = new Map<string, number>()

export function triggerMockRealtimeMutation(label = "模拟扫码出租变更"): number {
  currentRevision += 1
  const categories = DEFAULT_GARMENT_TYPES.slice(0, 8).map((t) => t.type_name)
  const targetCat = categories[currentRevision % categories.length]
  const prev = terrainDynamicBoost.get(targetCat) ?? 0
  terrainDynamicBoost.set(targetCat, prev + 3 + (currentRevision % 4))

  dispatchDataChanged({
    revision: currentRevision,
    entities: ["dashboard", "orders", "garments", "analytics"],
    simulated: true,
  })

  window.setTimeout(() => {
    dispatchAnalysisReady({
      revision: currentRevision,
      run_id: nextRunId++,
      algorithms: ["forecast", "associations", "anomalies"],
      simulated: true,
    })
  }, 1100)

  void label
  return currentRevision
}

function getDateSpanDays(start?: string, end?: string): number {
  const s = start ? new Date(start) : new Date("2026-06-01")
  const e = end ? new Date(end) : new Date(BASE_END_DATE)
  const diff = Math.round((e.getTime() - s.getTime()) / 86400_000) + 1
  return Math.max(1, Math.min(1096, diff))
}

export function mockGetDashboardSummary(params: {
  start?: string
  end?: string
  type_id?: number
}): DashboardSummary {
  const spanDays = getDateSpanDays(params.start, params.end)
  const typeFactor = params.type_id ? 0.14 : 1.0
  const revDelta = currentRevision - 18
  const baseOrders = Math.max(12, Math.round(spanDays * 11.4 * typeFactor) + revDelta * 2)
  const rentalCount = Math.round(baseOrders * 3.01)
  const avgOrderCents = params.type_id
    ? (DEFAULT_GARMENT_TYPES.find((t) => t.type_id === params.type_id)?.daily_rent_cents ?? 12000) * 6
    : 86450
  const revenueCents = baseOrders * avgOrderCents

  const available = 826 - Math.min(20, revDelta)
  const rented = 343 + Math.min(20, revDelta)
  const overdue = 85 + (revDelta % 3)

  return {
    start: params.start || "2026-06-01",
    end: params.end || BASE_END_DATE,
    order_count: baseOrders,
    rental_count: rentalCount,
    revenue_cents: revenueCents,
    average_order_cents: avgOrderCents,
    available_garments: available,
    active_rentals: rented,
    overdue_orders: overdue,
    status_distribution: {
      PENDING: 0,
      AVAILABLE: available,
      RENTED: rented,
      CLEANING: 7,
      MAINTENANCE: 14,
      RETIRED: 10,
    },
    revision: currentRevision,
    generated_at: toShanghaiISO(new Date()),
  }
}

export function mockGetTrend(params: {
  start?: string
  end?: string
  granularity?: Granularity
  metric?: Metric
  type_id?: number
}): TrendResponse {
  const granularity: Granularity = params.granularity ?? "day"
  const metric: Metric = params.metric ?? "revenue_cents"
  const typeFactor = params.type_id ? 0.16 : 1.0
  const endDate = new Date(params.end || BASE_END_DATE)
  const points: TrendPoint[] = []
  const count = granularity === "day" ? 30 : granularity === "week" ? 16 : 12

  for (let i = count - 1; i >= 0; i--) {
    const d = new Date(endDate)
    let period = ""
    if (granularity === "day") {
      d.setDate(d.getDate() - i)
      period = d.toISOString().slice(0, 10)
    } else if (granularity === "week") {
      d.setDate(d.getDate() - i * 7)
      period = `${d.toISOString().slice(5, 10)}周`
    } else {
      d.setMonth(d.getMonth() - i)
      period = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`
    }

    const seasonal = 1 + 0.25 * Math.sin((i + 2) * 0.55)
    const weekendBoost = granularity === "day" && [0, 5, 6].includes(d.getDay()) ? 1.26 : 1.0
    const jitter = 0.9 + seededNoise(i + (params.type_id ?? 0) * 19 + currentRevision) * 0.22
    const scale = granularity === "day" ? 12 : granularity === "week" ? 78 : 310
    const orderCount = Math.max(2, Math.round(scale * seasonal * weekendBoost * jitter * typeFactor))
    const rentalCount = Math.round(orderCount * 3.0)
    const revenueCents = orderCount * 86200 + (i === 0 ? (currentRevision - 18) * 145000 : 0)

    points.push({
      period,
      order_count: orderCount,
      rental_count: rentalCount,
      revenue_cents: revenueCents,
    })
  }

  return {
    granularity,
    metric,
    points,
    revision: currentRevision,
    generated_at: toShanghaiISO(new Date()),
  }
}

export function mockGetCategoryRank(params: {
  start?: string
  end?: string
  metric?: Metric
  limit?: number
}): CategoryRankResponse {
  const metric: Metric = params.metric ?? "rental_count"
  const spanFactor = Math.max(0.06, getDateSpanDays(params.start, params.end) / 1096)
  const baseCounts: Record<string, number> = {
    西装: 4464,
    汉服: 4273,
    配饰: 3493,
    舞台服: 3231,
    儿童演出服: 3054,
    道具: 2662,
    民族服装: 2606,
    礼服: 2183,
    军旅服: 2154,
    卡通人偶服: 1880,
  }

  const items: CategoryRankItem[] = DEFAULT_GARMENT_TYPES.map((gt) => {
    const dynBoost = terrainDynamicBoost.get(gt.type_name) ?? 0
    const rentalCount = Math.max(
      4,
      Math.round((baseCounts[gt.type_name] ?? 2000) * spanFactor) + dynBoost * 2,
    )
    const orderCount = Math.max(2, Math.round(rentalCount * 0.62))
    const revenueCents = rentalCount * gt.daily_rent_cents * 2 + rentalCount * 1200
    return {
      type_id: gt.type_id,
      type_name: gt.type_name,
      order_count: orderCount,
      rental_count: rentalCount,
      revenue_cents: revenueCents,
    }
  })

  items.sort((a, b) => b[metric] - a[metric])
  const limit = params.limit ?? 10

  return {
    metric,
    items: items.slice(0, limit),
    revision: currentRevision,
    generated_at: toShanghaiISO(new Date()),
  }
}

export function mockGetTerrain(params: {
  days?: number
  metric?: TerrainMetric
}): TerrainData {
  const daysCount = params.days ?? 7
  const end = new Date(`${BASE_END_DATE}T12:00:00+08:00`)
  const days: string[] = []
  for (let i = daysCount - 1; i >= 0; i--) {
    const d = new Date(end.getTime() - i * 86400_000)
    days.push(d.toISOString().slice(0, 10))
  }

  const depths = ["汉服", "礼服", "西装", "民族服装", "舞台服", "儿童演出服", "配饰", "道具"]
  const baseProfile = [18, 13, 16, 11, 14, 12, 15, 10]
  const rentCentsMap: Record<string, number> = {
    汉服: 12000,
    礼服: 18000,
    西装: 15000,
    民族服装: 13000,
    舞台服: 10000,
    儿童演出服: 7000,
    配饰: 3500,
    道具: 4500,
  }

  const rentalMatrix: number[][] = []
  const revenueMatrix: number[][] = []
  const utilMatrix: number[][] = []

  depths.forEach((cat, catIdx) => {
    const rRow: number[] = []
    const revRow: number[] = []
    const uRow: number[] = []
    const dynBoost = terrainDynamicBoost.get(cat) ?? 0

    days.forEach((dayStr, dayIdx) => {
      const wd = new Date(`${dayStr}T12:00:00+08:00`).getDay()
      const weekend = wd === 0 || wd === 5 || wd === 6 ? 1.38 : 0.88
      const wave = 0.65 + 0.55 * Math.sin(dayIdx * 0.65 + catIdx * 0.85)
      const noise = 0.82 + seededNoise(dayIdx * 13 + catIdx * 31 + 7) * 0.42
      const isLastDay = dayIdx === days.length - 1
      let val = Math.round(baseProfile[catIdx] * weekend * wave * noise)
      if (isLastDay) {
        val += dynBoost
      }
      // 保留极少量零值验证“零值不创建柱体”
      if (catIdx === 7 && dayIdx === 1 && daysCount >= 14) {
        val = 0
      }
      const safeVal = Math.max(0, val)
      rRow.push(safeVal)
      revRow.push(safeVal * (rentCentsMap[cat] ?? 10000) * 2)
      uRow.push(safeVal === 0 ? 0 : Number(Math.min(0.95, 0.14 + safeVal / 42).toFixed(3)))
    })

    rentalMatrix.push(rRow)
    revenueMatrix.push(revRow)
    utilMatrix.push(uRow)
  })

  return {
    days,
    depths,
    metrics: {
      rental_count: rentalMatrix,
      revenue_cents: revenueMatrix,
      utilization: utilMatrix,
    },
    revision: currentRevision,
    generated_at: toShanghaiISO(new Date()),
  }
}

export function mockGetUtilization(params: {
  type_id?: number
  page?: number
  page_size?: number
}): Page<UtilizationItem> {
  const page = params.page ?? 1
  const pageSize = params.page_size ?? 10
  const filtered = params.type_id
    ? mockGarments.filter((g) => g.type_id === params.type_id)
    : mockGarments

  const items: UtilizationItem[] = filtered.map((g, idx) => {
    const avail = 365
    const rentedDays = Math.max(8, Math.round(16 + seededNoise(g.garment_id * 17 + idx) * 68))
    return {
      garment_id: g.garment_id,
      garment_code: g.garment_code,
      type_name: g.type_name,
      rented_days: rentedDays,
      available_days: avail,
      utilization: Number((rentedDays / avail).toFixed(4)),
    }
  })
  items.sort((a, b) => a.utilization - b.utilization)
  const start = (page - 1) * pageSize
  return {
    items: items.slice(start, start + pageSize),
    total: items.length,
    page,
    page_size: pageSize,
  }
}

export function mockGetForecast(params: {
  type_id?: number
  horizon?: number
}): ForecastResponse {
  const typeId = params.type_id ?? 1
  const horizon = params.horizon ?? 4
  const gt = DEFAULT_GARMENT_TYPES.find((t) => t.type_id === typeId) ?? DEFAULT_GARMENT_TYPES[0]
  const baseWeekly = [42, 26, 44, 29, 34, 31, 18, 22, 36, 28][typeId - 1] ?? 30
  const stock = [155, 88, 78, 90, 102, 86, 56, 65, 138, 104][typeId - 1] ?? 80

  const history = Array.from({ length: 8 }, (_, idx) => {
    const d = new Date("2026-06-29T00:00:00+08:00")
    d.setDate(d.getDate() - (8 - idx) * 7)
    const seasonal = 1 + 0.18 * Math.sin((idx + typeId) * 0.7)
    return {
      week: d.toISOString().slice(0, 10),
      actual_count: Math.round(baseWeekly * seasonal + (currentRevision % 3)),
    }
  })

  const points = Array.from({ length: horizon }, (_, idx) => {
    const d = new Date("2026-07-06T00:00:00+08:00")
    d.setDate(d.getDate() + idx * 7)
    const pred = Math.round(baseWeekly * (0.94 + 0.08 * Math.cos(idx + typeId)) + (idx === 0 ? 4 : 0))
    const band = Math.max(4, Math.round(pred * (0.14 + idx * 0.03)))
    return {
      week: d.toISOString().slice(0, 10),
      predicted_count: pred,
      lower_count: Math.max(1, pred - band),
      upper_count: pred + band,
    }
  })

  const peakUpper = Math.max(...points.map((p) => p.upper_count))
  const shortage = Math.max(0, Math.round(peakUpper * 2.1 - stock))

  return {
    type_id: gt.type_id,
    type_name: gt.type_name,
    horizon,
    model: "Holt-Winters Additive (Seasonal=52w)",
    mae: Number((2.8 + (typeId % 4) * 0.45).toFixed(2)),
    smape: Number((0.082 + (typeId % 3) * 0.014).toFixed(4)),
    available_stock: stock,
    predicted_shortage: shortage,
    history,
    points,
    revision: currentRevision,
    generated_at: toShanghaiISO(new Date()),
  }
}

export function mockGetAssociations(params: {
  min_support?: number
  min_confidence?: number
  limit?: number
}): AssociationResponse {
  const minSupport = params.min_support ?? 0.02
  const minConfidence = params.min_confidence ?? 0.3
  const rules: AssociationRule[] = [
    { antecedents: ["汉服"], consequents: ["配饰"], support: 0.1273, confidence: 0.5991, lift: 1.8501 },
    { antecedents: ["儿童演出服"], consequents: ["道具"], support: 0.0863, confidence: 0.6121, lift: 2.5208 },
    { antecedents: ["民族服装"], consequents: ["配饰"], support: 0.0731, confidence: 0.5825, lift: 1.7989 },
    { antecedents: ["礼服"], consequents: ["配饰"], support: 0.0666, confidence: 0.5371, lift: 1.6587 },
    { antecedents: ["军旅服"], consequents: ["舞台服"], support: 0.0324, confidence: 0.3612, lift: 1.4820 },
    { antecedents: ["卡通人偶服"], consequents: ["道具"], support: 0.0342, confidence: 0.4280, lift: 1.7630 },
  ]

  const filtered = rules
    .filter((r) => r.support >= minSupport && r.confidence >= minConfidence)
    .slice(0, params.limit ?? 20)

  return {
    min_support: minSupport,
    min_confidence: minConfidence,
    items: filtered,
    revision: currentRevision,
    generated_at: toShanghaiISO(new Date()),
  }
}

export function mockGetAnomalies(params: {
  start?: string
  end?: string
  metric?: Metric
}): AnomalyResponse {
  const metric: Metric = params.metric ?? "order_count"
  const raw: AnomalyItem[] = [
    { date: "2026-03-13", metric, actual: metric === "revenue_cents" ? 174000 : 2, baseline: metric === "revenue_cents" ? 865000 : 10, score: -4.12, reason: "区域交通管制活动取消（明显低谷）" },
    { date: "2026-01-17", metric, actual: metric === "revenue_cents" ? 2360000 : 26, baseline: metric === "revenue_cents" ? 870000 : 10, score: 5.42, reason: "企业临时周年庆晚会（非旺季高峰）" },
    { date: "2025-07-03", metric, actual: metric === "revenue_cents" ? 2080000 : 24, baseline: metric === "revenue_cents" ? 692000 : 8, score: 5.88, reason: "市级青少年才艺复赛（非旺季高峰）" },
    { date: "2025-04-07", metric, actual: metric === "revenue_cents" ? 168000 : 2, baseline: metric === "revenue_cents" ? 690000 : 8, score: -3.76, reason: "门店临时盘点与洗护检修（明显低谷）" },
    { date: "2025-02-11", metric, actual: metric === "revenue_cents" ? 2180000 : 25, baseline: metric === "revenue_cents" ? 605000 : 7, score: 6.31, reason: "临时大型团体演出（淡季突发高峰）" },
    { date: "2024-08-09", metric, actual: metric === "revenue_cents" ? 2260000 : 26, baseline: metric === "revenue_cents" ? 862000 : 10, score: 5.21, reason: "暑期文旅国风巡游活动（非旺季高峰）" },
  ]

  const items = raw.filter((item) => {
    if (params.start && item.date < params.start) return false
    if (params.end && item.date > params.end) return false
    return true
  })

  return {
    metric,
    items,
    revision: currentRevision,
    generated_at: toShanghaiISO(new Date()),
  }
}

export function mockGetOrders(params: {
  keyword?: string
  status?: OrderStatus | ""
  start?: string
  end?: string
  category?: string
  page?: number
  page_size?: number
}): Page<Order> {
  const page = params.page ?? 1
  const pageSize = params.page_size ?? 10
  const kw = (params.keyword ?? "").trim().toLowerCase()
  const cat = (params.category ?? "").trim()

  const filtered = mockOrders.filter((o) => {
    if (params.status && o.status !== params.status) return false
    const rentedDay = o.rented_at.slice(0, 10)
    if (params.start && rentedDay < params.start) return false
    if (params.end && rentedDay > params.end) return false
    if (cat && !(o.items ?? []).some((it) => it.type_name === cat)) return false
    if (kw) {
      const matchNo = o.order_no.toLowerCase().includes(kw)
      const matchCust = o.customer_name.toLowerCase().includes(kw)
      const matchItem = (o.items ?? []).some(
        (it) =>
          it.garment_code.toLowerCase().includes(kw) || it.type_name.toLowerCase().includes(kw),
      )
      if (!matchNo && !matchCust && !matchItem) return false
    }
    return true
  })

  const startIdx = (page - 1) * pageSize
  const pageItems = filtered.slice(startIdx, startIdx + pageSize).map((o) => ({
    ...o,
    items: undefined,
  }))

  return {
    items: pageItems,
    total: filtered.length,
    page,
    page_size: pageSize,
  }
}

export function mockGetOrderDetail(orderId: number): Order {
  const found = mockOrders.find((o) => o.order_id === orderId)
  if (!found) {
    throw new ApiClientError(404, "ORDER_NOT_FOUND", `未找到订单 #${orderId}`)
  }
  return {
    ...found,
    items: (found.items ?? []).map((it) => ({ ...it })),
  }
}

export function mockCreateOrder(payload: OrderCreateRequest): Order {
  const fieldErrors: Record<string, string> = {}
  if (!payload.customer_name.trim()) fieldErrors.customer_name = "请填写客户名称"
  if (!payload.phone.trim()) fieldErrors.phone = "请填写联系方式"
  if (!payload.garment_ids.length) fieldErrors.garment_ids = "请至少选择一件可租服装"

  const rentedMs = new Date(payload.rented_at).getTime()
  const dueMs = new Date(payload.due_at).getTime()
  if (Number.isNaN(rentedMs) || Number.isNaN(dueMs) || dueMs <= rentedMs) {
    fieldErrors.due_at = "应还时间必须晚于租出时间"
  }
  if (Object.keys(fieldErrors).length > 0) {
    throw new ApiClientError(422, "VALIDATION_ERROR", "新建订单字段校验失败", fieldErrors)
  }

  const rentalDays = Math.max(1, Math.min(14, Math.ceil((dueMs - rentedMs) / 86400_000)))
  const selected = payload.garment_ids.map((id) => {
    const g = mockGarments.find((item) => item.garment_id === id)
    if (!g) {
      throw new ApiClientError(404, "GARMENT_NOT_FOUND", `服装 #${id} 不存在`)
    }
    if (g.status !== "AVAILABLE") {
      throw new ApiClientError(409, "GARMENT_UNAVAILABLE", `服装 ${g.garment_code} 当前不可租（状态：${g.status}）`)
    }
    return g
  })

  const orderId = nextOrderId++
  const nowIso = toShanghaiISO(new Date())
  const dayStr = payload.rented_at.slice(0, 10).replace(/-/g, "")
  const items: OrderItem[] = []
  let totalCents = 0

  for (const g of selected) {
    const gt = DEFAULT_GARMENT_TYPES.find((t) => t.type_id === g.type_id) ?? DEFAULT_GARMENT_TYPES[0]
    const subtotal = gt.daily_rent_cents * rentalDays
    totalCents += subtotal
    items.push({
      order_item_id: nextOrderItemId++,
      order_id: orderId,
      garment_id: g.garment_id,
      garment_code: g.garment_code,
      type_name: g.type_name,
      daily_rent_cents: gt.daily_rent_cents,
      rental_days: rentalDays,
      subtotal_cents: subtotal,
    })
    g.status = "RENTED"
    const hist = ensureGarmentHistory(g)
    hist.push({
      event_id: nextEventId++,
      garment_id: g.garment_id,
      order_id: orderId,
      event_type: "CHECK_OUT",
      occurred_at: payload.rented_at,
      detail_json: { order_no: `ZJ${dayStr}${String(orderId % 100000).padStart(6, "0")}` },
    })
  }

  const order: Order = {
    order_id: orderId,
    order_no: `ZJ${dayStr}${String(orderId % 100000).padStart(6, "0")}`,
    customer_id: 2500 + (orderId % 90),
    customer_name: payload.customer_name.trim(),
    status: "ACTIVE",
    rented_at: payload.rented_at,
    due_at: payload.due_at,
    returned_at: null,
    total_cents: totalCents,
    created_at: nowIso,
    items,
  }

  mockOrders.unshift(order)
  triggerMockRealtimeMutation("新建订单")
  return order
}

export function mockGetGarments(params: {
  keyword?: string
  type_id?: number
  size?: GarmentSize | ""
  status?: GarmentStatus | ""
  page?: number
  page_size?: number
}): Page<Garment> {
  const page = params.page ?? 1
  const pageSize = params.page_size ?? 12
  const kw = (params.keyword ?? "").trim().toLowerCase()

  const filtered = mockGarments.filter((g) => {
    if (params.type_id && g.type_id !== params.type_id) return false
    if (params.size && g.size !== params.size) return false
    if (params.status && g.status !== params.status) return false
    if (kw) {
      const hit =
        g.garment_code.toLowerCase().includes(kw) ||
        g.public_id.toLowerCase().includes(kw) ||
        g.type_name.toLowerCase().includes(kw) ||
        g.color.toLowerCase().includes(kw)
      if (!hit) return false
    }
    return true
  })

  const start = (page - 1) * pageSize
  return {
    items: filtered.slice(start, start + pageSize).map((g) => ({ ...g })),
    total: filtered.length,
    page,
    page_size: pageSize,
  }
}

export function mockCreateGarment(payload: GarmentCreateRequest): Garment {
  const gt = DEFAULT_GARMENT_TYPES.find((t) => t.type_id === payload.type_id)
  if (!gt) {
    throw new ApiClientError(422, "INVALID_TYPE", "请选择有效的服装品类", { type_id: "品类不存在" })
  }
  if (!payload.color.trim()) {
    throw new ApiClientError(422, "INVALID_COLOR", "请填写服装颜色", { color: "颜色不能为空" })
  }

  const gid = nextGarmentId++
  const nowIso = toShanghaiISO(new Date())
  const garment: Garment = {
    garment_id: gid,
    garment_code: `${gt.type_code}-${String(gid).padStart(6, "0")}`,
    public_id: `g${String(gid).padStart(8, "0")}`,
    type_id: gt.type_id,
    type_name: gt.type_name,
    size: payload.size,
    color: payload.color.trim(),
    status: "PENDING",
    purchase_date: payload.purchase_date,
    created_at: nowIso,
  }
  mockGarments.unshift(garment)
  mockHistoryByGarment.set(gid, [
    {
      event_id: nextEventId++,
      garment_id: gid,
      order_id: null,
      event_type: "STOCK_IN",
      occurred_at: nowIso,
      detail_json: { source: "manual_create", note: "新建服装建档" },
    },
  ])
  triggerMockRealtimeMutation("新增服装")
  return garment
}

export function mockGetGarmentLabels(garmentIds: number[]): GarmentLabelResponse {
  const items: GarmentLabel[] = garmentIds.map((id) => {
    const g = mockGarments.find((item) => item.garment_id === id)
    if (!g) {
      throw new ApiClientError(404, "GARMENT_NOT_FOUND", `服装 #${id} 不存在`)
    }
    const payload = `ZJ1.${g.public_id}.mock_sig_${g.garment_id}`
    return {
      garment_id: g.garment_id,
      garment_code: g.garment_code,
      qr_payload: payload,
      qr_data_url: buildQrSvgDataUrl(payload),
    }
  })
  return { items }
}

export function mockGetGarmentHistory(garmentId: number): InventoryEvent[] {
  const g = mockGarments.find((item) => item.garment_id === garmentId)
  if (!g) {
    throw new ApiClientError(404, "GARMENT_NOT_FOUND", `未找到服装 #${garmentId}`)
  }
  return [...ensureGarmentHistory(g)].reverse()
}

const VALID_TRANSITIONS: Record<ScanAction, { allowed: GarmentStatus[]; next: GarmentStatus }> = {
  STOCK_IN: { allowed: ["PENDING"], next: "AVAILABLE" },
  CHECK_OUT: { allowed: ["AVAILABLE"], next: "RENTED" },
  RETURN: { allowed: ["RENTED"], next: "AVAILABLE" },
  CLEAN: { allowed: ["AVAILABLE"], next: "CLEANING" },
  CLEAN_DONE: { allowed: ["CLEANING"], next: "AVAILABLE" },
  MAINTENANCE: { allowed: ["AVAILABLE", "CLEANING"], next: "MAINTENANCE" },
  RETIRE: { allowed: ["AVAILABLE", "MAINTENANCE", "CLEANING"], next: "RETIRED" },
}

export function mockSubmitScanEvent(payload: ScanEventRequest): ScanEventResponse {
  const cached = processedScanEvents.get(payload.event_id)
  if (cached) {
    return {
      ...cached,
      duplicate: true,
      message: "该操作已处理（幂等重放）",
    }
  }

  // 解析 ZJ1.<public_id>.<sig> 或直接支持 garment_code / public_id
  const rawCode = payload.code.trim()
  if (!rawCode) {
    throw new ApiClientError(400, "INVALID_QR", "二维码内容不能为空")
  }
  const parts = rawCode.split(".")
  const key = parts.length === 3 && parts[0] === "ZJ1" ? parts[1] : rawCode

  const garment = mockGarments.find(
    (g) =>
      g.public_id.toLowerCase() === key.toLowerCase() ||
      g.garment_code.toLowerCase() === key.toLowerCase(),
  )
  if (!garment) {
    throw new ApiClientError(404, "QR_NOT_FOUND", `无效二维码：未匹配到服装档案（${rawCode}）`)
  }

  if (payload.action === "CHECK_OUT" && !payload.order_id) {
    throw new ApiClientError(422, "ORDER_ID_REQUIRED", "出租操作必须填写或关联 order_id")
  }

  const rule = VALID_TRANSITIONS[payload.action]
  if (!rule.allowed.includes(garment.status)) {
    throw new ApiClientError(
      409,
      "INVALID_TRANSITION",
      `当前状态为「${garment.status}」，不允许执行「${payload.action}」。允许起始状态：${rule.allowed.join(" / ")}`,
    )
  }

  garment.status = rule.next
  const hist = ensureGarmentHistory(garment)
  hist.push({
    event_id: nextEventId++,
    garment_id: garment.garment_id,
    order_id: payload.order_id ?? null,
    event_type: payload.action,
    occurred_at: payload.occurred_at,
    detail_json: { source: "mobile_scan", event_id: payload.event_id },
  })

  // 如果执行 RETURN 且关联了某个在租/逾期订单，顺带同步更新该订单状态
  if (payload.action === "RETURN") {
    const openOrder = mockOrders.find(
      (o) =>
        (payload.order_id ? o.order_id === payload.order_id : true) &&
        (o.status === "ACTIVE" || o.status === "OVERDUE") &&
        (o.items ?? []).some((it) => it.garment_id === garment.garment_id),
    )
    if (openOrder) {
      openOrder.status = "COMPLETED"
      openOrder.returned_at = payload.occurred_at
    }
  }

  const rev = triggerMockRealtimeMutation(`扫码 ${payload.action}`)
  const resp: ScanEventResponse = {
    event_id: payload.event_id,
    duplicate: false,
    garment_id: garment.garment_id,
    garment_code: garment.garment_code,
    action: payload.action,
    status: garment.status,
    order_id: payload.order_id ?? null,
    revision: rev,
    processed_at: toShanghaiISO(new Date()),
    message: `${garment.garment_code} 已完成操作，当前状态更新为 ${garment.status}`,
  }
  processedScanEvents.set(payload.event_id, resp)
  return resp
}

export function mockQueryAssistant(question: string): AssistantResponse {
  const q = question.trim()

  if (q.includes("收入") || q.includes("30 天") || q.includes("营收")) {
    const trend = mockGetTrend({ granularity: "day", metric: "revenue_cents" })
    const totalRev = trend.points.reduce((sum, p) => sum + p.revenue_cents, 0)
    const totalOrders = trend.points.reduce((sum, p) => sum + p.order_count, 0)
    return {
      answer: `最近 30 天累计租赁订单 ${totalOrders} 单，实现租赁收入 ¥${(totalRev / 100).toLocaleString("zh-CN", { minimumFractionDigits: 2 })}，客单价约 ¥${(totalRev / Math.max(1, totalOrders) / 100).toFixed(2)}。6 月毕业季带动整体走势上行，周末订单明显高于工作日。`,
      intent: "revenue_trend_summary",
      filters: { window: "last_30_days", metric: "revenue_cents", granularity: "day" },
      chart_type: "line",
      chart_data: {
        kpis: [
          { label: "近 30 天订单", value: `${totalOrders} 单` },
          { label: "近 30 天收入", value: `¥${(totalRev / 100).toLocaleString("zh-CN", { minimumFractionDigits: 0 })}` },
        ],
        labels: trend.points.slice(-14).map((p) => p.period.slice(5)),
        series: [
          {
            name: "日租赁收入（元）",
            data: trend.points.slice(-14).map((p) => Math.round(p.revenue_cents / 100)),
          },
        ],
      },
      trace: {
        reason: "命中时间范围与收入指标关键词，路由至趋势汇总查询",
        confidence: 0.94,
        elapsed_ms: 186,
        fallback: false,
      },
      revision: currentRevision,
    }
  }

  if (q.includes("最多") || q.includes("排行") || q.includes("哪类")) {
    const rank = mockGetCategoryRank({ metric: "rental_count", limit: 6 })
    const top = rank.items[0]
    return {
      answer: `历史全量统计中，「${top.type_name}」与「${rank.items[1]?.type_name}」出租件次位居前二，分别达到 ${top.rental_count} 件次与 ${rank.items[1]?.rental_count} 件次。建议在 5-6 月及 12 月旺季前优先补充高频尺码库存。`,
      intent: "category_rank",
      filters: { metric: "rental_count", limit: 6 },
      chart_type: "bar",
      chart_data: {
        labels: rank.items.map((i) => i.type_name),
        series: [{ name: "出租件次", data: rank.items.map((i) => i.rental_count) }],
      },
      trace: {
        reason: "识别品类排序意图，调用品类排行聚合接口",
        confidence: 0.96,
        elapsed_ms: 142,
        fallback: false,
      },
      revision: currentRevision,
    }
  }

  if (q.includes("利用率") || q.includes("闲置")) {
    const util = mockGetUtilization({ page: 1, page_size: 6 })
    return {
      answer: `当前识别出利用率偏低的单件服装共 ${util.total} 件（展示最低 6 件）。建议针对低周转款式推出套装折扣，或评估是否进入淘汰清单。`,
      intent: "low_utilization_garments",
      filters: { sort: "utilization_asc", limit: 6 },
      chart_type: "table",
      chart_data: {
        columns: [
          { key: "garment_code", label: "服装编码" },
          { key: "type_name", label: "品类" },
          { key: "rented_days", label: "已租天数" },
          { key: "utilization", label: "利用率" },
        ],
        rows: util.items.map((it) => ({
          garment_code: it.garment_code,
          type_name: it.type_name,
          rented_days: it.rented_days,
          utilization: `${(it.utilization * 100).toFixed(1)}%`,
        })),
      },
      trace: {
        reason: "命中利用率与低效库存关键词，查询单件利用率升序列表",
        confidence: 0.91,
        elapsed_ms: 164,
        fallback: false,
      },
      revision: currentRevision,
    }
  }

  if (q.includes("预测") || q.includes("四周") || q.includes("未来")) {
    const forecast = mockGetForecast({ type_id: 1, horizon: 4 })
    const sumPred = forecast.points.reduce((s, p) => s + p.predicted_count, 0)
    return {
      answer: `基于 ${forecast.model} 模型预测，未来 4 周「${forecast.type_name}」预计需求约 ${sumPred} 件次（sMAPE ${(Number(forecast.smape) * 100).toFixed(1)}%）。当前可租库存 ${forecast.available_stock} 件，预计库存缺口 ${forecast.predicted_shortage} 件。`,
      intent: "demand_forecast",
      filters: { type_id: 1, type_name: "汉服", horizon: 4 },
      chart_type: "line",
      chart_data: {
        labels: forecast.points.map((p) => p.week.slice(5)),
        series: [
          { name: "预测需求", data: forecast.points.map((p) => p.predicted_count) },
          { name: "预测上限", data: forecast.points.map((p) => p.upper_count) },
        ],
      },
      trace: {
        reason: "识别未来 4 周需求预测意图，路由至时间序列预测结果",
        confidence: 0.93,
        elapsed_ms: 215,
        fallback: false,
      },
      revision: currentRevision,
    }
  }

  if (q.includes("异常") || q.includes("波动")) {
    const anomalies = mockGetAnomalies({ metric: "order_count" })
    return {
      answer: `稳健中位数与 MAD 异常检测共捕获 ${anomalies.items.length} 次显著波动，包括多次非旺季临时大型团体演出高峰，以及强对流天气/门店盘点导致的订单低谷。`,
      intent: "anomaly_detection",
      filters: { metric: "order_count" },
      chart_type: "table",
      chart_data: {
        columns: [
          { key: "date", label: "异常日期" },
          { key: "actual", label: "实际值" },
          { key: "baseline", label: "基线" },
          { key: "score", label: "稳健分数" },
          { key: "reason", label: "异常原因" },
        ],
        rows: anomalies.items.map((a) => ({
          date: a.date,
          actual: a.actual,
          baseline: a.baseline,
          score: a.score,
          reason: a.reason,
        })),
      },
      trace: {
        reason: "识别异常波动意图，查询 MAD 异常检测结果",
        confidence: 0.92,
        elapsed_ms: 158,
        fallback: false,
      },
      revision: currentRevision,
    }
  }

  if (q.includes("一起") || q.includes("搭配") || q.includes("关联")) {
    const assoc = mockGetAssociations({ min_support: 0.02, min_confidence: 0.3 })
    return {
      answer: `Apriori 关联规则挖掘显示，「汉服 → 配饰」（置信度 59.9%，提升度 1.85）与「儿童演出服 → 道具」（置信度 61.2%，提升度 2.52）是最强的跨品类搭配关系，建议在下单和扫码出库环节推荐联动租赁。`,
      intent: "association_rules",
      filters: { min_support: 0.02, min_confidence: 0.3 },
      chart_type: "table",
      chart_data: {
        columns: [
          { key: "rule", label: "搭配规则" },
          { key: "support", label: "支持度" },
          { key: "confidence", label: "置信度" },
          { key: "lift", label: "提升度" },
        ],
        rows: assoc.items.map((r) => ({
          rule: `${r.antecedents.join("+")} → ${r.consequents.join("+")}`,
          support: `${(r.support * 100).toFixed(1)}%`,
          confidence: `${(r.confidence * 100).toFixed(1)}%`,
          lift: r.lift.toFixed(2),
        })),
      },
      trace: {
        reason: "命中搭配与关联规则意图，查询 Apriori 规则表",
        confidence: 0.95,
        elapsed_ms: 134,
        fallback: false,
      },
      revision: currentRevision,
    }
  }

  // 低置信度回退示例（文档第 7.5 节要求不显示空白回答，而是展示候选意图）
  return {
    answer: `当前问题「${q}」的意图置信度偏低，我已为您整理最相关的分析方向。您可以直接点击下方候选意图继续追问，或补充具体时间范围与服装品类。`,
    intent: "clarification_needed",
    filters: { raw_query: q },
    chart_type: "none",
    chart_data: {
      suggestions: [
        "最近 30 天租赁收入怎么样？",
        "哪类服装出租次数最多？",
        "哪些服装利用率偏低？",
        "未来四周汉服需求大概是多少？",
        "最近有没有异常订单波动？",
        "哪些品类经常一起出租？",
      ],
    },
    trace: {
      reason: "未高置信匹配固定经营意图，启用候选意图引导回退",
      confidence: 0.42,
      elapsed_ms: 95,
      fallback: true,
    },
    revision: currentRevision,
  }
}

export function mockGetAnalysisRun(runId: number): AnalysisRunStatus {
  return {
    run_id: runId,
    status: "COMPLETED",
    revision: currentRevision,
    started_at: toShanghaiISO(new Date(Date.now() - 1200)),
    finished_at: toShanghaiISO(new Date()),
  }
}
