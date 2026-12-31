import axios, { AxiosError } from "axios"
import type { ApiErrorBody } from "@/types/api"
import { getAuthToken } from "@/api/token"

export const isMockMode: boolean = import.meta.env.VITE_USE_MOCK === "true"

export const apiClient = axios.create({
  baseURL: "/api/v1",
  timeout: 30000,
})

export class ApiClientError extends Error {
  readonly status: number
  readonly code: string
  readonly details?: Record<string, unknown>

  constructor(status: number, code: string, message: string, details?: Record<string, unknown>) {
    super(message)
    this.name = "ApiClientError"
    this.status = status
    this.code = code
    this.details = details
  }
}

const HTTP_STATUS_FALLBACK: Record<number, string> = {
  400: "请求参数有误，请检查输入内容",
  404: "未找到对应记录，请刷新后重试",
  409: "状态冲突或重复操作，请确认当前业务状态",
  422: "表单字段校验失败，请检查高亮项",
  500: "服务端处理异常，请稍后重试",
}

export function normalizeApiError(error: unknown): ApiClientError {
  if (error instanceof ApiClientError) {
    return error
  }
  if (axios.isAxiosError(error)) {
    const axiosErr = error as AxiosError<Partial<ApiErrorBody>>
    const status = axiosErr.response?.status ?? 0
    const body = axiosErr.response?.data
    if (status === 0) {
      return new ApiClientError(0, "NETWORK_ERROR", "网络连接失败，请检查网络或稍后重试")
    }
    const message =
      (typeof body?.message === "string" && body.message.trim().length > 0
        ? body.message
        : HTTP_STATUS_FALLBACK[status]) ?? `请求失败（HTTP ${status}）`
    const code = typeof body?.code === "string" ? body.code : `HTTP_${status}`
    return new ApiClientError(status, code, message, body?.details)
  }
  if (error instanceof Error) {
    return new ApiClientError(500, "UNKNOWN_ERROR", error.message)
  }
  return new ApiClientError(500, "UNKNOWN_ERROR", "发生未知错误，请重试")
}

apiClient.interceptors.response.use(
  (response) => response,
  (error: unknown) => Promise.reject(normalizeApiError(error)),
)

apiClient.interceptors.request.use((config) => {
  const token = getAuthToken()
  if (token) {
    config.headers.set("Authorization", `Bearer ${token}`)
  }
  return config
})
