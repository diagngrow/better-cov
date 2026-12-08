export function compute(unitPrice: number, quantity: number): number {
  return unitPrice * quantity
}

export function discount(amount: number, percent: number): number {
  return amount - Math.floor((amount * percent) / 100)
}
