export const DEFAULT_GPS_UPDATE_INTERVAL_SECONDS = 15
export const GPS_UPDATE_INTERVAL_OPTIONS = [15, 30, 60]
export const MAX_GPS_ACCURACY_METERS = 1000

const isLocalDevelopmentHost = (hostname) => (
  hostname === 'localhost'
  || hostname === '127.0.0.1'
  || hostname === '[::1]'
)

export function isSecureApiEndpoint(endpoint) {
  try {
    const url = new URL(endpoint)
    return url.protocol === 'https:'
      || (url.protocol === 'http:' && isLocalDevelopmentHost(url.hostname))
  } catch {
    return false
  }
}

export function createTelemetryPayload(position) {
  const { latitude, longitude, accuracy } = position?.coords || {}
  const recordedAt = new Date(position?.timestamp)

  if (!Number.isFinite(latitude) || latitude < -90 || latitude > 90) {
    throw new Error('GPS returned an invalid latitude.')
  }
  if (!Number.isFinite(longitude) || longitude < -180 || longitude > 180) {
    throw new Error('GPS returned an invalid longitude.')
  }
  if (
    !Number.isFinite(accuracy)
    || accuracy < 0
    || accuracy > MAX_GPS_ACCURACY_METERS
  ) {
    throw new Error('GPS accuracy is over 1000 m; waiting for a more accurate reading.')
  }
  if (!Number.isFinite(recordedAt.getTime())) {
    throw new Error('GPS did not provide a valid recorded timestamp.')
  }

  return {
    latitude,
    longitude,
    accuracy_m: accuracy,
    recorded_at: recordedAt.toISOString(),
  }
}

function verificationError(status) {
  if (status === 401) return 'Device credential was not accepted. Check it with your operator.'
  return `Unable to verify this device (HTTP ${status}).`
}

function telemetryError(status) {
  if (status === 401) return 'Device credential is no longer accepted. Stop and verify it again.'
  if (status === 403) return 'This device is not authorized for the assigned vehicle.'
  if (status === 409) return 'The location timestamp was older than the last accepted update.'
  if (status === 422) return 'The server rejected this GPS reading. Check accuracy and timestamp.'
  return `GPS update failed (HTTP ${status}).`
}

export function createDriverGpsController({
  fetchImpl = globalThis.fetch,
  geolocation = globalThis.navigator?.geolocation,
  urlFor,
  onState = () => {},
  now = () => Date.now(),
  isSecureContext = globalThis.isSecureContext,
}) {
  let destroyed = false
  let sharing = false
  let stopping = false
  let watchId = null
  let sessionId = 0
  let credential = ''
  let vehicleId = ''
  let intervalMs = DEFAULT_GPS_UPDATE_INTERVAL_SECONDS * 1000
  let lastAttemptAt = Number.NEGATIVE_INFINITY
  let requestInFlight = false
  let activeRequest = null
  let activeStopRequest = null
  let stopPromise = null
  let verificationRequest = null
  let permissionStatus = 'not-requested'

  const publish = (patch) => {
    if (!destroyed) onState(patch)
  }

  const sessionIsCurrent = (expectedSessionId) => (
    !destroyed && sharing && expectedSessionId === sessionId
  )

  async function verifyDevice(rawCredential) {
    const candidate = typeof rawCredential === 'string' ? rawCredential.trim() : ''
    if (!candidate) throw new Error('Enter the provisioned device credential.')
    if (isSecureContext === false) {
      throw new Error('Device verification requires HTTPS (localhost is allowed for development).')
    }

    let endpoint
    try {
      endpoint = urlFor('/vehicles/device')
    } catch {
      throw new Error('Unable to verify this device. Check the API configuration.')
    }
    if (!isSecureApiEndpoint(endpoint)) {
      throw new Error('Device credentials require an HTTPS API (localhost is allowed for development).')
    }

    const request = new AbortController()
    verificationRequest?.abort()
    verificationRequest = request

    let response
    try {
      response = await fetchImpl(endpoint, {
        method: 'GET',
        headers: { Authorization: `Bearer ${candidate}` },
        cache: 'no-store',
        credentials: 'omit',
        signal: request.signal,
      })
    } catch {
      throw new Error('Unable to reach GeoGuardianAI to verify this device.')
    } finally {
      if (verificationRequest === request) verificationRequest = null
    }

    if (!response?.ok) throw new Error(verificationError(response?.status))

    let data
    try {
      data = await response.json()
    } catch {
      throw new Error('The device verification response was invalid.')
    }
    if (typeof data?.vehicle_id !== 'string' || !data.vehicle_id.trim()) {
      throw new Error('The device verification response did not include an assigned vehicle.')
    }

    return { vehicleId: data.vehicle_id }
  }

  function startSharing({ deviceCredential, assignedVehicleId, intervalSeconds }) {
    if (destroyed || stopping || stopPromise) return false
    if (!deviceCredential || !assignedVehicleId) {
      publish({ error: 'Verify a provisioned device before starting GPS sharing.' })
      return false
    }
    if (isSecureContext === false) {
      permissionStatus = 'unavailable'
      publish({
        sharing: false,
        permissionStatus,
        error: 'GPS sharing requires HTTPS (localhost is allowed for development).',
      })
      return false
    }
    if (!geolocation || typeof geolocation.watchPosition !== 'function') {
      permissionStatus = 'unavailable'
      publish({
        sharing: false,
        permissionStatus,
        error: 'This browser does not provide GPS location sharing.',
      })
      return false
    }

    stopInternal({}, true)
    credential = deviceCredential.trim()
    vehicleId = assignedVehicleId
    const selectedInterval = Number(intervalSeconds)
    intervalMs = GPS_UPDATE_INTERVAL_OPTIONS.includes(selectedInterval)
      ? selectedInterval * 1000
      : DEFAULT_GPS_UPDATE_INTERVAL_SECONDS * 1000
    lastAttemptAt = Number.NEGATIVE_INFINITY
    requestInFlight = false
    sharing = true
    const currentSessionId = sessionId
    permissionStatus = 'requesting'
    publish({ sharing: true, permissionStatus, error: '' })

    try {
      watchId = geolocation.watchPosition(
        (position) => { void sendPosition(position, currentSessionId) },
        (error) => handleGeolocationError(error, currentSessionId),
        { enableHighAccuracy: true, maximumAge: 0, timeout: 15000 },
      )
      return true
    } catch {
      sharing = false
      sessionId += 1
      permissionStatus = 'unavailable'
      publish({
        sharing: false,
        permissionStatus,
        error: 'Unable to start browser location sharing.',
      })
      return false
    }
  }

  async function sendPosition(position, expectedSessionId) {
    if (!sessionIsCurrent(expectedSessionId)) return

    let payload
    try {
      payload = createTelemetryPayload(position)
    } catch (error) {
      publish({
        permissionStatus: 'granted',
        latitude: position?.coords?.latitude,
        longitude: position?.coords?.longitude,
        accuracyMeters: position?.coords?.accuracy,
        error: error instanceof Error ? error.message : 'GPS returned an invalid reading.',
      })
      return
    }

    publish({
      permissionStatus: 'granted',
      latitude: payload.latitude,
      longitude: payload.longitude,
      accuracyMeters: payload.accuracy_m,
    })

    const attemptAt = now()
    if (requestInFlight || attemptAt - lastAttemptAt < intervalMs) return
    lastAttemptAt = attemptAt
    requestInFlight = true
    const request = new AbortController()
    activeRequest = request

    try {
      const endpoint = urlFor(
        `/vehicles/${encodeURIComponent(vehicleId)}/location`,
      )
      const response = await fetchImpl(endpoint, {
        method: 'POST',
        headers: {
          Authorization: `Bearer ${credential}`,
          'Content-Type': 'application/json',
        },
        body: JSON.stringify(payload),
        credentials: 'omit',
        signal: request.signal,
      })
      if (!sessionIsCurrent(expectedSessionId)) return
      if (!response?.ok) {
        const message = telemetryError(response?.status)
        if (response?.status === 401 || response?.status === 403) {
          stopInternal({ error: message })
        } else {
          publish({ error: message })
        }
        return
      }
      publish({ lastSuccessfulUpdateAt: now(), error: '' })
    } catch {
      if (request.signal.aborted || !sessionIsCurrent(expectedSessionId)) return
      publish({ error: 'Network error while sending GPS. Check your connection.' })
    } finally {
      if (expectedSessionId === sessionId) {
        requestInFlight = false
        if (activeRequest === request) activeRequest = null
      }
    }
  }

  function handleGeolocationError(error, expectedSessionId) {
    if (!sessionIsCurrent(expectedSessionId)) return
    if (error?.code === 1) {
      permissionStatus = 'denied'
      stopInternal({
        permissionStatus,
        error: 'Location permission was denied. Allow location access to share GPS.',
      })
      return
    }
    const unavailable = error?.code === 2
    if (permissionStatus === 'requesting') {
      permissionStatus = unavailable ? 'unavailable' : 'requesting'
    }
    publish({
      permissionStatus,
      error: unavailable
        ? 'Browser location is temporarily unavailable.'
        : 'Browser location timed out. Keep the page open and try again.',
    })
  }

  function stopInternal(patch = {}, silent = false, preserveCredential = false) {
    sharing = false
    sessionId += 1
    if (watchId !== null) geolocation?.clearWatch?.(watchId)
    watchId = null
    activeRequest?.abort()
    activeRequest = null
    requestInFlight = false
    if (!preserveCredential) {
      credential = ''
      stopping = false
    }
    vehicleId = ''
    if (!silent && !destroyed) {
      if (!patch.permissionStatus && permissionStatus === 'requesting') {
        permissionStatus = 'not-requested'
      }
      publish({
        sharing: false,
        permissionStatus,
        stopping,
        ...patch,
      })
    }
  }

  function stopSharing() {
    if (stopPromise) return stopPromise
    const stopCredential = credential
    const shouldNotifyBackend = sharing && Boolean(stopCredential)
    if (!shouldNotifyBackend) {
      stopInternal()
      return Promise.resolve({ confirmed: false })
    }

    stopping = true
    stopInternal({ stopping: true, error: '' }, false, true)
    const request = new AbortController()
    activeStopRequest = request
    const pending = (async () => {
      await Promise.resolve()
      try {
        const endpoint = urlFor('/vehicles/device/sharing/stop')
        if (!isSecureApiEndpoint(endpoint)) {
          return { confirmed: false }
        }
        const response = await fetchImpl(endpoint, {
          method: 'POST',
          headers: { Authorization: `Bearer ${stopCredential}` },
          credentials: 'omit',
          signal: request.signal,
        })
        return { confirmed: response?.ok === true }
      } catch {
        return { confirmed: false }
      } finally {
        if (activeStopRequest === request) activeStopRequest = null
        credential = ''
        vehicleId = ''
        stopping = false
        publish({ sharing: false, stopping: false })
        if (stopPromise === pending) stopPromise = null
      }
    })()
    stopPromise = pending
    return pending
  }

  function stopLocally() {
    stopInternal()
  }

  function destroy() {
    destroyed = true
    verificationRequest?.abort()
    activeStopRequest?.abort()
    stopInternal({}, true)
  }

  return {
    verifyDevice,
    startSharing,
    stopSharing,
    stopLocally,
    destroy,
  }
}
