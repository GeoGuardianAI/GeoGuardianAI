import assert from 'node:assert/strict'
import test from 'node:test'
import { readFile } from 'node:fs/promises'

const appSource = await readFile(new URL('./App.jsx', import.meta.url), 'utf8')

test('removes demo shelter management without removing nearby-facility map markers', () => {
  assert.doesNotMatch(
    appSource,
    /EmergencyShelterManagement|shelter-management-title|Shelter Management|\/shelters|\/nearest-shelter|ACCEPTING_EVACUEES|CAPACITY CONTROL/,
  )
  assert.doesNotMatch(
    appSource,
    /Lower Manhattan Community Shelter|Los Angeles Civic Relief Center|Chicago Westside Emergency Shelter|Houston Flood Evacuation Shelter/,
  )
  assert.doesNotMatch(appSource, /shelter\.status|shelter\.available_capacity|Find nearest shelter/)
  assert.match(appSource, /NearbyFacilitiesPanel/)
  assert.match(appSource, /nearbyFacilities\.filter/)
  assert.match(appSource, /kind: 'nearby-facility'/)
})
