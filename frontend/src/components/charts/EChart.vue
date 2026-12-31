<script setup lang="ts">
import { onMounted, onUnmounted, ref, watch } from "vue"
import * as echarts from "echarts"
import type { ECElementEvent, ECharts, EChartsOption } from "echarts"
import { baseChartOption } from "@/styles/charts"

interface Props {
  option: EChartsOption
  height?: string
}

const props = withDefaults(defineProps<Props>(), {
  height: "320px",
})

const emit = defineEmits<{
  (e: "chart-click", params: ECElementEvent): void
}>()

const elRef = ref<HTMLDivElement | null>(null)
let chart: ECharts | null = null
let resizeObserver: ResizeObserver | null = null

function renderOption(opt: EChartsOption) {
  if (!chart) return
  chart.setOption(
    {
      ...baseChartOption,
      ...opt,
    },
    { notMerge: true },
  )
}

onMounted(() => {
  if (!elRef.value) return
  chart = echarts.init(elRef.value)
  chart.on("click", (params) => {
    emit("chart-click", params as ECElementEvent)
  })
  renderOption(props.option)

  resizeObserver = new ResizeObserver(() => {
    chart?.resize()
  })
  resizeObserver.observe(elRef.value)
})

watch(
  () => props.option,
  (nextOpt) => {
    renderOption(nextOpt)
  },
  { deep: true },
)

onUnmounted(() => {
  if (resizeObserver) {
    resizeObserver.disconnect()
    resizeObserver = null
  }
  if (chart) {
    chart.dispose()
    chart = null
  }
})
</script>

<template>
  <div ref="elRef" class="zhiji-echart" :style="{ height }" />
</template>

<style scoped>
.zhiji-echart {
  width: 100%;
  min-height: 260px;
}
</style>
