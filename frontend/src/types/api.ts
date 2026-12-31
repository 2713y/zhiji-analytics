export type ISODateTime = string
export type ISODate = string

export type OrderStatus = "COMPLETED" | "ACTIVE" | "OVERDUE"

export type GarmentStatus =
  | "PENDING"
  | "AVAILABLE"
  | "RENTED"
  | "CLEANING"
  | "MAINTENANCE"
  | "RETIRED"

export type GarmentSize = "XS" | "S" | "M" | "L" | "XL" | "XXL" | "FREE"

export type Metric = "order_count" | "revenue_cents" | "rental_count"
export type Granularity = "day" | "week" | "month"
export type TerrainMetric = "rental_count" | "revenue_cents" | "utilization"

export type ScanAction =
  | "STOCK_IN"
  | "CHECK_OUT"
  | "RETURN"
  | "CLEAN"
  | "CLEAN_DONE"
  | "MAINTENANCE"
  | "RETIRE"

export type InventoryEventType =
  | "STOCK_IN"
  | "CHECK_OUT"
  | "RETURN"
  | "CLEAN"
  | "CLEAN_DONE"
  | "MAINTENANCE"
  | "MAINTENANCE_DONE"
  | "RETIRE"

export interface Page<T> {
  items: T[]
  total: number
  page: number
  page_size: number
}

export interface ApiErrorBody {
  code: string
  message: string
  details?: Record<string, unknown>
}

export interface RevisionFields {
  revision: number
  generated_at: ISODateTime
}

export interface GarmentType {
  type_id: number
  type_code: string
  type_name: string
  style: string
  daily_rent_cents: number
  deposit_cents: number
}

export interface Garment {
  garment_id: number
  garment_code: string
  public_id: string
  type_id: number
  type_name: string
  size: GarmentSize
  color: string
  status: GarmentStatus
  purchase_date: ISODate
  created_at: ISODateTime
}

export interface GarmentCreateRequest {
  type_id: number
  size: GarmentSize
  color: string
  purchase_date: ISODate
}

export interface OrderItem {
  order_item_id: number
  order_id: number
  garment_id: number
  garment_code: string
  type_name: string
  daily_rent_cents: number
  rental_days: number
  subtotal_cents: number
}

export interface Order {
  order_id: number
  order_no: string
  customer_id: number
  customer_name: string
  status: OrderStatus
  rented_at: ISODateTime
  due_at: ISODateTime
  returned_at: ISODateTime | null
  total_cents: number
  created_at: ISODateTime
  items?: OrderItem[]
}

export interface OrderCreateRequest {
  customer_name: string
  phone: string
  rented_at: ISODateTime
  due_at: ISODateTime
  garment_ids: number[]
}

export interface DashboardSummary extends RevisionFields {
  start: ISODate
  end: ISODate
  order_count: number
  rental_count: number
  revenue_cents: number
  average_order_cents: number
  available_garments: number
  active_rentals: number
  overdue_orders: number
  status_distribution?: Record<GarmentStatus, number>
}

export interface TrendPoint {
  period: string
  order_count: number
  rental_count: number
  revenue_cents: number
}

export interface TrendResponse extends RevisionFields {
  granularity: Granularity
  metric: Metric
  points: TrendPoint[]
}

export interface CategoryRankItem {
  type_id: number
  type_name: string
  order_count: number
  rental_count: number
  revenue_cents: number
}

export interface CategoryRankResponse extends RevisionFields {
  metric: Metric
  items: CategoryRankItem[]
}

export interface TerrainData {
  days: string[]
  depths: string[]
  metrics: Record<string, number[][]>
  revision: number
  generated_at?: ISODateTime
}

export interface TerrainCellClick {
  day: string
  category: string
  value: number
  metric: TerrainMetric
}

export interface UtilizationItem {
  garment_id: number
  garment_code: string
  type_name: string
  rented_days: number
  available_days: number
  utilization: number
}

export interface ForecastPoint {
  week: ISODate
  predicted_count: number
  lower_count: number
  upper_count: number
}

export interface ForecastHistoryPoint {
  week: ISODate
  actual_count: number
}

export interface ForecastResponse extends RevisionFields {
  type_id: number
  type_name: string
  horizon: number
  model: string
  mae: number | null
  smape: number | null
  available_stock: number
  predicted_shortage: number
  history?: ForecastHistoryPoint[]
  points: ForecastPoint[]
}

export interface AssociationRule {
  antecedents: string[]
  consequents: string[]
  support: number
  confidence: number
  lift: number
}

export interface AssociationResponse extends RevisionFields {
  min_support: number
  min_confidence: number
  items: AssociationRule[]
}

export interface AnomalyItem {
  date: ISODate
  metric: Metric
  actual: number
  baseline: number
  score: number
  reason: string
}

export interface AnomalyResponse extends RevisionFields {
  metric: Metric
  items: AnomalyItem[]
}

export interface InventoryEvent {
  event_id: number
  garment_id: number
  order_id: number | null
  event_type: InventoryEventType
  occurred_at: ISODateTime
  detail_json: Record<string, unknown>
}

export interface GarmentLabel {
  garment_id: number
  garment_code: string
  qr_payload: string
  qr_data_url: string
}

export interface GarmentLabelRequest {
  garment_ids: number[]
}

export interface GarmentLabelResponse {
  items: GarmentLabel[]
}

export interface ScanEventRequest {
  event_id: string
  code: string
  action: ScanAction
  order_id?: number
  occurred_at: ISODateTime
}

export interface ScanEventResponse {
  event_id: string
  duplicate: boolean
  garment_id: number
  garment_code: string
  action: ScanAction
  status: GarmentStatus
  order_id: number | null
  revision: number
  processed_at: ISODateTime
  message: string
}

export interface AssistantChartSeries {
  name: string
  data: number[]
}

export interface AssistantChartData {
  labels?: string[]
  series?: AssistantChartSeries[]
  columns?: Array<{ key: string; label: string }>
  rows?: Array<Record<string, string | number>>
  kpis?: Array<{ label: string; value: string }>
  suggestions?: string[]
}

export interface AssistantResponse {
  answer: string
  intent: string
  filters: Record<string, unknown>
  chart_type: "line" | "bar" | "table" | "none"
  chart_data: AssistantChartData | null
  trace: {
    reason?: string
    confidence?: number
    elapsed_ms?: number
    fallback?: boolean
  }
  revision: number
}

export interface AnalysisRunStatus {
  run_id: number
  status: "PENDING" | "RUNNING" | "COMPLETED" | "FAILED"
  revision: number
  started_at: ISODateTime
  finished_at: ISODateTime | null
}

export interface DataChangedMessage {
  revision: number
  entities: Array<"garments" | "orders" | "dashboard" | "analytics">
  simulated?: boolean
}

export interface AnalysisReadyMessage {
  revision: number
  run_id: number
  algorithms: Array<"forecast" | "associations" | "anomalies">
  simulated?: boolean
}

/** 演示沙盒身份：与后端 `ISSUABLE_ROLES` 保持一致。 */
export type DemoRole = "staff" | "manager"
export type IdentityRole = "viewer" | DemoRole | "admin"

export interface DemoTokenResponse {
  access_token: string
  token_type: "bearer"
  role: IdentityRole
  expires_at: ISODateTime
  permissions: string[]
}

export interface IdentityResponse {
  role: IdentityRole
  authenticated: boolean
  subject: string | null
  permissions: string[]
  auth_enforced: boolean
}

export interface DemoScanSample {
  action: ScanAction
  label: string
  code: string
  garment_id: number
  garment_code: string
  public_id: string
  order_id: number | null
  requires_new_order: boolean
  note: string
}

export interface DemoScanSampleResponse {
  items: DemoScanSample[]
  today: string
  fresh_order_due_at: ISODateTime
}
