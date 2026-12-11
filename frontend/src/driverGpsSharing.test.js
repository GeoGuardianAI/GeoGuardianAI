import assert from 'node:assert/strict'
import test from 'node:test'

import {
  createDriverGpsController,
  createTelemetryPayload,
  isSecureApiEndpoint,
} from './driverGpsSharing.js'

function fakeResponse({ ok = true, status = 200, body = {} } = {}) {
  return {
    ok,
    status,
    json: async () => body,
  }
}

function createFakeGeolocation() {
  let nextId = 0
  const watches = new Map()
  const cleared = []

  return {
    watches,
    cleared,
    watchPosition(success, error, options) {
      nextId += 1
      watches.set(nextId, { success, error, options })
      return nextId
    },
    clearWatch(id) {
      cleared.push(id)
      watches.delete(id)
    },
    emitPosition(position, id = 1) {
      watches.get(id)?.success(position)
    },
    emitError(error, id = 1) {
      watches.get(id)?.error(error)
    },
  }
}

function createPosition(timestamp = Date.parse('2026-12-11T08:00:00.000Z')) {
  return {
    timestamp,
    coords: {
      latitude: 12.9716,
      longitude: 77.5946,
      accuracy: 18.4,
    },
  }
}

function flushAsyncWork() {
  return new Promise((resolve) => setTimeout(resolve, 0))
}

test('requires a secure API transport except for localhost development', () => {
  assert.equal(isSecureApiEndpoint('https://api.example.test/vehicles/device'), true)
  assert.equal(isSecureApiEndpoint('http://localhost:8000/vehicles/device'), true)
  assert.equal(isSecureApiEndpoint('http://127.0.0.1:8000/vehicles/device'), true)
  assert.equal(isSecureApiEndpoint('http://api.example.test/vehicles/device'), false)
})

test('builds the Phase 1 telemetry payload from the device position', () => {
  assert.deepEqual(createTelemetryPayload(createPosition()), {
    latitude: 12.9716,
    longitude: 77.5946,
    accuracy_m: 18.4,
    recorded_at: '2026-12-11T08:00:00.000Z',
  })

  assert.throws(
    () => createTelemetryPayload({
      ...createPosition(),
      coords: { ...createPosition().coords, accuracy: 1000.1 },
    }),
    /accuracy is over 1000 m/,
  )
})

test('verifies a credential to discover its bound vehicle without requesting GPS', async () => {
  const geolocation = createFakeGeolocation()
  const requests = []
  const credential = 'device-opaque.secret-value'
  const controller = createDriverGpsController({
    geolocation,
    urlFor: (path) => `https://api.example.test${path}`,
    fetchImpl: async (url, options) => {
      requests.push({ url, options })
      return fakeResponse({ body: { vehicle_id: 'ambulance-blr-01' } })
    },
  })

  const device = await controller.verifyDevice(credential)

  assert.deepEqual(device, { vehicleId: 'ambulance-blr-01' })
  assert.equal(requests[0].options.method, 'GET')
  assert.equal(requests[0].options.headers.Authorization, `Bearer ${credential}`)
  assert.equal(new URL(requests[0].url).pathname, '/vehicles/device')
  assert.equal(requests[0].url.includes(credential), false)
  assert.equal(geolocation.watches.size, 0)
  controller.destroy()
})

test('starts consented sharing and sends the exact authenticated telemetry payload', async () => {
  const geolocation = createFakeGeolocation()
  const requests = []
  const state = {}
  const credential = 'device-opaque.secret-value'
  const now = Date.parse('2026-12-11T08:01:00.000Z')
  const controller = createDriverGpsController({
    geolocation,
    now: () => now,
    urlFor: (path) => `https://api.example.test${path}`,
    onState: (patch) => Object.assign(state, patch),
    fetchImpl: async (url, options) => {
      requests.push({ url, options })
      return options.method === 'GET'
        ? fakeResponse({ body: { vehicle_id: 'ambulance-blr-01' } })
        : fakeResponse()
    },
  })
  const device = await controller.verifyDevice(credential)

  assert.equal(
    controller.startSharing({
      deviceCredential: credential,
      assignedVehicleId: device.vehicleId,
      intervalSeconds: 15,
    }),
    true,
  )
  assert.equal(state.permissionStatus, 'requesting')
  assert.equal(geolocation.watches.get(1).options.enableHighAccuracy, true)

  geolocation.emitPosition(createPosition())
  await flushAsyncWork()

  const update = requests[1]
  assert.equal(update.options.method, 'POST')
  assert.equal(
    new URL(update.url).pathname,
    '/vehicles/ambulance-blr-01/location',
  )
  assert.equal(update.options.headers.Authorization, `Bearer ${credential}`)
  assert.deepEqual(JSON.parse(update.options.body), {
    latitude: 12.9716,
    longitude: 77.5946,
    accuracy_m: 18.4,
    recorded_at: '2026-12-11T08:00:00.000Z',
  })
  assert.equal(state.permissionStatus, 'granted')
  assert.equal(state.lastSuccessfulUpdateAt, now)
  controller.destroy()
})

test('throttles GPS updates to the configured interval', async () => {
  const geolocation = createFakeGeolocation()
  const requests = []
  let clock = 100000
  const controller = createDriverGpsController({
    geolocation,
    now: () => clock,
    urlFor: (path) => `https://api.example.test${path}`,
    fetchImpl: async (url, options) => {
      requests.push({ url, options })
      return options.method === 'GET'
        ? fakeResponse({ body: { vehicle_id: 'ambulance-blr-01' } })
        : fakeResponse()
    },
  })
  const device = await controller.verifyDevice('device-opaque.secret-value')
  controller.startSharing({
    deviceCredential: 'device-opaque.secret-value',
    assignedVehicleId: device.vehicleId,
    intervalSeconds: 15,
  })

  geolocation.emitPosition(createPosition())
  await flushAsyncWork()
  clock += 5000
  geolocation.emitPosition(createPosition(clock))
  await flushAsyncWork()
  assert.equal(requests.length, 2)

  clock += 10000
  geolocation.emitPosition(createPosition(clock))
  await flushAsyncWork()
  assert.equal(requests.length, 3)
  controller.destroy()
})

test('restarting sharing replaces the existing watcher instead of duplicating it', async () => {
  const geolocation = createFakeGeolocation()
  const requests = []
  const controller = createDriverGpsController({
    geolocation,
    urlFor: (path) => `https://api.example.test${path}`,
    fetchImpl: async (url, options) => {
      requests.push({ url, options })
      return options.method === 'GET'
        ? fakeResponse({ body: { vehicle_id: 'ambulance-blr-01' } })
        : fakeResponse()
    },
  })
  const credential = 'device-opaque.secret-value'
  const device = await controller.verifyDevice(credential)
  const startOptions = {
    deviceCredential: credential,
    assignedVehicleId: device.vehicleId,
    intervalSeconds: 15,
  }

  controller.startSharing(startOptions)
  controller.startSharing(startOptions)

  assert.equal(geolocation.watches.size, 1)
  assert.deepEqual(geolocation.cleared, [1])
  geolocation.emitPosition(createPosition(), 2)
  await flushAsyncWork()
  assert.equal(requests.filter(({ options }) => options.method === 'POST').length, 1)

  controller.stopLocally()
  assert.equal(geolocation.watches.size, 0)
  assert.deepEqual(geolocation.cleared, [1, 2])
  controller.destroy()
})

test('stops watching and ignores subsequent positions when sharing stops or unmounts', async () => {
  const geolocation = createFakeGeolocation()
  const requests = []
  const controller = createDriverGpsController({
    geolocation,
    urlFor: (path) => `https://api.example.test${path}`,
    fetchImpl: async (url, options) => {
      requests.push({ url, options })
      return options.method === 'GET'
        ? fakeResponse({ body: { vehicle_id: 'ambulance-blr-01' } })
        : fakeResponse()
    },
  })
  const device = await controller.verifyDevice('device-opaque.secret-value')
  controller.startSharing({
    deviceCredential: 'device-opaque.secret-value',
    assignedVehicleId: device.vehicleId,
    intervalSeconds: 15,
  })

  controller.stopLocally()
  geolocation.emitPosition(createPosition())
  await flushAsyncWork()
  assert.deepEqual(geolocation.cleared, [1])
  assert.equal(requests.length, 1)

  controller.startSharing({
    deviceCredential: 'device-opaque.secret-value',
    assignedVehicleId: device.vehicleId,
    intervalSeconds: 15,
  })
  controller.destroy()
  geolocation.emitPosition(createPosition())
  await flushAsyncWork()
  assert.deepEqual(geolocation.cleared, [1, 2])
  assert.equal(requests.length, 1)
})

test('explicit stop immediately clears the watcher and records a stop with the device credential', async () => {
  const geolocation = createFakeGeolocation()
  const requests = []
  const state = {}
  const credential = 'device-opaque.secret-value'
  let resolveStop
  const controller = createDriverGpsController({
    geolocation,
    urlFor: (path) => `https://api.example.test${path}`,
    onState: (patch) => Object.assign(state, patch),
    fetchImpl: (url, options) => {
      requests.push({ url, options })
      if (options.method === 'GET') {
        return Promise.resolve(fakeResponse({ body: { vehicle_id: 'ambulance-blr-01' } }))
      }
      return new Promise((resolve) => { resolveStop = resolve })
    },
  })
  const device = await controller.verifyDevice(credential)
  controller.startSharing({
    deviceCredential: credential,
    assignedVehicleId: device.vehicleId,
    intervalSeconds: 15,
  })

  const stopRequest = controller.stopSharing()
  assert.equal(geolocation.watches.size, 0)
  assert.equal(state.sharing, false)
  assert.equal(state.stopping, true)
  await flushAsyncWork()

  const stopCall = requests[1]
  assert.equal(stopCall.options.method, 'POST')
  assert.equal(new URL(stopCall.url).pathname, '/vehicles/device/sharing/stop')
  assert.equal(stopCall.options.headers.Authorization, `Bearer ${credential}`)
  assert.equal(stopCall.options.credentials, 'omit')
  assert.equal(stopCall.url.includes(credential), false)
  assert.equal(stopCall.options.body, undefined)

  resolveStop(fakeResponse())
  assert.deepEqual(await stopRequest, { confirmed: true })
  assert.equal(state.stopping, false)
  controller.destroy()
})

test('explicit stop reports an unconfirmed backend event without exposing credentials', async () => {
  const geolocation = createFakeGeolocation()
  const credential = 'device-opaque.secret-value'
  const controller = createDriverGpsController({
    geolocation,
    urlFor: (path) => `https://api.example.test${path}`,
    fetchImpl: async (url, options) => (
      options.method === 'GET'
        ? fakeResponse({ body: { vehicle_id: 'ambulance-blr-01' } })
        : fakeResponse({ ok: false, status: 503 })
    ),
  })
  const device = await controller.verifyDevice(credential)
  controller.startSharing({
    deviceCredential: credential,
    assignedVehicleId: device.vehicleId,
    intervalSeconds: 15,
  })

  const result = await controller.stopSharing()

  assert.deepEqual(result, { confirmed: false })
  assert.equal(geolocation.watches.size, 0)
  controller.destroy()
})

test('reports denied browser permission and stops its watch', () => {
  const geolocation = createFakeGeolocation()
  const state = {}
  const controller = createDriverGpsController({
    geolocation,
    urlFor: (path) => `https://api.example.test${path}`,
    onState: (patch) => Object.assign(state, patch),
  })

  controller.startSharing({
    deviceCredential: 'device-opaque.secret-value',
    assignedVehicleId: 'ambulance-blr-01',
    intervalSeconds: 15,
  })
  geolocation.emitError({ code: 1 })

  assert.equal(state.permissionStatus, 'denied')
  assert.equal(state.sharing, false)
  assert.match(state.error, /permission was denied/)
  assert.deepEqual(geolocation.cleared, [1])
  controller.destroy()
})

test('keeps API failure messages safe and does not display credentials', async () => {
  const credential = 'device-opaque.secret-value'
  const rejectedVerification = createDriverGpsController({
    urlFor: (path) => `https://api.example.test${path}`,
    fetchImpl: async () => fakeResponse({ ok: false, status: 401 }),
  })
  await assert.rejects(
    rejectedVerification.verifyDevice(credential),
    (error) => !error.message.includes(credential),
  )
  rejectedVerification.destroy()

  const geolocation = createFakeGeolocation()
  const state = {}
  const controller = createDriverGpsController({
    geolocation,
    urlFor: (path) => `https://api.example.test${path}`,
    onState: (patch) => Object.assign(state, patch),
    fetchImpl: async (url, options) => (
      options.method === 'GET'
        ? fakeResponse({ body: { vehicle_id: 'ambulance-blr-01' } })
        : fakeResponse({ ok: false, status: 503 })
    ),
  })
  controller.startSharing({
    deviceCredential: credential,
    assignedVehicleId: 'ambulance-blr-01',
    intervalSeconds: 15,
  })
  geolocation.emitPosition(createPosition())
  await flushAsyncWork()

  assert.match(state.error, /HTTP 503/)
  assert.equal(state.error.includes(credential), false)
  controller.destroy()
})

test('does not send credentials to an insecure remote API', async () => {
  let fetchCount = 0
  const controller = createDriverGpsController({
    urlFor: (path) => `http://api.example.test${path}`,
    fetchImpl: async () => {
      fetchCount += 1
      return fakeResponse()
    },
  })

  await assert.rejects(
    controller.verifyDevice('device-opaque.secret-value'),
    /HTTPS API/,
  )
  assert.equal(fetchCount, 0)
  controller.destroy()
})
