<script setup lang="ts">
import { computed, onMounted, ref } from "vue"
import { useRoute, useRouter } from "vue-router"
import { isMockMode } from "@/api/client"
import { triggerMockRealtimeMutation } from "@/api/mock/store"
import { ensureRealtimeConnection } from "@/composables/useRealtime"
import IdentitySwitcher from "@/components/IdentitySwitcher.vue"
import { useDataStore } from "@/stores/data"
import { useIdentityStore } from "@/stores/identity"

const route = useRoute()
const router = useRouter()
const dataStore = useDataStore()
const identity = useIdentityStore()

const mobileDrawerOpen = ref(false)

const isStandaloneMobile = computed(() => Boolean(route.meta.mobileStandalone))

const navItems = [
  { path: "/", label: "综合驾驶舱", desc: "KPI · 趋势 · 三维地形" },
  { path: "/orders", label: "订单中心", desc: "筛选 · 建单 · 归还" },
  { path: "/garments", label: "服装档案", desc: "库存 · 二维码 · 履历" },
  { path: "/insights", label: "智能分析", desc: "预测 · 关联 · 异常" },
  { path: "/assistant", label: "中文分析助手", desc: "自然语言问答与轨迹" },
  { path: "/scan", label: "手机扫码", desc: "移动端出入库操作" },
]

const realtimeBadge = computed(() => {
  switch (dataStore.realtimeStatus) {
    case "connected":
      return { text: "SSE 实时已连接", cls: "zhiji-badge-cream" }
    case "mock":
      return { text: "Mock 开发模式", cls: "zhiji-badge-yellow" }
    case "disconnected":
      return { text: "SSE 重连中（低频兜底）", cls: "zhiji-badge-yellow" }
    default:
      return { text: "SSE 连接中…", cls: "zhiji-badge-cream" }
  }
})

function goTo(path: string) {
  mobileDrawerOpen.value = false
  if (route.path !== path) {
    void router.push(path)
  }
}

function handleSimulateEvent() {
  triggerMockRealtimeMutation("顶部模拟扫码事件")
}

onMounted(() => {
  void identity.restore()
  if (!isStandaloneMobile.value) {
    ensureRealtimeConnection()
  }
})
</script>

<template>
  <!-- 手机扫码独立极简布局：不加载管理端侧边栏 -->
  <div v-if="isStandaloneMobile" class="standalone-shell">
    <div v-if="isMockMode" class="mock-strip">
      <span>Mock 开发模式（扫码将触发本地模拟状态变更）</span>
      <button type="button" class="strip-link" @click="goTo('/')">返回看板</button>
    </div>
    <div class="mobile-identity-strip">
      <IdentitySwitcher compact />
    </div>
    <router-view />
  </div>

  <!-- 桌面与平板管理端布局 -->
  <div v-else class="app-shell">
    <header class="top-bar">
      <div class="top-left">
        <button
          type="button"
          class="menu-toggle"
          aria-label="展开导航菜单"
          @click="mobileDrawerOpen = true"
        >
          ☰
        </button>
        <div class="brand" @click="goTo('/')">
          <span class="brand-mark" aria-hidden="true">织</span>
          <div class="brand-text">
            <span class="brand-name">织机 · 演出服装租赁经营分析</span>
            <span class="brand-sub">Zhiji Costume Rental Analytics</span>
          </div>
        </div>
      </div>

      <div class="top-right">
        <span v-if="dataStore.lastEventNotice" class="event-notice">
          {{ dataStore.lastEventNotice }}
        </span>
        <IdentitySwitcher />
        <span :class="realtimeBadge.cls">{{ realtimeBadge.text }}</span>
        <el-button
          v-if="isMockMode"
          size="small"
          type="warning"
          @click="handleSimulateEvent"
        >
          模拟 data.changed（Mock）
        </el-button>
      </div>
    </header>

    <div class="app-body">
      <aside class="side-nav" aria-label="主导航">
        <nav class="nav-list">
          <button
            v-for="item in navItems"
            :key="item.path"
            type="button"
            class="nav-item"
            :class="{ active: route.path === item.path }"
            @click="goTo(item.path)"
          >
            <span class="nav-label">{{ item.label }}</span>
            <span class="nav-desc">{{ item.desc }}</span>
          </button>
        </nav>

        <div class="side-footer">
          <div class="palette-bar" title="织机五色视觉体系">
            <span style="background: #2F2321" />
            <span style="background: #AA4F23" />
            <span style="background: #FFD875" />
            <span style="background: #F8EBDC" />
            <span style="background: #6C627A" />
          </div>
          <div class="side-meta tabular-nums">
            契约版本：zhiji-v1<br />
            当前数据：v{{ dataStore.revision }}<br />
            当前身份：{{ identity.meta.shortLabel }}
          </div>
        </div>
      </aside>

      <main class="main-stage">
        <div class="main-container">
          <router-view />
        </div>
      </main>
    </div>

    <el-drawer v-model="mobileDrawerOpen" title="织机导航" direction="ltr" size="250px">
      <nav class="nav-list">
        <button
          v-for="item in navItems"
          :key="`m-${item.path}`"
          type="button"
          class="nav-item"
          :class="{ active: route.path === item.path }"
          @click="goTo(item.path)"
        >
          <span class="nav-label">{{ item.label }}</span>
          <span class="nav-desc">{{ item.desc }}</span>
        </button>
      </nav>
    </el-drawer>
  </div>
</template>

<style scoped>
.standalone-shell {
  min-height: 100vh;
  background: var(--paper);
}

.mock-strip {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 14px;
  background: var(--yellow);
  color: var(--ink);
  border-bottom: 1px solid var(--ink);
  font-size: 12px;
  font-weight: 600;
}

.mobile-identity-strip {
  display: flex;
  justify-content: center;
  padding: 8px 12px 0;
}

.strip-link {
  border: 1px solid var(--ink);
  background: var(--cream);
  color: var(--ink);
  border-radius: 6px;
  padding: 4px 10px;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
}

.app-shell {
  min-height: 100vh;
  display: flex;
  flex-direction: column;
}

.top-bar {
  height: 64px;
  padding: 0 20px;
  background: var(--white);
  border-bottom: 1px solid var(--line-strong);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  position: sticky;
  top: 0;
  z-index: 40;
}

.top-left {
  display: flex;
  align-items: center;
  gap: 12px;
}

.menu-toggle {
  display: none;
  width: 38px;
  height: 38px;
  border-radius: 8px;
  border: 1px solid var(--line-strong);
  background: var(--cream);
  color: var(--ink);
  font-size: 18px;
  cursor: pointer;
}

.brand {
  display: flex;
  align-items: center;
  gap: 10px;
  cursor: pointer;
}

.brand-mark {
  width: 36px;
  height: 36px;
  border-radius: 10px;
  background: var(--rust);
  color: var(--cream);
  border: 1px solid var(--ink);
  display: grid;
  place-items: center;
  font-size: 18px;
  font-weight: 700;
}

.brand-text {
  display: flex;
  flex-direction: column;
}

.brand-name {
  font-size: 16px;
  font-weight: 700;
  color: var(--ink);
  line-height: 1.2;
}

.brand-sub {
  font-size: 11px;
  color: var(--purple);
}

.top-right {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.event-notice {
  font-size: 12px;
  color: var(--purple);
  max-width: 300px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.app-body {
  flex: 1;
  display: flex;
  min-height: calc(100vh - 64px);
}

.side-nav {
  width: 210px;
  flex-shrink: 0;
  background: var(--cream);
  border-right: 1px solid var(--line-strong);
  padding: 16px 12px;
  display: flex;
  flex-direction: column;
  justify-content: space-between;
}

.nav-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.nav-item {
  width: 100%;
  text-align: left;
  padding: 11px 12px;
  border-radius: var(--radius-md);
  border: 1px solid transparent;
  background: transparent;
  cursor: pointer;
  display: flex;
  flex-direction: column;
  gap: 2px;
  transition: background-color 0.16s ease, border-color 0.16s ease;
}

.nav-item:hover {
  background: rgba(255, 252, 248, 0.72);
  border-color: var(--line);
}

.nav-item.active {
  background: var(--white);
  border-color: var(--ink);
  box-shadow: 0 4px 12px rgba(47, 35, 33, 0.08);
}

.nav-label {
  font-size: 14px;
  font-weight: 700;
  color: var(--ink);
}

.nav-item.active .nav-label {
  color: var(--rust);
}

.nav-desc {
  font-size: 11px;
  color: var(--purple);
}

.side-footer {
  padding-top: 14px;
  border-top: 1px solid var(--line);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.palette-bar {
  display: grid;
  grid-template-columns: repeat(5, 1fr);
  height: 10px;
  border: 1px solid var(--ink);
  border-radius: 4px;
  overflow: hidden;
}

.side-meta {
  font-size: 11px;
  color: var(--purple);
  line-height: 1.5;
}

.main-stage {
  flex: 1;
  min-width: 0;
  padding: 18px 20px 28px;
}

.main-container {
  max-width: 1600px;
  margin: 0 auto;
}

@media (max-width: 960px) {
  .menu-toggle {
    display: inline-flex;
    align-items: center;
    justify-content: center;
  }

  .side-nav {
    display: none;
  }

  .event-notice {
    display: none;
  }

  .main-stage {
    padding: 14px 12px 24px;
  }
}
</style>
