<script setup lang="ts">
import { computed } from 'vue'
import { splitMoneyParts } from '../utils/format'

const props = defineProps<{ value: number | string | null | undefined }>()
const parts = computed(() => splitMoneyParts(props.value))
</script>

<template>
  <span class="money"><span class="money-cur">¥</span>{{ parts.intPart }}<span class="money-dec">{{ parts.decPart }}</span></span>
</template>
