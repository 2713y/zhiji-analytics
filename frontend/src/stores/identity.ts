import { defineStore } from "pinia"
import { computed, ref } from "vue"
import { fetchIdentity, requestDemoToken } from "@/api/auth"
import { ApiClientError } from "@/api/client"
import { restoreAuthToken, setAuthToken } from "@/api/token"
import type { DemoRole, IdentityResponse, IdentityRole } from "@/types/api"

export interface RoleMeta {
  label: string
  shortLabel: string
  desc: string
  badgeClass: string
}

export const ROLE_META: Record<IdentityRole, RoleMeta> = {
  viewer: {
    label: "访客（只读）",
    shortLabel: "访客",
    desc: "可浏览全部看板与问数，不能写入任何业务数据",
    badgeClass: "role-viewer",
  },
  staff: {
    label: "店员",
    shortLabel: "店员",
    desc: "可扫码出入库与创建订单",
    badgeClass: "role-staff",
  },
  manager: {
    label: "店长",
    shortLabel: "店长",
    desc: "在店员权限基础上可新建服装档案",
    badgeClass: "role-manager",
  },
  admin: {
    label: "沙盒管理员",
    shortLabel: "管理员",
    desc: "通过 X-Admin-Token 重置演示数据",
    badgeClass: "role-manager",
  },
}

export type SwitchableRole = "viewer" | DemoRole

export const useIdentityStore = defineStore("identity", () => {
  const role = ref<IdentityRole>("viewer")
  const authenticated = ref(false)
  const subject = ref<string | null>(null)
  const permissions = ref<string[]>([])
  const authEnforced = ref(false)
  const switching = ref(false)
  const lastError = ref<string | null>(null)
  const ready = ref(false)

  const meta = computed(() => ROLE_META[role.value])
  const isViewer = computed(() => role.value === "viewer")

  function applyIdentity(identity: IdentityResponse) {
    role.value = identity.role
    authenticated.value = identity.authenticated
    subject.value = identity.subject
    permissions.value = [...identity.permissions]
    authEnforced.value = identity.auth_enforced
  }

  function can(permission: string): boolean {
    return permissions.value.includes(permission)
  }

  async function loadAnonymous() {
    setAuthToken(null)
    applyIdentity(await fetchIdentity())
  }

  async function restore() {
    restoreAuthToken()
    try {
      applyIdentity(await fetchIdentity())
    } catch (error) {
      const apiError = error instanceof ApiClientError ? error : null
      if (apiError && (apiError.status === 401 || apiError.status === 403)) {
        setAuthToken(null)
        await loadAnonymous()
      } else {
        // 后端不可达时保持只读访客视图，不阻塞页面渲染
        applyIdentity({
          role: "viewer",
          authenticated: false,
          subject: null,
          permissions: ["garments:read", "assistant:query"],
          auth_enforced: false,
        })
      }
    } finally {
      ready.value = true
    }
  }

  async function switchTo(next: SwitchableRole) {
    if (switching.value || next === role.value) return
    switching.value = true
    lastError.value = null
    try {
      if (next === "viewer") {
        await loadAnonymous()
      } else {
        const token = await requestDemoToken(next)
        setAuthToken(token.access_token)
        applyIdentity(await fetchIdentity())
      }
    } catch (error) {
      const message =
        error instanceof ApiClientError ? error.message : "演示身份切换失败，请稍后重试"
      lastError.value = message
      setAuthToken(null)
      try {
        await loadAnonymous()
      } catch {
        role.value = "viewer"
      }
    } finally {
      switching.value = false
    }
  }

  return {
    role,
    authenticated,
    subject,
    permissions,
    authEnforced,
    switching,
    lastError,
    ready,
    meta,
    isViewer,
    can,
    restore,
    switchTo,
  }
})
