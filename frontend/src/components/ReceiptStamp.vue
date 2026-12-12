<script setup lang="ts">
defineProps<{
  stampSrc?: string
}>()
</script>

<template>
  <div class="stamp" role="img" aria-label="收租专用收款章">
    <img :src="stampSrc || './assets/v4/stamp.png'" alt="" />
    <svg v-if="!stampSrc" viewBox="0 0 1920 1920" aria-hidden="true">
      <defs>
        <path id="stampArc" d="M 460,960 A 500,500 0 1,1 1460,960" />
      </defs>
      <text font-size="190" font-weight="800" letter-spacing="40" fill="#B83828">
        <textPath href="#stampArc" startOffset="50%" text-anchor="middle">收租专用</textPath>
      </text>
      <text x="960" y="1480" text-anchor="middle" font-size="200" font-weight="800" letter-spacing="30" fill="#B83828">
        收款章
      </text>
    </svg>
  </div>
</template>
