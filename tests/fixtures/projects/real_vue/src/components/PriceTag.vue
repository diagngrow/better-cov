<template>
  <span class="price">{{ label(quantity) }}</span>
</template>

<script setup lang="ts">
import { compute, discount } from '../utils/pricing'

const props = defineProps<{ unitPrice: number; quantity: number; promo?: number }>()

function label(quantity: number): string {
  const total = compute(props.unitPrice, quantity)
  return props.promo ? `${discount(total, props.promo)} €` : `${total} €`
}
</script>
