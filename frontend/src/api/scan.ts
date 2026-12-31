import { apiClient, isMockMode } from "@/api/client"
import { mockSubmitScanEvent } from "@/api/mock/store"
import type {
  DemoScanSampleResponse,
  ScanEventRequest,
  ScanEventResponse,
} from "@/types/api"

export async function submitScanEvent(payload: ScanEventRequest): Promise<ScanEventResponse> {
  if (isMockMode) {
    return mockSubmitScanEvent(payload)
  }
  const response = await apiClient.post<ScanEventResponse>("/scan-events", payload)
  return response.data
}

/** 读取当前基准数据下可直接提交的演示样本（只读，不改变任何业务状态）。 */
export async function getDemoScanSamples(): Promise<DemoScanSampleResponse> {
  if (isMockMode) {
    return { items: [], today: new Date().toISOString().slice(0, 10), fresh_order_due_at: new Date().toISOString() }
  }
  const response = await apiClient.get<DemoScanSampleResponse>("/scan-events/demo-samples")
  return response.data
}
