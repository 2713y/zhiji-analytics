import { apiClient, isMockMode } from "@/api/client"
import { mockGetDashboardSummary } from "@/api/mock/store"
import type { DashboardSummary } from "@/types/api"

export interface DashboardSummaryParams {
  start?: string
  end?: string
  type_id?: number
}

export async function getDashboardSummary(
  params: DashboardSummaryParams = {},
): Promise<DashboardSummary> {
  if (isMockMode) {
    return mockGetDashboardSummary(params)
  }
  const response = await apiClient.get<DashboardSummary>("/dashboard/summary", { params })
  return response.data
}
