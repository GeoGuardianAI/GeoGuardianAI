import assert from 'node:assert/strict'
import test from 'node:test'
import { readFile } from 'node:fs/promises'

const [appSource, appStyles, driverComponentSource, controllerSource] = await Promise.all([
  readFile(new URL('./App.jsx', import.meta.url), 'utf8'),
  readFile(new URL('./App.css', import.meta.url), 'utf8'),
  readFile(new URL('./DriverGpsSharing.jsx', import.meta.url), 'utf8'),
  readFile(new URL('./driverGpsSharing.js', import.meta.url), 'utf8'),
])

test('Driver GPS Sharing stays mounted while its workspace is hidden', () => {
  assert.equal((appSource.match(/<DriverGpsSharing\b/g) || []).length, 1)
  assert.match(
    appSource,
    /<section id="vehicles" className="page-section"><ModuleHeader moduleId="vehicles" \/><DriverGpsSharing onStopRecorded=/,
  )
  assert.doesNotMatch(
    appSource,
    /activeModule\s*===\s*['"]facilities['"]\s*&&\s*<DriverGpsSharing/,
  )
  assert.match(
    appStyles,
    /\.dashboard-content > #vehicles,\s*[\s\S]*?display: none;/,
  )
  assert.match(appStyles, /\.workspace-facilities > #vehicles\s*\{\s*display: block;/)
  assert.match(driverComponentSource, /document\.addEventListener\('visibilitychange', stopWhenPageHidden\)/)
  assert.match(driverComponentSource, /document\.visibilityState === 'hidden'\) controller\.stopLocally\(\)/)
  assert.match(driverComponentSource, /controller\.destroy\(\)/)
  assert.match(controllerSource, /credential = ''/)
})

test('explicit stop refreshes audit activity only after backend confirmation', () => {
  assert.match(driverComponentSource, /const result = await controllerRef\.current\?\.stopSharing\(\)/)
  assert.match(
    driverComponentSource,
    /const result = await controllerRef\.current\?\.stopSharing\(\)\s*if \(!mountedRef\.current\) return\s*setCredential\(''\)\s*setDevice\(null\)/,
  )
  assert.match(driverComponentSource, /if \(result\?\.confirmed\) \{\s*setStopNotice/)
  assert.match(driverComponentSource, /Sharing stopped locally, but the backend stop event was not confirmed/)
  assert.match(
    appSource,
    /onStopRecorded=\{\(\) => \{\s*setAuditMissionId\(''\);\s*return fetchAuditEvents\('', 0\)\s*\}\}/,
  )
})
