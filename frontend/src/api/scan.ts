import { apiClient, isMockMode } from "@/api/client"
import { mockSubmitScanEvent } from "@/api/mock/store"
import type { ScanEventRequest, ScanEventResponse } from "@/types/api"

export async function submitScanEvent(payload: ScanEventRequest): Promise<ScanEventResponse> {
  if (isMockMode) {
    return mockSubmitScanEvent(payload)
  }
  const response = await apiClient.post<ScanEventResponse>("/scan-events", payload)
  return response.data
}
