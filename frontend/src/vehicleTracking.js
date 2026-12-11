export const VEHICLE_POLL_INTERVAL_MS = 5000
export const VEHICLE_LIVE_WINDOW_MS = 30_000
export const VEHICLE_OFFLINE_WINDOW_MS = 120_000

function receivedTimestamp(vehicle) {
  if (typeof vehicle?.location_received_at !== 'string') return null
  const timestamp = Date.parse(vehicle.location_received_at)
  return Number.isFinite(timestamp) ? timestamp : null
}

export function hasGpsTelemetry(vehicle) {
  return receivedTimestamp(vehicle) !== null
}

export function describeVehicleGpsSharing(vehicle, now = Date.now()) {
  if (vehicle?.gps_sharing_state === 'STOPPED') {
    return 'Driver explicitly stopped sharing'
  }
  if (!hasGpsTelemetry(vehicle)) {
    return 'No GPS telemetry or explicit sharing state is known'
  }
  const freshness = getVehicleFreshness(vehicle, now)
  if (freshness === 'offline') return 'Telemetry is older than 2 minutes'
  if (freshness === 'stale') {
    return 'No sufficiently recent GPS update; no explicit stop is known'
  }
  if (vehicle?.gps_sharing_state === 'SHARING') {
    return 'Actively sending GPS updates'
  }
  return 'GPS is recent; no explicit sharing state is recorded'
}

export function getVehicleFreshness(vehicle, now = Date.now()) {
  const receivedAt = receivedTimestamp(vehicle)
  if (receivedAt === null || receivedAt > now) return 'offline'

  const age = now - receivedAt
  if (age <= VEHICLE_LIVE_WINDOW_MS) return 'live'
  if (age <= VEHICLE_OFFLINE_WINDOW_MS) return 'stale'
  return 'offline'
}

export function normalizeVehicleList(vehicles) {
  if (!Array.isArray(vehicles)) return []

  const normalized = []
  const indexes = new Map()
  for (const vehicle of vehicles) {
    if (!vehicle || typeof vehicle.vehicle_id !== 'string' || !vehicle.vehicle_id) continue
    const existingIndex = indexes.get(vehicle.vehicle_id)
    if (existingIndex === undefined) {
      indexes.set(vehicle.vehicle_id, normalized.length)
      normalized.push(vehicle)
    } else {
      normalized[existingIndex] = vehicle
    }
  }
  return normalized
}

export function formatVehicleLocation(vehicle) {
  if (!Number.isFinite(vehicle?.latitude) || !Number.isFinite(vehicle?.longitude)) {
    return 'Location unavailable'
  }
  return `${vehicle.latitude.toFixed(5)}, ${vehicle.longitude.toFixed(5)}`
}

export function formatVehicleLocationTime(timestamp) {
  if (typeof timestamp !== 'string' || !Number.isFinite(Date.parse(timestamp))) {
    return 'No GPS update'
  }
  return new Date(timestamp).toLocaleString()
}

export function formatVehicleAccuracy(accuracy) {
  return Number.isFinite(accuracy) ? `${accuracy.toFixed(1)} m` : 'Not available'
}

export function buildVehicleMapLocations(vehicles, now = Date.now()) {
  return normalizeVehicleList(vehicles).map((vehicle) => {
    const gpsTracked = hasGpsTelemetry(vehicle)
    return {
      id: `vehicle-${vehicle.vehicle_id}`,
      name: vehicle.name || vehicle.registration_number || vehicle.vehicle_id,
      vehicleType: vehicle.vehicle_type,
      latitude: vehicle.latitude,
      longitude: vehicle.longitude,
      status: vehicle.status,
      missionId: vehicle.current_mission_id || vehicle.assigned_mission_id || null,
      accuracy: vehicle.location_accuracy_m,
      receivedAt: vehicle.location_received_at,
      gpsSharingState: vehicle.gps_sharing_state || null,
      gpsSharingDescription: describeVehicleGpsSharing(vehicle, now),
      gpsTracked,
      freshness: getVehicleFreshness(vehicle, now),
      dataSource: vehicle.data_source || 'UNKNOWN',
      deviceProvisioned: vehicle.device_provisioned === true,
      eligibleForResponse: vehicle.eligible_for_response === true,
    }
  })
}

export function startVehiclePolling(
  { load, onData, onError, onTick },
  {
    intervalMs = VEHICLE_POLL_INTERVAL_MS,
    immediate = true,
    setIntervalFn = globalThis.setInterval,
    clearIntervalFn = globalThis.clearInterval,
  } = {},
) {
  let active = true
  let inFlight = false
  let currentController = null

  const poll = async () => {
    if (!active || inFlight) return
    inFlight = true
    currentController = new AbortController()
    try {
      const vehicles = await load(currentController.signal)
      if (active) onData(vehicles)
    } catch (error) {
      if (active && error?.name !== 'AbortError') onError(error)
    } finally {
      inFlight = false
      currentController = null
    }
  }

  const intervalId = setIntervalFn(() => {
    if (!active) return
    onTick?.(Date.now())
    return poll()
  }, intervalMs)
  if (immediate) void poll()

  return () => {
    active = false
    clearIntervalFn(intervalId)
    currentController?.abort()
  }
}
