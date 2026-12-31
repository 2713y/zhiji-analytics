<script setup lang="ts">
interface Props {
  loading?: boolean
  error?: string | null
  empty?: boolean
  emptyText?: string
  minHeight?: string
}

withDefaults(defineProps<Props>(), {
  loading: false,
  error: null,
  empty: false,
  emptyText: "暂无相关数据",
  minHeight: "180px",
})

const emit = defineEmits<{
  (e: "retry"): void
}>()
</script>

<template>
  <div v-if="loading" class="state-box" :style="{ minHeight }">
    <el-skeleton :rows="4" animated style="width: 100%; max-width: 620px" />
    <span class="state-sub">数据加载中，请稍候…</span>
  </div>

  <div v-else-if="error" class="state-box state-error" :style="{ minHeight }">
    <div class="state-badge zhiji-badge-yellow">加载失败</div>
    <p class="state-msg">{{ error }}</p>
    <el-button type="primary" size="small" @click="emit('retry')">重新加载</el-button>
  </div>

  <div v-else-if="empty" class="state-box state-empty" :style="{ minHeight }">
    <div class="state-badge zhiji-badge-cream">暂无数据</div>
    <p class="state-msg">{{ emptyText }}</p>
  </div>

  <slot v-else />
</template>

<style scoped>
.state-box {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 10px;
  padding: 24px 16px;
  text-align: center;
}

.state-sub {
  font-size: 12px;
  color: var(--purple);
}

.state-msg {
  margin: 0;
  font-size: 13px;
  color: var(--ink);
  max-width: 480px;
  line-height: 1.6;
}
</style>
