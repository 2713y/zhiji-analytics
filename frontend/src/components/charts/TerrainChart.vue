<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from "vue"
import StateBlock from "@/components/StateBlock.vue"
import type { TerrainCellClick, TerrainData, TerrainMetric } from "@/types/api"
import { getTerrainFaceColors, PALETTE } from "@/utils/color"
import {
  formatInteger,
  formatShortDate,
  formatTerrainMetricValue,
  getTerrainMetricLabel,
} from "@/utils/format"

interface Props {
  data: TerrainData | null
  metric: TerrainMetric
  loading?: boolean
  error?: string | null
}

const props = withDefaults(defineProps<Props>(), {
  loading: false,
  error: null,
})

const emit = defineEmits<{
  (e: "cell-click", payload: TerrainCellClick): void
  (e: "retry"): void
}>()

const AXIS_X = 42
const AXIS_Y = 22
const MAX_HEIGHT = 220
const MIN_VISIBLE_HEIGHT = 2.5
// 单元格四角向中心收缩 19%（单侧内缩 0.095，形成清晰柱间缝隙）
const CELL_INSET = 0.095

const easeOutCubic = (t: number): number => 1 - Math.pow(1 - t, 3)

const containerRef = ref<HTMLElement | null>(null)
const containerSize = ref({ width: 960, height: 520 })
let resizeObserver: ResizeObserver | null = null

// 动画状态：key = `${category}::${day}` -> 当前帧高度
const animatedHeights = ref<Record<string, number>>({})
let rafId: number | null = null
let hasCompletedInitialAnim = false

interface HoveredBar {
  key: string
  day: string
  category: string
  value: number
  clientX: number
  clientY: number
}
const hovered = ref<HoveredBar | null>(null)

interface RawCell {
  key: string
  dayIndex: number
  catIndex: number
  day: string
  category: string
  value: number
  normalized: number
  targetHeight: number
}

const matrix = computed<number[][]>(() => {
  if (!props.data) return []
  return props.data.metrics[props.metric] ?? []
})

const maxValue = computed<number>(() => {
  let max = 0
  for (const row of matrix.value) {
    for (const v of row) {
      if (v > max) max = v
    }
  }
  return max
})

const isEmpty = computed<boolean>(() => {
  if (!props.data) return true
  if (props.data.days.length === 0 || props.data.depths.length === 0) return true
  return maxValue.value <= 0
})

// 显式按从远到近（i + j 从大到小）排序的非零柱体列表
const sortedCells = computed<RawCell[]>(() => {
  if (!props.data || maxValue.value <= 0) return []
  const cells: RawCell[] = []
  const { days, depths } = props.data
  const currentMatrix = matrix.value

  for (let j = 0; j < depths.length; j++) {
    const row = currentMatrix[j] ?? []
    for (let i = 0; i < days.length; i++) {
      const val = row[i] ?? 0
      if (val <= 0) continue
      const normalized = val / maxValue.value
      const targetHeight = Math.max(MIN_VISIBLE_HEIGHT, normalized * MAX_HEIGHT)
      cells.push({
        key: `${depths[j]}::${days[i]}`,
        dayIndex: i,
        catIndex: j,
        day: days[i],
        category: depths[j],
        value: val,
        normalized,
        targetHeight,
      })
    }
  }

  // 画家算法：i + j 越大说明越靠后（y 越小），必须先绘制；前排后绘制正确遮挡后排
  cells.sort((a, b) => {
    const depthDiff = b.dayIndex + b.catIndex - (a.dayIndex + a.catIndex)
    if (depthDiff !== 0) return depthDiff
    return a.dayIndex - b.dayIndex
  })
  return cells
})

// 动态计算 SVG 画布尺寸与原点，确保 7/14/30 天时均不重叠、不裁切
const layout = computed(() => {
  const nDays = props.data?.days.length ?? 0
  const nCats = props.data?.depths.length ?? 0
  const leftPad = 148
  const rightPad = 92
  const topPad = MAX_HEIGHT + 56
  const bottomPad = 82

  const minXRaw = -nCats * AXIS_X
  const maxXRaw = nDays * AXIS_X
  const minYRaw = -(nDays + nCats) * AXIS_Y

  const originX = leftPad - minXRaw
  const originY = topPad - minYRaw
  const width = Math.max(680, maxXRaw - minXRaw + leftPad + rightPad)
  const height = Math.max(460, originY + bottomPad)

  return { nDays, nCats, originX, originY, width, height }
})

interface Point2D {
  x: number
  y: number
}

function project(u: number, v: number): Point2D {
  return {
    x: layout.value.originX + (u - v) * AXIS_X,
    y: layout.value.originY - (u + v) * AXIS_Y,
  }
}

function pts(points: Point2D[]): string {
  return points.map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ")
}

interface RenderedBar {
  key: string
  day: string
  category: string
  value: number
  topPoints: string
  leftPoints: string
  rightPoints: string
  topFill: string
  leftFill: string
  rightFill: string
  centerX: number
  topY: number
  ariaLabel: string
}

const renderedBars = computed<RenderedBar[]>(() => {
  const heights = animatedHeights.value
  return sortedCells.value.map((cell) => {
    const h = Math.max(0, heights[cell.key] ?? 0)
    const i = cell.dayIndex
    const j = cell.catIndex

    const fl = project(i + CELL_INSET, j + CELL_INSET)
    const fr = project(i + 1 - CELL_INSET, j + CELL_INSET)
    const br = project(i + 1 - CELL_INSET, j + 1 - CELL_INSET)
    const bl = project(i + CELL_INSET, j + 1 - CELL_INSET)

    const flT: Point2D = { x: fl.x, y: fl.y - h }
    const frT: Point2D = { x: fr.x, y: fr.y - h }
    const brT: Point2D = { x: br.x, y: br.y - h }
    const blT: Point2D = { x: bl.x, y: bl.y - h }

    const colors = getTerrainFaceColors(cell.normalized)
    return {
      key: cell.key,
      day: cell.day,
      category: cell.category,
      value: cell.value,
      topPoints: pts([blT, flT, frT, brT]),
      leftPoints: pts([bl, fl, flT, blT]),
      rightPoints: pts([fl, fr, frT, flT]),
      topFill: colors.top,
      leftFill: colors.left,
      rightFill: colors.right,
      centerX: (flT.x + brT.x) / 2,
      topY: Math.min(flT.y, frT.y, blT.y, brT.y),
      ariaLabel: `${cell.day} ${cell.category} ${getTerrainMetricLabel(props.metric)} ${formatTerrainMetricValue(props.metric, cell.value)}`,
    }
  })
})

// 底面与背墙辅助网格线
const floorGridLines = computed(() => {
  const { nDays, nCats } = layout.value
  const lines: Array<{ x1: number; y1: number; x2: number; y2: number }> = []
  for (let i = 0; i <= nDays; i++) {
    const a = project(i, 0)
    const b = project(i, nCats)
    lines.push({ x1: a.x, y1: a.y, x2: b.x, y2: b.y })
  }
  for (let j = 0; j <= nCats; j++) {
    const a = project(0, j)
    const b = project(nDays, j)
    lines.push({ x1: a.x, y1: a.y, x2: b.x, y2: b.y })
  }
  return lines
})

const zTicks = computed(() => {
  const { nDays, nCats } = layout.value
  const mv = maxValue.value
  const leftCorner = project(0, nCats)
  const backCorner = project(nDays, nCats)
  const rightCorner = project(nDays, 0)
  const ratios = [0, 0.25, 0.5, 0.75, 1]

  return ratios.map((ratio) => {
    const h = ratio * MAX_HEIGHT
    const rawVal = mv * ratio
    let label = "0"
    if (ratio > 0) {
      if (props.metric === "revenue_cents") {
        label = `¥${formatInteger(rawVal / 100)}`
      } else if (props.metric === "utilization") {
        label = `${Math.round(rawVal * 100)}%`
      } else {
        label = formatInteger(rawVal)
      }
    }
    return {
      ratio,
      label,
      axisX: leftCorner.x,
      axisY: leftCorner.y - h,
      wall1: `${leftCorner.x.toFixed(1)},${(leftCorner.y - h).toFixed(1)} ${backCorner.x.toFixed(1)},${(backCorner.y - h).toFixed(1)}`,
      wall2: `${backCorner.x.toFixed(1)},${(backCorner.y - h).toFixed(1)} ${rightCorner.x.toFixed(1)},${(rightCorner.y - h).toFixed(1)}`,
    }
  })
})

const axesGeometry = computed(() => {
  const { nDays, nCats } = layout.value
  const o = project(0, 0)
  const dayEnd = project(nDays, 0)
  const catEnd = project(0, nCats)
  const zBase = project(0, nCats)
  const zTop: Point2D = { x: zBase.x, y: zBase.y - MAX_HEIGHT }
  return { o, dayEnd, catEnd, zBase, zTop }
})

const dayLabels = computed(() => {
  const days = props.data?.days ?? []
  const step = days.length > 20 ? 3 : days.length > 12 ? 2 : 1
  return days.map((day, i) => {
    const p = project(i + 0.5, 0)
    const tickEnd = { x: p.x + 6, y: p.y + 4 }
    const show = i % step === 0 || i === days.length - 1
    return {
      day,
      text: formatShortDate(day),
      show,
      x: p.x,
      y: p.y,
      tickX: tickEnd.x,
      tickY: tickEnd.y,
      labelX: p.x + 12,
      labelY: p.y + 15,
    }
  })
})

const categoryLabels = computed(() => {
  const depths = props.data?.depths ?? []
  return depths.map((cat, j) => {
    const p = project(0, j + 0.5)
    return {
      cat,
      x: p.x,
      y: p.y,
      tickX: p.x - 6,
      tickY: p.y + 4,
      labelX: p.x - 14,
      labelY: p.y + 12,
    }
  })
})

function cancelAnimation() {
  if (rafId !== null) {
    window.cancelAnimationFrame(rafId)
    rafId = null
  }
}

function startHeightAnimation() {
  cancelAnimation()
  const cells = sortedCells.value
  if (cells.length === 0) {
    animatedHeights.value = {}
    return
  }

  const reducedMotion =
    typeof window !== "undefined" &&
    window.matchMedia("(prefers-reduced-motion: reduce)").matches

  if (reducedMotion) {
    const direct: Record<string, number> = {}
    for (const c of cells) {
      direct[c.key] = c.targetHeight
    }
    animatedHeights.value = direct
    hasCompletedInitialAnim = true
    return
  }

  const isFirst = !hasCompletedInitialAnim
  const duration = isFirst ? 760 : 450
  const staggerMs = isFirst ? 22 : 0

  const startMap: Record<string, number> = {}
  const prev = animatedHeights.value
  for (const c of cells) {
    startMap[c.key] = isFirst ? 0 : (prev[c.key] ?? 0)
  }

  const startTime = performance.now()
  const step = (now: number) => {
    let allDone = true
    const nextHeights: Record<string, number> = {}

    for (let idx = 0; idx < cells.length; idx++) {
      const c = cells[idx]
      const delay = isFirst ? Math.min(idx, 24) * staggerMs : 0
      const elapsed = now - startTime - delay
      if (elapsed <= 0) {
        nextHeights[c.key] = startMap[c.key]
        allDone = false
      } else if (elapsed >= duration) {
        nextHeights[c.key] = c.targetHeight
      } else {
        const progress = easeOutCubic(elapsed / duration)
        nextHeights[c.key] =
          startMap[c.key] + (c.targetHeight - startMap[c.key]) * progress
        allDone = false
      }
    }

    animatedHeights.value = nextHeights
    if (!allDone) {
      rafId = window.requestAnimationFrame(step)
    } else {
      rafId = null
      hasCompletedInitialAnim = true
    }
  }

  rafId = window.requestAnimationFrame(step)
}

watch(
  [() => props.data, () => props.metric],
  () => {
    startHeightAnimation()
  },
  { immediate: true },
)

onMounted(() => {
  if (containerRef.value) {
    resizeObserver = new ResizeObserver((entries) => {
      for (const entry of entries) {
        containerSize.value = {
          width: entry.contentRect.width,
          height: entry.contentRect.height,
        }
      }
    })
    resizeObserver.observe(containerRef.value)
  }
})

onUnmounted(() => {
  cancelAnimation()
  if (resizeObserver) {
    resizeObserver.disconnect()
    resizeObserver = null
  }
})

function handleBarEnter(bar: RenderedBar, event: MouseEvent) {
  if (!containerRef.value) return
  const rect = containerRef.value.getBoundingClientRect()
  hovered.value = {
    key: bar.key,
    day: bar.day,
    category: bar.category,
    value: bar.value,
    clientX: event.clientX - rect.left,
    clientY: event.clientY - rect.top,
  }
}

function handleBarMove(event: MouseEvent) {
  if (!hovered.value || !containerRef.value) return
  const rect = containerRef.value.getBoundingClientRect()
  hovered.value = {
    ...hovered.value,
    clientX: event.clientX - rect.left,
    clientY: event.clientY - rect.top,
  }
}

function handleBarFocus(bar: RenderedBar, event: FocusEvent) {
  if (!containerRef.value) return
  const el = event.currentTarget as SVGGElement | null
  const containerRect = containerRef.value.getBoundingClientRect()
  const elRect = el?.getBoundingClientRect()
  hovered.value = {
    key: bar.key,
    day: bar.day,
    category: bar.category,
    value: bar.value,
    clientX: elRect ? elRect.left - containerRect.left + elRect.width / 2 : containerSize.value.width / 2,
    clientY: elRect ? elRect.top - containerRect.top : 80,
  }
}

function handleBarLeave() {
  hovered.value = null
}

function handleBarClick(bar: RenderedBar) {
  emit("cell-click", {
    day: bar.day,
    category: bar.category,
    value: bar.value,
    metric: props.metric,
  })
}

const tooltipStyle = computed(() => {
  if (!hovered.value) return {}
  const tipWidth = 196
  const tipHeight = 96
  const pad = 12
  let left = hovered.value.clientX + 16
  let top = hovered.value.clientY - tipHeight - 10

  if (left + tipWidth + pad > containerSize.value.width) {
    left = Math.max(pad, hovered.value.clientX - tipWidth - 16)
  }
  if (top < pad) {
    top = Math.min(containerSize.value.height - tipHeight - pad, hovered.value.clientY + 16)
  }

  return {
    left: `${Math.round(left)}px`,
    top: `${Math.round(top)}px`,
  }
})
</script>

<template>
  <div ref="containerRef" class="terrain-wrapper">
    <StateBlock
      :loading="loading && !data"
      :error="error"
      :empty="!loading && !error && isEmpty"
      empty-text="当前筛选区间暂无地形图数据"
      @retry="emit('retry')"
    >
      <div class="terrain-scroll">
        <svg
          class="terrain-svg"
          :viewBox="`0 0 ${layout.width} ${layout.height}`"
          :style="{ minWidth: `${Math.min(layout.width, 1360)}px` }"
          role="img"
          aria-label="演出服装租赁动态三维等距矩阵柱体地形图"
        >
          <!-- 图表背景 -->
          <rect
            x="0"
            y="0"
            :width="layout.width"
            :height="layout.height"
            fill="#FFFCF8"
            rx="12"
          />

          <!-- 底面网格 -->
          <g class="terrain-floor-grid">
            <line
              v-for="(line, idx) in floorGridLines"
              :key="`fg-${idx}`"
              :x1="line.x1"
              :y1="line.y1"
              :x2="line.x2"
              :y2="line.y2"
              stroke="rgba(47,35,33,0.12)"
              stroke-width="1"
            />
          </g>

          <!-- 背墙高度辅助线 -->
          <g class="terrain-z-grid">
            <template v-for="tick in zTicks" :key="`z-${tick.ratio}`">
              <polyline
                v-if="tick.ratio > 0"
                :points="tick.wall1"
                fill="none"
                stroke="rgba(47,35,33,0.12)"
                stroke-width="1"
                stroke-dasharray="3 3"
              />
              <polyline
                v-if="tick.ratio > 0"
                :points="tick.wall2"
                fill="none"
                stroke="rgba(47,35,33,0.12)"
                stroke-width="1"
                stroke-dasharray="3 3"
              />
              <line
                :x1="tick.axisX - 5"
                :y1="tick.axisY"
                :x2="tick.axisX"
                :y2="tick.axisY"
                stroke="#2F2321"
                stroke-width="0.8"
              />
              <text
                :x="tick.axisX - 10"
                :y="tick.axisY + 4"
                text-anchor="end"
                fill="#6C627A"
                font-size="11"
              >
                {{ tick.label }}
              </text>
            </template>
          </g>

          <!-- 数值纵轴、日期轴、品类轴 -->
          <g class="terrain-axes">
            <line
              :x1="axesGeometry.zBase.x"
              :y1="axesGeometry.zBase.y"
              :x2="axesGeometry.zTop.x"
              :y2="axesGeometry.zTop.y"
              stroke="#2F2321"
              stroke-width="1"
            />
            <line
              :x1="axesGeometry.o.x"
              :y1="axesGeometry.o.y"
              :x2="axesGeometry.dayEnd.x"
              :y2="axesGeometry.dayEnd.y"
              stroke="#2F2321"
              stroke-width="1"
            />
            <line
              :x1="axesGeometry.o.x"
              :y1="axesGeometry.o.y"
              :x2="axesGeometry.catEnd.x"
              :y2="axesGeometry.catEnd.y"
              stroke="#2F2321"
              stroke-width="1"
            />

            <!-- 轴标题 -->
            <text
              :x="axesGeometry.zTop.x - 10"
              :y="axesGeometry.zTop.y - 12"
              text-anchor="end"
              fill="#2F2321"
              font-size="12"
              font-weight="700"
            >
              {{ getTerrainMetricLabel(metric) }}
            </text>
          </g>

          <!-- 按从远到近排序绘制的三维立方柱（每个面均独立深棕黑描边） -->
          <g class="terrain-bars">
            <g
              v-for="bar in renderedBars"
              :key="bar.key"
              class="terrain-bar"
              :class="{ 'is-hovered': hovered?.key === bar.key }"
              tabindex="0"
              role="button"
              :aria-label="bar.ariaLabel"
              @mouseenter="handleBarEnter(bar, $event)"
              @mousemove="handleBarMove"
              @mouseleave="handleBarLeave"
              @focus="handleBarFocus(bar, $event)"
              @blur="handleBarLeave"
              @click="handleBarClick(bar)"
              @keydown.enter.prevent="handleBarClick(bar)"
              @keydown.space.prevent="handleBarClick(bar)"
            >
              <!-- 左面 -->
              <polygon
                :points="bar.leftPoints"
                :fill="bar.leftFill"
                :stroke="hovered?.key === bar.key ? PALETTE.purple : PALETTE.ink"
                :stroke-width="hovered?.key === bar.key ? 2 : 1.2"
                stroke-linejoin="round"
                vector-effect="non-scaling-stroke"
              />
              <!-- 右面 -->
              <polygon
                :points="bar.rightPoints"
                :fill="bar.rightFill"
                :stroke="hovered?.key === bar.key ? PALETTE.purple : PALETTE.ink"
                :stroke-width="hovered?.key === bar.key ? 2 : 1.2"
                stroke-linejoin="round"
                vector-effect="non-scaling-stroke"
              />
              <!-- 顶面 -->
              <polygon
                :points="bar.topPoints"
                :fill="bar.topFill"
                :stroke="hovered?.key === bar.key ? PALETTE.purple : PALETTE.ink"
                :stroke-width="hovered?.key === bar.key ? 2 : 1.2"
                stroke-linejoin="round"
                vector-effect="non-scaling-stroke"
              />
            </g>
          </g>

          <!-- 日期刻度与文字（#6C627A，绝不倒置） -->
          <g class="terrain-day-labels">
            <template v-for="dl in dayLabels" :key="`d-${dl.day}`">
              <line
                :x1="dl.x"
                :y1="dl.y"
                :x2="dl.tickX"
                :y2="dl.tickY"
                stroke="#2F2321"
                stroke-width="0.8"
              />
              <text
                v-if="dl.show"
                :x="dl.labelX"
                :y="dl.labelY"
                text-anchor="start"
                fill="#6C627A"
                font-size="11"
              >
                {{ dl.text }}
              </text>
            </template>
          </g>

          <!-- 品类刻度与文字（#2F2321，绝不倒置） -->
          <g class="terrain-cat-labels">
            <template v-for="cl in categoryLabels" :key="`c-${cl.cat}`">
              <line
                :x1="cl.x"
                :y1="cl.y"
                :x2="cl.tickX"
                :y2="cl.tickY"
                stroke="#2F2321"
                stroke-width="0.8"
              />
              <text
                :x="cl.labelX"
                :y="cl.labelY"
                text-anchor="end"
                fill="#2F2321"
                font-size="12"
                font-weight="600"
              >
                {{ cl.cat }}
              </text>
            </template>
          </g>
        </svg>
      </div>

      <!-- 色阶图例 -->
      <div class="terrain-legend">
        <span class="legend-caption">高度色阶（低 → 高）</span>
        <div class="legend-scale">
          <span class="legend-swatch" style="background: #F8EBDC"></span>
          <span class="legend-swatch" style="background: #FFD875"></span>
          <span class="legend-swatch" style="background: #AA4F23"></span>
          <span class="legend-swatch" style="background: #2F2321"></span>
        </div>
        <span class="legend-tip">悬停查看明细 · 点击柱体下钻至对应日期与品类订单</span>
      </div>
    </StateBlock>

    <!-- Tooltip（pointer-events: none，靠近右/上边缘自动避让） -->
    <div v-if="hovered" class="terrain-tooltip" :style="tooltipStyle" role="status">
      <div class="tooltip-title">日期：{{ formatShortDate(hovered.day) }}（{{ hovered.day }}）</div>
      <div class="tooltip-row">品类：{{ hovered.category }}</div>
      <div class="tooltip-row">
        {{ getTerrainMetricLabel(metric) }}：<strong>{{ formatTerrainMetricValue(metric, hovered.value) }}</strong>
      </div>
      <div class="tooltip-hint">点击下钻订单明细</div>
    </div>
  </div>
</template>

<style scoped>
.terrain-wrapper {
  position: relative;
  width: 100%;
  background: var(--paper);
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
  overflow: hidden;
}

.terrain-scroll {
  width: 100%;
  overflow-x: auto;
  overflow-y: hidden;
  padding: 6px;
}

.terrain-svg {
  display: block;
  width: 100%;
  height: auto;
  user-select: none;
}

.terrain-bar {
  cursor: pointer;
  outline: none;
}

.terrain-bar:focus-visible polygon {
  stroke: #6C627A;
  stroke-width: 2;
}

.terrain-legend {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
  padding: 10px 14px;
  border-top: 1px solid var(--line);
  background: var(--white);
  font-size: 12px;
  color: var(--purple);
}

.legend-caption {
  font-weight: 600;
  color: var(--ink);
}

.legend-scale {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.legend-swatch {
  display: inline-block;
  width: 26px;
  height: 12px;
  border: 1px solid #2F2321;
}

.legend-tip {
  margin-left: auto;
  color: var(--purple);
}

.terrain-tooltip {
  position: absolute;
  z-index: 20;
  min-width: 176px;
  max-width: 220px;
  padding: 10px 12px;
  background: #2F2321;
  color: #F8EBDC;
  border-radius: 8px;
  border: 1px solid rgba(248, 235, 220, 0.25);
  box-shadow: 0 10px 24px rgba(47, 35, 33, 0.28);
  pointer-events: none;
  font-size: 12px;
  line-height: 1.55;
}

.tooltip-title {
  color: #F8EBDC;
  font-weight: 700;
  margin-bottom: 4px;
}

.tooltip-row {
  color: #FFFFFF;
}

.tooltip-hint {
  margin-top: 4px;
  color: #FFD875;
  font-size: 11px;
}
</style>
