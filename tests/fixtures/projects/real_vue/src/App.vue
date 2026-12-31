<template>
  <PriceTag :unit-price="4" :quantity="3" />
  <p>{{ summary() }}</p>
</template>

<script setup lang="ts">
import PriceTag from './components/PriceTag.vue'
import { compute, discount } from './utils/pricing'

function summary(): number {
  return discount(compute(4, 3), 10)
}
</script>
