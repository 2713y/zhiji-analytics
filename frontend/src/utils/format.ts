import type { GarmentStatus, InventoryEventType, OrderStatus, ScanAction, TerrainMetric } from "@/types/api"

export function formatMoney(cents: number): string {
  return new Intl.NumberFormat("zh-CN", {
    style: "currency",
    currency: "CNY",
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  }).format(cents / 100)
}

export function formatInteger(value: number): string {
  return new Intl.NumberFormat("zh-CN").format(Math.round(value))
}

export function formatPercent(ratio: number | null, digits = 1): string {
  if (ratio === null || Number.isNaN(ratio)) {
    return "样本不足"
  }
  return `${(ratio * 100).toFixed(digits)}%`
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return "—"
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  const pad = (n: number) => String(n).padStart(2, "0")
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`
}

export function formatShortDate(dateStr: string): string {
  if (dateStr.length >= 10) {
    return dateStr.slice(5, 10)
  }
  return dateStr
}

export function formatTerrainMetricValue(metric: TerrainMetric, value: number): string {
  if (metric === "revenue_cents") {
    return formatMoney(value)
  }
  if (metric === "utilization") {
    return formatPercent(value, 1)
  }
  return `${formatInteger(value)} 次`
}

export function getTerrainMetricLabel(metric: TerrainMetric): string {
  switch (metric) {
    case "rental_count":
      return "租赁次数"
    case "revenue_cents":
      return "租赁收入"
    case "utilization":
      return "利用率"
  }
}

export const GARMENT_STATUS_META: Record<
  GarmentStatus,
  { label: string; badgeClass: string; desc: string }
> = {
  PENDING: { label: "待入库", badgeClass: "zhiji-badge-yellow", desc: "待扫码入库" },
  AVAILABLE: { label: "可租", badgeClass: "zhiji-badge-cream", desc: "在库可立即出租" },
  RENTED: { label: "已出租", badgeClass: "zhiji-badge-rust", desc: "当前客户在租中" },
  CLEANING: { label: "洗护中", badgeClass: "zhiji-badge-purple", desc: "归还后洗护整烫中" },
  MAINTENANCE: { label: "维修中", badgeClass: "zhiji-badge-yellow", desc: "修补维护中，暂停出租" },
  RETIRED: { label: "已报废", badgeClass: "zhiji-badge-ink", desc: "已下架报废" },
}

export const ORDER_STATUS_META: Record<
  OrderStatus,
  { label: string; badgeClass: string }
> = {
  COMPLETED: { label: "已归还", badgeClass: "zhiji-badge-cream" },
  ACTIVE: { label: "在租中", badgeClass: "zhiji-badge-rust" },
  OVERDUE: { label: "已逾期", badgeClass: "zhiji-badge-yellow" },
}

export const SCAN_ACTION_META: Record<
  ScanAction,
  { label: string; shortDesc: string; needsOrder: boolean }
> = {
  STOCK_IN: { label: "入库", shortDesc: "新购服装建档入库", needsOrder: false },
  CHECK_OUT: { label: "出租", shortDesc: "扫码出库并关联订单", needsOrder: true },
  RETURN: { label: "归还", shortDesc: "客户归还签收", needsOrder: false },
  CLEAN: { label: "送洗", shortDesc: "移交洗护整烫", needsOrder: false },
  CLEAN_DONE: { label: "洗护完成", shortDesc: "质检通过恢复可租", needsOrder: false },
  MAINTENANCE: { label: "维修", shortDesc: "转入修补维护", needsOrder: false },
  RETIRE: { label: "报废", shortDesc: "淘汰下架报废", needsOrder: false },
}

export const EVENT_TYPE_LABEL: Record<InventoryEventType, string> = {
  STOCK_IN: "入库",
  CHECK_OUT: "出租",
  RETURN: "归还",
  CLEAN: "送洗",
  CLEAN_DONE: "洗护完成",
  MAINTENANCE: "维修",
  MAINTENANCE_DONE: "维修完成",
  RETIRE: "报废",
}

export function toShanghaiISO(date: Date): string {
  const pad = (n: number) => String(n).padStart(2, "0")
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}+08:00`
}
