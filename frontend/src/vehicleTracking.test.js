import assert from 'node:assert/strict'
import test from 'node:test'

import {
  buildVehicleMapLocations,
  describeVehicleGpsSharing,
  getVehicleFreshness,
  hasGpsTelemetry,
  normalizeVehicleList,
  startVehiclePolling,
  VEHICLE_POLL_INTERVAL_MS,
} from './vehicleTracking.js'

const now = Date.parse('2026-12-11T10:00:00.000Z')

function demoVehicle(overrides = {}) {
  return {
    vehicle_id: 'ambulance-blr-01',
    name: 'Bengaluru Central Ambulance',
    vehicle_type: 'AMBULANCE',
    latitude: 12.9716,
    longitude: 77.5946,
    status: 'IN_TRANSIT',
    assigned_mission_id: 'mission-2001',
    current_mission_id: 'mission-2001',
    data_source: 'DEMO_SEED',
    device_provisioned: false,
    eligible_for_response: false,
    location_accuracy_m: null,
    location_recorded_at: null,
    location_received_at: null,
    gps_sharing_state: null,
    ...overrides,
  }
}

test('DEMO_SEED coordinates without a received timestamp are not GPS telemetry', () => {
  const vehicle = demoVehicle()
  const [location] = buildVehicleMapLocations([vehicle], now)

  assert.equal(hasGpsTelemetry(vehicle), false)
  assert.equal(location.gpsTracked, false)
  assert.equal(location.freshness, 'offline')
  assert.equal(location.latitude, 12.9716)
  assert.equal(location.dataSource, 'DEMO_SEED')
  assert.equal(location.deviceProvisioned, false)
  assert.equal(location.eligibleForResponse, false)
})

test('operator profiles remain ineligible until the backend reports an active device', () => {
  const [unprovisioned] = buildVehicleMapLocations([demoVehicle({
    data_source: 'OPERATOR_REGISTERED',
  })], now)
  const [provisioned] = buildVehicleMapLocations([demoVehicle({
    data_source: 'OPERATOR_REGISTERED',
    device_provisioned: true,
    eligible_for_response: true,
  })], now)

  assert.equal(unprovisioned.dataSource, 'OPERATOR_REGISTERED')
  assert.equal(unprovisioned.deviceProvisioned, false)
  assert.equal(unprovisioned.eligibleForResponse, false)
  assert.equal(provisioned.deviceProvisioned, true)
  assert.equal(provisioned.eligibleForResponse, true)
})

test('GPS coordinates update the existing map location without changing mission or status', () => {
  const before = demoVehicle({
    location_received_at: '2026-12-11T09:59:50.000Z',
    location_recorded_at: '2026-12-11T09:59:49.000Z',
    location_accuracy_m: 12.5,
    gps_sharing_state: 'SHARING',
  })
  const after = {
    ...before,
    latitude: 12.9721,
    longitude: 77.5952,
    location_received_at: '2026-12-11T09:59:58.000Z',
    location_recorded_at: '2026-12-11T09:59:57.000Z',
    gps_sharing_state: 'SHARING',
  }
  const [oldLocation] = buildVehicleMapLocations([before], now)
  const [newLocation] = buildVehicleMapLocations([after], now)

  assert.equal(oldLocation.id, newLocation.id)
  assert.deepEqual([newLocation.latitude, newLocation.longitude], [12.9721, 77.5952])
  assert.equal(newLocation.freshness, 'live')
  assert.equal(newLocation.accuracy, 12.5)
  assert.equal(newLocation.gpsSharingState, 'SHARING')
  assert.equal(newLocation.gpsSharingDescription, 'Actively sending GPS updates')
  assert.equal(newLocation.status, 'IN_TRANSIT')
  assert.equal(newLocation.missionId, 'mission-2001')
})

test('GPS sharing state and freshness remain distinct in their presentation', () => {
  const recent = demoVehicle({
    location_received_at: new Date(now - 10_000).toISOString(),
    gps_sharing_state: 'STOPPED',
  })
  assert.equal(getVehicleFreshness(recent, now), 'live')
  assert.equal(describeVehicleGpsSharing(recent, now), 'Driver explicitly stopped sharing')

  const stale = demoVehicle({
    location_received_at: new Date(now - 60_000).toISOString(),
  })
  assert.equal(getVehicleFreshness(stale, now), 'stale')
  assert.equal(
    describeVehicleGpsSharing(stale, now),
    'No sufficiently recent GPS update; no explicit stop is known',
  )

  const offline = demoVehicle({
    location_received_at: new Date(now - 121_000).toISOString(),
  })
  assert.equal(getVehicleFreshness(offline, now), 'offline')
  assert.equal(describeVehicleGpsSharing(offline, now), 'Telemetry is older than 2 minutes')
})

test('freshness boundaries distinguish live, stale, and offline telemetry', () => {
  const vehicle = demoVehicle({ location_received_at: new Date(now - 30_000).toISOString() })
  assert.equal(getVehicleFreshness(vehicle, now), 'live')
  assert.equal(
    getVehicleFreshness({ ...vehicle, location_received_at: new Date(now - 30_001).toISOString() }, now),
    'stale',
  )
  assert.equal(
    getVehicleFreshness({ ...vehicle, location_received_at: new Date(now - 120_001).toISOString() }, now),
    'offline',
  )
  assert.equal(
    getVehicleFreshness({ ...vehicle, location_received_at: new Date(now + 1).toISOString() }, now),
    'offline',
  )
})

test('normalizes duplicate vehicle IDs to one record with the latest API data', () => {
  const first = demoVehicle()
  const latest = { ...first, latitude: 12.99, status: 'AVAILABLE', assigned_mission_id: null }
  const vehicles = normalizeVehicleList([first, latest])

  assert.equal(vehicles.length, 1)
  assert.equal(vehicles[0].latitude, 12.99)
  assert.equal(vehicles[0].status, 'AVAILABLE')
  assert.equal(vehicles[0].assigned_mission_id, null)
})

test('polling uses the five-second interval, prevents overlap, and stops on cleanup', async () => {
  const intervals = new Map()
  let nextIntervalId = 0
  let clearedIntervalId = null
  let resolveLoad
  let requestCount = 0
  let received = 0
  let ticks = 0
  let requestSignal

  const stop = startVehiclePolling({
    load: (signal) => {
      requestCount += 1
      requestSignal = signal
      return new Promise((resolve) => { resolveLoad = resolve })
    },
    onData: () => { received += 1 },
    onError: (error) => { throw error },
    onTick: () => { ticks += 1 },
  }, {
    setIntervalFn: (callback, delay) => {
      assert.equal(delay, VEHICLE_POLL_INTERVAL_MS)
      nextIntervalId += 1
      intervals.set(nextIntervalId, callback)
      return nextIntervalId
    },
    clearIntervalFn: (id) => {
      clearedIntervalId = id
      intervals.delete(id)
    },
    immediate: false,
  })

  const tick = intervals.get(nextIntervalId)
  const firstRequest = tick()
  const overlappingRequest = tick()
  assert.equal(requestCount, 1)
  assert.equal(ticks, 2)

  resolveLoad([demoVehicle()])
  await Promise.all([firstRequest, overlappingRequest])
  assert.equal(received, 1)

  const pendingRequest = tick()
  assert.equal(requestCount, 2)
  stop()
  assert.equal(clearedIntervalId, nextIntervalId)
  assert.equal(requestSignal.aborted, true)
  resolveLoad([demoVehicle()])
  await pendingRequest
  assert.equal(received, 1)
  assert.equal(intervals.size, 0)
})
