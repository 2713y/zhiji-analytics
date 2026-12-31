import { apiClient, isMockMode } from "@/api/client"
import { mockCreateOrder, mockGetOrderDetail, mockGetOrders } from "@/api/mock/store"
import type { Order, OrderCreateRequest, OrderStatus, Page } from "@/types/api"

export interface OrderListParams {
  keyword?: string
  status?: OrderStatus | ""
  start?: string
  end?: string
  category?: string
  page?: number
  page_size?: number
}

export async function getOrders(params: OrderListParams = {}): Promise<Page<Order>> {
  if (isMockMode) {
    return mockGetOrders(params)
  }
  const cleanParams: Record<string, string | number> = {}
  if (params.keyword) cleanParams.keyword = params.keyword
  if (params.status) cleanParams.status = params.status
  if (params.start) cleanParams.start = params.start
  if (params.end) cleanParams.end = params.end
  if (params.category) cleanParams.category = params.category
  if (params.page) cleanParams.page = params.page
  if (params.page_size) cleanParams.page_size = params.page_size

  const response = await apiClient.get<Page<Order>>("/orders", { params: cleanParams })
  return response.data
}

export async function createOrder(payload: OrderCreateRequest): Promise<Order> {
  if (isMockMode) {
    return mockCreateOrder(payload)
  }
  const response = await apiClient.post<Order>("/orders", payload)
  return response.data
}

export async function getOrderDetail(orderId: number): Promise<Order> {
  if (isMockMode) {
    return mockGetOrderDetail(orderId)
  }
  const response = await apiClient.get<Order>(`/orders/${orderId}`)
  return response.data
}
