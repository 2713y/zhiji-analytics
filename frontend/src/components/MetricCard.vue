<script setup lang="ts">
interface Props {
  title: string
  value: string
  unit?: string
  note?: string
  accent?: "rust" | "yellow" | "purple" | "ink"
  loading?: boolean
}

withDefaults(defineProps<Props>(), {
  unit: "",
  note: "",
  accent: "rust",
  loading: false,
})
</script>

<template>
  <div class="metric-card" :class="`accent-${accent}`">
    <div class="metric-top">
      <span class="metric-title">{{ title }}</span>
      <span class="metric-dot" aria-hidden="true" />
    </div>

    <div v-if="loading" class="metric-skeleton">
      <el-skeleton :rows="1" animated />
    </div>

    <template v-else>
      <div class="metric-value-row tabular-nums">
        <span class="metric-value">{{ value }}</span>
        <span v-if="unit" class="metric-unit">{{ unit }}</span>
      </div>
      <div v-if="note" class="metric-note">{{ note }}</div>
    </template>
  </div>
</template>

<style scoped>
.metric-card {
  background: var(--white);
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
  padding: 16px 18px;
  box-shadow: var(--shadow);
  display: flex;
  flex-direction: column;
  gap: 8px;
  position: relative;
  overflow: hidden;
}

.metric-card::before {
  content: "";
  position: absolute;
  left: 0;
  top: 0;
  bottom: 0;
  width: 4px;
}

.accent-rust::before {
  background: var(--rust);
}
.accent-yellow::before {
  background: var(--yellow);
}
.accent-purple::before {
  background: var(--purple);
}
.accent-ink::before {
  background: var(--ink);
}

.metric-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.metric-title {
  font-size: 13px;
  font-weight: 600;
  color: var(--purple);
}

.metric-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  border: 1px solid var(--ink);
}

.accent-rust .metric-dot {
  background: var(--rust);
}
.accent-yellow .metric-dot {
  background: var(--yellow);
}
.accent-purple .metric-dot {
  background: var(--purple);
}
.accent-ink .metric-dot {
  background: var(--ink);
}

.metric-value-row {
  display: flex;
  align-items: baseline;
  justify-content: flex-end;
  gap: 4px;
}

.metric-value {
  font-size: 24px;
  font-weight: 700;
  color: var(--ink);
  line-height: 1.2;
}

.metric-unit {
  font-size: 12px;
  color: var(--purple);
  font-weight: 600;
}

.metric-note {
  font-size: 12px;
  color: var(--purple);
  text-align: right;
}

.metric-skeleton {
  padding-top: 4px;
}
</style>
