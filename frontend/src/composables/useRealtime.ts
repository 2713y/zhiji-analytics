import { onUnmounted } from "vue"
import { isMockMode } from "@/api/client"
import { useDataStore } from "@/stores/data"
import type { AnalysisReadyMessage, DataChangedMessage } from "@/types/api"

type DataChangedHandler = (msg: DataChangedMessage) => void
type AnalysisReadyHandler = (msg: AnalysisReadyMessage) => void

interface Subscriber {
  id: number
  entities?: ReadonlyArray<DataChangedMessage["entities"][number]>
  onDataChanged?: DataChangedHandler
  onAnalysisReady?: AnalysisReadyHandler
}

const MERGE_WINDOW_MS = 300
const FALLBACK_POLL_MS = 20000

let eventSource: EventSource | null = null
let nextSubscriberId = 1
const subscribers = new Map<number, Subscriber>()

let mergeTimer: number | null = null
let pendingDataChanged: DataChangedMessage | null = null
let fallbackPollTimer: number | null = null
let initialized = false

function flushMergedDataChanged() {
  mergeTimer = null
  const msg = pendingDataChanged
  pendingDataChanged = null
  if (!msg) return

  const store = useDataStore()
  store.updateRevision(msg.revision)
  store.setAnalysisRunning(true)
  store.setLastEventNotice(
    msg.simulated
      ? `收到模拟 data.changed 事件（版本 v${msg.revision}，Mock 开发模式）`
      : `收到实时更新（版本 v${msg.revision}）`,
  )

  for (const sub of subscribers.values()) {
    if (!sub.onDataChanged) continue
    if (!sub.entities || sub.entities.some((e) => msg.entities.includes(e))) {
      sub.onDataChanged(msg)
    }
  }
}

export function dispatchDataChanged(msg: DataChangedMessage) {
  if (!pendingDataChanged) {
    pendingDataChanged = {
      revision: msg.revision,
      entities: [...msg.entities],
      simulated: msg.simulated,
    }
  } else {
    pendingDataChanged = {
      revision: Math.max(pendingDataChanged.revision, msg.revision),
      entities: Array.from(new Set([...pendingDataChanged.entities, ...msg.entities])),
      simulated: pendingDataChanged.simulated || msg.simulated,
    }
  }

  if (mergeTimer === null) {
    mergeTimer = window.setTimeout(flushMergedDataChanged, MERGE_WINDOW_MS)
  }
}

export function dispatchAnalysisReady(msg: AnalysisReadyMessage) {
  const store = useDataStore()
  store.updateRevision(msg.revision)
  store.setAnalysisRunning(false)
  store.setLastEventNotice(
    msg.simulated
      ? `模拟分析完成（版本 v${msg.revision}，Mock 开发模式）`
      : `智能分析已完成（版本 v${msg.revision}）`,
  )

  for (const sub of subscribers.values()) {
    sub.onAnalysisReady?.(msg)
  }
}

function startFallbackPoll() {
  if (fallbackPollTimer !== null || isMockMode) return
  fallbackPollTimer = window.setInterval(() => {
    const store = useDataStore()
    if (store.realtimeStatus !== "disconnected") return
    dispatchDataChanged({
      revision: store.revision,
      entities: ["dashboard", "orders", "garments", "analytics"],
    })
  }, FALLBACK_POLL_MS)
}

function stopFallbackPoll() {
  if (fallbackPollTimer !== null) {
    window.clearInterval(fallbackPollTimer)
    fallbackPollTimer = null
  }
}

/**
 * 全局唯一的 SSE 连接管理器：
 * - 整个应用只建立一个 EventSource("/api/v1/events/stream")
 * - 合并 300ms 内的连续事件
 * - 仅在连接断开时启用低频兜底轮询
 */
export function ensureRealtimeConnection() {
  if (initialized) return
  initialized = true

  const store = useDataStore()
  if (isMockMode) {
    store.setRealtimeStatus("mock")
    return
  }

  store.setRealtimeStatus("connecting")
  const source = new EventSource("/api/v1/events/stream")
  eventSource = source

  source.onopen = () => {
    store.setRealtimeStatus("connected")
    stopFallbackPoll()
  }

  source.onerror = () => {
    store.setRealtimeStatus("disconnected")
    startFallbackPoll()
  }

  source.addEventListener("data.changed", (event: MessageEvent<string>) => {
    try {
      const payload = JSON.parse(event.data) as DataChangedMessage
      if (typeof payload.revision === "number" && Array.isArray(payload.entities)) {
        dispatchDataChanged(payload)
      }
    } catch {
      // 忽略无法解析的 SSE 帧
    }
  })

  source.addEventListener("analysis.ready", (event: MessageEvent<string>) => {
    try {
      const payload = JSON.parse(event.data) as AnalysisReadyMessage
      if (typeof payload.revision === "number" && Array.isArray(payload.algorithms)) {
        dispatchAnalysisReady(payload)
      }
    } catch {
      // 忽略无法解析的 SSE 帧
    }
  })
}

export function closeRealtimeConnection() {
  if (mergeTimer !== null) {
    window.clearTimeout(mergeTimer)
    mergeTimer = null
  }
  stopFallbackPoll()
  if (eventSource) {
    eventSource.close()
    eventSource = null
  }
  initialized = false
}

export interface UseRealtimeOptions {
  entities?: ReadonlyArray<DataChangedMessage["entities"][number]>
  onDataChanged?: DataChangedHandler
  onAnalysisReady?: AnalysisReadyHandler
}

export function useRealtime(options: UseRealtimeOptions) {
  ensureRealtimeConnection()
  const id = nextSubscriberId++
  subscribers.set(id, {
    id,
    entities: options.entities,
    onDataChanged: options.onDataChanged,
    onAnalysisReady: options.onAnalysisReady,
  })

  const unsubscribe = () => {
    subscribers.delete(id)
  }

  onUnmounted(unsubscribe)

  return {
    unsubscribe,
  }
}
