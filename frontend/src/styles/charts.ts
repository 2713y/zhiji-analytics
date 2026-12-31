import type { EChartsOption } from "echarts"

export const CHART_COLORS = [
  "#AA4F23",
  "#FFD875",
  "#6C627A",
  "#2F2321",
  "#F8EBDC",
] as const

export const BAR_ITEM_STYLE = {
  borderColor: "#2F2321",
  borderWidth: 1,
} as const

export const PIE_ITEM_STYLE = {
  borderColor: "#2F2321",
  borderWidth: 1,
} as const

export const baseChartOption: EChartsOption = {
  color: [...CHART_COLORS],
  backgroundColor: "transparent",
  textStyle: {
    color: "#2F2321",
    fontFamily: "Microsoft YaHei, PingFang SC, Noto Sans CJK SC, sans-serif",
  },
  tooltip: {
    backgroundColor: "#2F2321",
    borderColor: "#2F2321",
    textStyle: {
      color: "#F8EBDC",
    },
  },
}

export const baseAxisConfig = {
  axisLine: {
    lineStyle: { color: "rgba(47,35,33,0.42)" },
  },
  axisTick: {
    lineStyle: { color: "rgba(47,35,33,0.42)" },
  },
  axisLabel: {
    color: "#6C627A",
  },
  splitLine: {
    lineStyle: { color: "rgba(47,35,33,0.10)" },
  },
}
