<script setup lang="ts">
import { nextTick, ref, watch } from 'vue'
import AppIcon from './AppIcon.vue'
import ModalDialog from './ModalDialog.vue'

const props = defineProps<{
  open: boolean
  currentSignature?: string
}>()

const emit = defineEmits<{
  close: []
  save: [dataUri: string]
  clearSaved: []
}>()

const canvasRef = ref<HTMLCanvasElement | null>(null)
const hasStroke = ref(false)
let drawing = false
let lastX = 0
let lastY = 0

function initCanvas() {
  const canvas = canvasRef.value
  if (!canvas) return
  const dpr = window.devicePixelRatio || 1
  const cssW = 460
  const cssH = 180
  canvas.width = cssW * dpr
  canvas.height = cssH * dpr
  const ctx = canvas.getContext('2d')
  if (!ctx) return
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
  ctx.clearRect(0, 0, cssW, cssH)
  ctx.lineCap = 'round'
  ctx.lineJoin = 'round'
  ctx.lineWidth = 3.2
  ctx.strokeStyle = '#142427'
  hasStroke.value = false
}

watch(
  () => props.open,
  async (isOpen) => {
    if (isOpen) {
      await nextTick()
      initCanvas()
    }
  }
)

function getPoint(e: PointerEvent) {
  const canvas = canvasRef.value!
  const rect = canvas.getBoundingClientRect()
  return {
    x: ((e.clientX - rect.left) / rect.width) * 460,
    y: ((e.clientY - rect.top) / rect.height) * 180,
  }
}

function onPointerDown(e: PointerEvent) {
  const canvas = canvasRef.value
  if (!canvas) return
  canvas.setPointerCapture(e.pointerId)
  const pt = getPoint(e)
  drawing = true
  lastX = pt.x
  lastY = pt.y
  const ctx = canvas.getContext('2d')
  if (ctx) {
    ctx.beginPath()
    ctx.moveTo(lastX, lastY)
    ctx.lineTo(lastX + 0.1, lastY + 0.1)
    ctx.stroke()
    hasStroke.value = true
  }
}

function onPointerMove(e: PointerEvent) {
  if (!drawing || !canvasRef.value) return
  const ctx = canvasRef.value.getContext('2d')
  if (!ctx) return
  const pt = getPoint(e)
  ctx.beginPath()
  ctx.moveTo(lastX, lastY)
  ctx.lineTo(pt.x, pt.y)
  ctx.stroke()
  lastX = pt.x
  lastY = pt.y
  hasStroke.value = true
}

function onPointerUp() {
  drawing = false
}

function onSave() {
  const canvas = canvasRef.value
  if (!canvas || !hasStroke.value) return
  emit('save', canvas.toDataURL('image/png'))
}
</script>

<template>
  <ModalDialog :open="open" title="手写电子签名" @close="emit('close')">
    <div class="note note--teal">
      <AppIcon name="pen" />
      <span>在下方空白框内用鼠标或触控板签下您的名字，保存后每张房租收款单都会自动带上您的电子签名。</span>
    </div>

    <div class="sig-pad-wrap">
      <canvas
        ref="canvasRef"
        class="sig-pad-canvas"
        @pointerdown="onPointerDown"
        @pointermove="onPointerMove"
        @pointerup="onPointerUp"
        @pointercancel="onPointerUp"
      />
      <div v-if="!hasStroke" class="sig-pad-placeholder">请在此处手写签名</div>
    </div>

    <div v-if="currentSignature" class="sig-current">
      <span class="task-meta">当前已保存的电子签名：</span>
      <img :src="currentSignature" alt="当前电子签名" />
    </div>

    <template #footer>
      <button type="button" class="btn" @click="initCanvas">重写</button>
      <button v-if="currentSignature" type="button" class="btn btn-danger-soft" @click="emit('clearSaved')">
        清除已保存签名
      </button>
      <button type="button" class="btn btn-primary btn-lg" :disabled="!hasStroke" @click="onSave">
        <AppIcon name="check" />保存电子签名
      </button>
    </template>
  </ModalDialog>
</template>
