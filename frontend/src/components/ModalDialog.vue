<script setup lang="ts">
import { ref, useId, watch } from 'vue'

const props = defineProps<{
  open: boolean
  title: string
  drawer?: boolean
}>()

const emit = defineEmits<{
  close: []
}>()

const dlgRef = ref<HTMLDialogElement | null>(null)
const titleId = useId()
let pressedOutside = false

watch(
  () => props.open,
  (isOpen) => {
    const dlg = dlgRef.value
    if (!dlg) return
    if (isOpen) {
      if (!dlg.open) dlg.showModal()
    } else if (dlg.open) {
      dlg.close()
    }
  },
  { flush: 'post' }
)

function isOutside(e: PointerEvent, dlg: HTMLDialogElement): boolean {
  const r = dlg.getBoundingClientRect()
  return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom
}

function onPointerDown(e: PointerEvent) {
  if (!dlgRef.value) return
  pressedOutside = isOutside(e, dlgRef.value)
}

function onPointerUp(e: PointerEvent) {
  if (!dlgRef.value) return
  if (pressedOutside && isOutside(e, dlgRef.value)) {
    emit('close')
  }
  pressedOutside = false
}

function onCancel(e: Event) {
  e.preventDefault()
  emit('close')
}
</script>

<template>
  <dialog
    ref="dlgRef"
    :class="{ drawer: Boolean(drawer) }"
    :aria-labelledby="titleId"
    closedby="any"
    @pointerdown="onPointerDown"
    @pointerup="onPointerUp"
    @cancel="onCancel"
  >
    <div class="dlg">
      <div class="dlg-head">
        <h2 :id="titleId" class="dlg-title">{{ title }}</h2>
        <button type="button" class="dlg-close" aria-label="关闭" @click="emit('close')">×</button>
      </div>
      <div class="dlg-body">
        <slot />
      </div>
      <div v-if="$slots.footer" class="dlg-foot">
        <slot name="footer" />
      </div>
    </div>
  </dialog>
</template>
