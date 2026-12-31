<script setup lang="ts">
import { onMounted, reactive, ref } from "vue"
import { ElMessage } from "element-plus"
import { ApiClientError, normalizeApiError } from "@/api/client"
import {
  createGarment,
  getGarmentHistory,
  getGarmentLabels,
  getGarments,
} from "@/api/garments"
import PageHeader from "@/components/PageHeader.vue"
import StateBlock from "@/components/StateBlock.vue"
import { useRealtime } from "@/composables/useRealtime"
import { useDataStore } from "@/stores/data"
import type {
  Garment,
  GarmentLabel,
  GarmentSize,
  GarmentStatus,
  InventoryEvent,
} from "@/types/api"
import {
  EVENT_TYPE_LABEL,
  formatDateTime,
  GARMENT_STATUS_META,
} from "@/utils/format"

const dataStore = useDataStore()

const SIZES: GarmentSize[] = ["XS", "S", "M", "L", "XL", "XXL", "FREE"]
const STATUS_LIST: GarmentStatus[] = [
  "PENDING",
  "AVAILABLE",
  "RENTED",
  "CLEANING",
  "MAINTENANCE",
  "RETIRED",
]

const filters = reactive<{
  keyword: string
  type_id?: number
  size: GarmentSize | ""
  status: GarmentStatus | ""
}>({
  keyword: "",
  type_id: undefined,
  size: "",
  status: "",
})

const page = ref(1)
const pageSize = ref(12)
const total = ref(0)
const garments = ref<Garment[]>([])
const loading = ref(false)
const error = ref<string | null>(null)
const selectedIds = ref<number[]>([])

// 新增服装弹窗
const createOpen = ref(false)
const createSubmitting = ref(false)
const createError = ref<string | null>(null)
const createFieldErrors = reactive<Record<string, string>>({})
const createForm = reactive<{
  type_id: number
  size: GarmentSize
  color: string
  purchase_date: string
}>({
  type_id: 1,
  size: "M",
  color: "",
  purchase_date: new Date().toISOString().slice(0, 10),
})

// 二维码标签预览弹窗
const labelDialogOpen = ref(false)
const labelLoading = ref(false)
const labelError = ref<string | null>(null)
const labels = ref<GarmentLabel[]>([])

// 单件库存履历抽屉
const historyOpen = ref(false)
const historyLoading = ref(false)
const historyError = ref<string | null>(null)
const activeGarment = ref<Garment | null>(null)
const historyEvents = ref<InventoryEvent[]>([])

async function fetchGarments() {
  loading.value = true
  error.value = null
  try {
    const res = await getGarments({
      keyword: filters.keyword || undefined,
      type_id: filters.type_id,
      size: filters.size || undefined,
      status: filters.status || undefined,
      page: page.value,
      page_size: pageSize.value,
    })
    garments.value = res.items
    total.value = res.total
  } catch (err) {
    error.value = normalizeApiError(err).message
  } finally {
    loading.value = false
  }
}

function handleSearch() {
  page.value = 1
  void fetchGarments()
}

function handleReset() {
  filters.keyword = ""
  filters.type_id = undefined
  filters.size = ""
  filters.status = ""
  page.value = 1
  void fetchGarments()
}

function handleSelectionChange(rows: Garment[]) {
  selectedIds.value = rows.map((r) => r.garment_id)
}

function openCreateDialog() {
  createOpen.value = true
  createError.value = null
  Object.keys(createFieldErrors).forEach((k) => delete createFieldErrors[k])
  createForm.type_id = dataStore.garmentTypes[0]?.type_id ?? 1
  createForm.size = "M"
  createForm.color = ""
  createForm.purchase_date = new Date().toISOString().slice(0, 10)
}

async function handleCreateSubmit() {
  createError.value = null
  Object.keys(createFieldErrors).forEach((k) => delete createFieldErrors[k])
  if (!createForm.color.trim()) {
    createFieldErrors.color = "请输入服装颜色"
    return
  }
  if (!createForm.purchase_date) {
    createFieldErrors.purchase_date = "请选择采购日期"
    return
  }

  createSubmitting.value = true
  try {
    const created = await createGarment({
      type_id: createForm.type_id,
      size: createForm.size,
      color: createForm.color.trim(),
      purchase_date: createForm.purchase_date,
    })
    ElMessage.success(`服装 ${created.garment_code} 已建档（当前状态：待入库）`)
    createOpen.value = false
    page.value = 1
    await fetchGarments()
  } catch (err) {
    const apiErr = normalizeApiError(err)
    createError.value = apiErr.message
    if (apiErr instanceof ApiClientError && apiErr.status === 422 && apiErr.details) {
      for (const [k, v] of Object.entries(apiErr.details)) {
        createFieldErrors[k] = String(v)
      }
    }
  } finally {
    createSubmitting.value = false
  }
}

async function openLabels(ids: number[]) {
  if (ids.length === 0) {
    ElMessage.warning("请先选择需要生成二维码标签的服装")
    return
  }
  labelDialogOpen.value = true
  labelLoading.value = true
  labelError.value = null
  labels.value = []
  try {
    const res = await getGarmentLabels({ garment_ids: ids })
    labels.value = res.items
  } catch (err) {
    labelError.value = normalizeApiError(err).message
  } finally {
    labelLoading.value = false
  }
}

async function copyPayload(payload: string) {
  try {
    await navigator.clipboard.writeText(payload)
    ElMessage.success("二维码内容已复制，可用于扫码页测试")
  } catch {
    ElMessage.info(`二维码内容：${payload}`)
  }
}

async function openHistory(garment: Garment) {
  activeGarment.value = garment
  historyOpen.value = true
  historyLoading.value = true
  historyError.value = null
  historyEvents.value = []
  try {
    historyEvents.value = await getGarmentHistory(garment.garment_id)
  } catch (err) {
    historyError.value = normalizeApiError(err).message
  } finally {
    historyLoading.value = false
  }
}

function formatEventDetails(detail: Record<string, unknown>): string {
  const entries = Object.entries(detail)
  if (entries.length === 0) return "无补充信息"
  return entries.map(([k, v]) => `${k}: ${String(v)}`).join(" · ")
}

useRealtime({
  entities: ["garments"],
  onDataChanged: () => {
    void fetchGarments()
    if (historyOpen.value && activeGarment.value) {
      void openHistory(activeGarment.value)
    }
  },
})

onMounted(() => {
  void fetchGarments()
})
</script>

<template>
  <div class="garments-page">
    <PageHeader
      title="服装档案"
      subtitle="管理单件演出服装状态、二维码标签生成与全生命周期库存履历"
    >
      <template #actions>
        <el-button
          :disabled="selectedIds.length === 0"
          @click="openLabels(selectedIds)"
        >
          批量查看二维码（{{ selectedIds.length }}）
        </el-button>
        <el-button type="primary" @click="openCreateDialog">新增服装</el-button>
      </template>
    </PageHeader>

    <section class="zhiji-card filter-panel">
      <div class="filter-row">
        <div class="f-item">
          <label>关键字</label>
          <el-input
            v-model="filters.keyword"
            placeholder="编码 / 公开ID / 颜色"
            clearable
            style="width: 200px"
            @keyup.enter="handleSearch"
          />
        </div>

        <div class="f-item">
          <label>品类</label>
          <el-select v-model="filters.type_id" placeholder="全部品类" clearable style="width: 140px">
            <el-option
              v-for="t in dataStore.garmentTypes"
              :key="t.type_id"
              :label="t.type_name"
              :value="t.type_id"
            />
          </el-select>
        </div>

        <div class="f-item">
          <label>尺码</label>
          <el-select v-model="filters.size" placeholder="全部尺码" clearable style="width: 112px">
            <el-option v-for="s in SIZES" :key="s" :label="s" :value="s" />
          </el-select>
        </div>

        <div class="f-item">
          <label>状态</label>
          <el-select v-model="filters.status" placeholder="全部状态" clearable style="width: 128px">
            <el-option
              v-for="st in STATUS_LIST"
              :key="st"
              :label="GARMENT_STATUS_META[st].label"
              :value="st"
            />
          </el-select>
        </div>

        <div class="f-actions">
          <el-button type="primary" @click="handleSearch">查询</el-button>
          <el-button @click="handleReset">重置</el-button>
        </div>
      </div>
    </section>

    <section class="zhiji-card">
      <StateBlock
        :loading="loading && garments.length === 0"
        :error="error"
        :empty="!loading && !error && garments.length === 0"
        empty-text="当前筛选条件下没有匹配服装档案"
        @retry="fetchGarments"
      >
        <el-table
          :data="garments"
          v-loading="loading"
          stripe
          @selection-change="handleSelectionChange"
        >
          <el-table-column type="selection" width="44" />
          <el-table-column prop="garment_code" label="服装编码" min-width="126" />
          <el-table-column prop="public_id" label="公开标识" width="114" />
          <el-table-column prop="type_name" label="品类" width="110" />
          <el-table-column prop="size" label="尺码" width="76" align="center" />
          <el-table-column prop="color" label="颜色" width="96" />
          <el-table-column label="当前状态" min-width="180">
            <template #default="{ row }">
              <div class="status-cell">
                <span :class="GARMENT_STATUS_META[row.status as GarmentStatus].badgeClass">
                  {{ GARMENT_STATUS_META[row.status as GarmentStatus].label }}
                </span>
                <span v-if="row.status === 'MAINTENANCE'" class="maint-note">
                  {{ GARMENT_STATUS_META.MAINTENANCE.desc }}
                </span>
              </div>
            </template>
          </el-table-column>
          <el-table-column prop="purchase_date" label="采购日期" width="114" />
          <el-table-column label="操作" width="176" fixed="right">
            <template #default="{ row }">
              <el-button link type="primary" @click="openLabels([row.garment_id])">二维码</el-button>
              <el-button link type="primary" @click="openHistory(row)">库存履历</el-button>
            </template>
          </el-table-column>
        </el-table>

        <div class="pager-row">
          <el-pagination
            v-model:current-page="page"
            v-model:page-size="pageSize"
            background
            layout="total, sizes, prev, pager, next"
            :page-sizes="[12, 24, 50]"
            :total="total"
            @current-change="fetchGarments"
            @size-change="handleSearch"
          />
        </div>
      </StateBlock>
    </section>

    <!-- 新增服装对话框 -->
    <el-dialog v-model="createOpen" title="新增演出服装" width="460px" destroy-on-close>
      <div v-if="createError" class="form-error-banner">{{ createError }}</div>

      <el-form label-position="top">
        <el-form-item label="服装品类" :error="createFieldErrors.type_id" required>
          <el-select v-model="createForm.type_id" style="width: 100%">
            <el-option
              v-for="t in dataStore.garmentTypes"
              :key="t.type_id"
              :label="`${t.type_name}（${t.type_code} · ${t.style}）`"
              :value="t.type_id"
            />
          </el-select>
        </el-form-item>

        <el-form-item label="尺码" :error="createFieldErrors.size" required>
          <el-select v-model="createForm.size" style="width: 100%">
            <el-option v-for="s in SIZES" :key="s" :label="s" :value="s" />
          </el-select>
        </el-form-item>

        <el-form-item label="服装颜色" :error="createFieldErrors.color" required>
          <el-input v-model="createForm.color" placeholder="例如：月白、香槟金、正红" />
        </el-form-item>

        <el-form-item label="采购日期" :error="createFieldErrors.purchase_date" required>
          <el-date-picker
            v-model="createForm.purchase_date"
            type="date"
            value-format="YYYY-MM-DD"
            style="width: 100%"
          />
        </el-form-item>
      </el-form>

      <template #footer>
        <el-button @click="createOpen = false">取消</el-button>
        <el-button type="primary" :loading="createSubmitting" @click="handleCreateSubmit">
          确认建档
        </el-button>
      </template>
    </el-dialog>

    <!-- 二维码标签展示对话框 -->
    <el-dialog v-model="labelDialogOpen" title="服装二维码标签" width="660px">
      <StateBlock
        :loading="labelLoading"
        :error="labelError"
        :empty="!labelLoading && !labelError && labels.length === 0"
      >
        <div class="label-grid">
          <div v-for="lbl in labels" :key="lbl.garment_id" class="qr-card">
            <img :src="lbl.qr_data_url" :alt="`${lbl.garment_code} 二维码`" class="qr-img" />
            <div class="qr-code-title">{{ lbl.garment_code }}</div>
            <div class="qr-payload">{{ lbl.qr_payload }}</div>
            <el-button size="small" @click="copyPayload(lbl.qr_payload)">复制扫码内容</el-button>
          </div>
        </div>
      </StateBlock>
    </el-dialog>

    <!-- 单件服装库存履历抽屉 -->
    <el-drawer v-model="historyOpen" title="单件服装库存履历" size="520px">
      <template v-if="activeGarment">
        <div class="garment-banner">
          <div>
            <div class="g-code">{{ activeGarment.garment_code }}</div>
            <div class="g-meta">
              {{ activeGarment.type_name }} · {{ activeGarment.size }} · {{ activeGarment.color }} · 标识 {{ activeGarment.public_id }}
            </div>
          </div>
          <span :class="GARMENT_STATUS_META[activeGarment.status].badgeClass">
            {{ GARMENT_STATUS_META[activeGarment.status].label }}
          </span>
        </div>

        <StateBlock
          :loading="historyLoading"
          :error="historyError"
          :empty="!historyLoading && !historyError && historyEvents.length === 0"
          empty-text="暂无库存变更记录"
          @retry="openHistory(activeGarment)"
        >
          <div class="timeline-list">
            <div v-for="ev in historyEvents" :key="ev.event_id" class="timeline-item">
              <div class="tl-dot" />
              <div class="tl-body">
                <div class="tl-top">
                  <strong>{{ EVENT_TYPE_LABEL[ev.event_type] }}</strong>
                  <span class="tl-time tabular-nums">{{ formatDateTime(ev.occurred_at) }}</span>
                </div>
                <div class="tl-detail">
                  <span v-if="ev.order_id">关联订单 #{{ ev.order_id }} · </span>
                  <span>{{ formatEventDetails(ev.detail_json) }}</span>
                </div>
              </div>
            </div>
          </div>
        </StateBlock>
      </template>
    </el-drawer>
  </div>
</template>

<style scoped>
.garments-page {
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

.status-cell {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.maint-note {
  font-size: 11px;
  color: var(--purple);
}

.pager-row {
  margin-top: 16px;
  display: flex;
  justify-content: flex-end;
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

.label-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(180px, 1fr));
  gap: 14px;
}

.qr-card {
  border: 1px solid var(--line-strong);
  border-radius: var(--radius-md);
  background: var(--paper);
  padding: 14px;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 8px;
  text-align: center;
}

.qr-img {
  width: 136px;
  height: 136px;
  border: 1px solid var(--ink);
  border-radius: 6px;
  background: var(--white);
}

.qr-code-title {
  font-size: 15px;
  font-weight: 700;
  color: var(--ink);
}

.qr-payload {
  font-size: 11px;
  color: var(--purple);
  word-break: break-all;
}

.garment-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 12px 14px;
  border-radius: var(--radius-md);
  background: var(--cream);
  border: 1px solid var(--line-strong);
  margin-bottom: 16px;
}

.g-code {
  font-size: 16px;
  font-weight: 700;
  color: var(--ink);
}

.g-meta {
  font-size: 12px;
  color: var(--purple);
  margin-top: 2px;
}

.timeline-list {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding-left: 8px;
  border-left: 2px solid var(--line-strong);
}

.timeline-item {
  position: relative;
  padding-left: 16px;
}

.tl-dot {
  position: absolute;
  left: -7px;
  top: 6px;
  width: 10px;
  height: 10px;
  border-radius: 50%;
  background: var(--rust);
  border: 1px solid var(--ink);
}

.tl-body {
  padding: 10px 12px;
  background: var(--paper);
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
}

.tl-top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
}

.tl-time {
  font-size: 12px;
  color: var(--purple);
}

.tl-detail {
  margin-top: 4px;
  font-size: 12px;
  color: var(--purple);
}
</style>
