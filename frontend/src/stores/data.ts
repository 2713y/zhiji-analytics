import { defineStore } from "pinia"
import { ref } from "vue"
import type { GarmentType } from "@/types/api"

export const DEFAULT_GARMENT_TYPES: GarmentType[] = [
  { type_id: 1, type_code: "HF", type_name: "汉服", style: "古风、舞台剧、成人礼", daily_rent_cents: 12000, deposit_cents: 30000 },
  { type_id: 2, type_code: "LF", type_name: "礼服", style: "晚宴、主持、音乐会", daily_rent_cents: 18000, deposit_cents: 50000 },
  { type_id: 3, type_code: "XF", type_name: "西装", style: "正装、主持、合唱", daily_rent_cents: 15000, deposit_cents: 40000 },
  { type_id: 4, type_code: "MZ", type_name: "民族服装", style: "民族舞、节庆演出", daily_rent_cents: 13000, deposit_cents: 35000 },
  { type_id: 5, type_code: "WT", type_name: "舞台服", style: "舞蹈、话剧、群演", daily_rent_cents: 10000, deposit_cents: 25000 },
  { type_id: 6, type_code: "ET", type_name: "儿童演出服", style: "儿童舞、校园演出", daily_rent_cents: 7000, deposit_cents: 15000 },
  { type_id: 7, type_code: "KT", type_name: "卡通人偶服", style: "商演、亲子活动", daily_rent_cents: 20000, deposit_cents: 60000 },
  { type_id: 8, type_code: "JL", type_name: "军旅服", style: "红色剧目、合唱", daily_rent_cents: 9000, deposit_cents: 20000 },
  { type_id: 9, type_code: "PJ", type_name: "配饰", style: "头饰、首饰、帽饰", daily_rent_cents: 3500, deposit_cents: 8000 },
  { type_id: 10, type_code: "DJ", type_name: "道具", style: "手持道具、舞台道具", daily_rent_cents: 4500, deposit_cents: 10000 },
]

export type RealtimeStatus = "connecting" | "connected" | "disconnected" | "mock"

export const useDataStore = defineStore("data", () => {
  const revision = ref<number>(0)
  const lastUpdatedAt = ref<string>("2026-06-30T18:30:00+08:00")
  const realtimeStatus = ref<RealtimeStatus>("connecting")
  const isAnalysisRunning = ref<boolean>(false)
  const garmentTypes = ref<GarmentType[]>([...DEFAULT_GARMENT_TYPES])
  const lastEventNotice = ref<string>("")

  function updateRevision(nextRevision: number, updatedAt?: string) {
    if (nextRevision >= revision.value) {
      revision.value = nextRevision
    }
    if (updatedAt) {
      lastUpdatedAt.value = updatedAt
    } else {
      lastUpdatedAt.value = new Date().toISOString()
    }
  }

  function setRealtimeStatus(status: RealtimeStatus) {
    realtimeStatus.value = status
  }

  function setAnalysisRunning(running: boolean) {
    isAnalysisRunning.value = running
  }

  function setLastEventNotice(notice: string) {
    lastEventNotice.value = notice
  }

  return {
    revision,
    lastUpdatedAt,
    realtimeStatus,
    isAnalysisRunning,
    garmentTypes,
    lastEventNotice,
    updateRevision,
    setRealtimeStatus,
    setAnalysisRunning,
    setLastEventNotice,
  }
})
