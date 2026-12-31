import { apiClient, isMockMode } from "@/api/client"
import {
  mockGetAnalysisRun,
  mockGetAnomalies,
  mockGetAssociations,
  mockGetCategoryRank,
  mockGetForecast,
  mockGetTerrain,
  mockGetTrend,
  mockGetUtilization,
  mockQueryAssistant,
} from "@/api/mock/store"
import type {
  AnalysisRunStatus,
  AnomalyResponse,
  AssistantResponse,
  AssociationResponse,
  CategoryRankResponse,
  ForecastResponse,
  Granularity,
  Metric,
  Page,
  TerrainData,
  TerrainMetric,
  TrendResponse,
  UtilizationItem,
} from "@/types/api"

export interface TrendParams {
  start?: string
  end?: string
  granularity?: Granularity
  metric?: Metric
  type_id?: number
}

export interface CategoryRankParams {
  start?: string
  end?: string
  metric?: Metric
  limit?: number
}

export interface TerrainParams {
  days?: number
  metric?: TerrainMetric
}

export interface UtilizationParams {
  start?: string
  end?: string
  type_id?: number
  page?: number
  page_size?: number
}

export interface ForecastParams {
  type_id?: number
  horizon?: number
}

export interface AssociationParams {
  min_support?: number
  min_confidence?: number
  limit?: number
}

export interface AnomalyParams {
  start?: string
  end?: string
  metric?: Metric
}

export async function getTrend(params: TrendParams = {}): Promise<TrendResponse> {
  if (isMockMode) {
    return mockGetTrend(params)
  }
  const response = await apiClient.get<TrendResponse>("/analytics/trend", { params })
  return response.data
}

export async function getCategoryRank(
  params: CategoryRankParams = {},
): Promise<CategoryRankResponse> {
  if (isMockMode) {
    return mockGetCategoryRank(params)
  }
  const response = await apiClient.get<CategoryRankResponse>("/analytics/category-rank", { params })
  return response.data
}

export async function getTerrain(params: TerrainParams = {}): Promise<TerrainData> {
  if (isMockMode) {
    return mockGetTerrain(params)
  }
  const response = await apiClient.get<TerrainData>("/analytics/terrain", { params })
  return response.data
}

export async function getUtilization(
  params: UtilizationParams = {},
): Promise<Page<UtilizationItem>> {
  if (isMockMode) {
    return mockGetUtilization(params)
  }
  const response = await apiClient.get<Page<UtilizationItem>>("/analytics/utilization", { params })
  return response.data
}

export async function getForecast(params: ForecastParams = {}): Promise<ForecastResponse> {
  if (isMockMode) {
    return mockGetForecast(params)
  }
  const response = await apiClient.get<ForecastResponse>("/analytics/forecast", { params })
  return response.data
}

export async function getAssociations(
  params: AssociationParams = {},
): Promise<AssociationResponse> {
  if (isMockMode) {
    return mockGetAssociations(params)
  }
  const response = await apiClient.get<AssociationResponse>("/analytics/associations", { params })
  return response.data
}

export async function getAnomalies(params: AnomalyParams = {}): Promise<AnomalyResponse> {
  if (isMockMode) {
    return mockGetAnomalies(params)
  }
  const response = await apiClient.get<AnomalyResponse>("/analytics/anomalies", { params })
  return response.data
}

export async function queryAssistant(question: string): Promise<AssistantResponse> {
  if (isMockMode) {
    return mockQueryAssistant(question)
  }
  const response = await apiClient.post<AssistantResponse>("/assistant/query", { question })
  return response.data
}

export async function getAnalysisRun(runId: number): Promise<AnalysisRunStatus> {
  if (isMockMode) {
    return mockGetAnalysisRun(runId)
  }
  const response = await apiClient.get<AnalysisRunStatus>(`/analysis-runs/${runId}`)
  return response.data
}
