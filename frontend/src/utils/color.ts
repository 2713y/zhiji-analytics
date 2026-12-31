export interface RGB {
  r: number
  g: number
  b: number
}

export interface TerrainFaceColors {
  base: string
  top: string
  left: string
  right: string
}

export const PALETTE = {
  ink: "#2F2321",
  rust: "#AA4F23",
  cream: "#F8EBDC",
  yellow: "#FFD875",
  purple: "#6C627A",
} as const

interface ColorStop {
  stop: number
  rgb: RGB
}

// 文档第 4.3 节固定色标：0.00 -> #F8EBDC, 0.33 -> #FFD875, 0.66 -> #AA4F23, 1.00 -> #2F2321
const TERRAIN_STOPS: readonly ColorStop[] = [
  { stop: 0.0, rgb: { r: 248, g: 235, b: 220 } },
  { stop: 0.33, rgb: { r: 254, g: 216, b: 117 } },
  { stop: 0.66, rgb: { r: 170, g: 79, b: 35 } },
  { stop: 1.0, rgb: { r: 47, g: 35, b: 33 } },
]

const WHITE_RGB: RGB = { r: 255, g: 255, b: 255 }
const INK_RGB: RGB = { r: 47, g: 35, b: 33 }

function clamp01(value: number): number {
  if (Number.isNaN(value) || value <= 0) return 0
  if (value >= 1) return 1
  return value
}

export function mixRgb(a: RGB, b: RGB, ratio: number): RGB {
  const t = clamp01(ratio)
  return {
    r: Math.round(a.r + (b.r - a.r) * t),
    g: Math.round(a.g + (b.g - a.g) * t),
    b: Math.round(a.b + (b.b - a.b) * t),
  }
}

export function rgbToHex(rgb: RGB): string {
  const toHex = (n: number) => Math.max(0, Math.min(255, Math.round(n))).toString(16).padStart(2, "0")
  return `#${toHex(rgb.r)}${toHex(rgb.g)}${toHex(rgb.b)}`.toUpperCase()
}

export function sampleTerrainBaseRgb(normalizedValue: number): RGB {
  const t = clamp01(normalizedValue)
  for (let i = 0; i < TERRAIN_STOPS.length - 1; i++) {
    const start = TERRAIN_STOPS[i]
    const end = TERRAIN_STOPS[i + 1]
    if (t <= end.stop) {
      const localT = (t - start.stop) / (end.stop - start.stop)
      return mixRgb(start.rgb, end.rgb, localT)
    }
  }
  return TERRAIN_STOPS[TERRAIN_STOPS.length - 1].rgb
}

/**
 * 计算柱体顶面、左面、右面同源明暗填充色：
 * - 顶面 top：基础色向白色混合 18%
 * - 左面 left：基础色
 * - 右面 right：基础色向 #2F2321 混合 28%
 */
export function getTerrainFaceColors(normalizedValue: number): TerrainFaceColors {
  const baseRgb = sampleTerrainBaseRgb(normalizedValue)
  const topRgb = mixRgb(baseRgb, WHITE_RGB, 0.18)
  const rightRgb = mixRgb(baseRgb, INK_RGB, 0.28)
  return {
    base: rgbToHex(baseRgb),
    top: rgbToHex(topRgb),
    left: rgbToHex(baseRgb),
    right: rgbToHex(rightRgb),
  }
}
