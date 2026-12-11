import assert from 'node:assert/strict'
import test from 'node:test'

import {
  facilityAddressLabel,
  facilityDisplayName,
  facilityDistanceLabel,
  facilitySourceLabel,
  nearbyFacilityKey,
  requestNearbyFacilities,
} from './nearbyFacilities.js'

function response({ ok = true, status = 200, body }) {
  return {
    ok,
    status,
    json: async () => body,
  }
}

test('requests facilities using mission destination and chosen radius', async () => {
  let requestedUrl
  const result = {
    origin: { latitude: 12.9716, longitude: 77.5946 },
    radius_km: 5,
    facilities: [],
    attribution: '© Geoapify | © OpenStreetMap contributors',
  }

  const data = await requestNearbyFacilities(
    { destination_latitude: 12.9716, destination_longitude: 77.5946 },
    '5',
    async (url) => {
      requestedUrl = new URL(url)
      return response({ body: result })
    },
  )

  assert.equal(requestedUrl.pathname, '/nearby-facilities')
  assert.equal(requestedUrl.searchParams.get('latitude'), '12.9716')
  assert.equal(requestedUrl.searchParams.get('longitude'), '77.5946')
  assert.equal(requestedUrl.searchParams.get('radius_km'), '5')
  assert.equal(data, result)
})

test('reports structured API errors without hiding their message', async () => {
  await assert.rejects(
    requestNearbyFacilities(
      { destination_latitude: 1, destination_longitude: 2 },
      10,
      async () => response({
        ok: false,
        status: 503,
        body: { detail: { code: 'geoapify_rate_limited', message: 'Retry later.' } },
      }),
    ),
    { message: 'Retry later.' },
  )
})

test('rejects missing or invalid mission coordinates and radius before fetching', async () => {
  let fetchCount = 0
  const fetchImpl = async () => {
    fetchCount += 1
    return response({ body: { facilities: [] } })
  }

  await assert.rejects(
    requestNearbyFacilities(null, 10, fetchImpl),
    /valid destination coordinates/,
  )
  await assert.rejects(
    requestNearbyFacilities(
      { destination_latitude: 91, destination_longitude: 2 },
      10,
      fetchImpl,
    ),
    /valid destination coordinates/,
  )
  await assert.rejects(
    requestNearbyFacilities(
      { destination_latitude: 1, destination_longitude: 2 },
      51,
      fetchImpl,
    ),
    /no more than 50 km/,
  )
  assert.equal(fetchCount, 0)
})

test('rejects malformed success responses and preserves empty results', async () => {
  await assert.rejects(
    requestNearbyFacilities(
      { destination_latitude: 1, destination_longitude: 2 },
      10,
      async () => response({ body: { result: [] } }),
    ),
    /invalid response/,
  )

  const data = await requestNearbyFacilities(
    { destination_latitude: 1, destination_longitude: 2 },
    10,
    async () => response({ body: { facilities: [] } }),
  )
  assert.deepEqual(data.facilities, [])
})

test('formats missing names, distances, and available address fields safely', () => {
  assert.equal(facilityDisplayName('  '), 'Name unavailable')
  assert.equal(facilityDisplayName(' Mapped Clinic '), 'Mapped Clinic')
  assert.equal(facilityDistanceLabel(2.345), '2.3 km')
  assert.equal(facilityDistanceLabel(Number.NaN), 'Distance unavailable')
  assert.equal(facilityDistanceLabel(null), 'Distance unavailable')
  assert.equal(facilitySourceLabel('GEOAPIFY'), 'Geoapify')
  assert.equal(facilitySourceLabel('OPENSTREETMAP'), 'OpenStreetMap')
  assert.equal(facilitySourceLabel(null), 'Unknown')
  assert.equal(
    nearbyFacilityKey({ facility_id: 'geo-place-7', osm_id: null }, 2),
    'facility-geo-place-7',
  )
  assert.equal(
    nearbyFacilityKey({ osm_type: 'way', osm_id: 27 }, 2),
    'osm-way-27',
  )
  assert.equal(nearbyFacilityKey({}, 2), 'facility-2')
  assert.equal(
    facilityAddressLabel({
      street: 'Main Road',
      city: 'Bengaluru',
      postcode: '560001',
      unknown: 'Ignored',
    }),
    'Main Road, Bengaluru, 560001',
  )
  assert.equal(
    facilityAddressLabel({ address_line1: '12 Main Road', address_line2: 'Bengaluru' }),
    '12 Main Road, Bengaluru',
  )
  assert.equal(
    facilityAddressLabel({ formatted: '12 Main Road, Bengaluru' }),
    '12 Main Road, Bengaluru',
  )
  assert.equal(facilityAddressLabel(null), '')
})
