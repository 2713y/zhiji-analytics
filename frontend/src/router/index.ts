import { createRouter, createWebHistory, type RouteRecordRaw } from "vue-router"

const routes: RouteRecordRaw[] = [
  {
    path: "/",
    name: "dashboard",
    component: () => import("@/views/DashboardView.vue"),
    meta: { title: "综合驾驶舱", mobileStandalone: false },
  },
  {
    path: "/orders",
    name: "orders",
    component: () => import("@/views/OrdersView.vue"),
    meta: { title: "订单中心", mobileStandalone: false },
  },
  {
    path: "/garments",
    name: "garments",
    component: () => import("@/views/GarmentsView.vue"),
    meta: { title: "服装档案", mobileStandalone: false },
  },
  {
    path: "/insights",
    name: "insights",
    component: () => import("@/views/InsightsView.vue"),
    meta: { title: "智能分析", mobileStandalone: false },
  },
  {
    path: "/assistant",
    name: "assistant",
    component: () => import("@/views/AssistantView.vue"),
    meta: { title: "中文分析助手", mobileStandalone: false },
  },
  {
    path: "/scan",
    name: "scan",
    component: () => import("@/views/ScanView.vue"),
    meta: { title: "手机扫码", mobileStandalone: true },
  },
  {
    // 旧链接或手输地址（如 /dashboard）不再渲染空白壳，直接回到驾驶舱
    path: "/:pathMatch(.*)*",
    redirect: "/",
  },
]

const router = createRouter({
  history: createWebHistory(),
  routes,
})

router.afterEach((to) => {
  const pageTitle = typeof to.meta.title === "string" ? to.meta.title : "综合驾驶舱"
  document.title = `${pageTitle} · 织机`
})

export default router
