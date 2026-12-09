import { mount } from '@vue/test-utils'
import { expect, test } from 'vitest'
import PriceTag from '../src/components/PriceTag.vue'

test('PriceTag shows the total without promotion', () => {
  const wrapper = mount(PriceTag, { props: { unitPrice: 4, quantity: 3 } })

  expect(wrapper.text()).toBe('12 €')
})
