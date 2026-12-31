import { apiClient, isMockMode } from "@/api/client"
import {
  mockCreateGarment,
  mockGetGarmentHistory,
  mockGetGarmentLabels,
  mockGetGarments,
} from "@/api/mock/store"
import type {
  Garment,
  GarmentCreateRequest,
  GarmentLabelRequest,
  GarmentLabelResponse,
  GarmentSize,
  GarmentStatus,
  InventoryEvent,
  Page,
} from "@/types/api"

export interface GarmentListParams {
  keyword?: string
  type_id?: number
  size?: GarmentSize | ""
  status?: GarmentStatus | ""
  page?: number
  page_size?: number
}

export async function getGarments(params: GarmentListParams = {}): Promise<Page<Garment>> {
  if (isMockMode) {
    return mockGetGarments(params)
  }
  const cleanParams: Record<string, string | number> = {}
  if (params.keyword) cleanParams.keyword = params.keyword
  if (params.type_id) cleanParams.type_id = params.type_id
  if (params.size) cleanParams.size = params.size
  if (params.status) cleanParams.status = params.status
  if (params.page) cleanParams.page = params.page
  if (params.page_size) cleanParams.page_size = params.page_size

  const response = await apiClient.get<Page<Garment>>("/garments", { params: cleanParams })
  return response.data
}

export async function createGarment(payload: GarmentCreateRequest): Promise<Garment> {
  if (isMockMode) {
    return mockCreateGarment(payload)
  }
  const response = await apiClient.post<Garment>("/garments", payload)
  return response.data
}

export async function getGarmentLabels(
  payload: GarmentLabelRequest,
): Promise<GarmentLabelResponse> {
  if (isMockMode) {
    return mockGetGarmentLabels(payload.garment_ids)
  }
  const response = await apiClient.post<GarmentLabelResponse>("/garments/labels", payload)
  return response.data
}

export async function getGarmentHistory(garmentId: number): Promise<InventoryEvent[]> {
  if (isMockMode) {
    return mockGetGarmentHistory(garmentId)
  }
  const response = await apiClient.get<InventoryEvent[] | { items: InventoryEvent[] }>(
    `/garments/${garmentId}/history`,
  )
  return Array.isArray(response.data) ? response.data : response.data.items
}
