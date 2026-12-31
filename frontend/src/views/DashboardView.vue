<script setup lang="ts">
import { computed, onMounted, ref } from "vue"
import { useRouter } from "vue-router"
import type { ECElementEvent, EChartsOption } from "echarts"
import { getCategoryRank, getTerrain, getTrend } from "@/api/analytics"
import { isMockMode, normalizeApiError } from "@/api/client"
import { getDashboardSummary } from "@/api/dashboard"
import { triggerMockRealtimeMutation } from "@/api/mock/store"
import { getOrders } from "@/api/orders"
import EChart from "@/components/charts/EChart.vue"
import TerrainChart from "@/components/charts/TerrainChart.vue"
import FilterBar, { type FilterBarModel } from "@/components/FilterBar.vue"
import MetricCard from "@/components/MetricCard.vue"
import PageHeader from "@/components/PageHeader.vue"
import StateBlock from "@/components/StateBlock.vue"
import { useRealtime } from "@/composables/useRealtime"
import { useDataStore } from "@/stores/data"
import { BAR_ITEM_STYLE, baseAxisConfig, CHART_COLORS, PIE_ITEM_STYLE } from "@/styles/charts"
import type {
  CategoryRankResponse,
  DashboardSummary,
  Granularity,
  Metric,
  Order,
  TerrainCellClick,
  TerrainData,
  TerrainMetric,
  TrendResponse,
} from "@/types/api"
import {
  formatDateTime,
  formatInteger,
  formatMoney,
  ORDER_STATUS_META,
} from "@/utils/format"

const router = useRouter()
const dataStore = useDataStore()

const filter = ref<FilterBarModel>({
  start: "2026-06-01",
  end: "2026-06-30",
  type_id: undefined,
})

const trendGranularity = ref<Granularity>("day")
const trendMetric = ref<Metric>("revenue_cents")
const rankMetric = ref<Metric>("rental_count")
const terrainDays = ref<number>(7)
const terrainMetric = ref<TerrainMetric>("rental_count")

// 各模块独立加载与错误状态
const summary = ref<DashboardSummary | null>(null)
const summaryLoading = ref(false)
const summaryError = ref<string | null>(null)
const totalGarments = computed(() =>
  Object.values(summary.value?.status_distribution ?? {}).reduce((total, count) => total + count, 0),
)

const trend = ref<TrendResponse | null>(null)
const trendLoading = ref(false)
const trendError = ref<string | null>(null)

const categoryRank = ref<CategoryRankResponse | null>(null)
const rankLoading = ref(false)
const rankError = ref<string | null>(null)

const terrain = ref<TerrainData | null>(null)
const terrainLoading = ref(false)
const terrainError = ref<string | null>(null)

const recentOrders = ref<Order[]>([])
const ordersLoading = ref(false)
const ordersError = ref<string | null>(null)

let refreshInFlight = false
let refreshQueued = false

async function fetchSummary() {
  summaryLoading.value = true
  summaryError.value = null
  try {
    const res = await getDashboardSummary({
      start: filter.value.start || undefined,
      end: filter.value.end || undefined,
      type_id: filter.value.type_id,
    })
    summary.value = res
    dataStore.updateRevision(res.revision, res.generated_at)
  } catch (err) {
    summaryError.value = normalizeApiError(err).message
  } finally {
    summaryLoading.value = false
  }
}

async function fetchTrend() {
  trendLoading.value = true
  trendError.value = null
  try {
    const res = await getTrend({
      start: filter.value.start || undefined,
      end: filter.value.end || undefined,
      granularity: trendGranularity.value,
      metric: trendMetric.value,
      type_id: filter.value.type_id,
    })
    trend.value = res
  } catch (err) {
    trendError.value = normalizeApiError(err).message
  } finally {
    trendLoading.value = false
  }
}

async function fetchCategoryRank() {
  rankLoading.value = true
  rankError.value = null
  try {
    const res = await getCategoryRank({
      start: filter.value.start || undefined,
      end: filter.value.end || undefined,
      metric: rankMetric.value,
      limit: 8,
    })
    categoryRank.value = res
  } catch (err) {
    rankError.value = normalizeApiError(err).message
  } finally {
    rankLoading.value = false
  }
}

async function fetchTerrain() {
  terrainLoading.value = true
  terrainError.value = null
  try {
    const res = await getTerrain({
      days: terrainDays.value,
      metric: terrainMetric.value,
    })
    terrain.value = res
    dataStore.updateRevision(res.revision, res.generated_at)
  } catch (err) {
    terrainError.value = normalizeApiError(err).message
  } finally {
    terrainLoading.value = false
  }
}

async function fetchRecentOrders() {
  ordersLoading.value = true
  ordersError.value = null
  try {
    const res = await getOrders({
      start: filter.value.start || undefined,
      end: filter.value.end || undefined,
      page: 1,
      page_size: 6,
    })
    recentOrders.value = res.items
  } catch (err) {
    ordersError.value = normalizeApiError(err).message
  } finally {
    ordersLoading.value = false
  }
}

async function loadAll() {
  if (refreshInFlight) {
    refreshQueued = true
    return
  }
  refreshInFlight = true
  try {
    await Promise.all([
      fetchSummary(),
      fetchTrend(),
      fetchCategoryRank(),
      fetchTerrain(),
      fetchRecentOrders(),
    ])
  } finally {
    refreshInFlight = false
    if (refreshQueued) {
      refreshQueued = false
      void loadAll()
    }
  }
}

function applyQuickRange(days: number) {
  const end = new Date("2026-06-30T12:00:00+08:00")
  const start = new Date(end.getTime() - (days - 1) * 86400_000)
  filter.value = {
    ...filter.value,
    start: start.toISOString().slice(0, 10),
    end: end.toISOString().slice(0, 10),
  }
  void loadAll()
}

function handleResetFilter() {
  filter.value = {
    start: "2026-06-01",
    end: "2026-06-30",
    type_id: undefined,
  }
  void loadAll()
}

function handleTerrainCellClick(payload: TerrainCellClick) {
  void router.push({
    path: "/orders",
    query: {
      start: payload.day,
      end: payload.day,
      category: payload.category,
    },
  })
}

function handleRankBarClick(params: ECElementEvent) {
  if (typeof params.name === "string" && params.name.trim()) {
    void router.push({
      path: "/orders",
      query: {
        start: filter.value.start || undefined,
        end: filter.value.end || undefined,
        category: params.name,
      },
    })
  }
}

function handleMockTerrainPulse() {
  triggerMockRealtimeMutation("驾驶舱手动模拟事件")
}

// 趋势折线图配置
const trendOption = computed<EChartsOption>(() => {
  const points = trend.value?.points ?? []
  const labels = points.map((p) => p.period)
  const isMoney = trendMetric.value === "revenue_cents"
  const metricName =
    trendMetric.value === "revenue_cents"
      ? "租赁收入（元）"
      : trendMetric.value === "order_count"
        ? "订单量（单）"
        : "出租件次（件）"

  const values = points.map((p) =>
    isMoney ? Number((p.revenue_cents / 100).toFixed(2)) : p[trendMetric.value],
  )

  return {
    grid: { left: 56, right: 20, top: 30, bottom: 32 },
    tooltip: {
      trigger: "axis",
      backgroundColor: "#2F2321",
      borderColor: "#2F2321",
      textStyle: { color: "#F8EBDC" },
    },
    xAxis: {
      type: "category",
      data: labels,
      ...baseAxisConfig,
    },
    yAxis: {
      type: "value",
      name: metricName,
      nameTextStyle: { color: "#6C627A", fontSize: 12 },
      ...baseAxisConfig,
    },
    series: [
      {
        name: metricName,
        type: "line",
        smooth: 0.25,
        symbolSize: 7,
        lineStyle: { width: 2.5, color: "#AA4F23" },
        itemStyle: { color: "#AA4F23", borderColor: "#2F2321", borderWidth: 1.5 },
        areaStyle: { color: "rgba(254, 216, 117, 0.28)" },
        data: values,
      },
    ],
  }
})

// 品类排行横向柱状图配置（带 #2F2321 细描边）
const rankOption = computed<EChartsOption>(() => {
  const items = [...(categoryRank.value?.items ?? [])].reverse()
  const isMoney = rankMetric.value === "revenue_cents"
  const values = items.map((item) =>
    isMoney ? Number((item.revenue_cents / 100).toFixed(2)) : item[rankMetric.value],
  )

  return {
    grid: { left: 84, right: 24, top: 14, bottom: 28 },
    tooltip: {
      trigger: "axis",
      axisPointer: { type: "shadow" },
      backgroundColor: "#2F2321",
      borderColor: "#2F2321",
      textStyle: { color: "#F8EBDC" },
    },
    xAxis: {
      type: "value",
      ...baseAxisConfig,
    },
    yAxis: {
      type: "category",
      data: items.map((i) => i.type_name),
      ...baseAxisConfig,
      axisLabel: { color: "#2F2321", fontWeight: 600 },
    },
    series: [
      {
        name: isMoney ? "租赁收入（元）" : rankMetric.value === "order_count" ? "订单量" : "出租件次",
        type: "bar",
        barMaxWidth: 22,
        data: values.map((v, idx) => ({
          value: v,
          itemStyle: {
            color: idx === values.length - 1 ? "#AA4F23" : idx >= values.length - 3 ? "#FFD875" : "#F8EBDC",
            ...BAR_ITEM_STYLE,
          },
        })),
      },
    ],
  }
})

// 库存状态分布环图（各扇区使用 #2F2321 细描边）
const stockOption = computed<EChartsOption>(() => {
  const s = summary.value
  const dist = s?.status_distribution
  const data = dist
    ? [
        { name: "可租", value: dist.AVAILABLE },
        { name: "已出租", value: dist.RENTED },
        { name: "洗护中", value: dist.CLEANING },
        { name: "维修中", value: dist.MAINTENANCE },
        { name: "已报废", value: dist.RETIRED },
      ].filter((d) => d.value > 0)
    : s
      ? [
          { name: "可租", value: s.available_garments },
          { name: "待还/在租", value: s.active_rentals },
          { name: "逾期未还", value: s.overdue_orders },
        ]
      : []

  return {
    color: ["#F8EBDC", "#AA4F23", "#6C627A", "#FFD875", "#2F2321"],
    tooltip: {
      trigger: "item",
      backgroundColor: "#2F2321",
      borderColor: "#2F2321",
      textStyle: { color: "#F8EBDC" },
      formatter: "{b}：{c} 件 ({d}%)",
    },
    legend: {
      bottom: 4,
      textStyle: { color: "#2F2321", fontSize: 12 },
    },
    series: [
      {
        name: "库存状态",
        type: "pie",
        radius: ["45%", "72%"],
        center: ["50%", "44%"],
        itemStyle: PIE_ITEM_STYLE,
        label: { color: "#2F2321", fontSize: 12 },
        data,
      },
    ],
  }
})

// 订阅全局唯一 SSE 管理器，收到 data.changed 后静默平滑刷新
useRealtime({
  entities: ["dashboard", "orders", "garments"],
  onDataChanged: () => {
    void loadAll()
  },
})

onMounted(() => {
  void loadAll()
})
</script>

<template>
  <div class="dashboard-page">
    <PageHeader
      title="综合驾驶舱"
      subtitle="实时追踪演出服装租赁订单、收入、库存健康度与三维品类需求地形"
    >
      <template #actions>
        <el-button-group size="small">
          <el-button @click="applyQuickRange(7)">近 7 天</el-button>
          <el-button @click="applyQuickRange(30)">近 30 天</el-button>
          <el-button @click="applyQuickRange(90)">近 90 天</el-button>
        </el-button-group>
      </template>
    </PageHeader>

    <FilterBar
      v-model="filter"
      @search="loadAll"
      @reset="handleResetFilter"
    />

    <!-- 6 张核心 KPI 卡片 -->
    <section class="kpi-section">
      <StateBlock
        v-if="summaryError && !summary"
        :error="summaryError"
        min-height="120px"
        @retry="fetchSummary"
      />
      <div v-else class="kpi-grid">
        <MetricCard
          title="订单量"
          :value="summary ? formatInteger(summary.order_count) : '—'"
          unit="单"
          :note="summary ? `累计出租 ${formatInteger(summary.rental_count)} 件次` : ''"
          accent="rust"
          :loading="summaryLoading && !summary"
        />
        <MetricCard
          title="租赁收入"
          :value="summary ? formatMoney(summary.revenue_cents) : '—'"
          note="不含押金，单位人民币元"
          accent="ink"
          :loading="summaryLoading && !summary"
        />
        <MetricCard
          title="客单价"
          :value="summary ? formatMoney(summary.average_order_cents) : '—'"
          note="每笔订单平均成交金额"
          accent="yellow"
          :loading="summaryLoading && !summary"
        />
        <MetricCard
          title="可租库存"
          :value="summary ? formatInteger(summary.available_garments) : '—'"
          unit="件"
          note="当前在库可立即可租"
          accent="purple"
          :loading="summaryLoading && !summary"
        />
        <MetricCard
          title="待还数量"
          :value="summary ? formatInteger(summary.active_rentals) : '—'"
          unit="件"
          note="已出库尚在租期内"
          accent="rust"
          :loading="summaryLoading && !summary"
        />
        <MetricCard
          title="逾期数量"
          :value="summary ? formatInteger(summary.overdue_orders) : '—'"
          unit="单"
          note="超过应还时间未归还"
          accent="yellow"
          :loading="summaryLoading && !summary"
        />
      </div>
    </section>

    <!-- 动态等距三维统计地形图（原生 SVG） -->
    <section class="zhiji-card section-gap">
      <div class="zhiji-card-header">
        <div>
          <h2 class="zhiji-card-title">动态统计地形图（日期 × 服装品类）</h2>
          <p class="zhiji-card-subtitle">
            三维等距矩阵立方柱 · 逐面深棕黑描边 · 实时推送触发柱高平滑过渡
          </p>
        </div>

        <div class="controls-row">
          <el-radio-group v-model="terrainDays" size="small" @change="fetchTerrain">
            <el-radio-button :value="7">7 天</el-radio-button>
            <el-radio-button :value="14">14 天</el-radio-button>
            <el-radio-button :value="30">30 天</el-radio-button>
          </el-radio-group>

          <el-radio-group v-model="terrainMetric" size="small" @change="fetchTerrain">
            <el-radio-button value="rental_count">租赁次数</el-radio-button>
            <el-radio-button value="revenue_cents">租赁收入</el-radio-button>
            <el-radio-button value="utilization">利用率</el-radio-button>
          </el-radio-group>

          <el-button
            v-if="isMockMode"
            size="small"
            type="warning"
            @click="handleMockTerrainPulse"
          >
            模拟扫码更新柱高
          </el-button>
        </div>
      </div>

      <TerrainChart
        :data="terrain"
        :metric="terrainMetric"
        :loading="terrainLoading"
        :error="terrainError"
        @cell-click="handleTerrainCellClick"
        @retry="fetchTerrain"
      />
    </section>

    <!-- 趋势折线图 + 库存状态分布 -->
    <section class="two-col-grid section-gap">
      <div class="zhiji-card">
        <div class="zhiji-card-header">
          <div>
            <h2 class="zhiji-card-title">租赁走势分析</h2>
            <p class="zhiji-card-subtitle">按日 / 周 / 月查看收入与单量变化</p>
          </div>
          <div class="controls-row">
            <el-radio-group v-model="trendGranularity" size="small" @change="fetchTrend">
              <el-radio-button value="day">日</el-radio-button>
              <el-radio-button value="week">周</el-radio-button>
              <el-radio-button value="month">月</el-radio-button>
            </el-radio-group>
            <el-select v-model="trendMetric" size="small" style="width: 112px" @change="fetchTrend">
              <el-option label="租赁收入" value="revenue_cents" />
              <el-option label="订单量" value="order_count" />
              <el-option label="出租件次" value="rental_count" />
            </el-select>
          </div>
        </div>

        <StateBlock
          :loading="trendLoading && !trend"
          :error="trendError"
          :empty="!trendLoading && !trendError && (trend?.points.length ?? 0) === 0"
          @retry="fetchTrend"
        >
          <EChart :option="trendOption" height="320px" />
        </StateBlock>
      </div>

      <div class="zhiji-card">
        <div class="zhiji-card-header">
          <div>
            <h2 class="zhiji-card-title">库存状态分布</h2>
            <p class="zhiji-card-subtitle">实时统计在库、出租、洗护与维护占比</p>
          </div>
          <span class="zhiji-badge-cream" :style="{ borderColor: CHART_COLORS[3] }">{{ formatInteger(totalGarments) }} 件在册</span>
        </div>

        <StateBlock
          :loading="summaryLoading && !summary"
          :error="summaryError"
          :empty="!summaryLoading && !summaryError && !summary"
          @retry="fetchSummary"
        >
          <EChart :option="stockOption" height="320px" />
        </StateBlock>
      </div>
    </section>

    <!-- 品类排行横向柱状图 + 最近订单 -->
    <section class="two-col-grid section-gap">
      <div class="zhiji-card">
        <div class="zhiji-card-header">
          <div>
            <h2 class="zhiji-card-title">服装品类排行</h2>
            <p class="zhiji-card-subtitle">点击柱体可直接下钻该品类订单列表</p>
          </div>
          <el-radio-group v-model="rankMetric" size="small" @change="fetchCategoryRank">
            <el-radio-button value="rental_count">件次</el-radio-button>
            <el-radio-button value="revenue_cents">收入</el-radio-button>
            <el-radio-button value="order_count">单量</el-radio-button>
          </el-radio-group>
        </div>

        <StateBlock
          :loading="rankLoading && !categoryRank"
          :error="rankError"
          :empty="!rankLoading && !rankError && (categoryRank?.items.length ?? 0) === 0"
          @retry="fetchCategoryRank"
        >
          <EChart :option="rankOption" height="320px" @chart-click="handleRankBarClick" />
        </StateBlock>
      </div>

      <div class="zhiji-card">
        <div class="zhiji-card-header">
          <div>
            <h2 class="zhiji-card-title">最近租赁订单</h2>
            <p class="zhiji-card-subtitle">扫码出库或新建订单后自动刷新</p>
          </div>
          <el-button size="small" @click="router.push('/orders')">进入订单中心</el-button>
        </div>

        <StateBlock
          :loading="ordersLoading && recentOrders.length === 0"
          :error="ordersError"
          :empty="!ordersLoading && !ordersError && recentOrders.length === 0"
          @retry="fetchRecentOrders"
        >
          <el-table :data="recentOrders" size="small" stripe>
            <el-table-column prop="order_no" label="订单号" min-width="150" />
            <el-table-column prop="customer_name" label="客户" min-width="110" />
            <el-table-column label="状态" width="90">
              <template #default="{ row }">
                <span :class="ORDER_STATUS_META[row.status as keyof typeof ORDER_STATUS_META].badgeClass">
                  {{ ORDER_STATUS_META[row.status as keyof typeof ORDER_STATUS_META].label }}
                </span>
              </template>
            </el-table-column>
            <el-table-column label="租出时间" min-width="130">
              <template #default="{ row }">
                {{ formatDateTime(row.rented_at) }}
              </template>
            </el-table-column>
            <el-table-column label="金额" width="110" align="right">
              <template #default="{ row }">
                <span class="tabular-nums">{{ formatMoney(row.total_cents) }}</span>
              </template>
            </el-table-column>
          </el-table>
        </StateBlock>
      </div>
    </section>
  </div>
</template>

<style scoped>
.dashboard-page {
  display: flex;
  flex-direction: column;
}

.section-gap {
  margin-top: 18px;
}

.kpi-section {
  margin-top: 18px;
}

.kpi-grid {
  display: grid;
  grid-template-columns: repeat(6, minmax(0, 1fr));
  gap: 14px;
}

.controls-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.two-col-grid {
  display: grid;
  grid-template-columns: 1.35fr 1fr;
  gap: 18px;
}

@media (max-width: 1320px) {
  .kpi-grid {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}

@media (max-width: 960px) {
  .two-col-grid {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 640px) {
  .kpi-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>
