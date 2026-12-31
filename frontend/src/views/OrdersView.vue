<script setup lang="ts">
import { onMounted, reactive, ref, watch } from "vue"
import { useRoute, useRouter } from "vue-router"
import { ElMessage } from "element-plus"
import { ApiClientError, normalizeApiError } from "@/api/client"
import { getGarments } from "@/api/garments"
import { createOrder, getOrderDetail, getOrders } from "@/api/orders"
import { submitScanEvent } from "@/api/scan"
import PageHeader from "@/components/PageHeader.vue"
import StateBlock from "@/components/StateBlock.vue"
import { useRealtime } from "@/composables/useRealtime"
import type { Garment, Order, OrderStatus } from "@/types/api"
import {
  formatDateTime,
  formatMoney,
  ORDER_STATUS_META,
  toShanghaiISO,
} from "@/utils/format"

const route = useRoute()
const router = useRouter()

const filters = reactive<{
  keyword: string
  status: OrderStatus | ""
  start: string
  end: string
  category: string
}>({
  keyword: "",
  status: "",
  start: "",
  end: "",
  category: "",
})

const page = ref(1)
const pageSize = ref(10)
const total = ref(0)
const orders = ref<Order[]>([])
const loading = ref(false)
const error = ref<string | null>(null)

// 订单详情抽屉
const detailOpen = ref(false)
const detailLoading = ref(false)
const detailError = ref<string | null>(null)
const activeOrder = ref<Order | null>(null)
const returningItemId = ref<number | null>(null)

// 新建订单对话框
const createOpen = ref(false)
const createSubmitting = ref(false)
const availableGarments = ref<Garment[]>([])
const loadingAvailable = ref(false)
const createErrorBanner = ref<string | null>(null)
const fieldErrors = reactive<Record<string, string>>({})

const createForm = reactive({
  customer_name: "",
  phone: "",
  rented_at: "",
  due_at: "",
  garment_ids: [] as number[],
})

function syncFromRouteQuery() {
  filters.start = typeof route.query.start === "string" ? route.query.start : ""
  filters.end = typeof route.query.end === "string" ? route.query.end : ""
  filters.category = typeof route.query.category === "string" ? route.query.category : ""
  filters.keyword = typeof route.query.keyword === "string" ? route.query.keyword : ""
  const statusQ = typeof route.query.status === "string" ? route.query.status : ""
  if (statusQ === "COMPLETED" || statusQ === "ACTIVE" || statusQ === "OVERDUE") {
    filters.status = statusQ
  } else {
    filters.status = ""
  }
}

async function fetchOrders() {
  loading.value = true
  error.value = null
  try {
    const res = await getOrders({
      keyword: filters.keyword || undefined,
      status: filters.status || undefined,
      start: filters.start || undefined,
      end: filters.end || undefined,
      category: filters.category || undefined,
      page: page.value,
      page_size: pageSize.value,
    })
    orders.value = res.items
    total.value = res.total
  } catch (err) {
    error.value = normalizeApiError(err).message
  } finally {
    loading.value = false
  }
}

function handleSearch() {
  page.value = 1
  void fetchOrders()
}

function handleReset() {
  filters.keyword = ""
  filters.status = ""
  filters.start = ""
  filters.end = ""
  filters.category = ""
  page.value = 1
  void router.replace({ path: "/orders" })
  void fetchOrders()
}

async function openDetail(orderId: number) {
  detailOpen.value = true
  detailLoading.value = true
  detailError.value = null
  activeOrder.value = null
  try {
    activeOrder.value = await getOrderDetail(orderId)
  } catch (err) {
    detailError.value = normalizeApiError(err).message
  } finally {
    detailLoading.value = false
  }
}

function goScanReturn(order: Order) {
  void router.push({
    path: "/scan",
    query: { action: "RETURN", order_id: String(order.order_id) },
  })
}

async function quickReturnGarment(order: Order, garmentCode: string, itemId: number) {
  returningItemId.value = itemId
  try {
    const eventId =
      typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
        ? crypto.randomUUID()
        : `evt-${Date.now()}-${Math.random().toString(16).slice(2)}`
    const res = await submitScanEvent({
      event_id: eventId,
      code: garmentCode,
      action: "RETURN",
      order_id: order.order_id,
      occurred_at: toShanghaiISO(new Date()),
    })
    ElMessage.success(res.message)
    await openDetail(order.order_id)
    await fetchOrders()
  } catch (err) {
    ElMessage.error(normalizeApiError(err).message)
  } finally {
    returningItemId.value = null
  }
}

async function openCreateDialog() {
  createOpen.value = true
  createErrorBanner.value = null
  Object.keys(fieldErrors).forEach((k) => delete fieldErrors[k])

  const now = new Date()
  const due = new Date(now.getTime() + 3 * 86400_000)
  createForm.customer_name = ""
  createForm.phone = ""
  createForm.rented_at = toShanghaiISO(now)
  createForm.due_at = toShanghaiISO(due)
  createForm.garment_ids = []

  loadingAvailable.value = true
  try {
    const res = await getGarments({ status: "AVAILABLE", page: 1, page_size: 50 })
    availableGarments.value = res.items
  } catch (err) {
    createErrorBanner.value = `加载可租服装失败：${normalizeApiError(err).message}`
  } finally {
    loadingAvailable.value = false
  }
}

function validateCreateForm(): boolean {
  Object.keys(fieldErrors).forEach((k) => delete fieldErrors[k])
  if (!createForm.customer_name.trim()) {
    fieldErrors.customer_name = "请填写客户或团体名称"
  }
  if (!createForm.phone.trim()) {
    fieldErrors.phone = "请填写联系方式"
  }
  if (!createForm.rented_at) {
    fieldErrors.rented_at = "请选择租出时间"
  }
  if (!createForm.due_at) {
    fieldErrors.due_at = "请选择应还时间"
  } else if (new Date(createForm.due_at).getTime() <= new Date(createForm.rented_at).getTime()) {
    fieldErrors.due_at = "应还时间必须晚于租出时间"
  }
  if (createForm.garment_ids.length === 0) {
    fieldErrors.garment_ids = "请至少选择一件可租服装"
  }
  return Object.keys(fieldErrors).length === 0
}

async function handleSubmitCreate() {
  createErrorBanner.value = null
  if (!validateCreateForm()) return

  createSubmitting.value = true
  try {
    const created = await createOrder({
      customer_name: createForm.customer_name.trim(),
      phone: createForm.phone.trim(),
      rented_at: createForm.rented_at,
      due_at: createForm.due_at,
      garment_ids: [...createForm.garment_ids],
    })
    ElMessage.success(`订单 ${created.order_no} 创建成功，成交金额 ${formatMoney(created.total_cents)}`)
    createOpen.value = false
    page.value = 1
    await fetchOrders()
  } catch (err) {
    const apiErr = normalizeApiError(err)
    createErrorBanner.value = apiErr.message
    if (apiErr instanceof ApiClientError && apiErr.status === 422 && apiErr.details) {
      for (const [k, v] of Object.entries(apiErr.details)) {
        fieldErrors[k] = String(v)
      }
    }
  } finally {
    createSubmitting.value = false
  }
}

watch(
  () => route.query,
  () => {
    syncFromRouteQuery()
    page.value = 1
    void fetchOrders()
  },
)

useRealtime({
  entities: ["orders"],
  onDataChanged: () => {
    void fetchOrders()
    if (detailOpen.value && activeOrder.value) {
      void openDetail(activeOrder.value.order_id)
    }
  },
})

onMounted(() => {
  syncFromRouteQuery()
  void fetchOrders()
})
</script>

<template>
  <div class="orders-page">
    <PageHeader
      title="订单中心"
      subtitle="支持按关键字、状态、起止日期及下钻品类检索订单，电脑端建单并与扫码归还实时同步"
    >
      <template #actions>
        <el-button type="primary" @click="openCreateDialog">新建租赁订单</el-button>
      </template>
    </PageHeader>

    <!-- 筛选区 -->
    <section class="zhiji-card filter-panel">
      <div class="filter-row">
        <div class="f-item">
          <label>关键字</label>
          <el-input
            v-model="filters.keyword"
            placeholder="订单号 / 客户名 / 服装编码"
            clearable
            style="width: 220px"
            @keyup.enter="handleSearch"
          />
        </div>

        <div class="f-item">
          <label>订单状态</label>
          <el-select v-model="filters.status" placeholder="全部状态" clearable style="width: 130px">
            <el-option label="已归还" value="COMPLETED" />
            <el-option label="在租中" value="ACTIVE" />
            <el-option label="已逾期" value="OVERDUE" />
          </el-select>
        </div>

        <div class="f-item">
          <label>起始日期</label>
          <el-date-picker
            v-model="filters.start"
            type="date"
            value-format="YYYY-MM-DD"
            placeholder="选择起始日期"
            style="width: 146px"
          />
        </div>

        <div class="f-item">
          <label>结束日期</label>
          <el-date-picker
            v-model="filters.end"
            type="date"
            value-format="YYYY-MM-DD"
            placeholder="选择结束日期"
            style="width: 146px"
          />
        </div>

        <div v-if="filters.category" class="f-item">
          <label>下钻品类</label>
          <span class="zhiji-badge-yellow">
            {{ filters.category }}
            <button type="button" class="clear-chip" @click="filters.category = ''; handleSearch()">×</button>
          </span>
        </div>

        <div class="f-actions">
          <el-button type="primary" @click="handleSearch">查询</el-button>
          <el-button @click="handleReset">重置</el-button>
        </div>
      </div>
    </section>

    <!-- 订单分页表格 -->
    <section class="zhiji-card table-card">
      <StateBlock
        :loading="loading && orders.length === 0"
        :error="error"
        :empty="!loading && !error && orders.length === 0"
        empty-text="当前筛选条件下没有匹配订单"
        @retry="fetchOrders"
      >
        <el-table :data="orders" v-loading="loading" stripe>
          <el-table-column prop="order_no" label="订单号" min-width="168" />
          <el-table-column prop="customer_name" label="客户名称" min-width="140" />
          <el-table-column label="状态" width="108">
            <template #default="{ row }">
              <span :class="ORDER_STATUS_META[row.status as OrderStatus].badgeClass">
                {{ ORDER_STATUS_META[row.status as OrderStatus].label }}
              </span>
            </template>
          </el-table-column>
          <el-table-column label="租出时间" min-width="150">
            <template #default="{ row }">{{ formatDateTime(row.rented_at) }}</template>
          </el-table-column>
          <el-table-column label="应还时间" min-width="150">
            <template #default="{ row }">{{ formatDateTime(row.due_at) }}</template>
          </el-table-column>
          <el-table-column label="实际归还" min-width="150">
            <template #default="{ row }">
              <span>{{ formatDateTime(row.returned_at) }}</span>
              <span
                v-if="row.returned_at && row.returned_at > row.due_at"
                class="zhiji-badge-yellow overdue-mini"
              >
                曾逾期
              </span>
            </template>
          </el-table-column>
          <el-table-column label="订单金额" width="128" align="right">
            <template #default="{ row }">
              <strong class="tabular-nums">{{ formatMoney(row.total_cents) }}</strong>
            </template>
          </el-table-column>
          <el-table-column label="操作" width="168" fixed="right">
            <template #default="{ row }">
              <el-button link type="primary" @click="openDetail(row.order_id)">详情</el-button>
              <el-button
                v-if="row.status !== 'COMPLETED'"
                link
                type="primary"
                @click="goScanReturn(row)"
              >
                扫码归还
              </el-button>
            </template>
          </el-table-column>
        </el-table>

        <div class="pager-row">
          <el-pagination
            v-model:current-page="page"
            v-model:page-size="pageSize"
            background
            layout="total, sizes, prev, pager, next"
            :page-sizes="[10, 20, 50]"
            :total="total"
            @current-change="fetchOrders"
            @size-change="handleSearch"
          />
        </div>
      </StateBlock>
    </section>

    <!-- 新建订单对话框 -->
    <el-dialog v-model="createOpen" title="新建租赁订单" width="580px" destroy-on-close>
      <div v-if="createErrorBanner" class="form-error-banner">{{ createErrorBanner }}</div>

      <el-form label-position="top">
        <div class="form-grid">
          <el-form-item label="客户 / 团体名称" :error="fieldErrors.customer_name" required>
            <el-input v-model="createForm.customer_name" placeholder="例如：星澜剧社 或 林先生" />
          </el-form-item>

          <el-form-item label="联系方式" :error="fieldErrors.phone" required>
            <el-input v-model="createForm.phone" placeholder="例如：TEST-000188" />
          </el-form-item>
        </div>

        <div class="form-grid">
          <el-form-item label="租出时间" :error="fieldErrors.rented_at" required>
            <el-date-picker
              v-model="createForm.rented_at"
              type="datetime"
              value-format="YYYY-MM-DDTHH:mm:ss+08:00"
              style="width: 100%"
            />
          </el-form-item>

          <el-form-item label="应还时间" :error="fieldErrors.due_at" required>
            <el-date-picker
              v-model="createForm.due_at"
              type="datetime"
              value-format="YYYY-MM-DDTHH:mm:ss+08:00"
              style="width: 100%"
            />
          </el-form-item>
        </div>

        <el-form-item label="选择可租服装（支持多件）" :error="fieldErrors.garment_ids" required>
          <el-select
            v-model="createForm.garment_ids"
            multiple
            filterable
            :loading="loadingAvailable"
            placeholder="请选择当前处于可租状态的服装"
            style="width: 100%"
          >
            <el-option
              v-for="g in availableGarments"
              :key="g.garment_id"
              :label="`${g.garment_code} · ${g.type_name} (${g.size} / ${g.color})`"
              :value="g.garment_id"
            />
          </el-select>
        </el-form-item>

        <p class="price-note">
          提示：订单最终成交金额与每件日租金小计均以后端计算返回值为准，押金不计入租赁收入。
        </p>
      </el-form>

      <template #footer>
        <el-button @click="createOpen = false">取消</el-button>
        <el-button type="primary" :loading="createSubmitting" @click="handleSubmitCreate">
          提交订单
        </el-button>
      </template>
    </el-dialog>

    <!-- 订单详情抽屉 -->
    <el-drawer v-model="detailOpen" title="订单详情与明细" size="600px">
      <StateBlock
        :loading="detailLoading"
        :error="detailError"
        :empty="!detailLoading && !detailError && !activeOrder"
        @retry="activeOrder && openDetail(activeOrder.order_id)"
      >
        <template v-if="activeOrder">
          <div class="detail-summary">
            <div>
              <div class="detail-no">{{ activeOrder.order_no }}</div>
              <div class="detail-cust">客户：{{ activeOrder.customer_name }}</div>
            </div>
            <span :class="ORDER_STATUS_META[activeOrder.status].badgeClass">
              {{ ORDER_STATUS_META[activeOrder.status].label }}
            </span>
          </div>

          <el-descriptions :column="2" border size="small" class="detail-desc">
            <el-descriptions-item label="订单 ID">#{{ activeOrder.order_id }}</el-descriptions-item>
            <el-descriptions-item label="订单总额">
              <strong>{{ formatMoney(activeOrder.total_cents) }}</strong>
            </el-descriptions-item>
            <el-descriptions-item label="租出时间">{{ formatDateTime(activeOrder.rented_at) }}</el-descriptions-item>
            <el-descriptions-item label="应还时间">{{ formatDateTime(activeOrder.due_at) }}</el-descriptions-item>
            <el-descriptions-item label="实际归还">{{ formatDateTime(activeOrder.returned_at) }}</el-descriptions-item>
            <el-descriptions-item label="创建时间">{{ formatDateTime(activeOrder.created_at) }}</el-descriptions-item>
          </el-descriptions>

          <div class="drawer-subhead">
            <h3>租赁服装明细（{{ activeOrder.items?.length ?? 0 }} 件）</h3>
            <el-button
              v-if="activeOrder.status !== 'COMPLETED'"
              size="small"
              type="primary"
              @click="goScanReturn(activeOrder)"
            >
              前往手机扫码归还
            </el-button>
          </div>

          <el-table :data="activeOrder.items ?? []" size="small" border>
            <el-table-column prop="garment_code" label="服装编码" min-width="115" />
            <el-table-column prop="type_name" label="品类" width="96" />
            <el-table-column prop="rental_days" label="租期" width="66" align="center">
              <template #default="{ row }">{{ row.rental_days }} 天</template>
            </el-table-column>
            <el-table-column label="日租金" width="96" align="right">
              <template #default="{ row }">{{ formatMoney(row.daily_rent_cents) }}</template>
            </el-table-column>
            <el-table-column label="小计" width="102" align="right">
              <template #default="{ row }">
                <strong>{{ formatMoney(row.subtotal_cents) }}</strong>
              </template>
            </el-table-column>
            <el-table-column
              v-if="activeOrder.status !== 'COMPLETED'"
              label="操作"
              width="78"
              align="center"
            >
              <template #default="{ row }">
                <el-button
                  link
                  type="primary"
                  size="small"
                  :loading="returningItemId === row.order_item_id"
                  @click="quickReturnGarment(activeOrder!, row.garment_code, row.order_item_id)"
                >
                  归还
                </el-button>
              </template>
            </el-table-column>
          </el-table>
        </template>
      </StateBlock>
    </el-drawer>
  </div>
</template>

<style scoped>
.orders-page {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.filter-panel {
  padding: 14px 18px;
}

.filter-row {
  display: flex;
  align-items: flex-end;
  flex-wrap: wrap;
  gap: 12px;
}

.f-item {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.f-item label {
  font-size: 12px;
  font-weight: 600;
  color: var(--purple);
}

.f-actions {
  display: flex;
  gap: 8px;
  margin-left: auto;
}

.clear-chip {
  border: none;
  background: transparent;
  color: var(--ink);
  font-weight: 700;
  cursor: pointer;
  padding: 0 2px;
}

.overdue-mini {
  margin-left: 6px;
  font-size: 11px;
  padding: 1px 6px;
}

.pager-row {
  margin-top: 16px;
  display: flex;
  justify-content: flex-end;
}

.form-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
}

.form-error-banner {
  padding: 10px 12px;
  margin-bottom: 12px;
  border-radius: 8px;
  background: var(--soft-rust);
  border: 1px solid var(--rust);
  color: var(--ink);
  font-size: 13px;
}

.price-note {
  margin: 0;
  font-size: 12px;
  color: var(--purple);
}

.detail-summary {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 14px;
  padding: 12px 14px;
  background: var(--cream);
  border: 1px solid var(--line-strong);
  border-radius: var(--radius-md);
}

.detail-no {
  font-size: 16px;
  font-weight: 700;
  color: var(--ink);
}

.detail-cust {
  margin-top: 2px;
  font-size: 13px;
  color: var(--purple);
}

.detail-desc {
  margin-bottom: 18px;
}

.drawer-subhead {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 10px;
}

.drawer-subhead h3 {
  margin: 0;
  font-size: 14px;
  color: var(--ink);
}

@media (max-width: 640px) {
  .form-grid {
    grid-template-columns: 1fr;
  }
}
</style>
