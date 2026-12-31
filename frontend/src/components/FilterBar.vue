<script setup lang="ts">
import { useDataStore } from "@/stores/data"
import type { GarmentSize } from "@/types/api"

export interface FilterBarModel {
  start: string
  end: string
  type_id?: number
  size?: GarmentSize | ""
  keyword?: string
}

interface Props {
  modelValue: FilterBarModel
  showDate?: boolean
  showCategory?: boolean
  showSize?: boolean
  showKeyword?: boolean
  keywordPlaceholder?: string
}

const props = withDefaults(defineProps<Props>(), {
  showDate: true,
  showCategory: true,
  showSize: false,
  showKeyword: false,
  keywordPlaceholder: "输入关键字搜索",
})

const emit = defineEmits<{
  (e: "update:modelValue", value: FilterBarModel): void
  (e: "search"): void
  (e: "reset"): void
}>()

const dataStore = useDataStore()
const SIZES: GarmentSize[] = ["XS", "S", "M", "L", "XL", "XXL", "FREE"]

function updateField<K extends keyof FilterBarModel>(key: K, val: FilterBarModel[K]) {
  emit("update:modelValue", {
    ...props.modelValue,
    [key]: val,
  })
}
</script>

<template>
  <div class="filter-bar zhiji-card">
    <div class="filter-fields">
      <div v-if="showKeyword" class="filter-item">
        <label class="filter-label">关键字</label>
        <el-input
          :model-value="modelValue.keyword ?? ''"
          :placeholder="keywordPlaceholder"
          clearable
          style="width: 210px"
          @update:model-value="(v: string) => updateField('keyword', v)"
          @keyup.enter="emit('search')"
        />
      </div>

      <div v-if="showDate" class="filter-item">
        <label class="filter-label">起始日期</label>
        <el-date-picker
          :model-value="modelValue.start"
          type="date"
          value-format="YYYY-MM-DD"
          placeholder="开始日期"
          style="width: 148px"
          @update:model-value="(v: string | null) => updateField('start', v ?? '')"
        />
      </div>

      <div v-if="showDate" class="filter-item">
        <label class="filter-label">结束日期</label>
        <el-date-picker
          :model-value="modelValue.end"
          type="date"
          value-format="YYYY-MM-DD"
          placeholder="结束日期"
          style="width: 148px"
          @update:model-value="(v: string | null) => updateField('end', v ?? '')"
        />
      </div>

      <div v-if="showCategory" class="filter-item">
        <label class="filter-label">服装品类</label>
        <el-select
          :model-value="modelValue.type_id"
          placeholder="全部品类"
          clearable
          style="width: 148px"
          @update:model-value="(v: number | undefined) => updateField('type_id', v || undefined)"
        >
          <el-option
            v-for="t in dataStore.garmentTypes"
            :key="t.type_id"
            :label="t.type_name"
            :value="t.type_id"
          />
        </el-select>
      </div>

      <div v-if="showSize" class="filter-item">
        <label class="filter-label">尺码</label>
        <el-select
          :model-value="modelValue.size ?? ''"
          placeholder="全部尺码"
          clearable
          style="width: 116px"
          @update:model-value="(v: GarmentSize | undefined) => updateField('size', v ?? '')"
        >
          <el-option v-for="s in SIZES" :key="s" :label="s" :value="s" />
        </el-select>
      </div>

      <slot name="extra" />
    </div>

    <div class="filter-actions">
      <el-button type="primary" @click="emit('search')">查询</el-button>
      <el-button @click="emit('reset')">重置</el-button>
      <slot name="actions" />
    </div>
  </div>
</template>

<style scoped>
.filter-bar {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 14px;
  flex-wrap: wrap;
  padding: 14px 18px;
}

.filter-fields {
  display: flex;
  align-items: flex-end;
  flex-wrap: wrap;
  gap: 12px;
}

.filter-item {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.filter-label {
  font-size: 12px;
  font-weight: 600;
  color: var(--purple);
}

.filter-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
</style>
