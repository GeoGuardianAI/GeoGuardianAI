import assert from 'node:assert/strict'
import test from 'node:test'
import { readFile } from 'node:fs/promises'

const appSource = await readFile(new URL('./App.jsx', import.meta.url), 'utf8')

test('vehicle workspace distinguishes demo, unprovisioned, and response-eligible profiles', () => {
  assert.match(appSource, /DEMO PROFILE · not for response/)
  assert.match(appSource, /Operator profile · unprovisioned/)
  assert.match(appSource, /Not eligible for response/)
  assert.match(appSource, /Response-Eligible Vehicles/)
})
