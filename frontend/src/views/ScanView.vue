<script setup lang="ts">
import { computed, onMounted, ref } from "vue"
import { useRoute } from "vue-router"
import { ApiClientError, isMockMode, normalizeApiError } from "@/api/client"
import { getOrders } from "@/api/orders"
import { getDemoScanSamples, submitScanEvent } from "@/api/scan"
import IdentitySwitcher from "@/components/IdentitySwitcher.vue"
import { useScanner } from "@/composables/useScanner"
import { useIdentityStore } from "@/stores/identity"
import type { DemoScanSample, Order, ScanAction, ScanEventResponse } from "@/types/api"
import {
  formatDateTime,
  GARMENT_STATUS_META,
  SCAN_ACTION_META,
  toShanghaiISO,
} from "@/utils/format"

const route = useRoute()
const identity = useIdentityStore()

const ACTIONS: ScanAction[] = [
  "STOCK_IN",
  "CHECK_OUT",
  "RETURN",
  "CLEAN",
  "CLEAN_DONE",
  "MAINTENANCE",
  "RETIRE",
]

const selectedAction = ref<ScanAction>("CHECK_OUT")
const orderIdInput = ref<string>("")
const activeOrders = ref<Order[]>([])
const manualCode = ref<string>("")
const showManualBox = ref(false)

// 演示样本与图片解码：让没有摄像头的桌面浏览器也能演示完整扫码链路
const demoItems = ref<DemoScanSample[]>([])
const demoBusy = ref(false)
const demoError = ref<string | null>(null)
const decodingFile = ref(false)
const uploadError = ref<string | null>(null)

// 幂等与重试状态：失败时保留原 event_id 与二维码内容
const pendingCode = ref<string>("")
const pendingEventId = ref<string>("")
const pendingOccurredAt = ref<string>("")

const submitting = ref(false)
const lastSuccess = ref<ScanEventResponse | null>(null)
const lastError = ref<{ title: string; message: string; retryable: boolean } | null>(null)

const needsOrder = computed(() => SCAN_ACTION_META[selectedAction.value].needsOrder)

function generateEventId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID()
  }
  return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (c) => {
    const r = (Math.random() * 16) | 0
    const v = c === "x" ? r : (r & 0x3) | 0x8
    return v.toString(16)
  })
}

async function processCode(code: string, reusePending = false) {
  const cleanCode = code.trim()
  if (!cleanCode) {
    lastError.value = {
      title: "二维码内容为空",
      message: "请扫描有效服装二维码或在下方输入服装编码。",
      retryable: false,
    }
    return
  }

  let parsedOrderId: number | undefined
  if (needsOrder.value) {
    const num = Number(orderIdInput.value)
    if (!orderIdInput.value.trim() || !Number.isInteger(num) || num <= 0) {
      lastError.value = {
        title: "缺少关联订单号",
        message: "执行「出租」操作前，请先填写或选择有效的 order_id。",
        retryable: false,
      }
      scanner.unlockSubmit()
      return
    }
    parsedOrderId = num
  } else if (orderIdInput.value.trim()) {
    const num = Number(orderIdInput.value)
    if (Number.isInteger(num) && num > 0) {
      parsedOrderId = num
    }
  }

  if (!reusePending || !pendingEventId.value) {
    pendingCode.value = cleanCode
    pendingEventId.value = generateEventId()
    pendingOccurredAt.value = toShanghaiISO(new Date())
  }

  submitting.value = true
  lastError.value = null
  lastSuccess.value = null

  try {
    const res = await submitScanEvent({
      event_id: pendingEventId.value,
      code: pendingCode.value,
      action: selectedAction.value,
      order_id: parsedOrderId,
      occurred_at: pendingOccurredAt.value,
    })
    lastSuccess.value = res
    // 成功后清空待重试上下文，等待用户点击“继续扫描”
    pendingCode.value = ""
    pendingEventId.value = ""
    pendingOccurredAt.value = ""
    void loadDemoSamples()
  } catch (err) {
    const apiErr = normalizeApiError(err)
    if (apiErr instanceof ApiClientError && apiErr.status === 0) {
      lastError.value = {
        title: "网络提交失败（可原样重试）",
        message: `${apiErr.message}。已保留本次扫码内容与幂等编号，点击重试不会重复入库。`,
        retryable: true,
      }
    } else if (apiErr instanceof ApiClientError && apiErr.status === 409) {
      lastError.value = {
        title: "服装状态不允许当前操作",
        message: apiErr.message,
        retryable: false,
      }
    } else if (apiErr instanceof ApiClientError && (apiErr.status === 400 || apiErr.status === 404)) {
      lastError.value = {
        title: "二维码无效或未找到档案",
        message: apiErr.message,
        retryable: false,
      }
    } else {
      lastError.value = {
        title: "提交失败",
        message: apiErr.message,
        retryable: true,
      }
    }
  } finally {
    submitting.value = false
  }
}

const scanner = useScanner({
  elementId: "zhiji-qr-reader",
  onDecode: async (decodedText: string) => {
    await processCode(decodedText, false)
  },
})

function handleSelectAction(action: ScanAction) {
  selectedAction.value = action
  lastError.value = null
  lastSuccess.value = null
}

async function handleStartScan() {
  if (needsOrder.value && !orderIdInput.value.trim()) {
    lastError.value = {
      title: "请先指定关联订单",
      message: "当前操作为「出租」，请先填写或选择一个在租订单 ID 后再开始扫码。",
      retryable: false,
    }
    return
  }
  lastError.value = null
  lastSuccess.value = null
  scanner.unlockSubmit()
  await scanner.start()
}

async function handleContinueScan() {
  lastSuccess.value = null
  lastError.value = null
  pendingCode.value = ""
  pendingEventId.value = ""
  scanner.unlockSubmit()
  await scanner.start()
}

async function handleRetryPending() {
  if (!pendingCode.value || !pendingEventId.value) return
  await processCode(pendingCode.value, true)
}

async function handleManualSubmit() {
  if (!manualCode.value.trim()) return
  await processCode(manualCode.value, false)
}

async function loadDemoSamples() {
  if (isMockMode) return
  demoBusy.value = true
  demoError.value = null
  try {
    const res = await getDemoScanSamples()
    demoItems.value = res.items
  } catch (err) {
    demoError.value = normalizeApiError(err).message
  } finally {
    demoBusy.value = false
  }
}

async function handleDemoSample(sample: DemoScanSample) {
  lastError.value = null
  lastSuccess.value = null
  selectedAction.value = sample.action
  if (sample.order_id) {
    orderIdInput.value = String(sample.order_id)
  }
  manualCode.value = sample.code
  showManualBox.value = true
  await processCode(sample.code, false)
}

async function handleFilePicked(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  decodingFile.value = true
  uploadError.value = null
  lastError.value = null
  try {
    const decoded = await scanner.scanFile(file)
    manualCode.value = decoded
    await processCode(decoded, false)
  } catch {
    uploadError.value = "未能从图片中识别二维码，请换一张更清晰的图片，或改用摄像头/手动输入。"
  } finally {
    decodingFile.value = false
    input.value = ""
  }
}

async function loadActiveOrders() {
  try {
    const res = await getOrders({ status: "ACTIVE", page: 1, page_size: 10 })
    activeOrders.value = res.items
  } catch {
    // 订单辅助下拉失败不阻断手动输入 order_id
  }
}

onMounted(() => {
  const actQ = typeof route.query.action === "string" ? route.query.action : ""
  if (ACTIONS.includes(actQ as ScanAction)) {
    selectedAction.value = actQ as ScanAction
  }
  if (typeof route.query.order_id === "string") {
    orderIdInput.value = route.query.order_id
  }
  void loadActiveOrders()
  void loadDemoSamples()
})
</script>

<template>
  <div class="scan-page">
    <header class="scan-header">
      <h1>织机 · 手机扫码</h1>
      <p>扫描服装二维码完成出入库，电脑看板实时自动更新</p>
    </header>

    <!-- 演示身份：访客只读 / 店员扫码 / 店长全权 -->
    <section class="scan-card identity-card">
      <div class="card-step">当前演示身份：{{ identity.meta.label }}</div>
      <p class="identity-desc">{{ identity.meta.desc }}</p>
      <IdentitySwitcher compact />
      <p v-if="identity.isViewer" class="identity-warn">
        访客身份下扫码提交会被服务端拒绝（401 AUTH_REQUIRED）。点选上方「店员扫码」即可写入。
      </p>
      <p v-else-if="!identity.can('scan:write')" class="identity-warn">
        当前身份缺少 scan:write 权限，请切换到店员或店长。
      </p>
    </section>

    <!-- 一键填入在库演示样本：桌面浏览器没有摄像头时也能演示完整链路 -->
    <section v-if="demoItems.length > 0" class="scan-card">
      <div class="card-step">演示样本（一键填入并提交）</div>
      <p class="demo-note">以下样本来自当前数据库真实状态，点击即可直接提交。</p>
      <div class="demo-list">
        <button
          v-for="sample in demoItems"
          :key="`${sample.action}-${sample.garment_id}`"
          type="button"
          class="demo-chip"
          :disabled="submitting || decodingFile"
          @click="handleDemoSample(sample)"
        >
          <span class="demo-chip-head">
            {{ SCAN_ACTION_META[sample.action].label }} · {{ sample.garment_code }}
          </span>
          <span class="demo-chip-note">{{ sample.note }}</span>
        </button>
      </div>
      <p v-if="demoError" class="identity-warn">演示样本加载失败：{{ demoError }}</p>
      <p v-else-if="demoBusy" class="demo-note">正在读取演示样本…</p>
    </section>

    <!-- 1. 选择操作类型（大按钮 >= 48px，适配红米 8A 拇指触控） -->
    <section class="scan-card">
      <div class="card-step">1. 选择业务操作</div>
      <div class="action-grid">
        <button
          v-for="act in ACTIONS"
          :key="act"
          type="button"
          class="action-btn"
          :class="{ active: selectedAction === act }"
          @click="handleSelectAction(act)"
        >
          <span class="act-name">{{ SCAN_ACTION_META[act].label }}</span>
          <span class="act-code">{{ act }}</span>
        </button>
      </div>
      <div class="action-hint">
        当前操作：<strong>{{ SCAN_ACTION_META[selectedAction].label }}</strong> — {{ SCAN_ACTION_META[selectedAction].shortDesc }}
      </div>
    </section>

    <!-- 2. 出租时必填 order_id -->
    <section v-if="needsOrder || selectedAction === 'RETURN'" class="scan-card">
      <div class="card-step">
        2. {{ needsOrder ? "关联订单 ID（出租必填）" : "关联订单 ID（可选）" }}
      </div>
      <input
        v-model="orderIdInput"
        type="number"
        inputmode="numeric"
        class="mobile-input"
        placeholder="输入数字 order_id，例如 10000"
      />
      <div v-if="activeOrders.length > 0" class="order-picks">
        <span class="picks-label">快速选择在租订单：</span>
        <button
          v-for="ord in activeOrders.slice(0, 4)"
          :key="ord.order_id"
          type="button"
          class="order-chip"
          :class="{ selected: orderIdInput === String(ord.order_id) }"
          @click="orderIdInput = String(ord.order_id)"
        >
          #{{ ord.order_id }} {{ ord.customer_name }}
        </button>
      </div>
    </section>

    <!-- 3. 摄像头扫码区域（100% 宽度） -->
    <section class="scan-card">
      <div class="card-step">{{ needsOrder || selectedAction === "RETURN" ? "3" : "2" }}. 对准服装二维码扫描</div>

      <div class="camera-box">
        <div id="zhiji-qr-reader" class="qr-reader-mount" />
        <div v-if="!scanner.isScanning.value && !scanner.isStarting.value" class="camera-placeholder">
          <span>点击下方“开始扫码”调用后置摄像头</span>
        </div>
      </div>

      <!-- 摄像头权限被拒或启动异常说明 -->
      <div v-if="scanner.cameraError.value" class="status-box status-error" role="alert">
        <div class="status-heading">摄像头无法启动</div>
        <p>{{ scanner.cameraError.value }}</p>
        <p v-if="scanner.permissionDenied.value" class="perm-guide">
          开启权限步骤：点击浏览器地址栏左侧锁形/权限图标 → 权限 → 开启“摄像头” → 刷新页面后重试。
        </p>
      </div>

      <!-- 提交中状态 -->
      <div v-if="submitting" class="status-box status-loading" role="status">
        <div class="status-heading">正在提交扫码记录…</div>
        <p>二维码：{{ pendingCode }}</p>
      </div>

      <!-- 成功结果（文字与状态标签双重明确展示） -->
      <div v-if="lastSuccess" class="status-box status-success" role="status">
        <div class="status-heading">
          {{ lastSuccess.duplicate ? "该操作已处理（幂等确认）" : "扫码处理成功" }}
        </div>
        <div class="result-rows">
          <div>服装编码：<strong>{{ lastSuccess.garment_code }}</strong></div>
          <div>执行动作：<strong>{{ SCAN_ACTION_META[lastSuccess.action].label }}</strong></div>
          <div>
            最新状态：
            <span :class="GARMENT_STATUS_META[lastSuccess.status].badgeClass">
              {{ GARMENT_STATUS_META[lastSuccess.status].label }}
            </span>
          </div>
          <div>数据版本：v{{ lastSuccess.revision }} · {{ formatDateTime(lastSuccess.processed_at) }}</div>
        </div>
        <p class="result-msg">{{ lastSuccess.message }}</p>
      </div>

      <!-- 失败结果与幂等重试入口 -->
      <div v-if="lastError" class="status-box status-error" role="alert">
        <div class="status-heading">{{ lastError.title }}</div>
        <p>{{ lastError.message }}</p>
        <div v-if="lastError.retryable && pendingCode" class="retry-wrap">
          <div class="pending-code">待重试二维码：{{ pendingCode }}</div>
          <button
            type="button"
            class="primary-btn"
            :disabled="submitting"
            @click="handleRetryPending"
          >
            使用原事件编号重试提交
          </button>
        </div>
      </div>
    </section>

    <!-- 备用手动输入（相机不可用或桌面调试时使用） -->
    <section class="scan-card">
      <button
        type="button"
        class="manual-toggle"
        @click="showManualBox = !showManualBox"
      >
        {{ showManualBox ? "收起手动输入二维码 ▲" : "摄像头不可用？展开手动输入二维码 ▼" }}
      </button>
      <div v-if="showManualBox" class="manual-box">
        <input
          v-model="manualCode"
          type="text"
          class="mobile-input"
          placeholder="输入二维码内容，如 ZJ1.g00000001.sig 或 HF-000001"
        />
        <button
          type="button"
          class="secondary-btn"
          :disabled="submitting || !manualCode.trim()"
          @click="handleManualSubmit"
        >
          提交手动输入
        </button>
        <label class="upload-label" :class="{ disabled: decodingFile }">
          <input
            type="file"
            accept="image/*"
            class="upload-input"
            :disabled="decodingFile"
            @change="handleFilePicked"
          />
          {{ decodingFile ? "正在识别图片中的二维码…" : "上传二维码图片解码（无需摄像头）" }}
        </label>
        <p v-if="uploadError" class="identity-warn">{{ uploadError }}</p>
      </div>
    </section>

    <!-- 底部拇指易触达主操作栏（按钮高度 >= 52px） -->
    <footer class="thumb-dock">
      <button
        v-if="scanner.isScanning.value"
        type="button"
        class="secondary-btn dock-btn"
        @click="scanner.stop()"
      >
        停止扫描
      </button>
      <button
        v-else-if="lastSuccess"
        type="button"
        class="primary-btn dock-btn"
        @click="handleContinueScan"
      >
        继续扫描下一件
      </button>
      <button
        v-else
        type="button"
        class="primary-btn dock-btn"
        :disabled="scanner.isStarting.value || submitting"
        @click="handleStartScan"
      >
        {{ scanner.isStarting.value ? "正在开启后置摄像头…" : "开始扫码" }}
      </button>
    </footer>
  </div>
</template>

<style scoped>
.scan-page {
  max-width: 520px;
  margin: 0 auto;
  padding: 14px 12px 96px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.scan-header {
  padding: 12px 14px;
  background: var(--cream);
  border: 1px solid var(--ink);
  border-radius: var(--radius-md);
}

.scan-header h1 {
  margin: 0;
  font-size: 20px;
  color: var(--ink);
}

.scan-header p {
  margin: 4px 0 0;
  font-size: 13px;
  color: var(--purple);
}

.scan-card {
  background: var(--white);
  border: 1px solid var(--line-strong);
  border-radius: var(--radius-md);
  padding: 14px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.card-step {
  font-size: 14px;
  font-weight: 700;
  color: var(--ink);
}

.identity-card {
  border-color: var(--ink);
  background: var(--cream);
}

.identity-desc {
  margin: 0;
  font-size: 12px;
  color: var(--purple);
}

.identity-warn {
  margin: 0;
  font-size: 12px;
  font-weight: 600;
  color: var(--rust);
  line-height: 1.5;
}

.demo-note {
  margin: 0;
  font-size: 12px;
  color: var(--purple);
}

.demo-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.demo-chip {
  display: flex;
  flex-direction: column;
  gap: 2px;
  text-align: left;
  padding: 10px 12px;
  min-height: 52px;
  border-radius: var(--radius-sm);
  border: 1px dashed var(--ink);
  background: var(--soft-yellow);
  color: var(--ink);
  cursor: pointer;
}

.demo-chip:disabled {
  opacity: 0.6;
  cursor: not-allowed;
}

.demo-chip-head {
  font-size: 14px;
  font-weight: 700;
}

.demo-chip-note {
  font-size: 11px;
  color: var(--purple);
}

.upload-label {
  display: flex;
  align-items: center;
  justify-content: center;
  min-height: 48px;
  padding: 8px 12px;
  border-radius: var(--radius-md);
  border: 1px dashed var(--ink);
  background: var(--paper);
  color: var(--ink);
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
  text-align: center;
}

.upload-label.disabled {
  opacity: 0.6;
  cursor: progress;
}

.upload-input {
  display: none;
}

.action-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}

.action-btn {
  min-height: 50px;
  padding: 8px 10px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--line-strong);
  background: var(--paper);
  color: var(--ink);
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 2px;
  cursor: pointer;
}

.action-btn.active {
  background: var(--rust);
  color: var(--cream);
  border-color: var(--ink);
}

.act-name {
  font-size: 15px;
  font-weight: 700;
}

.act-code {
  font-size: 11px;
  opacity: 0.8;
}

.action-hint {
  font-size: 12px;
  color: var(--purple);
}

.mobile-input {
  width: 100%;
  min-height: 48px;
  padding: 10px 12px;
  border: 1px solid var(--line-strong);
  border-radius: var(--radius-sm);
  font-size: 15px;
  color: var(--ink);
  background: var(--paper);
}

.order-picks {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.picks-label {
  font-size: 12px;
  color: var(--purple);
  width: 100%;
}

.order-chip {
  min-height: 36px;
  padding: 4px 10px;
  border-radius: 999px;
  border: 1px solid var(--line-strong);
  background: var(--cream);
  color: var(--ink);
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
}

.order-chip.selected {
  background: var(--yellow);
  border-color: var(--ink);
}

.camera-box {
  width: 100%;
  min-height: 240px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--ink);
  background: var(--ink);
  overflow: hidden;
  position: relative;
}

.qr-reader-mount {
  width: 100%;
}

.camera-placeholder {
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 16px;
  text-align: center;
  color: var(--cream);
  font-size: 14px;
  pointer-events: none;
}

.status-box {
  padding: 12px 14px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--ink);
  font-size: 13px;
  line-height: 1.6;
}

.status-box p {
  margin: 4px 0 0;
}

.status-heading {
  font-size: 15px;
  font-weight: 700;
}

.status-success {
  background: var(--cream);
  color: var(--ink);
}

.status-loading {
  background: var(--soft-yellow);
  color: var(--ink);
}

.status-error {
  background: var(--yellow);
  color: var(--ink);
}

.perm-guide {
  font-weight: 600;
}

.result-rows {
  margin-top: 8px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.result-msg {
  color: var(--purple);
}

.retry-wrap {
  margin-top: 10px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.pending-code {
  font-size: 12px;
  font-weight: 600;
  word-break: break-all;
}

.manual-toggle {
  min-height: 44px;
  border: none;
  background: transparent;
  color: var(--purple);
  font-size: 13px;
  font-weight: 600;
  text-align: left;
  cursor: pointer;
  padding: 0;
}

.manual-box {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.primary-btn,
.secondary-btn {
  width: 100%;
  min-height: 52px;
  border-radius: var(--radius-md);
  font-size: 16px;
  font-weight: 700;
  cursor: pointer;
  border: 1px solid var(--ink);
}

.primary-btn {
  background: var(--rust);
  color: var(--cream);
}

.primary-btn:disabled {
  opacity: 0.6;
  cursor: not-allowed;
}

.secondary-btn {
  background: var(--cream);
  color: var(--ink);
}

.thumb-dock {
  position: fixed;
  left: 0;
  right: 0;
  bottom: 0;
  padding: 12px 14px;
  background: rgba(255, 252, 248, 0.96);
  border-top: 1px solid var(--line-strong);
  z-index: 30;
}

.dock-btn {
  max-width: 496px;
  margin: 0 auto;
  display: block;
}
</style>
