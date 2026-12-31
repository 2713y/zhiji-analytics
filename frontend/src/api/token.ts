/**
 * 演示身份的 JWT 存取：与 axios 拦截器解耦，避免 client ↔ store 循环依赖。
 * 只保存在 localStorage，键名带版本前缀，便于演示沙盒随时重置。
 */

export const TOKEN_STORAGE_KEY = "zhiji.demo.token.v1"

let currentToken: string | null = null

export function getAuthToken(): string | null {
  return currentToken
}

export function setAuthToken(token: string | null): void {
  currentToken = token
  if (typeof window === "undefined") return
  try {
    if (token) {
      window.localStorage.setItem(TOKEN_STORAGE_KEY, token)
    } else {
      window.localStorage.removeItem(TOKEN_STORAGE_KEY)
    }
  } catch {
    // 隐私模式下 localStorage 可能被禁用，退化为仅内存保存
  }
}

export function restoreAuthToken(): string | null {
  if (currentToken) return currentToken
  if (typeof window === "undefined") return null
  try {
    const stored = window.localStorage.getItem(TOKEN_STORAGE_KEY)
    currentToken = stored && stored.trim().length > 0 ? stored : null
  } catch {
    currentToken = null
  }
  return currentToken
}
