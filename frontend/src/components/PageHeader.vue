<script setup lang="ts">
import { useDataStore } from "@/stores/data"
import { formatDateTime } from "@/utils/format"

interface Props {
  title: string
  subtitle?: string
  showRevision?: boolean
}

withDefaults(defineProps<Props>(), {
  subtitle: "",
  showRevision: true,
})

const dataStore = useDataStore()
</script>

<template>
  <header class="page-header">
    <div class="header-main">
      <h1 class="page-title">{{ title }}</h1>
      <p v-if="subtitle" class="page-subtitle">{{ subtitle }}</p>
    </div>

    <div class="header-right">
      <div v-if="showRevision" class="revision-pill tabular-nums">
        <span>数据版本 v{{ dataStore.revision }}</span>
        <span class="sep">·</span>
        <span>更新于 {{ formatDateTime(dataStore.lastUpdatedAt) }}</span>
      </div>
      <slot name="actions" />
    </div>
  </header>
</template>

<style scoped>
.page-header {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 14px;
  flex-wrap: wrap;
  margin-bottom: 16px;
}

.page-title {
  margin: 0;
  font-size: 22px;
  font-weight: 700;
  color: var(--ink);
  letter-spacing: 0.01em;
}

.page-subtitle {
  margin: 4px 0 0;
  font-size: 13px;
  color: var(--purple);
}

.header-right {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.revision-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 5px 12px;
  background: var(--cream);
  border: 1px solid var(--line-strong);
  border-radius: 999px;
  font-size: 12px;
  color: var(--ink);
}

.sep {
  color: var(--purple);
}
</style>
