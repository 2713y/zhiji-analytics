<script setup lang="ts">
import { computed } from "vue"
import { ROLE_META, useIdentityStore, type SwitchableRole } from "@/stores/identity"

const props = withDefaults(
  defineProps<{
    compact?: boolean
  }>(),
  { compact: false },
)

const identity = useIdentityStore()

const options: Array<{ role: SwitchableRole; label: string; hint: string }> = [
  { role: "viewer", label: "访客只读", hint: ROLE_META.viewer.desc },
  { role: "staff", label: "店员扫码", hint: ROLE_META.staff.desc },
  { role: "manager", label: "店长全权", hint: ROLE_META.manager.desc },
]

const activeLabel = computed(() => identity.meta.shortLabel)

async function handleSwitch(role: SwitchableRole) {
  await identity.switchTo(role)
}
</script>

<template>
  <div class="identity-switcher" :class="{ compact: props.compact }">
    <span class="identity-label">演示身份</span>
    <div class="identity-pills" role="group" aria-label="演示身份一键切换">
      <button
        v-for="option in options"
        :key="option.role"
        type="button"
        class="identity-pill"
        :class="{ active: identity.role === option.role }"
        :title="option.hint"
        :aria-pressed="identity.role === option.role"
        :disabled="identity.switching"
        @click="handleSwitch(option.role)"
      >
        {{ option.label }}
      </button>
    </div>
    <span v-if="!props.compact" class="identity-state" :class="identity.meta.badgeClass">
      当前：{{ activeLabel }}
      <template v-if="identity.authEnforced">· 已强制鉴权</template>
    </span>
    <span v-if="identity.lastError" class="identity-error" role="alert">
      {{ identity.lastError }}
    </span>
  </div>
</template>

<style scoped>
.identity-switcher {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.identity-label {
  font-size: 11px;
  color: var(--purple);
  letter-spacing: 0.04em;
}

.identity-pills {
  display: inline-flex;
  padding: 2px;
  border: 1px solid var(--ink);
  border-radius: 999px;
  background: var(--cream);
  gap: 2px;
}

.identity-pill {
  min-height: 28px;
  padding: 3px 10px;
  border: none;
  border-radius: 999px;
  background: transparent;
  color: var(--ink);
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  white-space: nowrap;
}

.identity-pill.active {
  background: var(--rust);
  color: var(--cream);
}

.identity-pill:disabled {
  opacity: 0.6;
  cursor: progress;
}

.identity-state {
  font-size: 11px;
  font-weight: 600;
  padding: 2px 8px;
  border-radius: 999px;
  border: 1px solid var(--line-strong);
  background: var(--white);
  color: var(--ink);
}

.role-viewer {
  background: var(--paper);
}

.role-staff {
  background: var(--soft-yellow);
}

.role-manager {
  background: var(--yellow);
}

.identity-error {
  font-size: 11px;
  color: var(--rust);
  max-width: 260px;
}

.compact {
  gap: 6px;
}

.compact .identity-label {
  display: none;
}

.compact .identity-pill {
  min-height: 34px;
  padding: 4px 12px;
  font-size: 13px;
}
</style>
