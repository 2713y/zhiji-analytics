import { apiClient, isMockMode } from "@/api/client"
import type { DemoRole, DemoTokenResponse, IdentityResponse } from "@/types/api"

export async function requestDemoToken(role: DemoRole): Promise<DemoTokenResponse> {
  if (isMockMode) {
    return {
      access_token: `mock-${role}`,
      token_type: "bearer",
      role,
      expires_at: new Date(Date.now() + 8 * 3600 * 1000).toISOString(),
      permissions:
        role === "manager"
          ? ["garments:read", "scan:write", "orders:write", "garments:write"]
          : ["garments:read", "scan:write", "orders:write"],
    }
  }
  const response = await apiClient.post<DemoTokenResponse>("/auth/demo-token", { role })
  return response.data
}

export async function fetchIdentity(): Promise<IdentityResponse> {
  if (isMockMode) {
    return {
      role: "viewer",
      authenticated: false,
      subject: null,
      permissions: ["garments:read", "assistant:query"],
      auth_enforced: false,
    }
  }
  const response = await apiClient.get<IdentityResponse>("/auth/me")
  return response.data
}
