import { apiUrl } from './apiConfig.js'

export const MAX_NEARBY_FACILITY_RADIUS_KM = 50

function parseCoordinate(value, minimum, maximum) {
  if (value === null || value === undefined || (typeof value === 'string' && !value.trim())) {
    return null
  }
  const coordinate = Number(value)
  return Number.isFinite(coordinate) && coordinate >= minimum && coordinate <= maximum
    ? coordinate
    : null
}

export async function requestNearbyFacilities(mission, radiusKm, fetchImpl = fetch) {
  const latitude = parseCoordinate(mission?.destination_latitude, -90, 90)
  const longitude = parseCoordinate(mission?.destination_longitude, -180, 180)
  if (latitude === null || longitude === null) {
    throw new Error('The selected mission does not have valid destination coordinates.')
  }

  const radius = Number(radiusKm)
  if (!Number.isFinite(radius) || radius <= 0 || radius > MAX_NEARBY_FACILITY_RADIUS_KM) {
    throw new Error(`Search radius must be greater than 0 and no more than ${MAX_NEARBY_FACILITY_RADIUS_KM} km.`)
  }

  const query = new URLSearchParams({
    latitude: String(latitude),
    longitude: String(longitude),
    radius_km: String(radius),
  })
  const response = await fetchImpl(`${apiUrl('/nearby-facilities')}?${query}`)
  let data
  try {
    data = await response.json()
  } catch {
    data = null
  }

  if (!response.ok) {
    const detail = data?.detail
    const message = typeof detail === 'string'
      ? detail
      : typeof detail?.message === 'string'
        ? detail.message
        : `Nearby facility search failed with status ${response.status}.`
    throw new Error(message)
  }
  if (!data || !Array.isArray(data.facilities)) {
    throw new Error('The nearby facility service returned an invalid response.')
  }
  return data
}

export function facilityDisplayName(name) {
  return typeof name === 'string' && name.trim() ? name.trim() : 'Name unavailable'
}

export function facilityDistanceLabel(distanceKm) {
  if (distanceKm === null || distanceKm === undefined || distanceKm === '') {
    return 'Distance unavailable'
  }
  const distance = typeof distanceKm === 'number' ? distanceKm : Number(distanceKm)
  return Number.isFinite(distance) && distance >= 0
    ? `${distance.toFixed(1)} km`
    : 'Distance unavailable'
}

export function facilitySourceLabel(source) {
  if (source === 'GEOAPIFY') return 'Geoapify'
  if (source === 'OPENSTREETMAP') return 'OpenStreetMap'
  return typeof source === 'string' && source.trim() ? source : 'Unknown'
}

export function nearbyFacilityKey(facility, index) {
  if (typeof facility?.facility_id === 'string' && facility.facility_id.trim()) {
    return `facility-${facility.facility_id.trim()}`
  }
  if (
    typeof facility?.osm_type === 'string'
    && ['string', 'number'].includes(typeof facility.osm_id)
    && String(facility.osm_id).trim()
  ) {
    return `osm-${facility.osm_type}-${facility.osm_id}`
  }
  return `facility-${index}`
}

export function facilityAddressLabel(address) {
  if (!address || typeof address !== 'object' || Array.isArray(address)) return ''
  const formatted = typeof address.formatted === 'string' ? address.formatted.trim() : ''
  if (formatted) return formatted
  const addressLines = ['address_line1', 'address_line2']
    .map((key) => address[key])
    .filter((value) => typeof value === 'string' && value.trim())
    .map((value) => value.trim())

  const addressKeys = addressLines.length
    ? ['suburb', 'city', 'county', 'state', 'postcode', 'country']
    : [
        'housenumber',
        'street',
        'unit',
        'suburb',
        'city',
        'county',
        'state',
        'postcode',
        'country',
      ]
  const addressParts = [
    ...addressLines,
    ...addressKeys
    .map((key) => address[key])
    .filter((value) => typeof value === 'string' && value.trim())
    .map((value) => value.trim()),
  ]
  const seen = new Set()
  return addressParts
    .filter((part) => {
      const normalized = part.toLocaleLowerCase()
      if (seen.has(normalized)) return false
      seen.add(normalized)
      return !addressLines.some((line) => (
        line !== part && line.toLocaleLowerCase().includes(normalized)
      ))
    })
    .join(', ')
}
