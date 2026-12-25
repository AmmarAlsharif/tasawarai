import assert from 'node:assert/strict'
import { test } from 'node:test'
import { onBrandTextColor } from './brand-workspace'

const MIN_CONTRAST = 4.5

/** WCAG 2.x relative luminance, computed independently of the code under test. */
function relativeLuminance(hex: string): number {
  assert.match(hex, /^#[0-9A-Fa-f]{6}$/)
  const [r, g, b] = [1, 3, 5].map((i) => {
    const channel = parseInt(hex.slice(i, i + 2), 16) / 255
    return channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4
  })
  return 0.2126 * r + 0.7152 * g + 0.0722 * b
}

function contrastRatio(a: string, b: string): number {
  const [light, dark] = [relativeLuminance(a), relativeLuminance(b)].sort((x, y) => y - x)
  return (light + 0.05) / (dark + 0.05)
}

const brandColors = [
  ['amber', '#F59E0B'],
  ['orange', '#F97316'],
  ['green', '#22C55E'],
]

for (const [name, brand] of brandColors) {
  test(`${name} ${brand} gets text with at least ${MIN_CONTRAST}:1 contrast`, () => {
    const text = onBrandTextColor(brand)
    const ratio = contrastRatio(brand, text)
    assert.ok(
      ratio >= MIN_CONTRAST,
      `${text} on ${name} ${brand} is ${ratio.toFixed(2)}:1, needs at least ${MIN_CONTRAST}:1`,
    )
  })
}
