import assert from 'node:assert/strict'
import test from 'node:test'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { fileURLToPath } from 'node:url'
import { createServer } from 'vite'

let viteServer
let NearbyFacilitiesPanel

test.before(async () => {
  viteServer = await createServer({
    configFile: fileURLToPath(new URL('../vite.config.js', import.meta.url)),
    root: fileURLToPath(new URL('../', import.meta.url)),
    server: { middlewareMode: true },
    appType: 'custom',
    logLevel: 'silent',
  })
  ;({ default: NearbyFacilitiesPanel } = await viteServer.ssrLoadModule('/src/NearbyFacilitiesPanel.jsx'))
})

test.after(async () => {
  await viteServer?.close()
})

const mission = {
  mission_id: 'mission-12',
  disaster_id: 'disaster-4',
  status: 'ASSIGNED',
  destination_latitude: 12.9716,
  destination_longitude: 77.5946,
}

function renderPanel(overrides = {}) {
  const props = {
    missions: [mission],
    missionsLoading: false,
    missionsError: '',
    selectedMissionId: mission.mission_id,
    onMissionChange() {},
    radiusKm: '10',
    onRadiusChange() {},
    facilities: [],
    response: null,
    loading: false,
    error: '',
    searched: false,
    onSearch() {},
    onViewMap() {},
    ...overrides,
  }
  return renderToStaticMarkup(createElement(NearbyFacilitiesPanel, props))
}

test('renders mission coordinates and a visible loading state', () => {
  const html = renderPanel({ loading: true })

  assert.match(html, /GEOAPIFY PLACES SEARCH/)
  assert.match(html, /Searching Geoapify for nearby facilities/)
  assert.match(html, /Search origin: 12\.9716, 77\.5946/)
  assert.match(html, /disabled=""[^>]*>Searching\.\.\./)
})

test('renders API errors accessibly', () => {
  const html = renderPanel({ error: 'Geoapify is temporarily unavailable.' })

  assert.match(html, /role="alert"/)
  assert.match(html, /Geoapify is temporarily unavailable\./)
  assert.doesNotMatch(html, /nearby-facility-card/)
})

test('renders an empty-result state and attribution', () => {
  const html = renderPanel({
    searched: true,
    response: { facilities: [], attribution: '© Geoapify | © OpenStreetMap contributors' },
  })

  assert.match(html, /No mapped hospitals, clinics, or shelters were found within 10 km/)
  assert.match(html, /© Geoapify \| © OpenStreetMap contributors/)
  assert.match(html, /© OpenStreetMap contributors/)
})

test('renders categorized facilities and their available details', () => {
  const html = renderPanel({
    facilities: [
      {
        facility_id: 'geo-place-18',
        source: 'GEOAPIFY',
        name: 'Central Hospital',
        facility_type: 'hospital',
        distance_km: 1.24,
        address: { address_line1: 'Central Road', city: 'Bengaluru' },
      },
      {
        facility_id: 'geo-place-27',
        source: 'GEOAPIFY',
        name: 'Community Shelter',
        facility_type: 'shelter',
        distance_km: 2.5,
        address: null,
      },
      {
        facility_id: 'geo-place-31',
        source: 'GEOAPIFY',
        name: 'العيادة المجتمعية',
        original_name: 'Neighborhood Clinic',
        facility_type: 'clinic',
        distance_km: 19,
        address: { formatted: 'North Avenue, Bengaluru' },
      },
      {
        facility_id: 'geo-place-42',
        source: 'GEOAPIFY',
        name: 'Same Name',
        original_name: 'Same Name',
        facility_type: 'hospital',
        distance_km: 3,
        address: null,
      },
    ],
    response: { attribution: '© Geoapify | © OpenStreetMap contributors' },
    searched: true,
  })

  assert.match(html, /Hospitals &amp; clinics/)
  assert.match(html, /Shelters/)
  assert.match(html, /class="nearby-facility-category">Hospital<\/span>/)
  assert.match(html, /class="nearby-facility-category">Shelter<\/span>/)
  assert.match(html, /class="nearby-facility-name">Central Hospital<\/strong>/)
  assert.match(html, /class="nearby-facility-category">Clinic<\/span>/)
  assert.match(html, /class="nearby-facility-name">العيادة المجتمعية<\/strong>/)
  assert.match(html, /Original name:<\/strong> Neighborhood Clinic/)
  assert.equal((html.match(/class="nearby-facility-original-name"/g) || []).length, 1)
  assert.match(html, /1\.2 km away/)
  assert.match(html, /19\.0 km away/)
  assert.match(html, /Central Road, Bengaluru/)
  assert.match(html, /North Avenue, Bengaluru/)
  assert.match(html, /Address unavailable/)
  assert.match(html, /Source: Geoapify/)
  assert.match(html, /© Geoapify \| © OpenStreetMap contributors/)
  assert.match(html, /View on existing map/)
})
