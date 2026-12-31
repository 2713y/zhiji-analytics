<script setup lang="ts">
import { computed, onMounted, ref } from "vue"
import { useRouter } from "vue-router"
import type { EChartsOption } from "echarts"
import {
  getAnomalies,
  getAssociations,
  getForecast,
  getUtilization,
} from "@/api/analytics"
import { normalizeApiError } from "@/api/client"
import EChart from "@/components/charts/EChart.vue"
import PageHeader from "@/components/PageHeader.vue"
import StateBlock from "@/components/StateBlock.vue"
import { useRealtime } from "@/composables/useRealtime"
import { useDataStore } from "@/stores/data"
import { baseAxisConfig } from "@/styles/charts"
import type {
  AnomalyResponse,
  AssociationResponse,
  AssociationRule,
  ForecastPoint,
  ForecastResponse,
  Metric,
  UtilizationItem,
} from "@/types/api"
import { formatInteger, formatMoney, formatPercent } from "@/utils/format"

const router = useRouter()
const dataStore = useDataStore()

const activeTab = ref<"forecast" | "associations" | "anomalies" | "utilization">("forecast")

// 1. 需求预测状态
const forecastTypeId = ref<number>(1)
const forecast = ref<ForecastResponse | null>(null)
const shortageRows = ref<ForecastResponse[]>([])
const forecastLoading = ref(false)
const forecastError = ref<string | null>(null)

// 2. 关联规则状态
const minSupport = ref<number>(0.02)
const minConfidence = ref<number>(0.3)
const associations = ref<AssociationResponse | null>(null)
const assocLoading = ref(false)
const assocError = ref<string | null>(null)

// 3. 异常检测状态
const anomalyMetric = ref<Metric>("order_count")
const anomalies = ref<AnomalyResponse | null>(null)
const anomalyLoading = ref(false)
const anomalyError = ref<string | null>(null)

// 4. 服装利用率状态
const utilTypeId = ref<number | undefined>(undefined)
const utilPage = ref(1)
const utilTotal = ref(0)
const utilItems = ref<UtilizationItem[]>([])
const utilLoading = ref(false)
const utilError = ref<string | null>(null)

async function fetchForecast() {
  forecastLoading.value = true
  forecastError.value = null
  try {
    const [selected, ...overview] = await Promise.all([
      getForecast({ type_id: forecastTypeId.value, horizon: 4 }),
      ...dataStore.garmentTypes.slice(0, 6).map((gt) =>
        getForecast({ type_id: gt.type_id, horizon: 4 }),
      ),
    ])
    forecast.value = selected
    shortageRows.value = overview
    dataStore.updateRevision(selected.revision, selected.generated_at)
  } catch (err) {
    forecastError.value = normalizeApiError(err).message
  } finally {
    forecastLoading.value = false
  }
}

async function fetchAssociations() {
  assocLoading.value = true
  assocError.value = null
  try {
    associations.value = await getAssociations({
      min_support: minSupport.value,
      min_confidence: minConfidence.value,
      limit: 20,
    })
  } catch (err) {
    assocError.value = normalizeApiError(err).message
  } finally {
    assocLoading.value = false
  }
}

async function fetchAnomalies() {
  anomalyLoading.value = true
  anomalyError.value = null
  try {
    anomalies.value = await getAnomalies({ metric: anomalyMetric.value })
  } catch (err) {
    anomalyError.value = normalizeApiError(err).message
  } finally {
    anomalyLoading.value = false
  }
}

async function fetchUtilization() {
  utilLoading.value = true
  utilError.value = null
  try {
    const res = await getUtilization({
      type_id: utilTypeId.value,
      page: utilPage.value,
      page_size: 10,
    })
    utilItems.value = res.items
    utilTotal.value = res.total
  } catch (err) {
    utilError.value = normalizeApiError(err).message
  } finally {
    utilLoading.value = false
  }
}

function refreshAllInsights() {
  void Promise.all([
    fetchForecast(),
    fetchAssociations(),
    fetchAnomalies(),
    fetchUtilization(),
  ])
}

// 预测折线图：清晰区分历史实际值、预测值以及上下预测区间
const forecastChartOption = computed<EChartsOption>(() => {
  const f = forecast.value
  if (!f) return {}
  const hist = f.history ?? []
  const pts = f.points ?? []
  const labels = [...hist.map((h) => h.week), ...pts.map((p) => p.week)]
  const histLen = hist.length

  const actualData: Array<number | null> = [
    ...hist.map((h) => h.actual_count),
    ...pts.map(() => null),
  ]
  const predData: Array<number | null> = [
    ...hist.map((h, i) => (i === histLen - 1 ? h.actual_count : null)),
    ...pts.map((p) => p.predicted_count),
  ]
  const upperData: Array<number | null> = [
    ...hist.map(() => null),
    ...pts.map((p) => p.upper_count),
  ]
  const lowerData: Array<number | null> = [
    ...hist.map(() => null),
    ...pts.map((p) => p.lower_count),
  ]

  return {
    grid: { left: 52, right: 24, top: 38, bottom: 36 },
    tooltip: {
      trigger: "axis",
      backgroundColor: "#2F2321",
      borderColor: "#2F2321",
      textStyle: { color: "#F8EBDC" },
    },
    legend: {
      top: 4,
      textStyle: { color: "#2F2321", fontSize: 12 },
    },
    xAxis: {
      type: "category",
      data: labels,
      ...baseAxisConfig,
    },
    yAxis: {
      type: "value",
      name: "周租赁件次",
      nameTextStyle: { color: "#6C627A" },
      ...baseAxisConfig,
    },
    series: [
      {
        name: "历史实际值",
        type: "line",
        data: actualData,
        lineStyle: { color: "#2F2321", width: 2.5 },
        itemStyle: { color: "#2F2321" },
        symbolSize: 7,
      },
      {
        name: "未来 4 周预测",
        type: "line",
        data: predData,
        lineStyle: { color: "#AA4F23", width: 2.5, type: "dashed" },
        itemStyle: { color: "#AA4F23" },
        symbolSize: 8,
      },
      {
        name: "预测上限",
        type: "line",
        data: upperData,
        lineStyle: { color: "#FFD875", width: 1.5, type: "dotted" },
        itemStyle: { color: "#FFD875" },
        areaStyle: { color: "rgba(254, 216, 117, 0.22)" },
      },
      {
        name: "预测下限",
        type: "line",
        data: lowerData,
        lineStyle: { color: "#6C627A", width: 1.5, type: "dotted" },
        itemStyle: { color: "#6C627A" },
      },
    ],
  }
})

function explainRule(rule: AssociationRule): string {
  const ant = rule.antecedents.join("、")
  const con = rule.consequents.join("、")
  return `租「${ant}」的客户同时租「${con}」的置信度为 ${(rule.confidence * 100).toFixed(1)}%，提升度 ${rule.lift.toFixed(2)}`
}

function formatAnomalyValue(metric: Metric, val: number): string {
  return metric === "revenue_cents" ? formatMoney(val) : formatInteger(val)
}

function sumForecastPoints(points: ForecastPoint[]): number {
  return points.reduce((sum, p) => sum + p.predicted_count, 0)
}

function drillAnomalyDate(dateStr: string) {
  void router.push({
    path: "/orders",
    query: { start: dateStr, end: dateStr },
  })
}

useRealtime({
  entities: ["analytics"],
  onAnalysisReady: () => {
    refreshAllInsights()
  },
})

onMounted(() => {
  refreshAllInsights()
})
</script>

<template>
  <div class="insights-page">
    <PageHeader
      title="智能分析"
      subtitle="Holt-Winters 需求预测、库存缺口预警、Apriori 搭配关联规则与 MAD 稳健异常检测"
    />

    <div v-if="dataStore.isAnalysisRunning" class="analysis-running-banner">
      <span class="zhiji-badge-yellow">分析任务运行中</span>
      <span>正在基于最新数据重新分析，完成后将自动刷新预测、关联规则与异常列表…</span>
    </div>

    <section class="zhiji-card">
      <el-tabs v-model="activeTab">
        <!-- Tab 1: 需求预测 -->
        <el-tab-pane label="需求预测与库存缺口" name="forecast">
          <div class="tab-toolbar">
            <div class="toolbar-left">
              <span class="t-label">选择预测品类：</span>
              <el-select
                v-model="forecastTypeId"
                style="width: 168px"
                @change="fetchForecast"
              >
                <el-option
                  v-for="t in dataStore.garmentTypes"
                  :key="t.type_id"
                  :label="t.type_name"
                  :value="t.type_id"
                />
              </el-select>
            </div>

            <div v-if="forecast" class="model-meta">
              <span class="zhiji-badge-cream">模型：{{ forecast.model }}</span>
              <span class="zhiji-badge-cream">
                MAE：{{ forecast.mae === null ? "样本不足" : forecast.mae.toFixed(2) }}
              </span>
              <span class="zhiji-badge-cream">
                sMAPE：{{ formatPercent(forecast.smape, 1) }}
              </span>
            </div>
          </div>

          <StateBlock
            :loading="forecastLoading && !forecast"
            :error="forecastError"
            :empty="!forecastLoading && !forecastError && !forecast"
            @retry="fetchForecast"
          >
            <div class="chart-box">
              <EChart :option="forecastChartOption" height="330px" />
            </div>

            <h3 class="sub-section-title">各核心品类库存缺口评估（未来 4 周）</h3>
            <el-table :data="shortageRows" size="small" stripe>
              <el-table-column prop="type_name" label="品类" width="120" />
              <el-table-column prop="model" label="预测模型" min-width="200" />
              <el-table-column label="当前可租库存" width="120" align="right">
                <template #default="{ row }">{{ formatInteger(row.available_stock) }} 件</template>
              </el-table-column>
              <el-table-column label="未来 4 周预测总量" width="146" align="right">
                <template #default="{ row }">
                  {{ formatInteger(sumForecastPoints(row.points)) }} 件次
                </template>
              </el-table-column>
              <el-table-column label="MAE / sMAPE" width="146" align="right">
                <template #default="{ row }">
                  {{ row.mae === null ? "样本不足" : `${row.mae} / ${formatPercent(row.smape, 1)}` }}
                </template>
              </el-table-column>
              <el-table-column label="预计缺口" width="124" align="center">
                <template #default="{ row }">
                  <span v-if="row.predicted_shortage > 0" class="zhiji-badge-yellow">
                    缺 {{ row.predicted_shortage }} 件
                  </span>
                  <span v-else class="zhiji-badge-cream">库存充足</span>
                </template>
              </el-table-column>
            </el-table>
          </StateBlock>
        </el-tab-pane>

        <!-- Tab 2: 关联规则 -->
        <el-tab-pane label="服装搭配关联规则" name="associations">
          <div class="tab-toolbar">
            <div class="toolbar-left">
              <span class="t-label">最小支持度：</span>
              <el-input-number
                v-model="minSupport"
                :min="0.01"
                :max="0.5"
                :step="0.01"
                size="small"
                @change="fetchAssociations"
              />
              <span class="t-label">最小置信度：</span>
              <el-input-number
                v-model="minConfidence"
                :min="0.1"
                :max="0.95"
                :step="0.05"
                size="small"
                @change="fetchAssociations"
              />
              <el-button size="small" type="primary" @click="fetchAssociations">筛选规则</el-button>
            </div>
          </div>

          <StateBlock
            :loading="assocLoading && !associations"
            :error="assocError"
            :empty="!assocLoading && !assocError && (associations?.items.length ?? 0) === 0"
            empty-text="当前阈值下未挖掘到满足条件的搭配规则，请尝试调低最小支持度或置信度"
            @retry="fetchAssociations"
          >
            <el-table :data="associations?.items ?? []" stripe>
              <el-table-column label="前项品类" width="140">
                <template #default="{ row }">
                  <span class="zhiji-badge-cream">{{ row.antecedents.join(" + ") }}</span>
                </template>
              </el-table-column>
              <el-table-column label="后项品类" width="140">
                <template #default="{ row }">
                  <span class="zhiji-badge-rust">{{ row.consequents.join(" + ") }}</span>
                </template>
              </el-table-column>
              <el-table-column label="支持度" width="104" align="right">
                <template #default="{ row }">{{ formatPercent(row.support, 2) }}</template>
              </el-table-column>
              <el-table-column label="置信度" width="104" align="right">
                <template #default="{ row }">
                  <strong>{{ formatPercent(row.confidence, 1) }}</strong>
                </template>
              </el-table-column>
              <el-table-column label="提升度" width="96" align="right">
                <template #default="{ row }">
                  <span class="zhiji-badge-yellow">{{ row.lift.toFixed(2) }}</span>
                </template>
              </el-table-column>
              <el-table-column label="可读业务解释" min-width="280">
                <template #default="{ row }">{{ explainRule(row) }}</template>
              </el-table-column>
            </el-table>
          </StateBlock>
        </el-tab-pane>

        <!-- Tab 3: 异常检测 -->
        <el-tab-pane label="稳健异常检测" name="anomalies">
          <div class="tab-toolbar">
            <div class="toolbar-left">
              <span class="t-label">检测指标：</span>
              <el-radio-group v-model="anomalyMetric" size="small" @change="fetchAnomalies">
                <el-radio-button value="order_count">订单量</el-radio-button>
                <el-radio-button value="rental_count">出租件次</el-radio-button>
                <el-radio-button value="revenue_cents">租赁收入</el-radio-button>
              </el-radio-group>
            </div>
          </div>

          <StateBlock
            :loading="anomalyLoading && !anomalies"
            :error="anomalyError"
            :empty="!anomalyLoading && !anomalyError && (anomalies?.items.length ?? 0) === 0"
            empty-text="当前时间范围内未检测到显著统计异常"
            @retry="fetchAnomalies"
          >
            <el-table :data="anomalies?.items ?? []" stripe>
              <el-table-column prop="date" label="异常日期" width="124" />
              <el-table-column label="指标" width="104">
                <template #default="{ row }">
                  {{ row.metric === "revenue_cents" ? "租赁收入" : row.metric === "order_count" ? "订单量" : "出租件次" }}
                </template>
              </el-table-column>
              <el-table-column label="实际值" width="120" align="right">
                <template #default="{ row }">
                  <strong>{{ formatAnomalyValue(row.metric, row.actual) }}</strong>
                </template>
              </el-table-column>
              <el-table-column label="星期基线" width="120" align="right">
                <template #default="{ row }">{{ formatAnomalyValue(row.metric, row.baseline) }}</template>
              </el-table-column>
              <el-table-column label="稳健分数 (MAD)" width="136" align="center">
                <template #default="{ row }">
                  <span :class="row.score >= 0 ? 'zhiji-badge-rust' : 'zhiji-badge-purple'">
                    {{ row.score >= 0 ? `+${row.score.toFixed(2)}` : row.score.toFixed(2) }}
                  </span>
                </template>
              </el-table-column>
              <el-table-column prop="reason" label="异常原因说明" min-width="240" />
              <el-table-column label="操作" width="120" fixed="right">
                <template #default="{ row }">
                  <el-button link type="primary" @click="drillAnomalyDate(row.date)">
                    下钻订单
                  </el-button>
                </template>
              </el-table-column>
            </el-table>
          </StateBlock>
        </el-tab-pane>

        <!-- Tab 4: 单件利用率 -->
        <el-tab-pane label="单件服装利用率" name="utilization">
          <div class="tab-toolbar">
            <div class="toolbar-left">
              <span class="t-label">品类筛选：</span>
              <el-select
                v-model="utilTypeId"
                placeholder="全部品类"
                clearable
                style="width: 150px"
                @change="utilPage = 1; fetchUtilization()"
              >
                <el-option
                  v-for="t in dataStore.garmentTypes"
                  :key="t.type_id"
                  :label="t.type_name"
                  :value="t.type_id"
                />
              </el-select>
            </div>
          </div>

          <StateBlock
            :loading="utilLoading && utilItems.length === 0"
            :error="utilError"
            :empty="!utilLoading && !utilError && utilItems.length === 0"
            @retry="fetchUtilization"
          >
            <el-table :data="utilItems" v-loading="utilLoading" stripe>
              <el-table-column prop="garment_code" label="服装编码" min-width="130" />
              <el-table-column prop="type_name" label="品类" width="120" />
              <el-table-column prop="rented_days" label="已租天数" width="110" align="right" />
              <el-table-column prop="available_days" label="可租天数" width="110" align="right" />
              <el-table-column label="利用率" min-width="180">
                <template #default="{ row }">
                  <div class="util-bar-wrap">
                    <div class="util-track">
                      <div
                        class="util-fill"
                        :style="{ width: `${Math.min(100, Math.round(row.utilization * 100))}%` }"
                      />
                    </div>
                    <span class="tabular-nums">{{ formatPercent(row.utilization, 1) }}</span>
                  </div>
                </template>
              </el-table-column>
            </el-table>

            <div class="pager-row">
              <el-pagination
                v-model:current-page="utilPage"
                :page-size="10"
                background
                layout="total, prev, pager, next"
                :total="utilTotal"
                @current-change="fetchUtilization"
              />
            </div>
          </StateBlock>
        </el-tab-pane>
      </el-tabs>
    </section>
  </div>
</template>

<style scoped>
.insights-page {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.analysis-running-banner {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 12px 16px;
  border-radius: var(--radius-md);
  background: var(--soft-yellow);
  border: 1px solid var(--ink);
  color: var(--ink);
  font-size: 13px;
  font-weight: 600;
}

.tab-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
  margin-bottom: 14px;
}

.toolbar-left {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}

.t-label {
  font-size: 13px;
  font-weight: 600;
  color: var(--purple);
}

.model-meta {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.chart-box {
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
  background: var(--paper);
  padding: 10px;
  margin-bottom: 18px;
}

.sub-section-title {
  margin: 0 0 10px;
  font-size: 15px;
  font-weight: 700;
  color: var(--ink);
}

.util-bar-wrap {
  display: flex;
  align-items: center;
  gap: 10px;
}

.util-track {
  flex: 1;
  height: 10px;
  background: var(--cream);
  border: 1px solid var(--ink);
  border-radius: 4px;
  overflow: hidden;
}

.util-fill {
  height: 100%;
  background: var(--rust);
}

.pager-row {
  margin-top: 14px;
  display: flex;
  justify-content: flex-end;
}
</style>
