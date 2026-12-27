#!/usr/bin/env node
// Draws the 1200 × 630 preview image of a website from the light README banner. Needs Playwright.
//   node docs-site/card.cjs BANNER.svg card.png
const { chromium } = require('playwright')
const { readFileSync } = require('node:fs')

const [banner, card] = process.argv.slice(2)
if (!card) throw new Error('usage: card.cjs BANNER.svg card.png')
const svg = readFileSync(banner, 'utf8')
// The background gradient of the banner continues to the edge of the card.
const stops = [...svg.match(/<linearGradient id="wash"[\s\S]*?<\/linearGradient>/)[0].matchAll(/stop-color="(#\w+)"/g)]
const edge = stops.map(stop => stop[1])

;(async () => {
  const browser = await chromium.launch()
  const page = await browser.newPage({ viewport: { width: 1200, height: 630 } })
  await page.setContent(`<style>
    body { margin: 0; height: 630px; display: grid; place-items: center; background: linear-gradient(135deg, ${edge[0]} 43%, ${edge.at(-1)}) }
    svg { width: 1120px; height: auto; display: block } svg > rect:first-of-type { display: none }
  </style>${svg}`)
  await page.screenshot({ path: card })
  await browser.close()
})()
