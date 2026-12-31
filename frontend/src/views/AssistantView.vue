<script setup lang="ts">
import { nextTick, ref } from "vue"
import type { EChartsOption } from "echarts"
import { queryAssistant } from "@/api/analytics"
import { normalizeApiError } from "@/api/client"
import EChart from "@/components/charts/EChart.vue"
import PageHeader from "@/components/PageHeader.vue"
import { BAR_ITEM_STYLE, baseAxisConfig, CHART_COLORS } from "@/styles/charts"
import type { AssistantResponse } from "@/types/api"

interface ChatTurn {
  id: number
  role: "user" | "assistant"
  text: string
  response?: AssistantResponse
  error?: string
  showTrace?: boolean
}

const RECOMMENDED_QUESTIONS: readonly string[] = [
  "最近 30 天租赁收入怎么样？",
  "哪类服装出租次数最多？",
  "哪些服装利用率偏低？",
  "未来四周汉服需求大概是多少？",
  "最近有没有异常订单波动？",
  "哪些品类经常一起出租？",
]

const inputQuestion = ref("")
const submitting = ref(false)
const streamRef = ref<HTMLElement | null>(null)
let nextTurnId = 1

const messages = ref<ChatTurn[]>([
  {
    id: nextTurnId++,
    role: "assistant",
    text: "你好，我是织机中文经营分析助手。你可以直接点击下方推荐问题，或输入中文查询收入走势、品类排行、低利用率库存、未来四周需求预测、异常波动和服装搭配规则。",
  },
])

function buildChartOption(resp: AssistantResponse): EChartsOption | null {
  if (resp.chart_type !== "line" && resp.chart_type !== "bar") return null
  const cd = resp.chart_data
  if (!cd?.labels || !cd.series || cd.series.length === 0) return null

  return {
    color: [...CHART_COLORS],
    grid: { left: 52, right: 20, top: 34, bottom: 32 },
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
      data: cd.labels,
      ...baseAxisConfig,
    },
    yAxis: {
      type: "value",
      ...baseAxisConfig,
    },
    series: cd.series.slice(0, 4).map((s, idx) =>
      resp.chart_type === "bar"
        ? {
            name: s.name,
            type: "bar" as const,
            barMaxWidth: 28,
            itemStyle: {
              color: CHART_COLORS[idx % CHART_COLORS.length],
              ...BAR_ITEM_STYLE,
            },
            data: s.data,
          }
        : {
            name: s.name,
            type: "line" as const,
            smooth: 0.25,
            lineStyle: { width: 2.5, color: CHART_COLORS[idx % CHART_COLORS.length] },
            itemStyle: { color: CHART_COLORS[idx % CHART_COLORS.length] },
            data: s.data,
          },
    ),
  }
}

async function scrollToBottom() {
  await nextTick()
  if (streamRef.value) {
    streamRef.value.scrollTop = streamRef.value.scrollHeight
  }
}

async function ask(questionText?: string) {
  const q = (questionText ?? inputQuestion.value).trim()
  if (!q || submitting.value) return

  inputQuestion.value = ""
  messages.value.push({
    id: nextTurnId++,
    role: "user",
    text: q,
  })
  await scrollToBottom()

  submitting.value = true
  try {
    const resp = await queryAssistant(q)
    messages.value.push({
      id: nextTurnId++,
      role: "assistant",
      text: resp.answer || "已收到您的提问，但未返回具体说明，请尝试选择下方推荐问题。",
      response: resp,
      showTrace: Boolean(resp.trace.fallback),
    })
  } catch (err) {
    messages.value.push({
      id: nextTurnId++,
      role: "assistant",
      text: "",
      error: normalizeApiError(err).message,
    })
  } finally {
    submitting.value = false
    await scrollToBottom()
  }
}
</script>

<template>
  <div class="assistant-page">
    <PageHeader
      title="中文分析助手"
      subtitle="用自然中文提问演出服装租赁经营数据，自动呈现指标、图表、表格与路由分析依据"
    />

    <section class="zhiji-card chat-shell">
      <!-- 对话区 -->
      <div ref="streamRef" class="chat-stream">
        <div
          v-for="turn in messages"
          :key="turn.id"
          class="chat-row"
          :class="`role-${turn.role}`"
        >
          <div class="chat-bubble">
            <div v-if="turn.error" class="err-box">
              <span class="zhiji-badge-yellow">查询失败</span>
              <p>{{ turn.error }}</p>
            </div>

            <template v-else>
              <p class="answer-text">{{ turn.text }}</p>

              <!-- KPI 摘要 -->
              <div
                v-if="turn.response?.chart_data?.kpis?.length"
                class="kpi-strip"
              >
                <div
                  v-for="kpi in turn.response.chart_data.kpis"
                  :key="kpi.label"
                  class="kpi-pill"
                >
                  <span class="kpi-pill-label">{{ kpi.label }}</span>
                  <strong class="kpi-pill-val tabular-nums">{{ kpi.value }}</strong>
                </div>
              </div>

              <!-- ECharts 折线/柱状图（严格结构化渲染，不执行后端 JS） -->
              <div
                v-if="turn.response && buildChartOption(turn.response)"
                class="assistant-chart"
              >
                <EChart :option="buildChartOption(turn.response)!" height="270px" />
              </div>

              <!-- 表格展示 -->
              <div
                v-if="
                  turn.response?.chart_type === 'table' &&
                  turn.response.chart_data?.columns?.length
                "
                class="assistant-table"
              >
                <el-table :data="turn.response.chart_data.rows ?? []" size="small" border>
                  <el-table-column
                    v-for="col in turn.response.chart_data.columns"
                    :key="col.key"
                    :prop="col.key"
                    :label="col.label"
                  />
                </el-table>
              </div>

              <!-- 低置信度候选意图引导（文档第 7.5 节要求不展示空白回答） -->
              <div
                v-if="turn.response?.chart_data?.suggestions?.length"
                class="suggestions-box"
              >
                <div class="sugg-title">您可以点击以下候选意图继续分析：</div>
                <div class="sugg-buttons">
                  <button
                    v-for="s in turn.response.chart_data.suggestions"
                    :key="s"
                    type="button"
                    class="quick-chip"
                    @click="ask(s)"
                  >
                    {{ s }}
                  </button>
                </div>
              </div>

              <!-- 可展开分析依据 -->
              <div v-if="turn.response" class="trace-section">
                <button
                  type="button"
                  class="trace-toggle"
                  @click="turn.showTrace = !turn.showTrace"
                >
                  {{ turn.showTrace ? "收起分析依据 ▲" : "展开分析依据 ▼" }}
                </button>

                <div v-if="turn.showTrace" class="trace-panel">
                  <div class="trace-grid">
                    <div>
                      <span class="t-k">识别意图</span>
                      <span class="t-v">{{ turn.response.intent }}</span>
                    </div>
                    <div>
                      <span class="t-k">数据版本</span>
                      <span class="t-v">v{{ turn.response.revision }}</span>
                    </div>
                    <div>
                      <span class="t-k">耗时</span>
                      <span class="t-v">
                        {{ turn.response.trace.elapsed_ms !== undefined ? `${turn.response.trace.elapsed_ms} ms` : "—" }}
                      </span>
                    </div>
                    <div>
                      <span class="t-k">是否回退</span>
                      <span class="t-v">{{ turn.response.trace.fallback ? "是（低置信引导）" : "否" }}</span>
                    </div>
                    <div class="span-2">
                      <span class="t-k">路由原因</span>
                      <span class="t-v">
                        {{ turn.response.trace.reason ?? "规则路由" }}
                        <template v-if="turn.response.trace.confidence !== undefined">
                          （置信度 {{ (turn.response.trace.confidence * 100).toFixed(0) }}%）
                        </template>
                      </span>
                    </div>
                    <div class="span-2">
                      <span class="t-k">筛选参数</span>
                      <code class="t-code">{{ JSON.stringify(turn.response.filters) }}</code>
                    </div>
                  </div>
                </div>
              </div>
            </template>
          </div>
        </div>

        <div v-if="submitting" class="chat-row role-assistant">
          <div class="chat-bubble loading-bubble">正在检索经营数据并生成分析结论…</div>
        </div>
      </div>

      <!-- 推荐问题快捷按钮 -->
      <div class="quick-bar">
        <span class="quick-label">推荐问题：</span>
        <button
          v-for="q in RECOMMENDED_QUESTIONS"
          :key="q"
          type="button"
          class="quick-chip"
          :disabled="submitting"
          @click="ask(q)"
        >
          {{ q }}
        </button>
      </div>

      <!-- 输入框与发送按钮 -->
      <div class="composer">
        <el-input
          v-model="inputQuestion"
          placeholder="请输入中文经营问题，例如：最近 30 天租赁收入怎么样？"
          size="large"
          clearable
          :disabled="submitting"
          @keyup.enter="ask()"
        />
        <el-button
          type="primary"
          size="large"
          :loading="submitting"
          @click="ask()"
        >
          发送提问
        </el-button>
      </div>
    </section>
  </div>
</template>

<style scoped>
.assistant-page {
  display: flex;
  flex-direction: column;
}

.chat-shell {
  display: flex;
  flex-direction: column;
  gap: 14px;
  min-height: calc(100vh - 196px);
}

.chat-stream {
  flex: 1;
  min-height: 360px;
  max-height: 60vh;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding: 12px;
  background: var(--paper);
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
}

.chat-row {
  display: flex;
}

.role-user {
  justify-content: flex-end;
}

.role-assistant {
  justify-content: flex-start;
}

.chat-bubble {
  max-width: min(820px, 92%);
  padding: 14px 16px;
  border-radius: var(--radius-md);
  border: 1px solid var(--line-strong);
  line-height: 1.65;
  font-size: 14px;
}

.role-user .chat-bubble {
  background: var(--rust);
  color: var(--cream);
  border-color: var(--ink);
}

.role-assistant .chat-bubble {
  background: var(--white);
  color: var(--ink);
}

.loading-bubble {
  color: var(--purple);
  font-style: italic;
}

.answer-text {
  margin: 0;
  white-space: pre-wrap;
}

.err-box {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 6px;
}

.err-box p {
  margin: 0;
  font-size: 13px;
}

.kpi-strip {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  margin-top: 12px;
}

.kpi-pill {
  padding: 8px 12px;
  border-radius: var(--radius-sm);
  background: var(--cream);
  border: 1px solid var(--ink);
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.kpi-pill-label {
  font-size: 11px;
  color: var(--purple);
}

.kpi-pill-val {
  font-size: 16px;
  color: var(--ink);
}

.assistant-chart {
  margin-top: 12px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  padding: 8px;
  background: var(--paper);
}

.assistant-table {
  margin-top: 12px;
}

.suggestions-box {
  margin-top: 12px;
  padding: 10px 12px;
  background: var(--soft-yellow);
  border: 1px solid var(--ink);
  border-radius: var(--radius-sm);
}

.sugg-title {
  font-size: 12px;
  font-weight: 700;
  color: var(--ink);
  margin-bottom: 8px;
}

.sugg-buttons {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.trace-section {
  margin-top: 12px;
  padding-top: 10px;
  border-top: 1px dashed var(--line-strong);
}

.trace-toggle {
  border: none;
  background: transparent;
  color: var(--purple);
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  padding: 0;
}

.trace-panel {
  margin-top: 8px;
  padding: 10px 12px;
  border-radius: var(--radius-sm);
  background: var(--cream);
  border: 1px solid var(--line);
  font-size: 12px;
}

.trace-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px 14px;
}

.span-2 {
  grid-column: span 2;
}

.t-k {
  display: inline-block;
  min-width: 64px;
  color: var(--purple);
  font-weight: 600;
}

.t-v {
  color: var(--ink);
}

.t-code {
  font-family: Consolas, monospace;
  font-size: 12px;
  color: var(--ink);
  background: var(--white);
  padding: 2px 6px;
  border-radius: 4px;
  border: 1px solid var(--line);
}

.quick-bar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.quick-label {
  font-size: 12px;
  font-weight: 700;
  color: var(--purple);
}

.quick-chip {
  padding: 6px 12px;
  border-radius: 999px;
  border: 1px solid var(--line-strong);
  background: var(--cream);
  color: var(--ink);
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  transition: background-color 0.15s ease;
}

.quick-chip:hover:not(:disabled) {
  background: var(--yellow);
}

.quick-chip:disabled {
  opacity: 0.6;
  cursor: not-allowed;
}

.composer {
  display: flex;
  gap: 10px;
}
</style>
