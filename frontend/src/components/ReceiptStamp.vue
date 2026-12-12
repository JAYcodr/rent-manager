<script setup lang="ts">
import { computed } from 'vue'

const props = defineProps<{
  stampSrc?: string
  payeeName?: string
}>()

const sealChars = computed<[string, string, string, string]>(() => {
  const clean = (props.payeeName || '').replace(/\s+/g, '') || '房东'
  if (clean.length === 1) return [clean[0], '氏', '之', '印']
  if (clean.length === 2) return [clean[0], clean[1], '之', '印']
  if (clean.length === 3) return [clean[0], clean[1], clean[2], '印']
  return [clean[0], clean[1], clean[2], clean[3]]
})
</script>

<template>
  <div class="stamp stamp--seal" role="img" :aria-label="`${payeeName || '房东'}个人收款印章`">
    <img v-if="stampSrc" :src="stampSrc" alt="个人收款印章" />
    <svg v-else viewBox="0 0 120 120" aria-hidden="true">
      <rect x="6" y="6" width="108" height="108" rx="8" fill="rgba(184, 56, 40, 0.04)" stroke="#B83828" stroke-width="5" />
      <rect x="13" y="13" width="94" height="94" rx="4" fill="none" stroke="#B83828" stroke-width="1.6" />
      <g
        fill="#B83828"
        font-family="KaiTi, STKaiti, FangSong, 'Songti SC', serif"
        font-weight="800"
        font-size="34"
        text-anchor="middle"
      >
        <text x="82" y="50">{{ sealChars[0] }}</text>
        <text x="82" y="94">{{ sealChars[1] }}</text>
        <text x="38" y="50">{{ sealChars[2] }}</text>
        <text x="38" y="94">{{ sealChars[3] }}</text>
      </g>
    </svg>
  </div>
</template>
