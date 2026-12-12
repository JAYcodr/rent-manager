<script setup lang="ts">
import { computed } from 'vue'

const props = defineProps<{
  kind: 'allPaid' | 'noTodo' | 'noResult'
  title: string
  sub: string
}>()

const imgSrc = computed(() => {
  if (props.kind === 'allPaid') return './assets/v4/empty-all-paid.png'
  if (props.kind === 'noTodo') return './assets/v4/empty-no-todo.png'
  return './assets/v4/empty-no-result.png'
})
</script>

<template>
  <div class="empty">
    <img :src="imgSrc" alt="" aria-hidden="true" />
    <div class="empty-title">{{ title }}</div>
    <div class="empty-sub">{{ sub }}</div>
  </div>
</template>
