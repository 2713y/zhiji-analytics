import { onUnmounted, ref } from "vue"
import type { Html5Qrcode } from "html5-qrcode"

export interface UseScannerOptions {
  elementId: string
  onDecode: (decodedText: string) => void | Promise<void>
}

export function useScanner(options: UseScannerOptions) {
  const isScanning = ref(false)
  const isStarting = ref(false)
  const permissionDenied = ref(false)
  const cameraError = ref<string | null>(null)
  const submitLocked = ref(false)

  let instance: Html5Qrcode | null = null

  async function stop() {
    if (!instance) {
      isScanning.value = false
      return
    }
    try {
      if (instance.isScanning) {
        await instance.stop()
      }
      instance.clear()
    } catch {
      // 忽略停止阶段摄像头已释放的异常
    } finally {
      instance = null
      isScanning.value = false
    }
  }

  async function start() {
    if (isStarting.value || isScanning.value) return
    isStarting.value = true
    permissionDenied.value = false
    cameraError.value = null

    try {
      const { Html5Qrcode: Html5QrcodeCtor, Html5QrcodeSupportedFormats } = await import("html5-qrcode")
      if (!instance) {
        instance = new Html5QrcodeCtor(options.elementId, {
          formatsToSupport: [Html5QrcodeSupportedFormats.QR_CODE],
          useBarCodeDetectorIfSupported: false,
          verbose: false,
        })
      }

      await instance.start(
        { facingMode: "environment" },
        {
          fps: 5,
          qrbox: { width: 240, height: 240 },
          disableFlip: false,
        },
        async (decodedText: string) => {
          if (submitLocked.value) return
          submitLocked.value = true
          try {
            await stop()
            await options.onDecode(decodedText)
          } finally {
            // 解锁交由页面在完成或点击“继续扫描”时处理，防止重复触发
          }
        },
        () => {
          // 单帧未检测到二维码属于正常现象，不报错
        },
      )
      isScanning.value = true
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : String(err)
      const lower = msg.toLowerCase()
      if (
        lower.includes("notallowed") ||
        lower.includes("permission") ||
        lower.includes("denied")
      ) {
        permissionDenied.value = true
        cameraError.value = "摄像头权限被拒绝，请在浏览器地址栏或系统设置中允许访问相机后重试。"
      } else if (lower.includes("notfound") || lower.includes("no camera")) {
        cameraError.value = "未检测到可用后置摄像头，请确认设备相机正常或改用下方手动扫码输入。"
      } else if (lower.includes("secure") || lower.includes("https")) {
        cameraError.value = "当前页面未通过 HTTPS 或受信任本地地址打开，浏览器禁止调用摄像头。"
      } else {
        cameraError.value = `无法启动摄像头：${msg}`
      }
      await stop()
    } finally {
      isStarting.value = false
    }
  }

  function unlockSubmit() {
    submitLocked.value = false
  }

  /** 解码用户上传的二维码图片：走 html5-qrcode 的 scanFile，不占用摄像头。 */
  async function scanFile(file: File): Promise<string> {
    const { Html5Qrcode: Html5QrcodeCtor, Html5QrcodeSupportedFormats } = await import(
      "html5-qrcode"
    )
    const containerId = `${options.elementId}-file`
    let container = document.getElementById(containerId)
    if (!container) {
      container = document.createElement("div")
      container.id = containerId
      container.style.position = "fixed"
      container.style.left = "-9999px"
      container.style.top = "0"
      container.style.width = "320px"
      container.style.height = "320px"
      document.body.appendChild(container)
    }
    const helper = new Html5QrcodeCtor(containerId, {
      formatsToSupport: [Html5QrcodeSupportedFormats.QR_CODE],
      useBarCodeDetectorIfSupported: false,
      verbose: false,
    })
    try {
      return await helper.scanFile(file, false)
    } finally {
      try {
        helper.clear()
      } catch {
        // 清理阶段的异常不影响解码结果
      }
    }
  }

  onUnmounted(() => {
    void stop()
  })

  return {
    isScanning,
    isStarting,
    permissionDenied,
    cameraError,
    submitLocked,
    start,
    stop,
    unlockSubmit,
    scanFile,
  }
}
