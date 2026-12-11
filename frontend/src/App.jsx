import { useCallback, useEffect, useRef, useState } from 'react'
import './App.css'
import 'leaflet/dist/leaflet.css'
import { MapContainer, TileLayer, Marker, Popup, CircleMarker, Pane, useMap } from 'react-leaflet'
import TacticalCopilotPage from './pages/TacticalCopilotPage'
import { apiUrl } from './apiConfig'
import NearbyFacilitiesPanel from './NearbyFacilitiesPanel.jsx'
import DriverGpsSharing from './DriverGpsSharing.jsx'
import {
  facilityAddressLabel,
  facilityDisplayName,
  facilityDistanceLabel,
  facilitySourceLabel,
  nearbyFacilityKey,
  requestNearbyFacilities,
} from './nearbyFacilities'
import {
  buildVehicleMapLocations,
  describeVehicleGpsSharing,
  formatVehicleAccuracy,
  formatVehicleLocation,
  formatVehicleLocationTime,
  getVehicleFreshness,
  hasGpsTelemetry,
  normalizeVehicleList,
  startVehiclePolling,
} from './vehicleTracking'

const missionStatusActions = {
  ASSIGNED: [
    { label: 'Deploy', status: 'DEPLOYED' },
    { label: 'Cancel', status: 'CANCELLED' },
  ],
  DEPLOYED: [
    { label: 'En Route', status: 'EN_ROUTE' },
    { label: 'Cancel', status: 'CANCELLED' },
  ],
  EN_ROUTE: [
    { label: 'Arrived', status: 'ARRIVED' },
    { label: 'Cancel', status: 'CANCELLED' },
  ],
  ARRIVED: [
    { label: 'Complete', status: 'COMPLETED' },
    { label: 'Cancel', status: 'CANCELLED' },
  ],
}

const navigationItems = [
  { id: 'dashboard', label: 'Main Dashboard', icon: '⌂' },
  { id: 'hospital', label: 'Nearest Hospital', icon: '✚' },
  { id: 'resources', label: 'Recommended Resources', icon: '◈' },
  { id: 'route', label: 'Rescue Route Planning', icon: '⌁' },
  { id: 'teams', label: 'Available Rescue Teams', icon: '♙' },
  { id: 'deployment', label: 'Team Deployment', icon: '↗' },
  { id: 'vehicles', label: 'Vehicle Tracking', icon: '▣' },
  { id: 'allocation', label: 'Resource Allocation', icon: '＋' },
  { id: 'tactical-copilot', label: 'Tactical Copilot', icon: '✦' },
]

const workspaceNavigationItems = [
  { id: 'overview', label: 'Overview', icon: '⌂' },
  { id: 'missions', label: 'Missions', icon: '⌁' },
  { id: 'resources', label: 'Resources', icon: '◈' },
  { id: 'facilities', label: 'Routes & Facilities', icon: '✚' },
  { id: 'analysis', label: 'AI Disaster Analysis', icon: '✦' },
  { id: 'tactical-copilot', label: 'Tactical Copilot', icon: '✦' },
  { id: 'weather', label: 'Weather Intelligence', icon: '☼' },
  { id: 'historical-analytics', label: 'Historical Analytics', icon: '▤' },
  { id: 'audit', label: 'Audit History', icon: '≡' },
]

const weatherCodeLabels = {
  0: 'Clear',
  1: 'Mostly clear',
  2: 'Partly cloudy',
  3: 'Overcast',
  45: 'Fog',
  48: 'Rime fog',
  51: 'Light drizzle',
  53: 'Moderate drizzle',
  55: 'Dense drizzle',
  56: 'Light freezing drizzle',
  57: 'Dense freezing drizzle',
  61: 'Slight rain',
  63: 'Moderate rain',
  65: 'Heavy rain',
  66: 'Light freezing rain',
  67: 'Heavy freezing rain',
  71: 'Slight snow',
  73: 'Moderate snow',
  75: 'Heavy snow',
  77: 'Snow grains',
  80: 'Slight rain showers',
  81: 'Moderate rain showers',
  82: 'Violent rain showers',
  85: 'Slight snow showers',
  86: 'Heavy snow showers',
  95: 'Thunderstorm',
  96: 'Thunderstorm with slight hail',
  99: 'Thunderstorm with heavy hail',
}

function weatherConditionLabel(code) {
  if (code === null || code === undefined) return 'Condition unavailable'
  return weatherCodeLabels[code] || `Weather code ${code}`
}

function isFiniteWeatherValue(value) {
  return value === null || (typeof value === 'number' && Number.isFinite(value))
}

function hasWeatherValues(record, fields) {
  return record
    && typeof record === 'object'
    && typeof record.valid_time === 'string'
    && Number.isFinite(Date.parse(record.valid_time))
    && fields.every((field) => Object.hasOwn(record, field)
      && (field === 'weather_code'
        ? record[field] === null || (Number.isInteger(record[field]) && Number.isFinite(record[field]))
        : isFiniteWeatherValue(record[field])))
}

function isHospitalSelectable(hospital) {
  return hospital.emergency_available
    && (hospital.available_beds > 0 || hospital.available_icu > 0)
}

function isWeatherForecastResponse(data) {
  const isCoordinate = (coordinates) => coordinates
    && Number.isFinite(coordinates.latitude)
    && coordinates.latitude >= -90
    && coordinates.latitude <= 90
    && Number.isFinite(coordinates.longitude)
    && coordinates.longitude >= -180
    && coordinates.longitude <= 180
    && (coordinates.elevation_m === undefined
      || coordinates.elevation_m === null
      || isFiniteWeatherValue(coordinates.elevation_m))
  const currentFields = [
    'temperature_2m', 'relative_humidity_2m', 'precipitation', 'rain', 'showers',
    'weather_code', 'wind_speed_10m', 'wind_direction_10m', 'wind_gusts_10m',
  ]
  const hourlyFields = [
    ...currentFields.slice(0, 5), 'precipitation_probability', 'weather_code',
    ...currentFields.slice(6),
  ]
  const dailyFields = [
    'weather_code', 'temperature_2m_max', 'temperature_2m_min',
    'precipitation_sum', 'rain_sum', 'showers_sum',
    'precipitation_probability_max', 'wind_speed_10m_max', 'wind_gusts_10m_max',
  ]
  const isUnitsObject = (units, fields) => units
    && typeof units === 'object'
    && fields.every((field) => typeof units[field] === 'string')

  return data
    && typeof data === 'object'
    && typeof data.provider === 'string'
    && typeof data.data_product === 'string'
    && isCoordinate(data.requested_coordinates)
    && isCoordinate(data.resolved_coordinates)
    && typeof data.retrieved_at === 'string'
    && Number.isFinite(Date.parse(data.retrieved_at))
    && (data.forecast_issued_at === null
      || (typeof data.forecast_issued_at === 'string' && Number.isFinite(Date.parse(data.forecast_issued_at))))
    && Number.isFinite(data.cache_age_seconds)
    && data.cache_age_seconds >= 0
    && data.units
    && isUnitsObject(data.units.current, currentFields)
    && isUnitsObject(data.units.hourly, hourlyFields)
    && isUnitsObject(data.units.daily, dailyFields)
    && hasWeatherValues(data.current_conditions, currentFields)
    && Array.isArray(data.hourly)
    && data.hourly.every((record) => hasWeatherValues(record, hourlyFields))
    && Array.isArray(data.daily)
    && data.daily.every((record) => hasWeatherValues(record, dailyFields))
}

function isRecord(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
}

function isNonNegativeInteger(value) {
  return Number.isInteger(value) && value >= 0
}

function isFiniteOrNull(value) {
  return value === null || (typeof value === 'number' && Number.isFinite(value))
}

function isIsoDate(value) {
  if (typeof value !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return false
  const parsed = new Date(`${value}T00:00:00Z`)
  return Number.isFinite(parsed.getTime()) && parsed.toISOString().slice(0, 10) === value
}

function isHistoricalAnalyticsResponse(data) {
  if (!isRecord(data) || !isRecord(data.provenance) || !isRecord(data.date_coverage)
    || !isRecord(data.event_duration_statistics)) return false

  const provenance = data.provenance
  if (typeof provenance.title !== 'string'
    || !Array.isArray(provenance.creators)
    || !provenance.creators.every((creator) => typeof creator === 'string')
    || !Number.isInteger(provenance.publication_year)
    || typeof provenance.version_doi !== 'string'
    || typeof provenance.license !== 'string'
    || typeof provenance.associated_paper_citation !== 'string'
    || typeof provenance.derived_analytics_notice !== 'string') return false

  const isCountRow = (item) => isRecord(item)
    && typeof item.category === 'string'
    && isNonNegativeInteger(item.count)
  const isPeriodRow = (item) => isRecord(item)
    && typeof item.period === 'string'
    && isNonNegativeInteger(item.count)
  const isSourceRow = (item) => isRecord(item)
    && typeof item.file_name === 'string'
    && isNonNegativeInteger(item.rows)
  const isMissingRow = (item) => isRecord(item)
    && typeof item.field === 'string'
    && isNonNegativeInteger(item.count)
  const isDurationRow = (item) => isRecord(item)
    && isNonNegativeInteger(item.duration_days)
    && isNonNegativeInteger(item.count)
  const isGaugeRow = (item) => {
    if (!isRecord(item) || typeof item.gauge_id !== 'string'
      || !(item.station_name === null || typeof item.station_name === 'string')
      || !isNonNegativeInteger(item.event_count)) return false
    const coordinatesMissing = item.latitude === null && item.longitude === null
    const coordinatesPresent = typeof item.latitude === 'number'
      && Number.isFinite(item.latitude)
      && item.latitude >= -90
      && item.latitude <= 90
      && typeof item.longitude === 'number'
      && Number.isFinite(item.longitude)
      && item.longitude >= -180
      && item.longitude <= 180
    return coordinatesMissing || coordinatesPresent
  }
  const durationStatistics = data.event_duration_statistics
  const isPrecipitationRow = (item) => isRecord(item)
    && typeof item.variable === 'string'
    && item.unit === 'mm'
    && typeof item.definition === 'string'
    && isNonNegativeInteger(item.observation_count)
    && isNonNegativeInteger(item.missing_count)
    && ['minimum', 'mean', 'median', 'maximum'].every((field) => isFiniteOrNull(item[field]))

  if (!Array.isArray(data.source_row_counts) || !data.source_row_counts.every(isSourceRow)
    || !isNonNegativeInteger(data.total_gauge_event_records)
    || !isNonNegativeInteger(data.unique_monitoring_gauges)
    || !Array.isArray(data.flood_type_counts) || !data.flood_type_counts.every(isCountRow)
    || !Array.isArray(data.annual_event_start_counts) || !data.annual_event_start_counts.every(isPeriodRow)
    || !Array.isArray(data.monthly_event_start_counts) || !data.monthly_event_start_counts.every(isPeriodRow)
    || !Array.isArray(data.event_duration_distribution) || !data.event_duration_distribution.every(isDurationRow)
    || !isNonNegativeInteger(durationStatistics.observation_count)
    || !['minimum_days', 'mean_days', 'median_days', 'maximum_days'].every((field) => isFiniteOrNull(durationStatistics[field]))
    || !Array.isArray(data.gauge_event_counts) || !data.gauge_event_counts.every(isGaugeRow)
    || !isNonNegativeInteger(data.gauges_without_coordinates)
    || !Array.isArray(data.missing_value_counts) || !data.missing_value_counts.every(isMissingRow)
    || !isIsoDate(data.date_coverage.first_event_start_date)
    || !isIsoDate(data.date_coverage.last_event_start_date)
    || !isIsoDate(data.date_coverage.last_event_end_date)
    || !Array.isArray(data.precipitation_statistics) || !data.precipitation_statistics.every(isPrecipitationRow)
    || !Array.isArray(data.interpretation_notes)
    || !data.interpretation_notes.every((note) => typeof note === 'string')) return false

  const floodTypeCounts = new Map(data.flood_type_counts.map(({ category, count }) => [category, count]))
  const gaugeIds = new Set(data.gauge_event_counts.map(({ gauge_id }) => gauge_id))
  const missingFields = new Set(data.missing_value_counts.map(({ field }) => field))
  const precipitationVariables = new Set(data.precipitation_statistics.map(({ variable }) => variable))
  const expectedPrecipitationVariables = Array.from({ length: 10 }, (_, index) => `T${index + 1}d`)
  const sumCounts = (items) => items.reduce((total, item) => total + item.count, 0)
  return floodTypeCounts.size === 2
    && floodTypeCounts.size === data.flood_type_counts.length
    && floodTypeCounts.has('Flood')
    && floodTypeCounts.has('Severe Flood')
    && sumCounts(data.flood_type_counts) === data.total_gauge_event_records
    && sumCounts(data.annual_event_start_counts) === data.total_gauge_event_records
    && sumCounts(data.monthly_event_start_counts) === data.total_gauge_event_records
    && data.gauge_event_counts.length === data.unique_monitoring_gauges
    && gaugeIds.size === data.gauge_event_counts.length
    && data.gauge_event_counts.reduce((total, gauge) => total + gauge.event_count, 0) === data.total_gauge_event_records
    && data.gauge_event_counts.filter((gauge) => gauge.latitude === null).length === data.gauges_without_coordinates
    && data.event_duration_distribution.reduce((total, item) => total + item.count, 0) === durationStatistics.observation_count
    && durationStatistics.observation_count <= data.total_gauge_event_records
    && missingFields.size === data.missing_value_counts.length
    && missingFields.has('Peak Discharge Q (cumec)')
    && missingFields.has('Flood Volume (cumec)')
    && precipitationVariables.size === data.precipitation_statistics.length
    && expectedPrecipitationVariables.every((variable) => precipitationVariables.has(variable))
    && data.precipitation_statistics.every((item) => item.observation_count + item.missing_count === data.total_gauge_event_records)
}

function formatWeatherValue(value, unit, maximumFractionDigits = 1) {
  if (value === null || value === undefined) return '—'
  return `${new Intl.NumberFormat(undefined, { maximumFractionDigits }).format(value)}${unit ? ` ${unit}` : ''}`
}

function formatWeatherTimestamp(value, options = {}) {
  if (!value) return 'Unavailable'
  return new Intl.DateTimeFormat(undefined, {
    dateStyle: 'medium',
    timeStyle: 'short',
    timeZone: 'UTC',
    ...options,
  }).format(new Date(value))
}

function formatWeatherDate(value) {
  if (!value) return 'Unavailable'
  return new Intl.DateTimeFormat(undefined, {
    weekday: 'short',
    month: 'short',
    day: 'numeric',
    timeZone: 'UTC',
  }).format(new Date(value))
}

function WeatherIntelligenceWorkspace() {
  const [latitude, setLatitude] = useState('')
  const [longitude, setLongitude] = useState('')
  const [loading, setLoading] = useState(false)
  const [validationError, setValidationError] = useState('')
  const [requestError, setRequestError] = useState(null)
  const [forecast, setForecast] = useState(null)
  const [forecastStale, setForecastStale] = useState(false)

  const fetchWeather = async (event) => {
    event.preventDefault()
    if (loading) return

    const latitudeValue = Number(latitude)
    const longitudeValue = Number(longitude)
    if (!latitude.trim() || !longitude.trim()
      || !Number.isFinite(latitudeValue) || latitudeValue < -90 || latitudeValue > 90
      || !Number.isFinite(longitudeValue) || longitudeValue < -180 || longitudeValue > 180) {
      setValidationError('Enter a latitude from -90 to 90 and a longitude from -180 to 180.')
      return
    }

    setValidationError('')
    setRequestError(null)
    setForecastStale(Boolean(forecast))
    setLoading(true)
    try {
      const query = new URLSearchParams({
        latitude: String(latitudeValue),
        longitude: String(longitudeValue),
      })
      const response = await fetch(apiUrl(`/weather?${query}`))
      let data = null
      try {
        data = await response.json()
      } catch {
        if (response.ok) {
          setRequestError({ kind: 'response', message: 'Weather service returned malformed JSON.' })
          return
        }
      }

      if (!response.ok) {
        const detail = Array.isArray(data?.detail)
          ? data.detail.map((item) => item.msg).filter(Boolean).join(' ')
          : data?.detail
        if (response.status === 422) {
          setForecastStale(Boolean(forecast))
          setRequestError({
            kind: 'validation',
            message: typeof detail === 'string' ? detail : 'The backend rejected the supplied coordinates.',
          })
        } else if ([502, 503, 504].includes(response.status)) {
          setForecastStale(Boolean(forecast))
          setRequestError({
            kind: 'upstream',
            message: typeof detail === 'string' ? detail : 'Weather provider is unavailable.',
          })
        } else {
          setForecastStale(Boolean(forecast))
          setRequestError({
            kind: 'request',
            message: typeof detail === 'string' ? detail : `Weather request failed (HTTP ${response.status}).`,
          })
        }
        return
      }

      if (!isWeatherForecastResponse(data)) {
        setForecastStale(Boolean(forecast))
        setRequestError({
          kind: 'response',
          message: 'Weather service returned an incomplete or invalid forecast response.',
        })
        return
      }

      setForecast(data)
      setForecastStale(false)
    } catch {
      setForecastStale(Boolean(forecast))
      setRequestError({
        kind: 'network',
        message: 'Unable to reach the GeoGuardian weather service. Check the backend connection and try again.',
      })
    } finally {
      setLoading(false)
    }
  }

  const current = forecast?.current_conditions
  const currentUnits = forecast?.units?.current || {}

  return (
    <section id="weather" className="page-section weather-intelligence-workspace" aria-labelledby="weather-workspace-title">
      <div className="module-header">
        <div>
          <h1 id="weather-workspace-title">Weather Intelligence</h1>
          <p>Review provider-sourced current conditions and forecasts for an explicit location.</p>
        </div>
        <span className="module-status">PROVIDER DATA</span>
      </div>

      <section className="panel weather-location-panel" aria-labelledby="weather-location-title">
        <div className="panel-header">
          <div><span className="eyebrow">LOCATION INPUT</span><h2 id="weather-location-title">Choose coordinates</h2></div>
        </div>
        <form className="weather-location-form" onSubmit={fetchWeather} noValidate>
          <label htmlFor="weather-latitude">Latitude
            <input id="weather-latitude" type="number" step="any" min="-90" max="90" value={latitude} onChange={(event) => { setLatitude(event.target.value); setValidationError('') }} placeholder="-90 to 90" aria-invalid={Boolean(validationError)} />
          </label>
          <label htmlFor="weather-longitude">Longitude
            <input id="weather-longitude" type="number" step="any" min="-180" max="180" value={longitude} onChange={(event) => { setLongitude(event.target.value); setValidationError('') }} placeholder="-180 to 180" aria-invalid={Boolean(validationError)} />
          </label>
          <button className="inventory-allocation-button" type="submit" disabled={loading}>
            {loading ? 'Loading forecast…' : forecast ? 'Refresh forecast' : 'Get weather'}
          </button>
        </form>
        {validationError && <p className="weather-form-error" role="alert">{validationError}</p>}
      </section>

      {loading && <p className="weather-loading" role="status">Loading weather from the GeoGuardian service…</p>}
      {requestError && <p className={`weather-request-error weather-request-error-${requestError.kind}`} role="alert">
        <strong>{requestError.kind === 'validation' ? 'Coordinate validation' : requestError.kind === 'upstream' ? 'Weather provider error' : requestError.kind === 'response' ? 'Invalid weather response' : requestError.kind === 'network' ? 'Connection error' : 'Weather request error'}:</strong> {requestError.message}
      </p>}

      {forecast && (
        <div className="weather-forecast-content">
          {forecastStale && <p className="weather-stale-notice" role="status">
            Refresh failed or is in progress. The following data is from the previous successful request and remains associated with its displayed coordinates and retrieval time.
          </p>}

          <section className="panel weather-current-panel" aria-labelledby="weather-current-title">
            <div className="panel-header">
              <div><span className="eyebrow">CURRENT CONDITIONS</span><h2 id="weather-current-title">At {formatWeatherTimestamp(current.valid_time)}</h2></div>
              <span className={`weather-data-badge ${forecastStale ? 'stale' : ''}`}>{forecastStale ? 'STALE EXTERNAL DATA' : 'OPEN-METEO MODEL ESTIMATE'}</span>
            </div>
            <div className="weather-current-grid">
              <article className="weather-temperature-card">
                <span>Temperature</span>
                <strong>{formatWeatherValue(current.temperature_2m, currentUnits.temperature_2m)}</strong>
                <span>{weatherConditionLabel(current.weather_code)}</span>
              </article>
              <div className="weather-current-metrics">
                <div><span>Relative humidity</span><strong>{formatWeatherValue(current.relative_humidity_2m, currentUnits.relative_humidity_2m)}</strong></div>
                <div><span>Precipitation</span><strong>{formatWeatherValue(current.precipitation, currentUnits.precipitation)}</strong></div>
                <div><span>Rain</span><strong>{formatWeatherValue(current.rain, currentUnits.rain)}</strong></div>
                <div><span>Showers</span><strong>{formatWeatherValue(current.showers, currentUnits.showers)}</strong></div>
                <div><span>Wind speed</span><strong>{formatWeatherValue(current.wind_speed_10m, currentUnits.wind_speed_10m)}</strong></div>
                <div><span>Wind direction</span><strong>{formatWeatherValue(current.wind_direction_10m, currentUnits.wind_direction_10m)}</strong></div>
                <div><span>Wind gusts</span><strong>{formatWeatherValue(current.wind_gusts_10m, currentUnits.wind_gusts_10m)}</strong></div>
              </div>
            </div>
          </section>

          <section className="panel weather-hourly-panel" aria-labelledby="weather-hourly-title">
            <div className="panel-header"><div><span className="eyebrow">HOURLY OUTLOOK</span><h2 id="weather-hourly-title">Hourly forecast</h2></div></div>
            {forecast.hourly.length > 0
              ? <div className="weather-table-scroll" tabIndex="0" role="region" aria-label="Hourly forecast table; scroll horizontally to see all columns">
                <table className="weather-forecast-table">
                  <thead><tr><th>Valid time (UTC)</th><th>Temperature</th><th>Precipitation</th><th>Precipitation probability</th><th>Wind speed</th></tr></thead>
                  <tbody>{forecast.hourly.map((hour, index) => (
                    <tr key={`${hour.valid_time}-${index}`}>
                      <td>{formatWeatherTimestamp(hour.valid_time)}</td>
                      <td>{formatWeatherValue(hour.temperature_2m, forecast.units.hourly.temperature_2m)}</td>
                      <td>{formatWeatherValue(hour.precipitation, forecast.units.hourly.precipitation)}</td>
                      <td>{formatWeatherValue(hour.precipitation_probability, forecast.units.hourly.precipitation_probability)}</td>
                      <td>{formatWeatherValue(hour.wind_speed_10m, forecast.units.hourly.wind_speed_10m)}</td>
                    </tr>
                  ))}</tbody>
                </table>
              </div>
              : <p className="weather-empty-state">No hourly forecast records were returned for this location.</p>}
            <p className="weather-table-note">Hourly precipitation is the provider’s amount for the preceding hour associated with each valid time.</p>
          </section>

          <section className="panel weather-daily-panel" aria-labelledby="weather-daily-title">
            <div className="panel-header"><div><span className="eyebrow">DAILY OUTLOOK</span><h2 id="weather-daily-title">Daily forecast</h2></div></div>
            {forecast.daily.length > 0
              ? <div className="weather-daily-grid">{forecast.daily.map((day, index) => (
                <article className="weather-day-card" key={`${day.valid_time}-${index}`}>
                  <h3>{formatWeatherDate(day.valid_time)}</h3>
                  <strong className="weather-day-condition">{weatherConditionLabel(day.weather_code)}</strong>
                  <div><span>Temperature</span><strong>{formatWeatherValue(day.temperature_2m_min, forecast.units.daily.temperature_2m_min)} – {formatWeatherValue(day.temperature_2m_max, forecast.units.daily.temperature_2m_max)}</strong></div>
                  <div><span>Precipitation sum</span><strong>{formatWeatherValue(day.precipitation_sum, forecast.units.daily.precipitation_sum)}</strong></div>
                  <div><span>Precipitation probability</span><strong>{formatWeatherValue(day.precipitation_probability_max, forecast.units.daily.precipitation_probability_max)}</strong></div>
                  <div><span>Maximum wind speed</span><strong>{formatWeatherValue(day.wind_speed_10m_max, forecast.units.daily.wind_speed_10m_max)}</strong></div>
                </article>
              ))}</div>
              : <p className="weather-empty-state">No daily forecast records were returned for this location.</p>}
          </section>

          <section className="panel weather-provenance-panel" aria-labelledby="weather-provenance-title">
            <div className="panel-header"><div><span className="eyebrow">DATA SOURCE & FRESHNESS</span><h2 id="weather-provenance-title">Forecast provenance</h2></div></div>
            <div className="weather-provenance-grid">
              <div><span>Provider / product</span><strong>{forecast.provider} · {forecast.data_product}</strong></div>
              <div><span>Requested coordinates</span><strong>{forecast.requested_coordinates.latitude}, {forecast.requested_coordinates.longitude}</strong></div>
              <div><span>Provider-resolved coordinates</span><strong>{forecast.resolved_coordinates.latitude}, {forecast.resolved_coordinates.longitude}{forecast.resolved_coordinates.elevation_m !== null && forecast.resolved_coordinates.elevation_m !== undefined ? ` · ${formatWeatherValue(forecast.resolved_coordinates.elevation_m, 'm elevation')}` : ''}</strong></div>
              <div><span>Retrieved at (UTC)</span><strong>{formatWeatherTimestamp(forecast.retrieved_at)}</strong></div>
              <div><span>Cache age when returned</span><strong>{formatWeatherValue(forecast.cache_age_seconds, 'seconds')}</strong></div>
              {forecast.forecast_issued_at && <div><span>Forecast issue time (UTC)</span><strong>{formatWeatherTimestamp(forecast.forecast_issued_at)}</strong></div>}
            </div>
            <p className="weather-attribution">
              Weather data by <a href="https://open-meteo.com/" target="_blank" rel="noreferrer">Open-Meteo.com</a>.
              Licensed under <a href="https://creativecommons.org/licenses/by/4.0/" target="_blank" rel="noreferrer">CC BY 4.0</a>.
            </p>
          </section>
        </div>
      )}
    </section>
  )
}

function formatHistoricalNumber(value, maximumFractionDigits = 1) {
  if (value === null || value === undefined) return 'Not available'
  return new Intl.NumberFormat(undefined, { maximumFractionDigits }).format(value)
}

function HistoricalBarChart({ title, eyebrow, items, labelField, valueField, emptyMessage, scrollable = false, scrollLabel }) {
  const maximum = Math.max(1, ...items.map((item) => item[valueField]))
  const rows = items.map((item) => {
    const value = item[valueField]
    const label = item[labelField]
    return <div className="historical-bar-row" key={label} role="listitem" aria-label={`${label}: ${formatHistoricalNumber(value, 0)} gauge-event records`}>
      <span className="historical-bar-label">{label}</span>
      <span className="historical-bar-track" aria-hidden="true">
        <span className={`historical-bar-fill ${label === 'Severe Flood' ? 'severe' : ''}`} style={{ width: `${(value / maximum) * 100}%` }} />
      </span>
      <strong>{formatHistoricalNumber(value, 0)}</strong>
    </div>
  })

  return (
    <section className="panel historical-panel" aria-label={title}>
      <div className="panel-header"><div><span className="eyebrow">{eyebrow}</span><h2>{title}</h2></div></div>
      {items.length > 0
        ? <div
          className={`historical-bar-chart ${scrollable ? 'scrollable' : ''}`}
          role={scrollable ? 'region' : 'list'}
          aria-label={scrollable ? scrollLabel || `${title} counts` : undefined}
          tabIndex={scrollable ? 0 : undefined}
        >
          {scrollable ? <div className="historical-bar-chart-list" role="list">{rows}</div> : rows}
        </div>
        : <p className="historical-empty-state" role="status">{emptyMessage}</p>}
    </section>
  )
}

function HistoricalGaugeMap({ gauges, gaugesWithoutCoordinates }) {
  const mappedGauges = gauges.filter((gauge) => gauge.latitude !== null && gauge.longitude !== null)

  return (
    <section className="panel historical-panel" aria-labelledby="historical-gauge-map-title">
      <div className="panel-header"><div><span className="eyebrow">MONITORING NETWORK</span><h2 id="historical-gauge-map-title">Gauge locations</h2></div></div>
      <p className="historical-panel-note">Markers represent monitoring gauges with published coordinates—not flood locations, affected areas, or flood extents.</p>
      {mappedGauges.length > 0
        ? <div className="historical-gauge-map">
          <MapContainer
            center={[
              mappedGauges.reduce((sum, gauge) => sum + gauge.latitude, 0) / mappedGauges.length,
              mappedGauges.reduce((sum, gauge) => sum + gauge.longitude, 0) / mappedGauges.length,
            ]}
            zoom={4}
            style={{ height: '360px', width: '100%' }}
            scrollWheelZoom={false}
          >
            <TileLayer attribution='&copy; OpenStreetMap contributors' url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png" />
            {mappedGauges.map((gauge) => (
              <CircleMarker
                key={gauge.gauge_id}
                center={[gauge.latitude, gauge.longitude]}
                radius={6}
                pathOptions={{ color: '#176e69', fillColor: '#35a49b', fillOpacity: 0.8 }}
              >
                <Popup>
                  <strong>{gauge.station_name || 'Station name unavailable'}</strong>
                  <div>Gauge ID: {gauge.gauge_id}</div>
                  <div>Gauge-event records: {formatHistoricalNumber(gauge.event_count, 0)}</div>
                </Popup>
              </CircleMarker>
            ))}
          </MapContainer>
        </div>
        : <p className="historical-empty-state" role="status">No gauge coordinates are available to map. Locations are not inferred.</p>}
      <p className="historical-panel-note">{formatHistoricalNumber(gaugesWithoutCoordinates, 0)} monitoring {gaugesWithoutCoordinates === 1 ? 'gauge has' : 'gauges have'} no coordinates and {gaugesWithoutCoordinates === 1 ? 'is' : 'are'} omitted from this map. Locations are not inferred.</p>
      <details className="historical-gauge-list">
        <summary>Browse all monitoring gauges ({formatHistoricalNumber(gauges.length, 0)})</summary>
        <p className="historical-panel-note">This list provides gauge details without requiring interaction with the map.</p>
        <div className="historical-table-scroll" tabIndex="0" role="region" aria-label="Monitoring gauge details">
          <table className="historical-table historical-gauge-table" aria-label="Monitoring gauges and gauge-event counts">
            <thead><tr><th scope="col">Station name</th><th scope="col">Gauge ID</th><th scope="col">Gauge-event records</th><th scope="col">Latitude</th><th scope="col">Longitude</th></tr></thead>
            <tbody>{gauges.map((gauge) => (
              <tr key={gauge.gauge_id}>
                <th scope="row">{gauge.station_name || 'Station name unavailable'}</th>
                <td>{gauge.gauge_id}</td>
                <td>{formatHistoricalNumber(gauge.event_count, 0)}</td>
                <td>{formatHistoricalNumber(gauge.latitude, 4)}</td>
                <td>{formatHistoricalNumber(gauge.longitude, 4)}</td>
              </tr>
            ))}</tbody>
          </table>
        </div>
      </details>
    </section>
  )
}

function HistoricalAnalyticsWorkspace({ active }) {
  const [analytics, setAnalytics] = useState(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const initialRequestStarted = useRef(false)

  const loadAnalytics = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      const response = await fetch(apiUrl('/analytics/historical'))
      if (!response.ok) {
        throw new Error(response.status === 503
          ? 'The historical dataset could not be loaded or did not pass validation.'
          : `Historical analytics request failed (HTTP ${response.status}).`)
      }

      let data
      try {
        data = await response.json()
      } catch {
        throw new Error('The historical analytics service returned malformed JSON.')
      }
      if (!isHistoricalAnalyticsResponse(data)) {
        throw new Error('The historical analytics response is incomplete or inconsistent.')
      }

      setAnalytics(data)
    } catch (requestError) {
      setError(requestError instanceof TypeError
        ? 'Unable to reach the GeoGuardian historical analytics service.'
        : requestError instanceof Error
          ? requestError.message
          : 'Historical analytics could not be loaded.')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    if (!active || initialRequestStarted.current) return
    initialRequestStarted.current = true
    void loadAnalytics()
  }, [active, loadAnalytics])

  const floodCounts = analytics?.flood_type_counts || []
  const floodCount = floodCounts.find((item) => item.category === 'Flood')?.count
  const severeFloodCount = floodCounts.find((item) => item.category === 'Severe Flood')?.count
  const coverage = analytics?.date_coverage

  return (
    <section id="historical-analytics" className="page-section historical-analytics-workspace" aria-labelledby="historical-analytics-title">
      <div className="module-header historical-module-header">
        <div>
          <h1 id="historical-analytics-title">Historical Analytics</h1>
          <p>Source-backed descriptive analysis of INDOFLOODS gauge-event records.</p>
        </div>
        <div className="historical-header-actions">
          <span className="module-status">DESCRIPTIVE DATA ONLY</span>
          <button className="inventory-allocation-button" type="button" onClick={() => void loadAnalytics()} disabled={loading}>
            {loading ? 'Loading…' : analytics ? 'Refresh data' : 'Retry'}
          </button>
        </div>
      </div>

      {loading && <p className="historical-loading" role="status">
        {analytics ? 'Refreshing historical analytics…' : 'Loading historical analytics from the GeoGuardian service…'}
      </p>}
      {error && <p className="historical-error" role="alert">
        <strong>Historical analytics unavailable:</strong> {error}
        {analytics && ' Previously loaded data remains displayed.'}
      </p>}
      {!analytics && !loading && error && <div className="historical-retry-panel">
        <p>No analytics are displayed until a valid response is available.</p>
        <button className="inventory-allocation-button" type="button" onClick={() => void loadAnalytics()}>Retry</button>
      </div>}

      {analytics && <>
        <div className="historical-summary-grid" aria-label="Historical analytics summary">
          <article className="historical-summary-card"><span>Total gauge-event records</span><strong>{formatHistoricalNumber(analytics.total_gauge_event_records, 0)}</strong><small>Event records at monitoring gauges; not unique disasters</small></article>
          <article className="historical-summary-card"><span>Flood records</span><strong>{formatHistoricalNumber(floodCount, 0)}</strong><small>Source Flood Type category</small></article>
          <article className="historical-summary-card"><span>Severe Flood records</span><strong>{formatHistoricalNumber(severeFloodCount, 0)}</strong><small>Source threshold category, not damage severity</small></article>
          <article className="historical-summary-card"><span>Monitoring gauges</span><strong>{formatHistoricalNumber(analytics.unique_monitoring_gauges, 0)}</strong><small>Open gauges represented by event records</small></article>
          <article className="historical-summary-card historical-coverage-card"><span>Historical date coverage</span><strong>{coverage.first_event_start_date} – {coverage.last_event_start_date}</strong><small>Last event end date: {coverage.last_event_end_date}</small></article>
        </div>

        {analytics.total_gauge_event_records === 0 && <p className="historical-empty-state" role="status">No gauge-event records are available in this response.</p>}

        <div className="historical-analysis-grid">
          <HistoricalBarChart
            title="Flood-type records"
            eyebrow="CATEGORY COUNTS"
            items={analytics.flood_type_counts}
            labelField="category"
            valueField="count"
            emptyMessage="No flood-type counts were returned."
          />
          <HistoricalBarChart
            title="Annual event-start records"
            eyebrow="YEARLY TREND"
            items={analytics.annual_event_start_counts}
            labelField="period"
            valueField="count"
            emptyMessage="No annual event-start counts were returned."
            scrollable
            scrollLabel="Annual historical event counts"
          />
          <div className="historical-full-width">
            <HistoricalBarChart
              title="Monthly event-start records"
              eyebrow="MONTHLY TREND"
              items={analytics.monthly_event_start_counts}
              labelField="period"
              valueField="count"
              emptyMessage="No monthly event-start counts were returned."
              scrollable
              scrollLabel="Monthly historical event counts"
            />
          </div>
          <div className="historical-full-width">
            <HistoricalGaugeMap gauges={analytics.gauge_event_counts} gaugesWithoutCoordinates={analytics.gauges_without_coordinates} />
          </div>
          <section className="panel historical-panel historical-full-width" aria-labelledby="historical-precipitation-title">
            <div className="panel-header"><div><span className="eyebrow">PRECIPITATION CONTEXT</span><h2 id="historical-precipitation-title">Historical precipitation summaries</h2></div></div>
            <p className="historical-panel-note">These are historical dataset summaries in millimetres (mm), not forecasts, warning thresholds, or live precipitation measurements.</p>
            {analytics.precipitation_statistics.length > 0
              ? <div className="historical-table-scroll" tabIndex="0" role="region" aria-label="Historical precipitation summaries">
                <table className="historical-table">
                  <thead><tr><th>Variable</th><th>Definition</th><th>Mean (mm)</th><th>Median (mm)</th><th>Observations</th><th>Missing</th></tr></thead>
                  <tbody>{analytics.precipitation_statistics.map((item) => (
                    <tr key={item.variable}>
                      <th scope="row">{item.variable}</th>
                      <td>{item.definition}</td>
                      <td>{formatHistoricalNumber(item.mean)}</td>
                      <td>{formatHistoricalNumber(item.median)}</td>
                      <td>{formatHistoricalNumber(item.observation_count, 0)}</td>
                      <td>{formatHistoricalNumber(item.missing_count, 0)}</td>
                    </tr>
                  ))}</tbody>
                </table>
              </div>
              : <p className="historical-empty-state" role="status">No precipitation summaries were returned.</p>}
          </section>
          <section className="panel historical-panel" aria-labelledby="historical-missing-title">
            <div className="panel-header"><div><span className="eyebrow">DATA QUALITY</span><h2 id="historical-missing-title">Missing source values</h2></div></div>
            {analytics.missing_value_counts.length > 0
              ? <div className="historical-table-scroll" tabIndex="0" role="region" aria-label="Missing value counts">
                <table className="historical-table historical-missing-table">
                  <thead><tr><th>Source field</th><th>Missing values</th></tr></thead>
                  <tbody>{analytics.missing_value_counts.map((item) => (
                    <tr key={item.field} className={item.field === 'Peak Discharge Q (cumec)' || item.field === 'Flood Volume (cumec)' ? 'historical-important-field' : ''}>
                      <th scope="row">{item.field}</th><td>{formatHistoricalNumber(item.count, 0)}</td>
                    </tr>
                  ))}</tbody>
                </table>
              </div>
              : <p className="historical-empty-state" role="status">No missing-value counts were returned.</p>}
            <p className="historical-panel-note">Missing values are reported as missing; they are not imputed or treated as zero. Flood Volume (cumec) is not summarized because its definition and unit are ambiguous.</p>
          </section>
          <section className="panel historical-panel" aria-labelledby="historical-provenance-title">
            <div className="panel-header"><div><span className="eyebrow">SOURCE & ATTRIBUTION</span><h2 id="historical-provenance-title">Dataset provenance</h2></div></div>
            <dl className="historical-provenance-list">
              <div><dt>Dataset</dt><dd>{analytics.provenance.title}</dd></div>
              <div><dt>Creators</dt><dd>{analytics.provenance.creators.join(', ')}</dd></div>
              <div><dt>Publication year</dt><dd>{analytics.provenance.publication_year}</dd></div>
              <div><dt>Dataset version / DOI</dt><dd>INDOFLOODS v1.0 · <a href={`https://doi.org/${encodeURIComponent(analytics.provenance.version_doi)}`} target="_blank" rel="noreferrer">{analytics.provenance.version_doi}</a></dd></div>
              <div><dt>License</dt><dd>{analytics.provenance.license}</dd></div>
              <div><dt>Associated publication</dt><dd>{analytics.provenance.associated_paper_citation}</dd></div>
            </dl>
            <p className="historical-panel-note">{analytics.provenance.derived_analytics_notice}</p>
            <h3 className="historical-subheading">Released source files</h3>
            {analytics.source_row_counts.length > 0
              ? <ul className="historical-source-list">{analytics.source_row_counts.map((item) => <li key={item.file_name}><span>{item.file_name}</span><strong>{formatHistoricalNumber(item.rows, 0)} rows</strong></li>)}</ul>
              : <p className="historical-empty-state">No source-file row counts were returned.</p>}
          </section>
          <section className="panel historical-panel historical-full-width" aria-labelledby="historical-limitations-title">
            <div className="panel-header"><div><span className="eyebrow">INTERPRETATION & LIMITATIONS</span><h2 id="historical-limitations-title">Read before interpreting</h2></div></div>
            <ul className="historical-limitations-list">
              {analytics.interpretation_notes.map((note, index) => <li key={`${index}-${note}`}>{note}</li>)}
              <li>Historical analysis is descriptive only—not a live prediction, early warning, or operational trigger.</li>
              <li>No affected population, flood extent, or predictive geographic risk is available from these analytics.</li>
            </ul>
          </section>
        </div>
      </>}
    </section>
  )
}

function hasValidIncidentCoordinates(latitude, longitude) {
  return Number.isFinite(latitude)
    && latitude >= -90
    && latitude <= 90
    && Number.isFinite(longitude)
    && longitude >= -180
    && longitude <= 180
    && (latitude !== 0 || longitude !== 0)
}

const acceptedImageTypes = new Set(['image/jpeg', 'image/png', 'image/tiff', 'image/geotiff'])

function Icon({ children }) {
  return <span className="icon" aria-hidden="true">{children}</span>
}

function PanelHeader({ eyebrow, title, action }) {
  return <div className="panel-header"><div><span className="eyebrow">{eyebrow}</span><h2>{title}</h2></div>{action && <button className="text-button" type="button">{action} <span aria-hidden="true">↗</span></button>}</div>
}

function ModuleHeader({ moduleId }) {
  const item = navigationItems.find((navigationItem) => navigationItem.id === moduleId)
  const headers = {
    hospital: ['MEDICAL DISPATCH', 'Locate the nearest hospital for an active response.'],
    resources: ['RESOURCE RECOMMENDATION', 'Rank nearby supplies before committing inventory.'],
    route: ['RISK-AWARE DISPATCH', 'Evaluate route distance, duration, and operational risk.'],
    teams: ['FIELD PERSONNEL', 'Review team readiness and current mission assignments.'],
    deployment: ['MISSION OPERATIONS', 'Assign a response team and coordinate the mission.'],
    vehicles: ['FLEET OPERATIONS', 'Monitor vehicle readiness, location, and mission status.'],
    allocation: ['RESOURCE CONTROL', 'Recommend, allocate, release, or cancel mission resources.'],
    'tactical-copilot': ['AI-ASSISTED REVIEW', 'Review an advisory priority suggestion before operator-controlled deployment.'],
  }
  const [eyebrow, description] = headers[moduleId] || ['OPERATIONS', 'Manage emergency response operations.']
  return <section className="module-header"><div><span className="eyebrow">{eyebrow}</span><h1>{item?.label}</h1><p>{description}</p></div><span className="module-status status-unverified">LOCAL VIEW · NO HEALTH CHECK</span></section>
}

function MetricCard({ label, value, icon, tone }) {
  return <article className="metric-card"><div className={`metric-icon ${tone}`}><Icon>{icon}</Icon></div><div className="metric-copy"><span>{label}</span><strong>{value}</strong></div><span className="metric-trend">↗</span></article>
}

function MissionStatusPanel({ ranking, detectionMissionLinks = [], loading, error, updatingId, operationInProgress, feedback, onRefresh, onStatusChange, onNavigate, limit, readOnly = false }) {
  const rankedMissions = ranking?.missions || []
  const visibleMissions = limit ? rankedMissions.slice(0, limit) : rankedMissions
  return <section className="panel missions-panel" aria-labelledby="active-missions-title">
    <div className="panel-header"><div><span className="eyebrow">MISSION CONTROL</span><h2 id="active-missions-title">Ranked Missions</h2></div><button className="inventory-allocation-button" type="button" onClick={onRefresh} disabled={loading}>{loading ? 'Loading...' : 'Refresh ranking'}</button></div>
    {feedback && <span className={`inventory-feedback inventory-feedback-${feedback.type}`} role={feedback.type === 'error' ? 'alert' : 'status'}>{feedback.message}</span>}
    {ranking?.risk_data_available && <p className="recommendation-copy">Integrated disaster risk scores rank first; assigned priority is a separate mission field.</p>}
    <div className="mission-list">{loading && <span className="muted">Loading ranked missions...</span>}{error && <span className="inventory-feedback inventory-feedback-error" role="alert">{error}</span>}{!loading && !error && rankedMissions.length === 0 && <span className="muted">No missions found.</span>}{!loading && !error && visibleMissions.map((entry) => {
      const mission = entry.mission
      const priority = mission.priority || 'MEDIUM'
      const tone = priority.toLowerCase()
      const actions = missionStatusActions[mission.status] || []
      const isUpdating = updatingId === mission.mission_id
      const detectionLink = detectionMissionLinks.find((link) => link.mission_id === mission.mission_id)
      return <article className="mission-row" key={mission.mission_id}>
        <div className={`priority-line ${tone}`} />
        <div className="mission-main">
          <div className="row-heading"><strong>{mission.mission_id}</strong><span className="mission-rank-badge">RANK #{entry.rank}</span><span className={`badge ${tone}`}>ASSIGNED PRIORITY: {priority}</span></div>
          <span className="muted">Disaster {mission.disaster_id} · {mission.status}</span>
          <span className="muted">Team {mission.team_id} · Destination {mission.destination_latitude}, {mission.destination_longitude}</span>
          {detectionLink && <span className="muted">Source detection {detectionLink.detection.detection_id} · {detectionLink.detection.disaster_type} · severity {detectionLink.detection.severity ?? 'not supplied by operator'}</span>}
          {entry.disaster_risk_score !== null && <span className="mission-risk-score">DISASTER RISK SCORE: {entry.disaster_risk_score}/100</span>}
        </div>
        {isUpdating ? <span className="muted" role="status">Updating...</span> : readOnly ? <button className="text-button" type="button" onClick={() => onNavigate('missions')}>Manage mission →</button> : actions.map((action) => <button className="text-button" type="button" onClick={() => onStatusChange(mission.mission_id, action.status)} disabled={Boolean(updatingId) || operationInProgress} key={action.status}>{action.label}</button>)}
        {actions.length === 0 && !isUpdating && !readOnly && <span className="muted terminal-mission-status">Terminal</span>}
      </article>
    })}</div>
    {!loading && !error && limit && rankedMissions.length > limit && <span className="muted">Showing the top {limit} of {rankedMissions.length} ranked missions. Open Missions for the full list.</span>}
  </section>
}

const resourceTypes = [
  'FOOD',
  'WATER',
  'MEDICAL_SUPPLIES',
  'RESCUE_EQUIPMENT',
  'TEMPORARY_SHELTER_SUPPLIES',
]

function RecommendedResources({ missions, missionId, quantity, latitude, longitude, resourceType, disasterId, disasterType, severity, onMissionChange, onQuantityChange, onLatitudeChange, onLongitudeChange, onResourceTypeChange, onDisasterIdChange, onDisasterTypeChange, onSeverityChange, onRecommend, loading, operationInProgress, error, resources, recommendationContext }) {
  return (
    <section className="panel recommendation-panel" aria-labelledby="recommended-resources-title">
      <div className="panel-header"><div><span className="eyebrow">READ-ONLY ROUTING</span><h2 id="recommended-resources-title">Recommended Resources</h2></div><span className="recommendation-status">{resources.length ? `${resources.length} ranked` : 'Awaiting query'}</span></div>
      <p className="recommendation-copy">Recommendations never reserve or allocate inventory. Select a mission to use its destination and disaster ID; otherwise search by location.</p>
      <form className="recommendation-controls" onSubmit={(event) => { event.preventDefault(); onRecommend() }}>
        <label htmlFor="recommendation-mission">Mission (optional)<select id="recommendation-mission" value={missionId} onChange={(event) => onMissionChange(event.target.value)}><option value="">Search by location</option>{missions.map((mission) => <option value={mission.mission_id} key={mission.mission_id}>{mission.mission_id} · {mission.disaster_id} · {mission.status}</option>)}</select></label>
        <label htmlFor="recommendation-quantity">Minimum quantity<input id="recommendation-quantity" type="number" min="1" step="1" value={quantity} onChange={(event) => onQuantityChange(event.target.value)} /></label>
        {!missionId && <>
          <label htmlFor="recommendation-disaster-id">Verified disaster ID<input id="recommendation-disaster-id" value={disasterId} required onChange={(event) => onDisasterIdChange(event.target.value)} /></label>
          <label htmlFor="recommendation-disaster-type">Disaster type<input id="recommendation-disaster-type" value={disasterType} required onChange={(event) => onDisasterTypeChange(event.target.value)} /></label>
          <label htmlFor="recommendation-severity">Severity (1–5)<input id="recommendation-severity" type="number" min="1" max="5" step="1" value={severity} required onChange={(event) => onSeverityChange(event.target.value)} /></label>
          <label htmlFor="recommendation-latitude">Verified latitude<input id="recommendation-latitude" type="number" step="any" min="-90" max="90" value={latitude} required onChange={(event) => onLatitudeChange(event.target.value)} /></label>
          <label htmlFor="recommendation-longitude">Verified longitude<input id="recommendation-longitude" type="number" step="any" min="-180" max="180" value={longitude} required onChange={(event) => onLongitudeChange(event.target.value)} /></label>
        </>}
        <label htmlFor="recommendation-type">Type filter<select id="recommendation-type" value={resourceType} onChange={(event) => onResourceTypeChange(event.target.value)}><option value="">Any type</option>{resourceTypes.map((type) => <option value={type} key={type}>{type.replaceAll('_', ' ')}</option>)}</select></label>
        <button className="inventory-allocation-button" type="submit" disabled={loading || operationInProgress}>{loading ? 'Searching...' : missionId ? 'Recommend for mission' : 'Find resources'}</button>
      </form>
      {error && <span className="inventory-feedback inventory-feedback-error">{error}</span>}
      {resources.length > 0 && <span className="inventory-feedback inventory-feedback-success" role="status">{recommendationContext?.mission_id ? `Read-only recommendations for ${recommendationContext.mission_id} · disaster ${recommendationContext.disaster_id}. No inventory was allocated.` : 'Read-only recommendations. No inventory was allocated.'}</span>}
      {!loading && !error && resources.length === 0 && <span className="muted">Enter a location to see ranked emergency resources.</span>}
      {!loading && !error && resources.length > 0 && <div className="recommended-resource-list">{resources.map((resource, index) => { const distance = resource.distance_km ?? resource.distance ?? resource.estimated_distance_km; return <article className="recommended-resource" key={resource.resource_id}><span className="recommendation-rank">{String(index + 1).padStart(2, '0')}</span><div className="compact-main"><strong>{resource.name}</strong><span>{resource.resource_id} · {resource.resource_type}</span></div><div className="recommended-resource-meta"><b>{resource.available_quantity}</b><small>available</small>{distance !== undefined && <small>{Number(distance).toFixed(1)} km</small>}</div></article>})}</div>}
    </section>
  )
}

function MissionResourceReadiness({ missions, missionId, requirements, assessment, loading, operationInProgress, error, onMissionChange, onRequirementChange, onAssess }) {
  return (
    <section className="panel recommendation-panel" aria-labelledby="mission-readiness-title">
      <div className="panel-header"><div><span className="eyebrow">READ-ONLY ASSESSMENT</span><h2 id="mission-readiness-title">Mission Resource Readiness</h2></div><span className="recommendation-status">{assessment ? assessment.ready ? 'Ready' : 'Shortages found' : 'Awaiting requirements'}</span></div>
      <p className="recommendation-copy">Select a mission and explicitly choose each resource requirement. Current stock and active mission allocations are reported separately; nothing is reserved.</p>
      <div className="readiness-controls">
        <label htmlFor="readiness-mission">Mission<select id="readiness-mission" value={missionId} onChange={(event) => onMissionChange(event.target.value)}><option value="">Select a mission</option>{missions.map((mission) => <option value={mission.mission_id} key={mission.mission_id}>{mission.mission_id} · {mission.disaster_id} · {mission.status}</option>)}</select></label>
        <div className="readiness-requirements">{resourceTypes.map((resourceType) => {
          const requirement = requirements[resourceType]
          return <label className="readiness-requirement" key={resourceType}><input type="checkbox" checked={requirement.included} onChange={(event) => onRequirementChange(resourceType, 'included', event.target.checked)} /><span>{resourceType.replaceAll('_', ' ')}</span><input aria-label={`${resourceType} required quantity`} type="number" min="1" step="1" value={requirement.quantity} disabled={!requirement.included} onChange={(event) => onRequirementChange(resourceType, 'quantity', event.target.value)} /></label>
        })}</div>
        <button className="inventory-allocation-button" type="button" disabled={loading || operationInProgress || !missionId} onClick={onAssess}>{loading ? 'Assessing...' : 'Assess readiness'}</button>
      </div>
      {error && <span className="inventory-feedback inventory-feedback-error" role="alert">{error}</span>}
      {assessment && <div className={`readiness-result ${assessment.ready ? 'readiness-result-ready' : 'readiness-result-short'}`} role="status">
        <strong>{assessment.ready ? 'All requested resources are covered.' : `${assessment.shortages.length} resource requirement(s) have a shortage.`}</strong>
        {assessment.requirements.map((item) => <span key={item.resource_type}>{item.resource_type.replaceAll('_', ' ')}: requested {item.requested_quantity} · inventory {item.inventory_available_quantity} · allocated to mission {item.mission_allocated_quantity}{item.shortage ? ` · shortage ${item.shortage}` : ' · satisfied'}</span>)}
      </div>}
    </section>
  )
}

function MissionOperationsWorkflow({ missions, selectedMissionId, onMissionChange, onNavigate }) {
  const mission = missions.find((item) => item.mission_id === selectedMissionId)
  const terminal = mission && ['COMPLETED', 'CANCELLED'].includes(mission.status)
  const stages = [
    { title: 'Review mission', detail: 'Confirm team, destination, priority, and status.', section: null },
    { title: 'Assess requirements', detail: 'Choose quantities explicitly; assessment is read-only.', section: 'resources' },
    { title: 'Review recommendations', detail: 'Inspect nearby eligible inventory without reserving it.', section: 'resources' },
    { title: 'Allocate resources', detail: 'Commit selected inventory to this mission.', section: 'allocation' },
    { title: 'Track status & history', detail: 'Update lifecycle status and review allocation records.', section: 'missions', secondarySection: 'allocation' },
  ]

  return (
    <section className="panel mission-operations-workflow" aria-labelledby="mission-workflow-title">
      <div className="panel-header"><div><span className="eyebrow">GUIDED OPERATIONS</span><h2 id="mission-workflow-title">Mission Operations Workflow</h2></div><span className="recommendation-status">{mission ? mission.status : 'Select mission'}</span></div>
      <label className="workflow-mission-select" htmlFor="mission-workflow-select">Mission<select id="mission-workflow-select" value={selectedMissionId} onChange={(event) => onMissionChange(event.target.value)}><option value="">Select an existing mission</option>{missions.map((item) => <option value={item.mission_id} key={item.mission_id}>{item.mission_id} · {item.disaster_id} · {item.status}</option>)}</select></label>
      {mission && <div className="workflow-mission-summary">
        <div><small>MISSION / DISASTER</small><strong>{mission.mission_id} · {mission.disaster_id}</strong></div>
        <div><small>STATUS / PRIORITY</small><strong>{mission.status} · {mission.priority}</strong></div>
        <div><small>ASSIGNED TEAM</small><strong>{mission.team_id}</strong></div>
        <div><small>DESTINATION</small><strong>{mission.destination_latitude}, {mission.destination_longitude}</strong></div>
      </div>}
      <ol className="mission-workflow-stages">{stages.map((stage, index) => {
        const disabled = !mission || (terminal && index > 0 && index < 4) || !stage.section
        return <li key={stage.title}>
          <span className="workflow-stage-number">{String(index + 1).padStart(2, '0')}</span>
          <div><strong>{stage.title}</strong><small>{stage.detail}</small></div>
          {stage.section && <div className="workflow-stage-actions"><button type="button" className="text-button" disabled={disabled} onClick={() => onNavigate(stage.section)}>{terminal && index < 4 ? 'Mission terminal' : index === 4 ? 'Mission status' : 'Open stage'}</button>{stage.secondarySection && <button type="button" className="text-button" disabled={!mission} onClick={() => onNavigate(stage.secondarySection)}>Allocation history</button>}</div>}
        </li>
      })}</ol>
      {!mission && <span className="muted">Select a mission to start the workflow. No requirements are assumed.</span>}
      {terminal && <span className="inventory-feedback inventory-feedback-error" role="status">This mission is terminal. Resource recommendations, assessment, and allocation are unavailable.</span>}
    </section>
  )
}

function NearestHospital({ latitude, longitude, onLatitudeChange, onLongitudeChange, onFind, loading, error, result }) {
  const distanceInKilometers = result
    ? 2 * 6371 * Math.asin(Math.sqrt(
      Math.sin(((result.latitude - Number(latitude)) * Math.PI / 180) / 2) ** 2
      + Math.cos(Number(latitude) * Math.PI / 180) * Math.cos(result.latitude * Math.PI / 180)
      * Math.sin(((result.longitude - Number(longitude)) * Math.PI / 180) / 2) ** 2,
    ))
    : null

  return (
    <section className="panel nearest-hospital-panel" aria-labelledby="nearest-hospital-title">
      <div className="panel-header"><div><span className="eyebrow">MEDICAL DISPATCH</span><h2 id="nearest-hospital-title">Nearest Hospital</h2></div><span className="recommendation-status">{result ? 'Hospital located' : 'Ready to search'}</span></div>
      <p className="recommendation-copy">Locate the closest hospital marked emergency-available with remaining bed or ICU capacity in the demo registry.</p>
      <form className="nearest-hospital-controls" onSubmit={(event) => { event.preventDefault(); onFind() }}>
        <label htmlFor="nearest-hospital-latitude">Verified latitude<input id="nearest-hospital-latitude" type="number" step="any" min="-90" max="90" value={latitude} required onChange={(event) => onLatitudeChange(event.target.value)} /></label>
        <label htmlFor="nearest-hospital-longitude">Verified longitude<input id="nearest-hospital-longitude" type="number" step="any" min="-180" max="180" value={longitude} required onChange={(event) => onLongitudeChange(event.target.value)} /></label>
        <button className="inventory-allocation-button" type="submit" disabled={loading}>{loading ? 'Searching...' : 'Find nearest hospital'}</button>
      </form>
      {error && <span className="inventory-feedback inventory-feedback-error">{error}</span>}
      {loading && <span className="muted">Searching the medical network...</span>}
      {result && !loading && !error && <div className="nearest-hospital-result"><div className="nearest-hospital-heading"><div className="facility-icon"><Icon>✚</Icon></div><div><strong>{result.name}</strong><span>{distanceInKilometers.toFixed(1)} km estimated straight-line distance</span></div></div><div className="hospital-detail-grid">{Object.entries(result).map(([field, value]) => <div key={field}><small>{field.replaceAll('_', ' ')}</small><strong>{typeof value === 'boolean' ? (value ? 'Available' : 'Unavailable') : String(value)}</strong></div>)}</div><span className="muted">Seeded demo record; hospital association does not reserve beds.</span></div>}
      {!loading && !error && !result && <span className="muted">Enter a location to locate the nearest hospital.</span>}
    </section>
  )
}

function AvailableRescueTeams({ teams, loading, error, onRefresh, latitude, longitude, searched, onLatitudeChange, onLongitudeChange }) {
  return (
    <section className="panel available-teams-panel" aria-labelledby="available-teams-title">
      <div className="panel-header"><div><span className="eyebrow">FIELD PERSONNEL</span><h2 id="available-teams-title">Available Rescue Teams</h2></div></div>
      <p className="recommendation-copy">Enter verified incident coordinates to search team availability. No response location is assumed.</p>
      <form className="team-search-controls" onSubmit={(event) => { event.preventDefault(); onRefresh() }}>
        <label htmlFor="team-search-latitude">Incident latitude<input id="team-search-latitude" type="number" step="any" min="-90" max="90" value={latitude} required onChange={(event) => onLatitudeChange(event.target.value)} /></label>
        <label htmlFor="team-search-longitude">Incident longitude<input id="team-search-longitude" type="number" step="any" min="-180" max="180" value={longitude} required onChange={(event) => onLongitudeChange(event.target.value)} /></label>
        <button className="inventory-allocation-button" type="submit" disabled={loading}>{loading ? 'Searching...' : 'Find available teams'}</button>
      </form>
      {error && <span className="inventory-feedback inventory-feedback-error">{error}</span>}
      {loading && <span className="muted" role="status">Loading available rescue teams...</span>}
      {!loading && !error && !searched && <span className="muted">Search a verified incident location to load team availability.</span>}
      {!loading && !error && searched && teams.length === 0 && <span className="muted">No available rescue teams were returned for this location.</span>}
      {!loading && !error && teams.length > 0 && <div className="available-team-list">{teams.map((team) => <article className="available-team-card" key={team.team_id}><div className="available-team-summary"><div className="avatar">{(team.name || 'Team').split(' ').map((part) => part[0]).join('').slice(0, 2)}</div><div className="compact-main"><strong>{team.name}</strong><span>{team.team_id} · {team.team_type}</span></div><span className="availability"><i />{team.availability}</span></div><div className="available-team-details">{Object.entries(team).map(([field, value]) => <div key={field}><small>{field.replaceAll('_', ' ')}</small><strong>{Array.isArray(value) ? value.join(' · ') || 'None' : value === null ? 'None' : String(value)}</strong></div>)}</div></article>)}</div>}
    </section>
  )
}

function NearestVehicleSearch({ latitude, longitude, onLatitudeChange, onLongitudeChange, onFind, loading, error, result }) {
  return <section className="panel nearest-vehicle-panel" aria-labelledby="nearest-vehicle-title">
    <div className="panel-header"><div><span className="eyebrow">FLEET DISPATCH</span><h2 id="nearest-vehicle-title">Find Nearest Available Vehicle</h2></div></div>
    <p className="recommendation-copy">Search with operator-confirmed coordinates. The result is supplied by the backend and is not a route or dispatch authorization.</p>
    <form className="nearest-hospital-controls" onSubmit={(event) => { event.preventDefault(); onFind() }}>
      <label htmlFor="nearest-vehicle-latitude">Latitude<input id="nearest-vehicle-latitude" type="number" step="any" min="-90" max="90" value={latitude} required onChange={(event) => onLatitudeChange(event.target.value)} /></label>
      <label htmlFor="nearest-vehicle-longitude">Longitude<input id="nearest-vehicle-longitude" type="number" step="any" min="-180" max="180" value={longitude} required onChange={(event) => onLongitudeChange(event.target.value)} /></label>
      <button className="inventory-allocation-button" type="submit" disabled={loading}>{loading ? 'Searching...' : 'Find nearest vehicle'}</button>
    </form>
    {error && <span className="inventory-feedback inventory-feedback-error" role="alert">{error}</span>}
    {loading && <span className="muted" role="status">Searching available vehicles...</span>}
    {result && !loading && !error && <div className="nearest-hospital-result"><strong>{result.registration_number}</strong><div className="hospital-detail-grid"><div><small>VEHICLE TYPE</small><strong>{result.vehicle_type}</strong></div><div><small>STATUS</small><strong>{result.status}</strong></div><div><small>CAPACITY</small><strong>{result.capacity}</strong></div><div><small>ASSIGNED MISSION</small><strong>{result.assigned_mission_id || 'Unassigned'}</strong></div><div><small>LOCATION</small><strong>{result.latitude}, {result.longitude}</strong></div></div></div>}
  </section>
}

function ObjectDetectionPanel({ assetId, latitude, longitude, location, onLatitudeChange, onLongitudeChange, onLocationChange, onDetect, loading, error, modelUnavailable }) {
  return (
    <section className="panel object-detection-panel" aria-labelledby="object-detection-title">
      <div className="panel-header"><div><span className="eyebrow">YOLO OBJECT DETECTION</span><h2 id="object-detection-title">Detect objects in uploaded image</h2></div></div>
      {modelUnavailable && <p className="detection-model-warning" role="alert">The object-detection model is unavailable. Check the backend YOLO model configuration and try again. Image classification is a separate workflow and is not a substitute for object detection.</p>}
      {assetId && <p className="recommendation-copy">Using the uploaded image asset <strong>{assetId}</strong>.</p>}
      <form className="object-detection-controls" onSubmit={(event) => { event.preventDefault(); onDetect() }}>
        <label htmlFor="detection-incident-latitude">Incident latitude (optional)<input id="detection-incident-latitude" type="number" step="any" min="-90" max="90" value={latitude} onChange={(event) => onLatitudeChange(event.target.value)} placeholder="-90 to 90" /></label>
        <label htmlFor="detection-incident-longitude">Incident longitude (optional)<input id="detection-incident-longitude" type="number" step="any" min="-180" max="180" value={longitude} onChange={(event) => onLongitudeChange(event.target.value)} placeholder="-180 to 180" /></label>
        <label className="detection-location-label" htmlFor="detection-location">Location label (optional)<input id="detection-location" type="text" maxLength="160" value={location} onChange={(event) => onLocationChange(event.target.value)} placeholder="Operator-provided location description" /></label>
        <button className="inventory-allocation-button" type="submit" disabled={!assetId || loading}>{loading ? 'Running object detection...' : 'Run object detection'}</button>
      </form>
      {error && <span className="inventory-feedback inventory-feedback-error" role="alert">{error}</span>}
    </section>
  )
}

function DetectionIncidentDetails({ incident, coordinatesSupplied, onPrepareMission, disasterId, onDisasterIdChange, confirmedDisasterType, onConfirmedDisasterTypeChange, severity, onSeverityChange, existingMissionId }) {
  const display = (value) => value === undefined || value === null
    ? 'Not returned'
    : Array.isArray(value) ? value.length ? value.join(', ') : 'None returned' : String(value)
  const formatCoordinate = (value) => Number.isFinite(value) ? value.toFixed(2) : display(value)
  const hasValidOperatorCoordinates = coordinatesSupplied
    && hasValidIncidentCoordinates(incident.coordinates?.lat, incident.coordinates?.lng)
  const unclassified = incident.disaster === 'Unclassified objects detected'
  const coordinateLabel = coordinatesSupplied === true
    ? 'OPERATOR-SUPPLIED INCIDENT COORDINATES'
    : coordinatesSupplied === false
      ? 'BACKEND-RETURNED COORDINATES (NOT OPERATOR-SUPPLIED)'
      : 'STORED RESPONSE COORDINATES (SOURCE NOT RECORDED)'

  return (
    <div className="detection-incident-details">
      <div className="detection-result-grid">
        <div><small>INCIDENT ID</small><strong>{display(incident.incident_id)}</strong></div>
        <div className={unclassified ? 'detection-unclassified-result' : ''}><small>{unclassified ? 'INFORMATION ONLY · NOT A CONFIRMED DISASTER' : 'DISASTER'}</small><strong>{display(incident.disaster)}</strong></div>
        <div><small>MODEL CONFIDENCE</small><strong>{Number.isFinite(incident.confidence) ? `${(incident.confidence * 100).toFixed(2)}%` : 'Not returned'}</strong></div>
        <div><small>SEVERITY</small><strong>Not provided by detector</strong></div>
        <div><small>AFFECTED AREA (SQ KM)</small><strong>{display(incident.affected_area_sqkm)}</strong></div>
        <div><small>DAMAGED BUILDINGS</small><strong>{display(incident.damaged_buildings)}</strong></div>
        <div><small>DAMAGED ROADS</small><strong>{display(incident.damaged_roads)}</strong></div>
        <div><small>DAMAGED BRIDGES</small><strong>{display(incident.damaged_bridges)}</strong></div>
        <div><small>LOCATION LABEL</small><strong>{display(incident.location)}</strong></div>
        <div className="detection-coordinate-summary">
          <small>{coordinateLabel}</small>
          <strong>{formatCoordinate(incident.coordinates?.lat)}, {formatCoordinate(incident.coordinates?.lng)}</strong>
          {coordinatesSupplied === false && <span>Coordinates were omitted in the request. The backend currently returns a default coordinate in this case; it is not a verified incident location.</span>}
          {coordinatesSupplied && !hasValidOperatorCoordinates && <span>The supplied (0, 0) placeholder is not treated as a verified location and cannot be used for mission handoff.</span>}
          {coordinatesSupplied === null && <span>The history record does not indicate whether coordinates were operator-supplied. Coordinates are not extracted from image pixels.</span>}
        </div>
        <div><small>TIMESTAMP</small><strong>{display(incident.timestamp)}</strong></div>
      </div>
      <p className="detection-advisory-note" role="note">Generic object detections do not confirm disaster presence, damage extent, or severity.</p>
      <div className="detected-object-list">
        <h3>Detected objects</h3>
        {Array.isArray(incident.detected_objects) && incident.detected_objects.length > 0
          ? incident.detected_objects.map((object, index) => {
            const className = object.class ?? object.class_name
            return <article className="detected-object-row" key={`${className || 'object'}-${index}`}>
              <strong>{display(className)}</strong>
              <span>Model confidence (not accuracy): {Number.isFinite(object.confidence) ? `${(object.confidence * 100).toFixed(2)}%` : 'Not returned'}</span>
              <span>Bounding box: {object.bbox
                ? `x1 ${formatCoordinate(object.bbox.x1)}, y1 ${formatCoordinate(object.bbox.y1)}, x2 ${formatCoordinate(object.bbox.x2)}, y2 ${formatCoordinate(object.bbox.y2)}`
                : 'Not returned'}</span>
              <span>Track ID: {display(object.track_id)}</span>
            </article>
          })
          : <p className="muted">No detected objects were returned.</p>}
      </div>
      {onPrepareMission && existingMissionId && <span className="inventory-feedback inventory-feedback-success" role="status">This detection is already linked to mission {existingMissionId}.</span>}
      {onPrepareMission && !existingMissionId && <div className="detection-mission-handoff">
        <label htmlFor="detection-verified-disaster-id">Verified disaster ID (required for mission handoff)
          <input id="detection-verified-disaster-id" value={disasterId} maxLength={160} onChange={(event) => onDisasterIdChange(event.target.value)} placeholder="Enter an existing, verified disaster ID" />
        </label>
        <label htmlFor="detection-confirmed-type">Operator-confirmed disaster type
          <input id="detection-confirmed-type" value={confirmedDisasterType} maxLength={160} onChange={(event) => onConfirmedDisasterTypeChange(event.target.value)} placeholder="Verify or correct the model's label" />
          <small className="muted">The detector's label is a model prediction, not a confirmed incident.</small>
        </label>
        <label htmlFor="detection-assessed-severity">Operator-assessed severity (1–5)
          <select id="detection-assessed-severity" value={severity} onChange={(event) => onSeverityChange(event.target.value)}>
            <option value="">Select after review</option>
            {[1, 2, 3, 4, 5].map((value) => <option value={value} key={value}>{value}</option>)}
          </select>
        </label>
        {!hasValidOperatorCoordinates && <span className="muted">Enter valid, operator-supplied latitude and longitude (not the placeholder 0, 0) before preparing a mission handoff.</span>}
        <button className="inventory-allocation-button" type="button" onClick={onPrepareMission} disabled={!hasValidOperatorCoordinates || !disasterId.trim() || !confirmedDisasterType.trim() || !severity}>
          Review and prepare mission
        </button>
      </div>}
    </div>
  )
}

function DetectionHistoryPanel({ incidents, missionLinks, missionLinksLoading, missionLinksError, loading, error, onRefresh }) {
  return (
    <section className="panel detection-history-panel" aria-labelledby="detection-history-title">
      <div className="panel-header"><div><span className="eyebrow">PERSISTED DETECTIONS</span><h2 id="detection-history-title">Detection History</h2></div><button className="inventory-allocation-button" type="button" onClick={onRefresh} disabled={loading}>{loading ? 'Refreshing...' : 'Refresh history'}</button></div>
      <p className="recommendation-copy">Newest first · up to 100 records. The API does not provide filters or pagination.</p>
      {loading && <span className="muted" role="status">Loading detection history...</span>}
      {error && <span className="inventory-feedback inventory-feedback-error" role="alert">{error}</span>}
      {!loading && !error && incidents.length === 0 && <span className="muted">No persisted detections found.</span>}
      {!loading && !error && incidents.length > 0 && <div className="detection-history-list">{incidents.map((incident) => {
        const missionLink = missionLinks.find((link) => link.detection?.detection_id === incident.incident_id)
        return <details className="detection-history-entry" key={incident.incident_id}>
          <summary><strong>{incident.incident_id}</strong><span>{incident.disaster}</span><span>{missionLinksError ? 'Mission link status unavailable' : missionLinksLoading ? 'Checking mission link...' : missionLink ? `Mission ${missionLink.mission_id}` : 'No mission linked'}</span><span>{incident.timestamp}</span></summary>
          <DetectionIncidentDetails incident={incident} coordinatesSupplied={null} />
        </details>
      })}</div>}
    </section>
  )
}

function DetectionHeatmapPanel({ features, loading, error, onRefresh }) {
  const mappedFeatures = features.filter((feature) => {
    const coordinates = feature?.geometry?.coordinates
    return feature?.geometry?.type === 'Point'
      && Array.isArray(coordinates)
      && coordinates.length >= 2
      && Number.isFinite(coordinates[0])
      && coordinates[0] >= -180
      && coordinates[0] <= 180
      && Number.isFinite(coordinates[1])
      && coordinates[1] >= -90
      && coordinates[1] <= 90
      && hasValidIncidentCoordinates(coordinates[1], coordinates[0])
  })

  return (
    <section className="panel detection-heatmap-panel" aria-labelledby="detection-heatmap-title">
      <div className="panel-header"><div><span className="eyebrow">DETECTION GEOJSON</span><h2 id="detection-heatmap-title">Detection Location Map</h2></div><button className="inventory-allocation-button" type="button" onClick={onRefresh} disabled={loading}>{loading ? 'Loading...' : 'Refresh map'}</button></div>
      <p className="recommendation-copy">The backend returns individual detection points, not a density heatmap. Marker values are model confidence, not risk or accuracy; only returned valid, non-placeholder coordinates are shown.</p>
      {error && <span className="inventory-feedback inventory-feedback-error" role="alert">{error}</span>}
      {loading && <span className="muted" role="status">Loading detection locations...</span>}
      {!loading && !error && mappedFeatures.length === 0 && <span className="muted">No detection locations with valid, non-placeholder coordinates are available to map. Coordinates are not inferred from image content, your location, or a location label.</span>}
      {!loading && !error && mappedFeatures.length > 0 && <div className="detection-heatmap-map">
        <MapContainer center={[mappedFeatures[0].geometry.coordinates[1], mappedFeatures[0].geometry.coordinates[0]]} zoom={8} style={{ height: '340px', width: '100%' }} scrollWheelZoom={false}>
          <TileLayer attribution='&copy; OpenStreetMap contributors' url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png" />
          {mappedFeatures.map((feature, index) => {
            const [longitude, latitude] = feature.geometry.coordinates
            const properties = feature.properties || {}
            const confidence = Number(properties.confidence ?? properties.risk)
            const color = Number.isFinite(confidence) && confidence >= 0.7 ? '#b94a4a' : Number.isFinite(confidence) && confidence >= 0.4 ? '#926311' : '#167f7b'
            return <CircleMarker key={`${properties.incident_id || 'detection'}-${index}`} center={[latitude, longitude]} radius={7} pathOptions={{ color, fillColor: color, fillOpacity: 0.75 }}>
              <Popup><strong>{properties.incident_id || 'Detection'}</strong><div>{properties.disaster || 'Disaster not returned'}</div><div>Model confidence (not accuracy): {properties.confidence ?? properties.risk ?? 'Not returned'}</div><div>{properties.timestamp || 'Timestamp not returned'}</div></Popup>
            </CircleMarker>
          })}
        </MapContainer>
      </div>}
    </section>
  )
}

function ResourceAllocationDashboard({ missions, selectedMissionId, onMissionChange, allocations, loading, error, onRefresh, onRelease, onCancel, releasingId, cancellingId, releaseError, cancellationError }) {
  return (
    <section className="panel resource-allocation-dashboard" aria-labelledby="resource-allocation-dashboard-title">
      <div className="panel-header"><div><span className="eyebrow">RESOURCE AUDIT</span><h2 id="resource-allocation-dashboard-title">Resource Allocation Dashboard</h2></div><button className="inventory-allocation-button" type="button" onClick={onRefresh} disabled={!selectedMissionId || loading}>{loading ? 'Refreshing...' : 'Refresh history'}</button></div>
      <div className="allocation-dashboard-controls"><label htmlFor="allocation-dashboard-mission">Mission<select id="allocation-dashboard-mission" value={selectedMissionId} onChange={(event) => onMissionChange(event.target.value)}><option value="">Select a mission</option>{missions.map((mission) => <option value={mission.mission_id} key={mission.mission_id}>{mission.mission_id} · {mission.disaster_id}</option>)}</select></label></div>
      {releaseError && <span className="inventory-feedback inventory-feedback-error">{releaseError}</span>}
      {cancellationError && <span className="inventory-feedback inventory-feedback-error">{cancellationError}</span>}
      {loading && <span className="muted">Loading allocation history...</span>}
      {error && <span className="inventory-feedback inventory-feedback-error">{error}</span>}
      {!selectedMissionId && <span className="muted">Select a mission to view its resource allocations.</span>}
      {selectedMissionId && !loading && !error && allocations.length === 0 && <span className="muted">No resource allocations for this mission.</span>}
      {selectedMissionId && !loading && !error && allocations.length > 0 && <div className="allocation-dashboard-list">{allocations.map((allocation) => <article className="allocation-dashboard-row" key={allocation.allocation_id}><div className="allocation-dashboard-fields"><div><small>ALLOCATION ID</small><strong>{allocation.allocation_id}</strong></div><div><small>RESOURCE ID</small><strong>{allocation.resource_id}</strong></div><div><small>QUANTITY</small><strong>{allocation.quantity}</strong></div><div><small>DISASTER ID</small><strong>{allocation.disaster_id}</strong></div><div><small>ALLOCATED TIME</small><strong>{allocation.allocated_at}</strong></div><div><small>STATUS</small><strong className={`allocation-status ${allocation.status.toLowerCase()}`}>{allocation.status}</strong></div></div>{allocation.status === 'ALLOCATED' && <div className="allocation-actions"><button className="allocation-release-button" type="button" onClick={() => onRelease(allocation.allocation_id)} disabled={releasingId === allocation.allocation_id || cancellingId === allocation.allocation_id}>{releasingId === allocation.allocation_id ? 'Releasing...' : 'Release'}</button><button className="allocation-cancel-button" type="button" onClick={() => onCancel(allocation.allocation_id)} disabled={releasingId === allocation.allocation_id || cancellingId === allocation.allocation_id}>{cancellingId === allocation.allocation_id ? 'Cancelling...' : 'Cancel'}</button></div>}</article>)}</div>}
    </section>
  )
}

function ResourceAllocationWorkspace({ resources, missions, selectedResourceId, allocationQuantity, onResourceChange, onQuantityChange, onAllocateInventory, onAllocateMission, inventoryAllocationDisabled, missionAllocationDisabled, inventoryLoading, missionLoading, inventoryError, missionError, inventoryResult, missionResult, selectedMissionId, onMissionChange, children }) {
  const selectedMission = missions.find((mission) => mission.mission_id === selectedMissionId)
  return <div className="resource-workspace">
    <section className="resource-control-strip"><div className="workflow-step"><span>01</span><div><strong>RECOMMEND</strong><small>Review available supplies</small></div></div><div className="workflow-step"><span>02</span><div><strong>ALLOCATE</strong><small>Commit to this mission</small></div></div><div className="workflow-step"><span>03</span><div><strong>RELEASE / CANCEL</strong><small>Manage mission resources</small></div></div></section>
    <section className="resource-selection-grid"><div><span className="eyebrow">MISSION CONTEXT</span><label htmlFor="workspace-allocation-mission">Mission<select id="workspace-allocation-mission" value={selectedMissionId} onChange={(event) => onMissionChange(event.target.value)}><option value="">Select a mission</option>{missions.map((mission) => <option value={mission.mission_id} key={mission.mission_id}>{mission.mission_id} · {mission.disaster_id}</option>)}</select></label>{selectedMission ? <div className="selected-mission-strip"><strong>{selectedMission.disaster_id}</strong><span>{selectedMission.team_id} · {selectedMission.status} · {selectedMission.priority}</span></div> : <span className="muted">Select a mission to connect resource actions to an operation.</span>}</div><div><span className="eyebrow">AVAILABLE INVENTORY</span><div className="inventory-allocation-controls workspace-inventory-controls"><label htmlFor="workspace-allocation-resource">Resource<select id="workspace-allocation-resource" value={selectedResourceId} onChange={(event) => onResourceChange(event.target.value)}><option value="">Select a resource</option>{resources.map((resource) => <option value={resource.resource_id} key={resource.resource_id}>{resource.name} ({resource.available_quantity} available)</option>)}</select></label><label htmlFor="workspace-allocation-quantity">Quantity<input id="workspace-allocation-quantity" type="number" min="1" value={allocationQuantity} onChange={(event) => onQuantityChange(event.target.value)} /></label><button className="inventory-allocation-button" type="button" onClick={onAllocateInventory} disabled={inventoryAllocationDisabled || inventoryLoading}>{inventoryLoading ? 'Allocating...' : 'Allocate inventory'}</button><button className="inventory-allocation-button" type="button" onClick={onAllocateMission} disabled={missionAllocationDisabled || missionLoading}>{missionLoading ? 'Assigning...' : 'Allocate to mission'}</button></div>{inventoryError && <span className="inventory-feedback inventory-feedback-error">{inventoryError}</span>}{missionError && <span className="inventory-feedback inventory-feedback-error">{missionError}</span>}{inventoryResult && <span className="inventory-feedback inventory-feedback-success">{inventoryResult.quantity} units allocated from inventory.</span>}{missionResult && <span className="inventory-feedback inventory-feedback-success">Resource linked to {missionResult.mission_id}.</span>}</div></section>
    {children}
  </div>
}

const vehicleStatuses = ['AVAILABLE', 'ASSIGNED', 'IN_TRANSIT', 'MAINTENANCE', 'UNAVAILABLE']

function VehicleFreshnessIndicator({ freshness }) {
  const label = freshness === 'live' ? 'Live' : freshness === 'stale' ? 'Stale' : 'Offline'
  return <span className={`vehicle-freshness vehicle-freshness-${freshness}`} aria-label={`GPS freshness: ${label}`}><i />{label}</span>
}

function vehicleProfileLabel(vehicle) {
  if (vehicle.data_source === 'DEMO_SEED') return 'DEMO PROFILE · not for response'
  if (vehicle.device_provisioned) return 'Operator profile · GPS device provisioned'
  return 'Operator profile · unprovisioned'
}

function vehicleResponseEligibilityLabel(vehicle) {
  return vehicle.eligible_for_response === true
    ? 'Eligible for response'
    : 'Not eligible for response'
}

function VehicleCompactList({ vehicles, loading, error, now }) {
  return <div className="compact-list">
    {loading && vehicles.length === 0 && <span className="muted">Loading emergency vehicles...</span>}
    {error && <span className="inventory-feedback inventory-feedback-error" role="status">{vehicles.length > 0 ? 'Vehicle refresh failed; showing the last successful data.' : error}</span>}
    {vehicles.map((vehicle) => {
      const gpsTracked = hasGpsTelemetry(vehicle)
      const freshness = getVehicleFreshness(vehicle, now)
      return <article className="compact-row vehicle-dashboard-row" key={vehicle.vehicle_id}>
        <div className={`facility-icon ${freshness === 'live' ? 'green' : 'amber'}`}><Icon>▣</Icon></div>
        <div className="compact-main">
          <strong>{vehicle.name || vehicle.registration_number || vehicle.vehicle_id}</strong>
          <span>{vehicle.vehicle_type} · {vehicleProfileLabel(vehicle)} · {gpsTracked ? 'GPS telemetry' : 'seeded coordinates · not live'} · {formatVehicleLocation(vehicle)}</span>
          <span>Last location update: {gpsTracked ? formatVehicleLocationTime(vehicle.location_received_at) : 'No GPS telemetry'} · GPS accuracy: {formatVehicleAccuracy(vehicle.location_accuracy_m)}</span>
          <span>GPS sharing: {vehicle.gps_sharing_state || 'Unknown'} · {describeVehicleGpsSharing(vehicle, now)}</span>
          <span>{vehicleResponseEligibilityLabel(vehicle)} · {vehicle.data_source === 'DEMO_SEED' ? `Demo status: ${vehicle.status}` : `Operator-entered status: ${vehicle.status}`}</span>
        </div>
        <div className="vehicle-dashboard-badges">
          <VehicleFreshnessIndicator freshness={freshness} />
          <span className={`availability ${vehicle.eligible_for_response && vehicle.status === 'AVAILABLE' ? 'available' : 'standby'}`}><i />{vehicle.data_source === 'DEMO_SEED' ? `Demo: ${vehicle.status}` : vehicle.eligible_for_response ? vehicle.status : `Unprovisioned: ${vehicle.status}`}</span>
        </div>
      </article>
    })}
    {!loading && !error && vehicles.length === 0 && <span className="muted">No vehicle records are available.</span>}
  </div>
}

function EmergencyVehicleTracking({ vehicles, loading, error, now, selectedVehicleId, onVehicleChange, status, onStatusChange, onRefresh, onUpdateStatus, updateLoading, success, updateError }) {
  const selectedVehicle = vehicles.find((vehicle) => vehicle.vehicle_id === selectedVehicleId)

  return (
    <section className="panel vehicle-tracking-panel" aria-labelledby="vehicle-tracking-title">
      <div className="panel-header"><div><span className="eyebrow">FLEET OPERATIONS</span><h2 id="vehicle-tracking-title">Emergency Vehicle Tracking</h2></div><button className="inventory-allocation-button" type="button" onClick={onRefresh} disabled={loading}>{loading ? 'Loading...' : 'Refresh vehicles'}</button></div>
      {loading && vehicles.length === 0 && <span className="muted">Loading emergency vehicles...</span>}
      {error && <span className="inventory-feedback inventory-feedback-error" role="status">{vehicles.length > 0 ? 'Vehicle refresh failed; showing the last successful data.' : error}</span>}
      {vehicles.length > 0 && <>
        <div className="vehicle-tracking-list">{vehicles.map((vehicle) => {
          const gpsTracked = hasGpsTelemetry(vehicle)
          const freshness = getVehicleFreshness(vehicle, now)
          return <article className={`vehicle-tracking-card ${vehicle.vehicle_id === selectedVehicleId ? 'selected' : ''}`} key={vehicle.vehicle_id}>
            <button type="button" className="vehicle-select-button" onClick={() => onVehicleChange(vehicle.vehicle_id)}>
              <div><strong>{vehicle.name || vehicle.registration_number || vehicle.vehicle_id}</strong><span>{vehicle.vehicle_id} · {vehicle.vehicle_type}</span></div>
              <span className={`availability ${vehicle.eligible_for_response && vehicle.status === 'AVAILABLE' ? 'available' : 'standby'}`}><i />{vehicle.data_source === 'DEMO_SEED' ? `Demo: ${vehicle.status}` : vehicle.status}</span>
            </button>
            <div className="vehicle-card-badges">
              <VehicleFreshnessIndicator freshness={freshness} />
              <span className={`vehicle-record-source ${gpsTracked ? 'gps-tracked' : 'demo-seed'}`}>{vehicleProfileLabel(vehicle)}{gpsTracked ? ' · GPS location' : ' · not live'}</span>
              <span className={`vehicle-record-source ${vehicle.eligible_for_response ? 'gps-tracked' : 'demo-seed'}`}>{vehicleResponseEligibilityLabel(vehicle)}</span>
            </div>
            <div className="vehicle-tracking-details">
              <span>LOCATION <b>{formatVehicleLocation(vehicle)}</b><small>{gpsTracked ? 'Latest device GPS telemetry' : 'Seeded profile coordinates · not live'}</small></span>
              <span>LAST LOCATION UPDATE <b>{gpsTracked ? formatVehicleLocationTime(vehicle.location_received_at) : 'No GPS telemetry'}</b></span>
              <span>GPS ACCURACY <b>{formatVehicleAccuracy(vehicle.location_accuracy_m)}</b></span>
              <span>GPS SHARING STATE <b>{vehicle.gps_sharing_state || 'Unknown'}</b><small>{describeVehicleGpsSharing(vehicle, now)}</small></span>
              <span>MISSION <b>{vehicle.current_mission_id || vehicle.assigned_mission_id || 'Unassigned'}</b></span>
              <span>RESPONSE ELIGIBILITY <b>{vehicleResponseEligibilityLabel(vehicle)}</b></span>
            </div>
          </article>
        })}</div>
        <div className="vehicle-update-form">
          <label htmlFor="vehicle-status">{selectedVehicle?.data_source === 'DEMO_SEED' ? 'Demo status (not verified)' : 'Operator-entered status'}<select id="vehicle-status" value={status} onChange={(event) => onStatusChange(event.target.value)} disabled={!selectedVehicleId}>{vehicleStatuses.map((option) => <option value={option} key={option}>{option}</option>)}</select></label>
          <button className="inventory-allocation-button" type="button" onClick={onUpdateStatus} disabled={!selectedVehicleId || updateLoading}>{updateLoading ? 'Updating...' : 'Update status'}</button>
        </div>
        <p className="muted">Seeded vehicle profiles and statuses are development data, not verified operational resources. GPS freshness is separate from vehicle status; telemetry does not change mission assignment.</p>
      </>}
      {!loading && !error && vehicles.length === 0 && <span className="muted">No vehicle records are available.</span>}
      {success && <span className="inventory-feedback inventory-feedback-success">{success}</span>}
      {updateError && <span className="inventory-feedback inventory-feedback-error">{updateError}</span>}
      {!selectedVehicleId && !loading && vehicles.length > 0 && <span className="muted">Select a vehicle to update its operational status.</span>}
    </section>
  )
}

const missionPriorities = ['LOW', 'MEDIUM', 'HIGH', 'CRITICAL']

function TeamDeploymentPanel({ teams, missions, hospitals, vehicles, selectedTeamId, onTeamChange, form, onFormChange, onDeploy, loading, error, success, result, detectionJson, detectionPreview, detectionError, detectionConfirmed, onDetectionJsonChange, onValidateDetection, onClearDetection, onDetectionConfirmationChange, aiHandoffNotice, aiHandoffConfirmed, onAiHandoffConfirmationChange }) {
  const selectedTeam = teams.find((team) => team.team_id === selectedTeamId)

  return (
    <section className="panel team-deployment-panel" aria-labelledby="team-deployment-title">
      <div className="panel-header"><div><span className="eyebrow">MISSION ASSIGNMENT</span><h2 id="team-deployment-title">Team Deployment</h2></div><span className="recommendation-status">{selectedTeam ? `${selectedTeam.team_id} selected` : 'Select a team'}</span></div>
      <section className="detection-handoff" aria-labelledby="detection-handoff-title">
        <span className="eyebrow">DETECTION REVIEW</span>
        <h3 id="detection-handoff-title">Review a detection before mission creation</h3>
        <p className="muted">The analysis workspace can prepare this handoff from a persisted detection. Review the adapter details below; no mission is created until you explicitly confirm.</p>
        <label htmlFor="detection-adapter-json">Detection handoff details<textarea id="detection-adapter-json" rows="5" value={detectionJson} onChange={(event) => onDetectionJsonChange(event.target.value)} placeholder="Prepare this from a detection result or enter a validated upstream adapter." /></label>
        <div className="detection-handoff-actions">
          <button className="inventory-allocation-button" type="button" onClick={onValidateDetection} disabled={!detectionJson.trim() || loading}>Validate and prefill</button>
          {detectionPreview && <button className="text-button" type="button" onClick={onClearDetection} disabled={loading}>Clear detection</button>}
        </div>
        {detectionError && <span className="inventory-feedback inventory-feedback-error" role="alert">{detectionError}</span>}
        {detectionPreview && <div className="deployment-result detection-preview" role="status">
          <strong>Validated detection · review before creating a mission</strong>
          <div className="deployment-result-grid">
            <div><small>DETECTION ID</small><strong>{detectionPreview.detection_id}</strong></div>
            <div><small>DISASTER ID</small><strong>{detectionPreview.disaster_id}</strong></div>
            <div><small>OPERATOR-CONFIRMED TYPE</small><strong>{detectionPreview.disaster_type}</strong></div>
            <div><small>DETECTED LOCATION</small><strong>{detectionPreview.latitude}, {detectionPreview.longitude}</strong></div>
            {detectionPreview.severity !== undefined && <div><small>OPERATOR-ASSESSED SEVERITY</small><strong>{detectionPreview.severity}/5</strong></div>}
            {detectionPreview.confidence !== undefined && <div><small>CONFIDENCE</small><strong>{detectionPreview.confidence}</strong></div>}
            {detectionPreview.affected_population !== undefined && <div><small>AFFECTED POPULATION</small><strong>{detectionPreview.affected_population}</strong></div>}
          </div>
          <strong>Model evidence</strong>
          {detectionPreview.evidence?.length
            ? <ul className="historical-limitations-list">{detectionPreview.evidence.map((item, index) => <li key={`${item.class_name}-${index}`}>{item.class_name} · model confidence (not accuracy) {Number(item.confidence).toFixed(4)}{item.track_id !== undefined && item.track_id !== null ? ` · track ${item.track_id}` : ''}</li>)}</ul>
            : <span className="muted">No object evidence was returned.</span>}
          <p className="detection-advisory-note" role="note">Confidence and object evidence are model output. Severity is supplied by the operator. Neither confirms a real-world disaster by itself.</p>
          <label className="detection-confirmation"><input type="checkbox" checked={detectionConfirmed} onChange={(event) => onDetectionConfirmationChange(event.target.checked)} disabled={loading} /> I reviewed the detection, evidence, coordinates, and operator-assessed severity, and authorize creating one assigned mission.</label>
        </div>}
      </section>
      {aiHandoffNotice && <div className="ai-handoff-notice" role="status">
        <strong>AI recommendation ready for operator review.</strong>
        <span>{aiHandoffNotice}</span>
        <label><input type="checkbox" checked={aiHandoffConfirmed} onChange={(event) => onAiHandoffConfirmationChange(event.target.checked)} disabled={loading} /> I confirmed the real incident details and destination coordinates above, and selected the appropriate available rescue team.</label>
      </div>}
      <form className="team-deployment-form" onSubmit={(event) => { event.preventDefault(); onDeploy() }}>
        <label htmlFor="deployment-team">Rescue team<select id="deployment-team" value={selectedTeamId} onChange={(event) => onTeamChange(event.target.value)}><option value="">Select an available team</option>{teams.map((team) => <option value={team.team_id} key={team.team_id}>{team.team_id} · {team.name} · {team.team_type} · {team.availability}{team.current_mission_id ? ` · ${team.current_mission_id}` : ''}</option>)}</select></label>
        <label htmlFor="deployment-disaster-id">Disaster ID<input id="deployment-disaster-id" value={form.disasterId} onChange={(event) => onFormChange('disasterId', event.target.value)} placeholder="Enter a real disaster ID" readOnly={Boolean(detectionPreview)} required /></label>
        <label htmlFor="deployment-latitude">Destination latitude<input id="deployment-latitude" type="number" step="any" min="-90" max="90" value={form.destinationLatitude} onChange={(event) => onFormChange('destinationLatitude', event.target.value)} readOnly={Boolean(detectionPreview)} required /></label>
        <label htmlFor="deployment-longitude">Destination longitude<input id="deployment-longitude" type="number" step="any" min="-180" max="180" value={form.destinationLongitude} onChange={(event) => onFormChange('destinationLongitude', event.target.value)} readOnly={Boolean(detectionPreview)} required /></label>
        <label htmlFor="deployment-priority">Priority<select id="deployment-priority" value={form.priority} onChange={(event) => onFormChange('priority', event.target.value)}>{missionPriorities.map((priority) => <option value={priority} key={priority}>{priority}</option>)}</select></label>
        <label htmlFor="deployment-hospital">Hospital association (optional)<select id="deployment-hospital" value={form.hospitalId} onChange={(event) => onFormChange('hospitalId', event.target.value)}><option value="">None</option>{hospitals.map((hospital) => {
          const selectable = isHospitalSelectable(hospital)
          return <option value={hospital.hospital_id} key={hospital.hospital_id} disabled={!selectable}>{hospital.hospital_id} · {hospital.name} · {selectable ? `${hospital.available_beds} beds / ${hospital.available_icu} ICU available` : 'Unavailable or at capacity'}</option>
        })}</select><small className="muted">Only eligible demo records can be selected. This association does not reserve beds.</small></label>
        <label htmlFor="deployment-vehicle">Vehicle (optional)<select id="deployment-vehicle" value={form.vehicleId} onChange={(event) => onFormChange('vehicleId', event.target.value)}><option value="">None</option>{vehicles.map((vehicle) => {
          const eligible = vehicle.status === 'AVAILABLE' && !vehicle.assigned_mission_id && !vehicle.current_mission_id
          return <option value={vehicle.vehicle_id} key={vehicle.vehicle_id} disabled={!eligible}>{vehicle.vehicle_id} · {vehicle.name || vehicle.registration_number || vehicle.vehicle_id} · {eligible ? 'Available' : vehicle.status}</option>
        })}</select></label>
        <button className="inventory-allocation-button" type="submit" disabled={loading || !selectedTeamId || (Boolean(detectionPreview) && !detectionConfirmed)}>{loading ? 'Creating mission...' : detectionPreview ? 'Confirm and create mission' : 'Deploy team'}</button>
      </form>
      {error && <span className="inventory-feedback inventory-feedback-error">{error}</span>}
      {success && <span className="inventory-feedback inventory-feedback-success">{success}</span>}
      {!selectedTeamId && <span className="muted">Choose an available team before creating a mission.</span>}
      {result && <div className="deployment-result"><div className="route-result-badge">MISSION CREATED</div><div className="deployment-result-grid"><div><small>MISSION ID</small><strong>{result.mission_id}</strong></div><div><small>ASSIGNED TEAM</small><strong>{result.team_id}</strong></div><div><small>DESTINATION</small><strong>{result.destination_latitude}, {result.destination_longitude}</strong></div><div><small>PRIORITY</small><strong>{result.priority}</strong></div><div><small>STATUS</small><strong>{result.status}</strong></div></div></div>}
      {missions.length > 0 && <span className="muted deployment-mission-count">{missions.length} missions currently loaded.</span>}
    </section>
  )
}

function MissionOperationsDetails({ mission, selectedTeam, hospitals, vehicles, detectionLink, detectionLinksLoading, detectionLinksError, routeResult, allocations, missionAllocationsLoading, missionAllocationsError, onStatusChange, missionUpdatingId, statusFeedback, onRelease, onCancel, releasingId, cancellingId }) {
  if (!mission) return null
  const actions = missionStatusActions[mission.status] || []
  const hospital = hospitals.find((item) => item.hospital_id === mission.hospital_id)
  const vehicle = vehicles.find((item) => item.vehicle_id === mission.vehicle_id)
  const sourceDetection = detectionLink?.detection
  return <section className="mission-operations-details">
    <div className="mission-result-banner"><div><span className="route-result-badge">MISSION OPERATIONS</span><h3>Mission {mission.mission_id} · {mission.status}</h3></div><span className={`badge ${(mission.priority || 'MEDIUM').toLowerCase()}`}>{mission.priority}</span></div>
    <div className="mission-summary-grid">
      <div><small>MISSION ID</small><strong>{mission.mission_id}</strong></div><div><small>DISASTER ID</small><strong>{mission.disaster_id}</strong></div><div><small>ASSIGNED TEAM</small><strong>{selectedTeam?.name || mission.team_id}</strong><span>{selectedTeam ? `${mission.team_id} · ${selectedTeam.team_type}` : 'Assigned rescue team'}</span></div><div><small>DESTINATION</small><strong>{mission.destination_latitude}, {mission.destination_longitude}</strong></div><div><small>PRIORITY</small><strong>{mission.priority}</strong></div><div><small>STATUS</small><strong className="status-live">{mission.status}</strong></div><div><small>HOSPITAL</small><strong>{hospital?.name || mission.hospital_id || 'Not linked'}</strong></div><div><small>VEHICLE</small><strong>{vehicle?.name || vehicle?.registration_number || mission.vehicle_id || 'Not linked'}</strong></div><div><small>CREATED</small><strong>{mission.created_at || 'Just now'}</strong></div><div><small>SOURCE DETECTION</small><strong>{sourceDetection?.detection_id || 'Not linked'}</strong></div>
    </div>
    <div className="mission-related-grid">
      <section className="related-section"><PanelHeader eyebrow="SOURCE DETECTION" title="Confirmed detection details" />{detectionLinksLoading && <span className="muted">Loading persisted detection links...</span>}{detectionLinksError && <span className="inventory-feedback inventory-feedback-error" role="alert">{detectionLinksError}</span>}{!detectionLinksLoading && !detectionLinksError && sourceDetection && <><div className="related-metrics"><span><small>CONFIRMED TYPE</small><b>{sourceDetection.disaster_type}</b></span><span><small>OPERATOR-ASSESSED SEVERITY</small><b>{sourceDetection.severity === null || sourceDetection.severity === undefined ? 'Not supplied' : `${sourceDetection.severity}/5`}</b></span><span><small>MODEL CONFIDENCE (NOT ACCURACY)</small><b>{Number.isFinite(sourceDetection.confidence) ? `${(sourceDetection.confidence * 100).toFixed(2)}%` : 'Not supplied'}</b></span><span><small>DETECTION COORDINATES</small><b>{sourceDetection.latitude}, {sourceDetection.longitude}</b></span></div><strong>Model evidence</strong>{sourceDetection.evidence?.length ? <ul className="historical-limitations-list">{sourceDetection.evidence.map((item, index) => <li key={`${item.class ?? item.class_name}-${index}`}>{item.class ?? item.class_name} · model confidence (not accuracy) {Number(item.confidence).toFixed(4)}{item.track_id !== undefined && item.track_id !== null ? ` · track ${item.track_id}` : ''}</li>)}</ul> : <span className="muted">No object evidence was returned.</span>}<p className="detection-advisory-note">Detection evidence is model output, not proof of a real-world disaster.</p></>}{!detectionLinksLoading && !detectionLinksError && !sourceDetection && <span className="muted">No confirmed source detection is linked to this mission.</span>}</section>
      <section className="related-section"><PanelHeader eyebrow="MISSION STATUS" title="Status actions" />{statusFeedback && <span className={`inventory-feedback inventory-feedback-${statusFeedback.type}`} role={statusFeedback.type === 'error' ? 'alert' : 'status'}>{statusFeedback.message}</span>}{missionUpdatingId !== '' ? <span className="muted" role="status">Updating mission status...</span> : <div className="status-actions">{actions.map((action) => <button className="text-button" type="button" key={action.status} onClick={() => onStatusChange(mission.mission_id, action.status)}>{action.label} <span aria-hidden="true">↗</span></button>)}{actions.length === 0 && <span className="muted">No further status actions available.</span>}</div>}</section>
      <section className="related-section"><PanelHeader eyebrow="ROUTE LINK" title="Route information" />{routeResult ? <div className="related-metrics"><span><small>DISTANCE</small><b>{routeResult.data?.distance_km || routeResult.distance_km} km</b></span><span><small>DURATION</small><b>{routeResult.data?.estimated_duration_minutes || routeResult.estimated_duration_minutes} min</b></span><span><small>RISK</small><b>{routeResult.data?.route_risk_score || routeResult.route_risk_score}</b></span></div> : <span className="muted">No route result linked to this mission yet.</span>}</section>
      <section className="related-section mission-resource-history"><PanelHeader eyebrow="MISSION RESOURCES" title="Allocated resources" />{missionAllocationsLoading && <span className="muted">Loading mission allocations...</span>}{missionAllocationsError && <span className="inventory-feedback inventory-feedback-error">{missionAllocationsError}</span>}{!missionAllocationsLoading && !missionAllocationsError && allocations.length === 0 && <span className="muted">No resources allocated to this mission.</span>}{!missionAllocationsLoading && !missionAllocationsError && allocations.map((allocation) => <div className="related-allocation-row" key={allocation.allocation_id}><div><strong>{allocation.resource_id}</strong><span>{allocation.quantity} units · {allocation.status}</span></div>{allocation.status === 'ALLOCATED' && <div className="allocation-actions"><button className="allocation-release-button" type="button" onClick={() => onRelease(allocation.allocation_id)} disabled={releasingId === allocation.allocation_id || cancellingId === allocation.allocation_id}>Release</button><button className="allocation-cancel-button" type="button" onClick={() => onCancel(allocation.allocation_id)} disabled={releasingId === allocation.allocation_id || cancellingId === allocation.allocation_id}>Cancel</button></div>}</div>)}</section>
    </div>
  </section>
}

function RescueRoutePlanning({ originLatitude, originLongitude, destinationLatitude, destinationLongitude, onChange, onPlan, loading, error, result }) {
  return (
    <section className="panel route-planning-panel" aria-labelledby="route-planning-title">
      <div className="panel-header"><div><span className="eyebrow">ROUTE PLANNING</span><h2 id="route-planning-title">Rescue Route Planning</h2></div><span className="recommendation-status">{result ? 'Mock estimate received' : 'Ready to plan'}</span></div>
      <p className="recommendation-copy">Provide operator-verified coordinates. The default distance is a straight-line estimate and duration uses a fixed-speed approximation; this is not road routing, live navigation, or verified road conditions.</p>
      <form className="route-planning-controls" onSubmit={(event) => { event.preventDefault(); onPlan() }}>
        <label htmlFor="route-origin-latitude">Origin latitude<input id="route-origin-latitude" type="number" step="any" min="-90" max="90" value={originLatitude} required onChange={(event) => onChange('originLatitude', event.target.value)} /></label>
        <label htmlFor="route-origin-longitude">Origin longitude<input id="route-origin-longitude" type="number" step="any" min="-180" max="180" value={originLongitude} required onChange={(event) => onChange('originLongitude', event.target.value)} /></label>
        <label htmlFor="route-destination-latitude">Destination latitude<input id="route-destination-latitude" type="number" step="any" min="-90" max="90" value={destinationLatitude} required onChange={(event) => onChange('destinationLatitude', event.target.value)} /></label>
        <label htmlFor="route-destination-longitude">Destination longitude<input id="route-destination-longitude" type="number" step="any" min="-180" max="180" value={destinationLongitude} required onChange={(event) => onChange('destinationLongitude', event.target.value)} /></label>
        <button className="inventory-allocation-button" type="submit" disabled={loading}>{loading ? 'Planning...' : 'Plan route'}</button>
      </form>
      {error && <span className="inventory-feedback inventory-feedback-error">{error}</span>}
      {loading && <span className="muted">Requesting a route estimate...</span>}
      {result && !loading && !error && <div className="route-planning-result"><div className="route-result-badge">STRAIGHT-LINE DEMO ESTIMATE</div><div className="route-result-metrics"><div><small>DISTANCE</small><strong>{result.distance_km} km</strong></div><div><small>DURATION</small><strong>{result.estimated_duration_minutes} min</strong></div><div><small>RISK SCORE</small><strong>{result.route_risk_score}</strong></div><div><small>STATUS</small><strong>{result.route_status}</strong></div></div><p>{result.explanation}</p></div>}
    </section>
  )
}

function DisasterRiskAssessment({ form, onChange, onCalculate, loading, error, result }) {
  return <section className="panel risk-assessment-panel" aria-labelledby="risk-assessment-title">
    <div className="panel-header"><div><span className="eyebrow">OPERATOR-ENTERED INCIDENT DATA</span><h2 id="risk-assessment-title">Disaster Risk Priority</h2></div></div>
    <p className="recommendation-copy">Enter verified incident details. This backend calculation is advisory and does not create or update a mission.</p>
    <form className="recommendation-controls" onSubmit={(event) => { event.preventDefault(); onCalculate() }}>
      <label htmlFor="risk-disaster-id">Disaster ID<input id="risk-disaster-id" value={form.disasterId} required onChange={(event) => onChange('disasterId', event.target.value)} /></label>
      <label htmlFor="risk-disaster-type">Disaster type<input id="risk-disaster-type" value={form.disasterType} required onChange={(event) => onChange('disasterType', event.target.value)} /></label>
      <label htmlFor="risk-latitude">Verified latitude<input id="risk-latitude" type="number" step="any" min="-90" max="90" value={form.latitude} required onChange={(event) => onChange('latitude', event.target.value)} /></label>
      <label htmlFor="risk-longitude">Verified longitude<input id="risk-longitude" type="number" step="any" min="-180" max="180" value={form.longitude} required onChange={(event) => onChange('longitude', event.target.value)} /></label>
      <label htmlFor="risk-severity">Severity (1–5)<input id="risk-severity" type="number" min="1" max="5" step="1" value={form.severity} required onChange={(event) => onChange('severity', event.target.value)} /></label>
      <label htmlFor="risk-population">Affected population<input id="risk-population" type="number" min="0" step="1" value={form.affectedPopulation} required onChange={(event) => onChange('affectedPopulation', event.target.value)} /></label>
      <label className="detection-confirmation" htmlFor="risk-infrastructure"><input id="risk-infrastructure" type="checkbox" checked={form.criticalInfrastructure} onChange={(event) => onChange('criticalInfrastructure', event.target.checked)} /> Critical infrastructure affected</label>
      <button className="inventory-allocation-button" type="submit" disabled={loading}>{loading ? 'Calculating...' : 'Calculate priority'}</button>
    </form>
    {error && <span className="inventory-feedback inventory-feedback-error" role="alert">{error}</span>}
    {result && <div className="risk-priority-result" role="status"><strong>{result.priority_level} · {result.risk_score}</strong><span>Deterministic weighted score from supplied inputs; heuristic prioritization, not a forecast or dispatch approval. Calculated for {result.disaster_id}.</span><p>{result.reasoning}</p></div>}
  </section>
}

function MapViewport({ coordinates, zoom }) {
  const map = useMap()
  const latitude = coordinates?.[0]
  const longitude = coordinates?.[1]

  useEffect(() => {
    if (
      Number.isFinite(latitude)
      && latitude >= -90
      && latitude <= 90
      && Number.isFinite(longitude)
      && longitude >= -180
      && longitude <= 180
    ) {
      map.setView([latitude, longitude], zoom)
    }
  }, [latitude, longitude, map, zoom])

  return null
}

function EmergencyMap({ hospitals, vehicles, missions, teams, nearbyFacilities = [], focusCoordinates, now }) {
  const validPoint = (latitude, longitude) => (
    Number.isFinite(latitude)
    && Number.isFinite(longitude)
    && latitude >= -90
    && latitude <= 90
    && longitude >= -180
    && longitude <= 180
  )
  const locations = [
    ...(missions || []).map((mission) => ({
      id: `mission-${mission.mission_id}`,
      name: `${mission.mission_id} · ${mission.status}`,
      latitude: mission.destination_latitude,
      longitude: mission.destination_longitude,
    })),
    ...(hospitals || []).map((hospital) => ({
      id: `hospital-${hospital.hospital_id}`,
      name: hospital.name,
      latitude: hospital.latitude,
      longitude: hospital.longitude,
      details: `${hospital.emergency_available ? 'Emergency available' : 'Emergency unavailable'} · ${hospital.available_beds} beds`,
    })),
    ...(teams || []).map((team) => ({
      id: `team-${team.team_id}`,
      name: `${team.name} · ${team.availability}`,
      latitude: team.latitude,
      longitude: team.longitude,
    })),
    ...buildVehicleMapLocations(vehicles, now).map((vehicle) => ({
      ...vehicle,
      kind: 'vehicle',
    })),
    ...(Array.isArray(nearbyFacilities)
      ? nearbyFacilities.filter((facility) => facility && typeof facility === 'object')
        .map((facility, index) => ({
          id: nearbyFacilityKey(facility, index),
          name: facilityDisplayName(facility.name),
          latitude: facility.latitude,
          longitude: facility.longitude,
          kind: 'nearby-facility',
          facilityType: facility.facility_type || 'Facility type unavailable',
          distanceKm: facility.distance_km,
          source: facilitySourceLabel(facility.source),
          address: facilityAddressLabel(facility.address),
        }))
      : []),
  ].filter((location) => validPoint(location.latitude, location.longitude))

  if (locations.length === 0) {
    return <div className="map-empty" role="status">No valid mission, facility, team, or vehicle coordinates are currently available to map.</div>
  }

  const focusPoint = validPoint(focusCoordinates?.latitude, focusCoordinates?.longitude)
    ? [focusCoordinates.latitude, focusCoordinates.longitude]
    : null

  return (
    <MapContainer
      center={focusPoint || [locations[0].latitude, locations[0].longitude]}
      zoom={focusPoint ? 10 : 12}
      style={{ height: '400px', width: '100%' }}
    >
      {focusPoint && <MapViewport coordinates={focusPoint} zoom={10} />}
      <TileLayer
        attribution='&copy; OpenStreetMap contributors'
        url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
      />
      <Pane name="nearby-facility-markers" style={{ zIndex: 650 }}>
        {locations.filter((location) => location.kind === 'nearby-facility').map((location) => (
          <CircleMarker
            key={location.id}
            center={[location.latitude, location.longitude]}
            radius={8}
            pathOptions={{ color: '#56339a', fillColor: '#8055c9', fillOpacity: 0.9, weight: 2 }}
          >
            <Popup>
              <strong>{location.name}</strong>
              <div>{location.facilityType}</div>
              <div>{facilityDistanceLabel(location.distanceKm)} away</div>
              {location.address && <div>{location.address}</div>}
              <div>Source: {location.source}</div>
            </Popup>
          </CircleMarker>
        ))}
      </Pane>
      {locations.filter((location) => location.kind !== 'nearby-facility').map((location) => (
        location.kind === 'vehicle'
          ? <CircleMarker
            key={location.id}
            center={[location.latitude, location.longitude]}
            radius={8}
            pathOptions={location.gpsTracked
              ? location.freshness === 'live'
                ? { color: '#62e99b', fillColor: '#22b86a', fillOpacity: 0.95, weight: 2 }
                : location.freshness === 'stale'
                  ? { color: '#ffc15f', fillColor: '#d28a24', fillOpacity: 0.9, weight: 2 }
                  : { color: '#9aa8b7', fillColor: '#647384', fillOpacity: 0.85, weight: 2 }
              : { color: '#b8c2ce', fillColor: '#536170', fillOpacity: 0.55, weight: 2, dashArray: '3 3' }}
          >
            <Popup>
              <strong>{location.name}</strong>
              <div>{location.vehicleType}</div>
              <div><VehicleFreshnessIndicator freshness={location.freshness} /></div>
              <div>GPS sharing state: {location.gpsSharingState || 'Unknown'}</div>
              <div>{location.gpsSharingDescription}</div>
              <div>Location: {formatVehicleLocation({ latitude: location.latitude, longitude: location.longitude })}</div>
              <div>{location.gpsTracked ? `GPS telemetry · ${location.dataSource === 'DEMO_SEED' ? 'demo profile' : 'operator-entered profile'}` : `${location.dataSource === 'DEMO_SEED' ? 'Demo' : 'Unprovisioned'} coordinates · not live`}</div>
              <div>Last location update: {location.gpsTracked ? formatVehicleLocationTime(location.receivedAt) : 'No GPS telemetry'}</div>
              <div>GPS accuracy: {formatVehicleAccuracy(location.accuracy)}</div>
              <div>{location.dataSource === 'DEMO_SEED' ? 'Demo status' : 'Operator-entered status'} (unverified): {location.status}</div>
              <div>{location.eligibleForResponse ? 'Eligible for response' : 'Not eligible for response'}</div>
              <div>Mission: {location.missionId || 'Unassigned'}</div>
            </Popup>
          </CircleMarker>
          : <Marker key={location.id} position={[location.latitude, location.longitude]}>
            <Popup><strong>{location.name}</strong>{location.details && <div>{location.details}</div>}</Popup>
          </Marker>
      ))}
    </MapContainer>
  )
}

function AuditHistoryPanel({ missions, events, total, offset, limit, loading, error, missionId, onMissionChange, onPageChange, onRefresh }) {
  return <section className="panel audit-history-panel" aria-labelledby="audit-history-title">
    <div className="panel-header"><div><span className="eyebrow">OPERATIONAL RECORD</span><h2 id="audit-history-title">Audit History</h2></div><button className="inventory-allocation-button" type="button" onClick={onRefresh} disabled={loading}>{loading ? 'Loading...' : 'Refresh history'}</button></div>
    <div className="audit-history-controls"><label htmlFor="audit-mission-filter">Filter by mission<select id="audit-mission-filter" value={missionId} onChange={(event) => onMissionChange(event.target.value)}><option value="">All missions</option>{missions.map((mission) => <option value={mission.mission_id} key={mission.mission_id}>{mission.mission_id} · {mission.disaster_id}</option>)}</select></label></div>
    {error && <span className="inventory-feedback inventory-feedback-error" role="alert">{error}</span>}
    {loading && <span className="muted" role="status">Loading audit history...</span>}
    {!loading && !error && events.length === 0 && <span className="muted">No audit events found.</span>}
    {!loading && !error && events.length > 0 && <div className="audit-event-list">{events.map((event) => <article className="audit-event-row" key={event.event_id}>
      <div><strong>{event.event_type.replaceAll('_', ' ')}</strong><span className="muted">{new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' }).format(new Date(event.occurred_at))} · {event.actor}</span></div>
      <span className="audit-event-summary">{Object.entries(event.summary).map(([key, value]) => `${key.replaceAll('_', ' ')}: ${value ?? '—'}`).join(' · ')}</span>
      <span className="muted">{[event.mission_id, event.disaster_id, event.resource_id, event.vehicle_id, event.detection_id].filter(Boolean).join(' · ')}</span>
    </article>)}</div>}
    <div className="audit-history-pagination"><span className="muted">{total ? `${offset + 1}–${Math.min(offset + events.length, total)} of ${total}` : '0 events'}</span><div><button className="text-button" type="button" onClick={() => onPageChange(Math.max(0, offset - limit))} disabled={loading || offset === 0}>Previous</button><button className="text-button" type="button" onClick={() => onPageChange(offset + limit)} disabled={loading || offset + limit >= total}>Next</button></div></div>
  </section>
}

function RecentActivitySummary({ events, loading, error, onViewAll }) {
  return <section className="panel recent-activity-summary" aria-labelledby="recent-activity-title">
    <div className="panel-header"><div><span className="eyebrow">OPERATIONAL LOG</span><h2 id="recent-activity-title">Recent Activity</h2></div><button className="text-button" type="button" onClick={onViewAll}>View audit history →</button></div>
    {loading && <span className="muted" role="status">Loading recent activity...</span>}
    {error && <span className="inventory-feedback inventory-feedback-error" role="alert">{error}</span>}
    {!loading && !error && events.length === 0 && <span className="muted">No operational activity has been recorded.</span>}
    {!loading && !error && events.slice(0, 3).map((event) => <article className="recent-activity-row" key={event.event_id}>
      <div><strong>{event.event_type.replaceAll('_', ' ')}</strong><span className="muted">{event.actor} · {new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' }).format(new Date(event.occurred_at))}</span></div>
      <span>{Object.entries(event.summary).map(([key, value]) => `${key.replaceAll('_', ' ')}: ${value ?? '—'}`).join(' · ') || 'No event details supplied.'}</span>
    </article>)}
  </section>
}

async function requestAuditEventPage(missionId, offset) {
  const params = new URLSearchParams({ limit: '10', offset: String(offset) })
  if (missionId) params.set('mission_id', missionId)
  const response = await fetch(apiUrl(`/audit-events?${params}`))
  const data = await response.json().catch(() => null)
  if (!response.ok) {
    throw new Error(data?.detail || `Audit history request failed with status ${response.status}`)
  }
  return data
}

function validateSegmentationResponse(data) {
  const isPositiveInteger = (value) => Number.isSafeInteger(value) && value > 0
  const isNonNegativeInteger = (value) => Number.isSafeInteger(value) && value >= 0
  const isFiniteNumber = (value) => typeof value === 'number' && Number.isFinite(value)

  if (
    !data || typeof data !== 'object' || Array.isArray(data)
    || typeof data.model !== 'string' || !data.model
    || !isPositiveInteger(data.original_image_width)
    || !isPositiveInteger(data.original_image_height)
    || !isPositiveInteger(data.image_width)
    || !isPositiveInteger(data.image_height)
    || !isNonNegativeInteger(data.mask_count)
    || !Array.isArray(data.masks)
    || data.mask_count !== data.masks.length
  ) {
    throw new Error('The segmentation service returned an invalid response.')
  }
  const expectedPixelCount = data.image_width * data.image_height
  if (!Number.isSafeInteger(expectedPixelCount)) {
    throw new Error('The segmentation service returned invalid image dimensions.')
  }

  const decodedRles = data.masks.map((mask) => {
    if (
      !mask || typeof mask !== 'object' || Array.isArray(mask)
      || !isNonNegativeInteger(mask.area)
      || !Array.isArray(mask.bbox)
      || mask.bbox.length !== 4
      || !mask.bbox.every(isFiniteNumber)
      || !isFiniteNumber(mask.predicted_iou)
      || mask.predicted_iou < 0 || mask.predicted_iou > 1
      || !isFiniteNumber(mask.stability_score)
      || mask.stability_score < 0 || mask.stability_score > 1
      || !mask.segmentation || typeof mask.segmentation !== 'object'
      || Array.isArray(mask.segmentation)
      || !Array.isArray(mask.segmentation.size)
      || mask.segmentation.size.length !== 2
      || mask.segmentation.size[0] !== data.image_height
      || mask.segmentation.size[1] !== data.image_width
      || typeof mask.segmentation.counts !== 'string'
    ) {
      throw new Error('The segmentation service returned an invalid mask.')
    }

    let counts
    try {
      counts = JSON.parse(mask.segmentation.counts)
    } catch {
      throw new Error('The segmentation service returned invalid mask data.')
    }
    let decodedPixelCount = 0
    const validCounts = Array.isArray(counts) && counts.every((count) => {
      if (!isNonNegativeInteger(count)) return false
      decodedPixelCount += count
      return Number.isSafeInteger(decodedPixelCount)
    })
    if (
      !validCounts
      || decodedPixelCount !== expectedPixelCount
    ) {
      throw new Error('The segmentation service returned invalid mask data.')
    }
    return counts
  })

  return { data, decodedRles }
}

function segmentationMaskColor(index) {
  const hue = (index * 137.508) % 360
  const saturation = 0.72
  const lightness = 0.54
  const chroma = (1 - Math.abs(2 * lightness - 1)) * saturation
  const hueSection = hue / 60
  const secondary = chroma * (1 - Math.abs((hueSection % 2) - 1))
  const [red, green, blue] = hueSection < 1
    ? [chroma, secondary, 0]
    : hueSection < 2
      ? [secondary, chroma, 0]
      : hueSection < 3
        ? [0, chroma, secondary]
        : hueSection < 4
          ? [0, secondary, chroma]
          : hueSection < 5
            ? [secondary, 0, chroma]
            : [chroma, 0, secondary]
  const lightnessOffset = lightness - chroma / 2
  return [
    Math.round((red + lightnessOffset) * 255),
    Math.round((green + lightnessOffset) * 255),
    Math.round((blue + lightnessOffset) * 255),
  ]
}

function SegmentationPanel({
  assetId,
  imageName,
  imagePreviewUrl,
  loading,
  error,
  result,
  maskVisibility,
  onRun,
  onToggleMask,
}) {
  const canvasRef = useRef(null)
  const [previewState, setPreviewState] = useState({
    src: imagePreviewUrl,
    dimensions: null,
    failed: false,
  })
  const [renderingOverlay, setRenderingOverlay] = useState(false)
  const hasUploadedAsset = typeof assetId === 'string' && assetId.trim().length > 0
  const previewMatchesImage = previewState.src === imagePreviewUrl
  const previewDimensions = previewMatchesImage ? previewState.dimensions : null
  const previewFailed = previewMatchesImage && previewState.failed
  const imageMatchesResult = Boolean(
    result
    && !previewFailed
    && previewDimensions
    && previewDimensions.width === result.data.original_image_width
    && previewDimensions.height === result.data.original_image_height,
  )

  useEffect(() => {
    const canvas = canvasRef.current
    const context = canvas?.getContext('2d')
    let animationFrame
    let cancelled = false
    const resetRenderingState = () => {
      animationFrame = window.requestAnimationFrame(() => {
        if (!cancelled) setRenderingOverlay(false)
      })
    }
    const cleanup = () => {
      cancelled = true
      if (animationFrame) window.cancelAnimationFrame(animationFrame)
    }

    if (!canvas || !context || !result || !imageMatchesResult) {
      if (canvas && context) context.clearRect(0, 0, canvas.width, canvas.height)
      resetRenderingState()
      return cleanup
    }

    const { image_width: width, image_height: height, masks } = result.data
    canvas.width = width
    canvas.height = height
    context.clearRect(0, 0, width, height)
    if (masks.length === 0 || !Object.values(maskVisibility).some(Boolean)) {
      resetRenderingState()
      return cleanup
    }

    const imageData = context.createImageData(width, height)
    const pixels = imageData.data
    const alpha = 0.42
    let maskIndex = 0
    let runIndex = 0
    let runOffset = 0
    let flatIndex = 0
    let framePixels = 0
    let frameOperations = 0

    const drawChunk = () => {
      if (cancelled) return
      framePixels = 0
      frameOperations = 0
      while (maskIndex < masks.length && framePixels < 50_000 && frameOperations < 50_000) {
        frameOperations += 1
        if (!maskVisibility[maskIndex]) {
          maskIndex += 1
          runIndex = 0
          runOffset = 0
          flatIndex = 0
          continue
        }

        const counts = result.decodedRles[maskIndex]
        if (runIndex >= counts.length) {
          maskIndex += 1
          runIndex = 0
          runOffset = 0
          flatIndex = 0
          continue
        }

        const runLength = counts[runIndex]
        const remaining = runLength - runOffset
        if (runIndex % 2 === 0 || remaining === 0) {
          flatIndex += remaining
          runIndex += 1
          runOffset = 0
          continue
        }

        const pixelsToDraw = Math.min(remaining, 50_000 - framePixels)
        const [red, green, blue] = segmentationMaskColor(maskIndex)
        for (let pixelInRun = 0; pixelInRun < pixelsToDraw; pixelInRun += 1) {
          const x = Math.floor(flatIndex / height)
          const y = flatIndex % height
          const pixelOffset = (y * width + x) * 4
          const destinationAlpha = pixels[pixelOffset + 3] / 255
          const outputAlpha = alpha + destinationAlpha * (1 - alpha)
          const destinationWeight = destinationAlpha * (1 - alpha)
          pixels[pixelOffset] = Math.round((red * alpha + pixels[pixelOffset] * destinationWeight) / outputAlpha)
          pixels[pixelOffset + 1] = Math.round((green * alpha + pixels[pixelOffset + 1] * destinationWeight) / outputAlpha)
          pixels[pixelOffset + 2] = Math.round((blue * alpha + pixels[pixelOffset + 2] * destinationWeight) / outputAlpha)
          pixels[pixelOffset + 3] = Math.round(outputAlpha * 255)
          flatIndex += 1
        }
        runOffset += pixelsToDraw
        framePixels += pixelsToDraw
        if (runOffset === runLength) {
          runIndex += 1
          runOffset = 0
        }
      }

      if (maskIndex < masks.length) {
        animationFrame = window.requestAnimationFrame(drawChunk)
      } else {
        context.putImageData(imageData, 0, 0)
        setRenderingOverlay(false)
      }
    }

    animationFrame = window.requestAnimationFrame(() => {
      if (cancelled) return
      setRenderingOverlay(true)
      animationFrame = window.requestAnimationFrame(drawChunk)
    })
    return cleanup
  }, [imageMatchesResult, maskVisibility, result])

  return (
    <section className="panel sam-segmentation-panel" aria-labelledby="sam-segmentation-title">
      <div className="panel-header">
        <div><span className="eyebrow">SAM2 VISUAL SEGMENTATION</span><h2 id="sam-segmentation-title">Image Segmentation</h2></div>
        {result && <span className="recommendation-status">{result.data.mask_count} masks</span>}
      </div>
      <div className="sam-segmentation-controls">
        <p className="recommendation-copy">{hasUploadedAsset ? <>Using uploaded image asset <strong>{assetId}</strong>. No second upload is required.</> : 'Upload an image and complete image upload before running segmentation.'}</p>
        <button className="inventory-allocation-button" type="button" onClick={onRun} disabled={!hasUploadedAsset || loading}>
          {loading ? 'Running segmentation...' : 'Run Segmentation'}
        </button>
      </div>
      {loading && <p className="muted" role="status">Generating generic visual segmentation masks...</p>}
      {error && <p className="inventory-feedback inventory-feedback-error" role="alert">{error}</p>}
      {!loading && !error && !result && <p className="muted">No segmentation result yet. Run segmentation on the uploaded image to view masks.</p>}
      {result && <>
        <div className="sam-segmentation-summary">
          <div><small>MODEL</small><strong>{result.data.model}</strong></div>
          <div><small>MASK COUNT</small><strong>{result.data.mask_count}</strong></div>
          <div><small>ORIGINAL DIMENSIONS</small><strong>{result.data.original_image_width} × {result.data.original_image_height}</strong></div>
          <div><small>PROCESSED DIMENSIONS</small><strong>{result.data.image_width} × {result.data.image_height}</strong></div>
        </div>
        <p className="sam-segmentation-metric-note">Predicted IoU and stability score are model-generated segmentation metrics, not disaster confidence.</p>
        {imagePreviewUrl && !previewFailed
          ? <div className="sam-segmentation-preview">
            <div className="sam-segmentation-image-layer">
              <img
                src={imagePreviewUrl}
                alt={`Original image with SAM2 segmentation overlay${imageName ? `: ${imageName}` : ''}`}
                onLoad={(event) => {
                  const { naturalWidth, naturalHeight } = event.currentTarget
                  setPreviewState({
                    src: imagePreviewUrl,
                    dimensions: { width: naturalWidth, height: naturalHeight },
                    failed: false,
                  })
                }}
                onError={() => setPreviewState({
                  src: imagePreviewUrl,
                  dimensions: null,
                  failed: true,
                })}
              />
              {imageMatchesResult && <canvas ref={canvasRef} className="sam-segmentation-canvas" aria-label="Transparent segmentation mask overlay" />}
            </div>
            {previewDimensions && !imageMatchesResult
              ? <p className="inventory-feedback inventory-feedback-error" role="alert">The preview dimensions do not match this segmentation result, so the overlay is hidden.</p>
              : renderingOverlay && <p className="muted" role="status">Rendering mask overlay...</p>}
          </div>
          : <p className="inventory-feedback inventory-feedback-error" role="alert">The original image preview is unavailable. Mask metadata remains available.</p>}
        {result.data.masks.length > 0
          ? <div className="sam-mask-list" aria-label="Segmentation masks">
            {result.data.masks.map((mask, index) => {
              const [red, green, blue] = segmentationMaskColor(index)
              return <article className="sam-mask-card" key={`mask-${index}`}>
                <label className="sam-mask-toggle">
                  <input
                    type="checkbox"
                    checked={Boolean(maskVisibility[index])}
                    onChange={() => onToggleMask(index)}
                    aria-label={`Show segmentation mask ${index + 1}`}
                  />
                  <span className="sam-mask-swatch" style={{ backgroundColor: `rgb(${red} ${green} ${blue})` }} />
                  <strong>Mask {index + 1}</strong>
                </label>
                <div className="sam-mask-metadata">
                  <span><small>AREA</small>{mask.area.toLocaleString()} px</span>
                  <span><small>BOUNDING BOX (X, Y, W, H)</small>{mask.bbox.map((value) => Number(value.toFixed(2))).join(', ')}</span>
                  <span><small>PREDICTED IOU</small>{mask.predicted_iou.toFixed(4)}</span>
                  <span><small>STABILITY SCORE</small>{mask.stability_score.toFixed(4)}</span>
                </div>
              </article>
            })}
          </div>
          : <p className="muted" role="status">Segmentation completed successfully; no masks were returned.</p>}
      </>}
    </section>
  )
}

function App() {
  const [currentTime, setCurrentTime] = useState(() => new Date())
  const [activeModule, setActiveModule] = useState('overview')
  const [sidebarOpen, setSidebarOpen] = useState(false)
  const imageInputRef = useRef(null)
  const videoInputRef = useRef(null)
  const [selectedImage, setSelectedImage] = useState(null)
  const [imagePreviewUrl, setImagePreviewUrl] = useState('')
  const [imagePreviewError, setImagePreviewError] = useState(false)
  const [imageUploadLoading, setImageUploadLoading] = useState(false)
  const [imageUploadError, setImageUploadError] = useState('')
  const [imageUploadResult, setImageUploadResult] = useState(null)
  const [selectedVideo, setSelectedVideo] = useState(null)
  const [videoAssetId, setVideoAssetId] = useState('')
  const [videoUploadLoading, setVideoUploadLoading] = useState(false)
  const [videoTrackingLoading, setVideoTrackingLoading] = useState(false)
  const [videoError, setVideoError] = useState('')
  const [videoTrackingResult, setVideoTrackingResult] = useState(null)
  const [videoMaxFrames, setVideoMaxFrames] = useState('90')
  const [imageClassificationLoading, setImageClassificationLoading] = useState(false)
  const [imageClassificationError, setImageClassificationError] = useState('')
  const [imageClassificationResult, setImageClassificationResult] = useState(null)
  const [segmentationLoading, setSegmentationLoading] = useState(false)
  const [segmentationError, setSegmentationError] = useState('')
  const [segmentationResult, setSegmentationResult] = useState(null)
  const [segmentationMaskVisibility, setSegmentationMaskVisibility] = useState({})
  const segmentationRequestId = useRef(0)
  const [objectDetectionLatitude, setObjectDetectionLatitude] = useState('')
  const [objectDetectionLongitude, setObjectDetectionLongitude] = useState('')
  const [objectDetectionLocation, setObjectDetectionLocation] = useState('')
  const [objectDetectionLoading, setObjectDetectionLoading] = useState(false)
  const [objectDetectionError, setObjectDetectionError] = useState('')
  const [objectDetectionModelUnavailable, setObjectDetectionModelUnavailable] = useState(false)
  const [objectDetectionResult, setObjectDetectionResult] = useState(null)
  const [objectDetectionCoordinatesSupplied, setObjectDetectionCoordinatesSupplied] = useState(false)
  const [detectionHistory, setDetectionHistory] = useState([])
  const [detectionHistoryLoading, setDetectionHistoryLoading] = useState(false)
  const [detectionHistoryError, setDetectionHistoryError] = useState('')
  const [detectionMissionLinks, setDetectionMissionLinks] = useState([])
  const [detectionMissionLinksLoading, setDetectionMissionLinksLoading] = useState(false)
  const [detectionMissionLinksError, setDetectionMissionLinksError] = useState('')
  const [detectionHeatmapFeatures, setDetectionHeatmapFeatures] = useState([])
  const [detectionHeatmapLoading, setDetectionHeatmapLoading] = useState(false)
  const [detectionHeatmapError, setDetectionHeatmapError] = useState('')
  const [handoffDisasterId, setHandoffDisasterId] = useState('')
  const [notice, setNotice] = useState('Command center ready. Use a workspace to begin.')
  const [hospitals, setHospitals] = useState([])
  const [hospitalsLoading, setHospitalsLoading] = useState(true)
  const [hospitalsError, setHospitalsError] = useState('')
  const [nearestHospitalResult, setNearestHospitalResult] = useState(null)
  const [nearestHospitalLoading, setNearestHospitalLoading] = useState(false)
  const [nearestHospitalError, setNearestHospitalError] = useState('')
  const [nearestHospitalLatitude, setNearestHospitalLatitude] = useState('')
  const [nearestHospitalLongitude, setNearestHospitalLongitude] = useState('')
  const [nearbyFacilityMissionId, setNearbyFacilityMissionId] = useState('')
  const [nearbyFacilityRadius, setNearbyFacilityRadius] = useState('10')
  const [nearbyFacilityResponse, setNearbyFacilityResponse] = useState(null)
  const [nearbyFacilityLoading, setNearbyFacilityLoading] = useState(false)
  const [nearbyFacilityError, setNearbyFacilityError] = useState('')
  const [nearbyFacilitySearched, setNearbyFacilitySearched] = useState(false)
  const [teams, setTeams] = useState([])
  const [teamsLoading, setTeamsLoading] = useState(false)
  const [teamsError, setTeamsError] = useState('')
  const [teamSearchLatitude, setTeamSearchLatitude] = useState('')
  const [teamSearchLongitude, setTeamSearchLongitude] = useState('')
  const [teamSearchPerformed, setTeamSearchPerformed] = useState(false)
  const [resources, setResources] = useState([])
  const [resourcesLoading, setResourcesLoading] = useState(true)
  const [resourcesError, setResourcesError] = useState('')
  const [vehicles, setVehicles] = useState([])
  const [vehiclesLoading, setVehiclesLoading] = useState(true)
  const [vehiclesError, setVehiclesError] = useState('')
  const [vehicleFreshnessNow, setVehicleFreshnessNow] = useState(() => Date.now())
  const [selectedVehicleId, setSelectedVehicleId] = useState('')
  const selectedVehicleIdRef = useRef('')
  const [vehicleStatus, setVehicleStatus] = useState('AVAILABLE')
  const [vehicleUpdateLoading, setVehicleUpdateLoading] = useState(false)
  const [vehicleUpdateSuccess, setVehicleUpdateSuccess] = useState('')
  const [vehicleUpdateError, setVehicleUpdateError] = useState('')
  const vehicleRequestRef = useRef(null)
  const [nearestVehicleResult, setNearestVehicleResult] = useState(null)
  const [nearestVehicleLoading, setNearestVehicleLoading] = useState(false)
  const [nearestVehicleError, setNearestVehicleError] = useState('')
  const [nearestVehicleLatitude, setNearestVehicleLatitude] = useState('')
  const [nearestVehicleLongitude, setNearestVehicleLongitude] = useState('')
  const [missions, setMissions] = useState([])
  const [missionsLoading, setMissionsLoading] = useState(true)
  const [missionsError, setMissionsError] = useState('')
  const [missionRanking, setMissionRanking] = useState(null)
  const [missionRankingLoading, setMissionRankingLoading] = useState(true)
  const [missionRankingError, setMissionRankingError] = useState('')
  const [missionUpdatingId, setMissionUpdatingId] = useState('')
  const [missionStatusFeedback, setMissionStatusFeedback] = useState(null)
  const [auditEvents, setAuditEvents] = useState([])
  const [auditTotal, setAuditTotal] = useState(0)
  const [auditOffset, setAuditOffset] = useState(0)
  const [auditMissionId, setAuditMissionId] = useState('')
  const [auditLoading, setAuditLoading] = useState(true)
  const [auditError, setAuditError] = useState('')
  const [deployLoading, setDeployLoading] = useState(false)
  const [deploymentError, setDeploymentError] = useState('')
  const [deploymentSuccess, setDeploymentSuccess] = useState('')
  const [deploymentResult, setDeploymentResult] = useState(null)
  const [aiHandoffNotice, setAiHandoffNotice] = useState('')
  const [aiHandoffConfirmed, setAiHandoffConfirmed] = useState(false)
  const [detectionJson, setDetectionJson] = useState('')
  const [detectionPreview, setDetectionPreview] = useState(null)
  const [detectionError, setDetectionError] = useState('')
  const [detectionConfirmed, setDetectionConfirmed] = useState(false)
  const [handoffDisasterType, setHandoffDisasterType] = useState('')
  const [handoffSeverity, setHandoffSeverity] = useState('')
  const [deploymentTeamId, setDeploymentTeamId] = useState('')
  const [deploymentForm, setDeploymentForm] = useState({
    disasterId: '',
    destinationLatitude: '',
    destinationLongitude: '',
    priority: 'MEDIUM',
    hospitalId: '',
    vehicleId: '',
  })
  const [routeResult, setRouteResult] = useState(null)
  const [routeLoading, setRouteLoading] = useState(false)
  const [routeError, setRouteError] = useState('')
  const [riskResult, setRiskResult] = useState(null)
  const [riskLoading, setRiskLoading] = useState(false)
  const [riskError, setRiskError] = useState('')
  const [allocationResult, setAllocationResult] = useState(null)
  const [allocationLoading, setAllocationLoading] = useState(false)
  const [allocationError, setAllocationError] = useState('')
  const [recommendationLatitude, setRecommendationLatitude] = useState('')
  const [recommendationLongitude, setRecommendationLongitude] = useState('')
  const [recommendationType, setRecommendationType] = useState('')
  const [recommendationDisasterId, setRecommendationDisasterId] = useState('')
  const [recommendationDisasterType, setRecommendationDisasterType] = useState('')
  const [recommendationSeverity, setRecommendationSeverity] = useState('')
  const [recommendationMissionId, setRecommendationMissionId] = useState('')
  const [recommendationQuantity, setRecommendationQuantity] = useState('')
  const [recommendationContext, setRecommendationContext] = useState(null)
  const [recommendedResources, setRecommendedResources] = useState([])
  const [recommendationLoading, setRecommendationLoading] = useState(false)
  const [recommendationError, setRecommendationError] = useState('')
  const [readinessMissionId, setReadinessMissionId] = useState('')
  const [readinessRequirements, setReadinessRequirements] = useState(() => Object.fromEntries(resourceTypes.map((type) => [type, { included: false, quantity: '1' }])))
  const [readinessAssessment, setReadinessAssessment] = useState(null)
  const [readinessLoading, setReadinessLoading] = useState(false)
  const [readinessError, setReadinessError] = useState('')
  const [routePlanningForm, setRoutePlanningForm] = useState({
    originLatitude: '',
    originLongitude: '',
    destinationLatitude: '',
    destinationLongitude: '',
  })
  const [routePlanningResult, setRoutePlanningResult] = useState(null)
  const [routePlanningLoading, setRoutePlanningLoading] = useState(false)
  const [routePlanningError, setRoutePlanningError] = useState('')
  const [riskForm, setRiskForm] = useState({
    disasterId: '',
    disasterType: '',
    latitude: '',
    longitude: '',
    severity: '',
    affectedPopulation: '',
    criticalInfrastructure: false,
  })
  const [selectedResourceId, setSelectedResourceId] = useState('')
  const [allocationQuantity, setAllocationQuantity] = useState('')
  const [inventoryAllocationLoading, setInventoryAllocationLoading] = useState(false)
  const [inventoryAllocationError, setInventoryAllocationError] = useState('')
  const [inventoryAllocationResult, setInventoryAllocationResult] = useState(null)
  const [missionAllocationLoading, setMissionAllocationLoading] = useState(false)
  const [missionAllocationError, setMissionAllocationError] = useState('')
  const [missionAllocationResult, setMissionAllocationResult] = useState(null)
  const [missionAllocations, setMissionAllocations] = useState([])
  const [missionAllocationsLoading, setMissionAllocationsLoading] = useState(false)
  const [missionAllocationsError, setMissionAllocationsError] = useState('')
  const [releasingAllocationId, setReleasingAllocationId] = useState('')
  const [allocationReleaseError, setAllocationReleaseError] = useState('')
  const [cancellingAllocationId, setCancellingAllocationId] = useState('')
  const [allocationCancellationError, setAllocationCancellationError] = useState('')
  const [selectedAllocationMissionId, setSelectedAllocationMissionIdState] = useState('')

  const setSelectedAllocationMissionId = (missionId) => {
    if (missionId !== selectedAllocationMissionId) {
      setMissionAllocationsLoading(Boolean(missionId))
      setMissionAllocationsError('')
      if (!missionId) setMissionAllocations([])
    }
    setSelectedAllocationMissionIdState(missionId)
    setReadinessMissionId(missionId)
    setRecommendationMissionId(missionId)
  }

  useEffect(() => {
    const timer = window.setInterval(() => setCurrentTime(new Date()), 1000)
    return () => window.clearInterval(timer)
  }, [])

  const currentDate = new Intl.DateTimeFormat(undefined, {
    day: 'numeric',
    month: 'long',
    year: 'numeric',
  }).format(currentTime)
  const currentClock = new Intl.DateTimeFormat(undefined, {
    hour: 'numeric',
    minute: '2-digit',
    second: '2-digit',
    hour12: true,
  }).format(currentTime)
  const requestVehicles = useCallback(async (signal) => {
    if (vehicleRequestRef.current) return vehicleRequestRef.current
    const request = (async () => {
      const response = await fetch(apiUrl('/vehicles'), { signal })
      if (!response.ok) {
        throw new Error(`Emergency vehicle request failed with status ${response.status}`)
      }

      const data = await response.json()
      return normalizeVehicleList(Array.isArray(data) ? data : Array.isArray(data.value) ? data.value : [])
    })()
    const trackedRequest = request.finally(() => {
      if (vehicleRequestRef.current === trackedRequest) vehicleRequestRef.current = null
    })
    vehicleRequestRef.current = trackedRequest
    return trackedRequest
  }, [])

  const updateVehicles = useCallback((nextVehicles) => {
    const normalizedVehicles = normalizeVehicleList(nextVehicles)
    const currentId = selectedVehicleIdRef.current
    const nextSelectedVehicleId = currentId && normalizedVehicles.some((vehicle) => vehicle.vehicle_id === currentId)
      ? currentId
      : normalizedVehicles[0]?.vehicle_id || ''
    const selectionChanged = currentId !== nextSelectedVehicleId
    selectedVehicleIdRef.current = nextSelectedVehicleId
    setVehicles(normalizedVehicles)
    setSelectedVehicleId(nextSelectedVehicleId)
    const selectedVehicle = normalizedVehicles.find((vehicle) => vehicle.vehicle_id === nextSelectedVehicleId)
    if (selectedVehicle && selectionChanged) {
      setVehicleStatus(selectedVehicle.status)
    }
  }, [])

  const fetchVehicles = async () => {
    setVehiclesLoading(true)
    setVehiclesError('')
    try {
      updateVehicles(await requestVehicles())
    } catch (error) {
      setVehiclesError(error instanceof Error ? error.message : 'Unable to load emergency vehicles.')
    } finally {
      setVehiclesLoading(false)
    }
  }

  const fetchAvailableTeams = async (latitudeValue = teamSearchLatitude, longitudeValue = teamSearchLongitude) => {
    const latitude = Number(latitudeValue)
    const longitude = Number(longitudeValue)
    if (!String(latitudeValue).trim() || !String(longitudeValue).trim() || !Number.isFinite(latitude) || latitude < -90 || latitude > 90 || !Number.isFinite(longitude) || longitude < -180 || longitude > 180) {
      setTeams([])
      setTeamsError('Enter valid incident coordinates to search team availability.')
      setTeamSearchPerformed(false)
      setDeploymentTeamId('')
      return
    }

    setTeamSearchLatitude(String(latitude))
    setTeamSearchLongitude(String(longitude))
    setTeamSearchPerformed(true)
    setTeamsLoading(true)
    setTeamsError('')

    try {
      const response = await fetch(apiUrl(`/available-team?latitude=${encodeURIComponent(latitude)}&longitude=${encodeURIComponent(longitude)}`))
      const errorData = response.ok ? null : await response.json().catch(() => null)

      if (!response.ok) {
        throw new Error(errorData?.detail || `Rescue team request failed with status ${response.status}`)
      }

      const data = await response.json()
      const nextTeams = Array.isArray(data) ? data : Array.isArray(data.value) ? data.value : null
      if (!nextTeams) throw new Error('Rescue team service returned an invalid response.')
      setTeams(nextTeams)
      setDeploymentTeamId((currentId) => nextTeams.some((team) => team.team_id === currentId) ? currentId : '')
    } catch (error) {
      setTeams([])
      setTeamsError(error instanceof Error ? error.message : 'Unable to load rescue teams.')
    } finally {
      setTeamsLoading(false)
    }
  }

  const fetchMissions = async () => {
    setMissionsLoading(true)
    setMissionsError('')
    try {
      const response = await fetch(apiUrl('/missions'))
      if (!response.ok) {
        throw new Error(`Mission request failed with status ${response.status}`)
      }

      const data = await response.json()
      setMissions(Array.isArray(data) ? data : Array.isArray(data?.value) ? data.value : [])
    } catch (error) {
      setMissions([])
      setMissionsError(error instanceof Error ? error.message : 'Unable to load missions.')
      setNotice(error instanceof Error ? error.message : 'Unable to load missions.')
    } finally {
      setMissionsLoading(false)
    }
  }

  const fetchDetectionMissionLinks = async () => {
    setDetectionMissionLinksLoading(true)
    setDetectionMissionLinksError('')
    try {
      const response = await fetch(apiUrl('/detection-mission-links?limit=500'))
      const data = await response.json().catch(() => null)
      if (!response.ok) {
        throw new Error(data?.detail || `Detection mission history request failed with status ${response.status}`)
      }
      if (!Array.isArray(data)) {
        throw new Error('Detection mission history returned an invalid response.')
      }
      setDetectionMissionLinks(data)
    } catch (error) {
      setDetectionMissionLinks([])
      setDetectionMissionLinksError(error instanceof Error ? error.message : 'Unable to load detection mission history.')
    } finally {
      setDetectionMissionLinksLoading(false)
    }
  }

  const refreshResourceInventory = async () => {
    try {
      const response = await fetch(apiUrl('/available-resources'))
      if (!response.ok) {
        throw new Error(`Emergency resource request failed with status ${response.status}`)
      }
      const data = await response.json()
      setResources(Array.isArray(data) ? data : Array.isArray(data?.value) ? data.value : [])
      setResourcesError('')
    } catch (error) {
      setResourcesError(error instanceof Error ? error.message : 'Unable to refresh emergency resources.')
    }
  }

  const fetchMissionRanking = async () => {
    setMissionRankingLoading(true)
    setMissionRankingError('')

    try {
      const response = await fetch(apiUrl('/missions/ranked'))
      const data = await response.json().catch(() => null)
      if (!response.ok) {
        throw new Error(data?.detail || `Mission ranking request failed with status ${response.status}`)
      }
      if (!Array.isArray(data?.missions)) {
        throw new Error('Mission ranking response did not contain a ranked mission list.')
      }
      setMissionRanking(data)
    } catch (error) {
      setMissionRanking(null)
      setMissionRankingError(error instanceof Error ? error.message : 'Unable to load mission ranking.')
    } finally {
      setMissionRankingLoading(false)
    }
  }

  const fetchAuditEvents = async (missionId = auditMissionId, offset = auditOffset) => {
    setAuditLoading(true)
    setAuditError('')
    try {
      const data = await requestAuditEventPage(missionId, offset)
      setAuditEvents(Array.isArray(data?.items) ? data.items : [])
      setAuditTotal(Number.isInteger(data?.total) ? data.total : 0)
      setAuditOffset(offset)
    } catch (error) {
      setAuditEvents([])
      setAuditTotal(0)
      setAuditError(error instanceof Error ? error.message : 'Unable to load audit history.')
    } finally {
      setAuditLoading(false)
    }
  }

  const findNearbyFacilities = async () => {
    const mission = missions.find((item) => item.mission_id === nearbyFacilityMissionId)
    if (!mission) return

    setNearbyFacilityLoading(true)
    setNearbyFacilityError('')
    setNearbyFacilityResponse(null)
    setNearbyFacilitySearched(true)
    try {
      const response = await requestNearbyFacilities(mission, nearbyFacilityRadius)
      setNearbyFacilityResponse(response)
    } catch (error) {
      setNearbyFacilityError(
        error instanceof Error ? error.message : 'Unable to search nearby Geoapify facilities.',
      )
    } finally {
      setNearbyFacilityLoading(false)
    }
  }

  useEffect(() => {
    const fetchHospitals = async () => {
      try {
        const response = await fetch(apiUrl('/hospitals'))

        if (!response.ok) {
          throw new Error(`Hospital request failed with status ${response.status}`)
        }

        const data = await response.json()
        setHospitals(data)
      } catch (error) {
        setHospitalsError(error instanceof Error ? error.message : 'Unable to load nearby hospitals.')
      } finally {
        setHospitalsLoading(false)
      }
    }

    const fetchResources = async () => {
      try {
        const response = await fetch(apiUrl('/available-resources'))

        if (!response.ok) {
          throw new Error(`Emergency resource request failed with status ${response.status}`)
        }

        const data = await response.json()
        setResources(Array.isArray(data) ? data : Array.isArray(data.value) ? data.value : [])
      } catch (error) {
        setResources([])
        setResourcesError(error instanceof Error ? error.message : 'Unable to load emergency resources.')
      } finally {
        setResourcesLoading(false)
      }
    }

    let active = true
    fetchHospitals()
    fetchResources()
    requestVehicles()
      .then((nextVehicles) => {
        if (active) updateVehicles(nextVehicles)
      })
      .catch((error) => {
        if (!active) return
        setVehiclesError(error instanceof Error ? error.message : 'Unable to load emergency vehicles.')
      })
      .finally(() => {
        if (active) setVehiclesLoading(false)
      })
    Promise.resolve().then(() => {
      if (!active) return
      fetchMissions()
      fetchMissionRanking()
      fetchDetectionMissionLinks()
    })
    return () => { active = false }
  }, [requestVehicles, updateVehicles])

  useEffect(() => {
    if (activeModule !== 'overview' && activeModule !== 'facilities') return undefined

    return startVehiclePolling({
      load: (signal) => requestVehicles(signal),
      onData: (nextVehicles) => {
        updateVehicles(nextVehicles)
        setVehiclesError('')
        setVehiclesLoading(false)
      },
      onError: (error) => {
        setVehiclesError(error instanceof Error ? error.message : 'Unable to refresh emergency vehicles.')
        setVehiclesLoading(false)
      },
      onTick: setVehicleFreshnessNow,
    })
  }, [activeModule, requestVehicles, updateVehicles])

  useEffect(() => {
    let active = true
    requestAuditEventPage('', 0)
      .then((data) => {
        if (!active) return
        setAuditEvents(Array.isArray(data?.items) ? data.items : [])
        setAuditTotal(Number.isInteger(data?.total) ? data.total : 0)
        setAuditOffset(0)
      })
      .catch((error) => {
        if (!active) return
        setAuditEvents([])
        setAuditTotal(0)
        setAuditError(error instanceof Error ? error.message : 'Unable to load audit history.')
      })
      .finally(() => {
        if (active) setAuditLoading(false)
      })
    return () => { active = false }
  }, [])

  const fetchMissionAllocations = async (missionId) => {
    if (!missionId) {
      setMissionAllocations([])
      setMissionAllocationsError('')
      setMissionAllocationsLoading(false)
      return
    }

    setMissionAllocationsLoading(true)
    setMissionAllocationsError('')

    try {
      const response = await fetch(apiUrl(`/mission/${missionId}/allocations`))

      if (!response.ok) {
        const data = await response.json().catch(() => null)
        throw new Error(data?.detail || `Mission allocation history request failed with status ${response.status}`)
      }

      const data = await response.json()
      setMissionAllocations(Array.isArray(data) ? data : [])
    } catch (error) {
      setMissionAllocations([])
      setMissionAllocationsError(error instanceof Error ? error.message : 'Unable to load mission allocation history.')
    } finally {
      setMissionAllocationsLoading(false)
    }
  }

  useEffect(() => {
    if (!selectedAllocationMissionId) return undefined

    let active = true
    const loadMissionAllocations = async () => {
      try {
        const response = await fetch(apiUrl(`/mission/${selectedAllocationMissionId}/allocations`))
        if (!response.ok) {
          const data = await response.json().catch(() => null)
          throw new Error(data?.detail || `Mission allocation history request failed with status ${response.status}`)
        }

        const data = await response.json()
        if (!active) return
        setMissionAllocations(Array.isArray(data) ? data : [])
        setMissionAllocationsError('')
      } catch (error) {
        if (!active) return
        setMissionAllocations([])
        setMissionAllocationsError(error instanceof Error ? error.message : 'Unable to load mission allocation history.')
      } finally {
        if (active) setMissionAllocationsLoading(false)
      }
    }

    void loadMissionAllocations()
    return () => { active = false }
  }, [selectedAllocationMissionId])

  const handleAction = (action) => setNotice(`${action} queued for command review.`)

  const selectVehicle = (vehicleId) => {
    selectedVehicleIdRef.current = vehicleId
    setSelectedVehicleId(vehicleId)
    const selectedVehicle = vehicles.find((vehicle) => vehicle.vehicle_id === vehicleId)
    if (selectedVehicle) {
      setVehicleStatus(selectedVehicle.status)
    }
    setVehicleUpdateSuccess('')
    setVehicleUpdateError('')
  }

  const clearQuickActionResults = () => {
    setNearestHospitalResult(null)
    setNearestHospitalError('')
    setNearestHospitalLoading(false)
    setNearestVehicleResult(null)
    setNearestVehicleError('')
    setNearestVehicleLoading(false)
    setAllocationResult(null)
    setAllocationError('')
    setAllocationLoading(false)
    setDeploymentResult(null)
    setDeploymentError('')
    setDeploymentSuccess('')
    setDeployLoading(false)
    setRouteResult(null)
    setRouteError('')
    setRouteLoading(false)
    setRiskResult(null)
    setRiskError('')
    setRiskLoading(false)
  }

  const updateVehicleStatus = async () => {
    if (!selectedVehicleId) {
      setVehicleUpdateError('Select a vehicle first.')
      return
    }

    setVehicleUpdateLoading(true)
    setVehicleUpdateSuccess('')
    setVehicleUpdateError('')

    try {
      const response = await fetch(apiUrl(`/vehicles/${encodeURIComponent(selectedVehicleId)}/status`), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ status: vehicleStatus }),
      })
      const data = await response.json().catch(() => null)

      if (!response.ok) {
        throw new Error(data?.detail || `Vehicle status update failed with status ${response.status}`)
      }

      setVehicleUpdateSuccess(`${data.name || data.vehicle_id} status updated successfully.`)
      await fetchVehicles()
    } catch (error) {
      setVehicleUpdateError(error instanceof Error ? error.message : 'Unable to update vehicle status.')
    } finally {
      setVehicleUpdateLoading(false)
    }
  }
  

  const findNearestHospital = async () => {
    navigateTo('facilities')
    clearQuickActionResults()
    const latitude = Number(nearestHospitalLatitude)
    const longitude = Number(nearestHospitalLongitude)

    if (!nearestHospitalLatitude.trim() || !nearestHospitalLongitude.trim() || !Number.isFinite(latitude) || latitude < -90 || latitude > 90 || !Number.isFinite(longitude) || longitude < -180 || longitude > 180) {
      setNearestHospitalError('Enter a valid latitude and longitude.')
      setNearestHospitalResult(null)
      return
    }

    setNearestHospitalLoading(true)
    setNearestHospitalError('')

    try {
      const response = await fetch(apiUrl(`/nearest-hospital?latitude=${encodeURIComponent(latitude)}&longitude=${encodeURIComponent(longitude)}`))

      if (!response.ok) {
        throw new Error(`Nearest hospital request failed with status ${response.status}`)
      }

      const data = await response.json()
      setNearestHospitalResult(data)
      setNotice(`Nearest hospital: ${data.name}.`)
    } catch (error) {
      setNearestHospitalError(error instanceof Error ? error.message : 'Unable to find nearest hospital.')
    } finally {
      setNearestHospitalLoading(false)
    }
  }

  const findNearestVehicle = async () => {
    navigateTo('facilities')
    clearQuickActionResults()
    const latitude = Number(nearestVehicleLatitude)
    const longitude = Number(nearestVehicleLongitude)
    if (!nearestVehicleLatitude.trim() || !nearestVehicleLongitude.trim() || !Number.isFinite(latitude) || latitude < -90 || latitude > 90 || !Number.isFinite(longitude) || longitude < -180 || longitude > 180) {
      setNearestVehicleError('Enter valid coordinates for the vehicle search.')
      setNearestVehicleResult(null)
      return
    }

    setNearestVehicleLoading(true)
    setNearestVehicleError('')

    try {
      const response = await fetch(apiUrl(`/nearest-vehicle?latitude=${encodeURIComponent(latitude)}&longitude=${encodeURIComponent(longitude)}`))

      if (!response.ok) {
        throw new Error(`Nearest vehicle request failed with status ${response.status}`)
      }

      const data = await response.json()
      setNearestVehicleResult(data)
      setNotice(`Nearest vehicle: ${data.registration_number}.`)
    } catch (error) {
      setNearestVehicleError(error instanceof Error ? error.message : 'Unable to find nearest vehicle.')
    } finally {
      setNearestVehicleLoading(false)
    }
  }

  const handleAiRecommendation = (recommendation) => {
    if (deployLoading) {
      setNotice('Wait for the current deployment request to finish before starting an AI handoff.')
      return
    }

    const priorityValues = { 1: 'HIGH', 2: 'MEDIUM', 3: 'LOW' }
    const priority = priorityValues[recommendation?.priority]
    if (!priority) {
      setNotice('The AI response did not contain a supported priority recommendation.')
      return
    }

    setDeploymentForm((currentForm) => ({ ...currentForm, priority }))
    setDeploymentError('')
    setDeploymentSuccess('')
    setDeploymentResult(null)
    setDeploymentTeamId('')
    setTeams([])
    setTeamsError('')
    setTeamSearchPerformed(false)
    setTeamSearchLatitude('')
    setTeamSearchLongitude('')
    setDetectionJson('')
    setDetectionPreview(null)
    setDetectionError('')
    setDetectionConfirmed(false)
    setAiHandoffConfirmed(false)

    const handoffNotice = 'Confirm the real incident details, destination coordinates, and an available rescue team before creating a mission.'
    setAiHandoffNotice(handoffNotice)
    setNotice(`AI recommendation is ready for operator review. ${handoffNotice}`)
    navigateTo('deployment')
  }

  const deployTeam = async () => {
    navigateTo('deployment')
    clearQuickActionResults()
    if (aiHandoffNotice && !aiHandoffConfirmed) {
      setDeploymentError('Confirm the incident details, destination coordinates, and rescue team before creating a mission.')
      return
    }
    const destinationLatitude = Number(deploymentForm.destinationLatitude)
    const destinationLongitude = Number(deploymentForm.destinationLongitude)

    if (!deploymentTeamId) {
      setDeploymentError('Select a rescue team before deploying.')
      return
    }
    if (!deploymentForm.disasterId.trim()) {
      setDeploymentError('Enter a disaster ID before deploying.')
      return
    }
    if (!deploymentForm.destinationLatitude.trim() || !deploymentForm.destinationLongitude.trim()) {
      setDeploymentError('Enter destination latitude and longitude before deploying.')
      return
    }
    if (!Number.isFinite(destinationLatitude) || destinationLatitude < -90 || destinationLatitude > 90 || !Number.isFinite(destinationLongitude) || destinationLongitude < -180 || destinationLongitude > 180) {
      setDeploymentError('Enter a valid destination latitude and longitude.')
      return
    }
    if (detectionPreview && !detectionConfirmed) {
      setDeploymentError('Review the detection and confirm before creating a mission.')
      return
    }

    setDeployLoading(true)
    setDeploymentError('')
    setDeploymentSuccess('')
    setDeploymentResult(null)

    try {
      const response = await fetch(
        detectionPreview
          ? apiUrl('/mission/from-detection')
          : apiUrl('/deploy-team'),
        {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(detectionPreview ? {
          detection: detectionPreview,
          confirmed: detectionConfirmed,
          team_id: deploymentTeamId,
          priority: deploymentForm.priority,
          hospital_id: deploymentForm.hospitalId || null,
          vehicle_id: deploymentForm.vehicleId || null,
        } : {
          team_id: deploymentTeamId,
          disaster_id: deploymentForm.disasterId.trim(),
          destination_latitude: destinationLatitude,
          destination_longitude: destinationLongitude,
          priority: deploymentForm.priority,
          hospital_id: deploymentForm.hospitalId || null,
          vehicle_id: deploymentForm.vehicleId || null,
        }),
      })
      const data = await response.json().catch(() => null)

      if (!response.ok) {
        throw new Error(data?.detail || `Team deployment failed with status ${response.status}`)
      }

      setDeploymentResult(data)
      setSelectedAllocationMissionId(data.mission_id)
      setDeploymentSuccess(`Mission ${data.mission_id} created successfully${detectionPreview ? ` from detection ${detectionPreview.detection_id}` : ''}.`)
      setNotice(`Mission ${data.mission_id} assigned to ${data.team_id}.`)
      setAiHandoffNotice('')
      setAiHandoffConfirmed(false)
      setTeamSearchLatitude(String(data.destination_latitude))
      setTeamSearchLongitude(String(data.destination_longitude))
      if (detectionPreview) {
        setDetectionConfirmed(false)
        setDetectionPreview(null)
        setDetectionJson('')
      }
      await Promise.all([
        fetchAvailableTeams(data.destination_latitude, data.destination_longitude),
        fetchMissions(),
        fetchMissionRanking(),
        fetchVehicles(),
        fetchDetectionMissionLinks(),
      ])
    } catch (error) {
      setDeploymentError(error instanceof Error ? error.message : 'Unable to deploy rescue team.')
    } finally {
      setDeployLoading(false)
    }
  }

  const validateDetectionForPrefill = (input = detectionJson) => {
    setAiHandoffNotice('')
    setAiHandoffConfirmed(false)
    setDetectionError('')
    setDeploymentError('')
    setDeploymentSuccess('')
    setDeploymentResult(null)
    setDetectionConfirmed(false)
    try {
      const candidate = JSON.parse(input)
      if (!candidate || typeof candidate !== 'object' || Array.isArray(candidate)) {
        throw new Error('Detection input must be a JSON object.')
      }
      const supportedFields = new Set([
        'detection_id',
        'disaster_id',
        'disaster_type',
        'latitude',
        'longitude',
        'severity',
        'confidence',
        'evidence',
        'affected_population',
        'critical_infrastructure',
      ])
      const unsupportedFields = Object.keys(candidate).filter((field) => !supportedFields.has(field))
      if (unsupportedFields.length > 0) {
        throw new Error(`Unsupported detection field(s): ${unsupportedFields.join(', ')}.`)
      }
      for (const field of ['detection_id', 'disaster_id', 'disaster_type']) {
        if (typeof candidate[field] !== 'string' || !candidate[field].trim()) {
          throw new Error(`${field} must be a non-empty string.`)
        }
      }
      if (!Number.isFinite(candidate.latitude) || candidate.latitude < -90 || candidate.latitude > 90) {
        throw new Error('latitude must be a number between -90 and 90.')
      }
      if (!Number.isFinite(candidate.longitude) || candidate.longitude < -180 || candidate.longitude > 180) {
        throw new Error('longitude must be a number between -180 and 180.')
      }
      if (!Number.isInteger(candidate.severity) || candidate.severity < 1 || candidate.severity > 5) {
        throw new Error('operator-assessed severity must be a whole number between 1 and 5.')
      }
      if (candidate.confidence !== undefined && (!Number.isFinite(candidate.confidence) || candidate.confidence < 0 || candidate.confidence > 1)) {
        throw new Error('confidence must be a number between 0 and 1.')
      }
      if (candidate.affected_population !== undefined && (!Number.isInteger(candidate.affected_population) || candidate.affected_population < 0)) {
        throw new Error('affected_population must be a non-negative whole number.')
      }
      if (candidate.critical_infrastructure !== undefined && typeof candidate.critical_infrastructure !== 'boolean') {
        throw new Error('critical_infrastructure must be true or false.')
      }
      if (candidate.evidence !== undefined && !Array.isArray(candidate.evidence)) {
        throw new Error('evidence must be a list of detection observations.')
      }
      const evidence = (candidate.evidence || []).map((item, index) => {
        const className = typeof item?.class_name === 'string'
          ? item.class_name.trim()
          : typeof item?.class === 'string' ? item.class.trim() : ''
        if (!className || !Number.isFinite(item.confidence) || item.confidence < 0 || item.confidence > 1) {
          throw new Error(`evidence item ${index + 1} needs a class and confidence from 0 to 1.`)
        }
        if (item.bbox !== undefined && item.bbox !== null && (
          !item.bbox || typeof item.bbox !== 'object' || Array.isArray(item.bbox)
          || ['x1', 'y1', 'x2', 'y2'].some((key) => !Number.isFinite(item.bbox[key]))
        )) {
          throw new Error(`evidence item ${index + 1} has an invalid bounding box.`)
        }
        if (item.track_id !== undefined && item.track_id !== null && !Number.isInteger(item.track_id)) {
          throw new Error(`evidence item ${index + 1} has an invalid track ID.`)
        }
        return {
          class_name: className,
          confidence: item.confidence,
          ...(item.bbox ? { bbox: item.bbox } : {}),
          ...(item.track_id !== undefined ? { track_id: item.track_id } : {}),
        }
      })
      const normalized = {
        ...candidate,
        detection_id: candidate.detection_id.trim(),
        disaster_id: candidate.disaster_id.trim(),
        disaster_type: candidate.disaster_type.trim(),
        evidence,
      }
      setDetectionPreview(normalized)
      setDeploymentForm((currentForm) => ({
        ...currentForm,
        disasterId: normalized.disaster_id,
        destinationLatitude: String(normalized.latitude),
        destinationLongitude: String(normalized.longitude),
      }))
      setTeams([])
      setTeamSearchPerformed(false)
      setDeploymentTeamId('')
      setNotice(`Detection ${normalized.detection_id} validated. Review model evidence and operator-assessed severity, then explicitly confirm mission creation.`)
      return true
    } catch (error) {
      setDetectionPreview(null)
      setDetectionError(error instanceof Error ? error.message : 'Detection JSON is invalid.')
      return false
    }
  }

  const allocateResource = () => navigateTo('resources')

  const assessMissionReadiness = async () => {
    const requirements = resourceTypes
      .filter((type) => readinessRequirements[type].included)
      .map((type) => ({
        resource_type: type,
        quantity: Number(readinessRequirements[type].quantity),
      }))

    if (!readinessMissionId) {
      setReadinessError('Select a mission before assessing resource readiness.')
      return
    }
    const readinessMission = missions.find((mission) => mission.mission_id === readinessMissionId)
    if (readinessMission && ['COMPLETED', 'CANCELLED'].includes(readinessMission.status)) {
      setReadinessError('Resource readiness cannot be assessed for a terminal mission.')
      return
    }
    if (requirements.length === 0) {
      setReadinessError('Select at least one explicit resource requirement.')
      setReadinessAssessment(null)
      return
    }
    if (requirements.some((item) => !Number.isInteger(item.quantity) || item.quantity < 1)) {
      setReadinessError('Enter a positive whole-number quantity for each selected resource type.')
      setReadinessAssessment(null)
      return
    }

    setReadinessLoading(true)
    setReadinessError('')
    setReadinessAssessment(null)
    try {
      const response = await fetch(apiUrl('/assess-resource-readiness-for-mission'), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ mission_id: readinessMissionId, requirements }),
      })
      const data = await response.json().catch(() => null)
      if (!response.ok) {
        throw new Error(data?.detail?.message || data?.detail || `Readiness assessment failed with status ${response.status}`)
      }
      setReadinessAssessment(data)
    } catch (error) {
      setReadinessError(error instanceof Error ? error.message : 'Unable to assess mission resource readiness.')
    } finally {
      setReadinessLoading(false)
    }
  }

  const recommendResources = async () => {
    const latitude = Number(recommendationLatitude)
    const longitude = Number(recommendationLongitude)
    const severity = Number(recommendationSeverity)
    const quantity = recommendationQuantity === '' ? undefined : Number(recommendationQuantity)

    if (recommendationQuantity !== '' && (!Number.isInteger(quantity) || quantity < 1)) {
      setRecommendationError('Enter a positive whole-number minimum quantity.')
      setRecommendedResources([])
      setRecommendationContext(null)
      return
    }
    const recommendationMission = missions.find((mission) => mission.mission_id === recommendationMissionId)
    if (recommendationMission && ['COMPLETED', 'CANCELLED'].includes(recommendationMission.status)) {
      setRecommendationError('Resources cannot be recommended for a terminal mission.')
      setRecommendedResources([])
      setRecommendationContext(null)
      return
    }

    if (!recommendationMissionId && (!recommendationDisasterId.trim() || !recommendationDisasterType.trim())) {
      setRecommendationError('Enter the verified disaster ID and type for a location-based recommendation.')
      setRecommendedResources([])
      setRecommendationContext(null)
      return
    }
    if (!recommendationMissionId && (!recommendationLatitude.trim() || !recommendationLongitude.trim() || !Number.isFinite(latitude) || latitude < -90 || latitude > 90 || !Number.isFinite(longitude) || longitude < -180 || longitude > 180)) {
      setRecommendationError('Enter valid verified coordinates.')
      setRecommendedResources([])
      setRecommendationContext(null)
      return
    }
    if (!recommendationMissionId && (!Number.isInteger(severity) || severity < 1 || severity > 5)) {
      setRecommendationError('Enter a whole-number severity from 1 to 5.')
      setRecommendedResources([])
      setRecommendationContext(null)
      return
    }
    if (recommendationLoading) return

    setRecommendationLoading(true)
    setRecommendationError('')

    try {
      const response = await fetch(apiUrl(`/${recommendationMissionId ? 'recommend-resources-for-mission' : 'allocate-resource'}`), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(recommendationMissionId ? {
          mission_id: recommendationMissionId,
          ...(recommendationType ? { resource_type: recommendationType } : {}),
          ...(quantity !== undefined ? { quantity } : {}),
        } : {
          disaster_id: recommendationDisasterId.trim(),
          disaster_type: recommendationDisasterType.trim(),
          latitude,
          longitude,
          severity,
          required_specialization: null,
          ...(recommendationType ? { resource_type: recommendationType } : {}),
        }),
      })

      const data = await response.json().catch(() => null)
      if (!response.ok) {
        throw new Error(data?.detail?.message || data?.detail || `Resource recommendation failed with status ${response.status}`)
      }

      setRecommendedResources(Array.isArray(data?.recommended_resources) ? data.recommended_resources : [])
      setRecommendationContext(data?.mission_id ? data : null)
    } catch (error) {
      setRecommendedResources([])
      setRecommendationContext(null)
      setRecommendationError(error instanceof Error ? error.message : 'Unable to recommend emergency resources.')
    } finally {
      setRecommendationLoading(false)
    }
  }

  const allocateResourceInventory = async () => {
    const selectedResource = resources.find((resource) => String(resource.resource_id) === selectedResourceId)
    const quantity = Number(allocationQuantity)

    if (!selectedResource) {
      setInventoryAllocationError('Select a resource before allocating.')
      return
    }

    if (!Number.isInteger(quantity) || quantity < 1 || quantity > selectedResource.available_quantity) {
      setInventoryAllocationError(`Enter a quantity from 1 to ${selectedResource.available_quantity}.`)
      return
    }

    setInventoryAllocationLoading(true)
    setInventoryAllocationError('')
    setInventoryAllocationResult(null)

    try {
      const response = await fetch(apiUrl('/allocate-resource-inventory'), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          resource_id: selectedResourceId,
          quantity,
        }),
      })
      const data = await response.json().catch(() => null)

      if (!response.ok) {
        throw new Error(data?.detail || `Inventory allocation request failed with status ${response.status}`)
      }

      setResources((currentResources) => currentResources.map((resource) => (
        resource.resource_id === data.resource_id ? data : resource
      )))
      setAllocationQuantity('')
      setInventoryAllocationResult({ resourceName: data.name || selectedResource.name, quantity })
    } catch (error) {
      setInventoryAllocationError(error instanceof Error ? error.message : 'Unable to allocate resource inventory.')
    } finally {
      setInventoryAllocationLoading(false)
    }
  }

  const allocateResourceToMission = async () => {
    const selectedResource = resources.find((resource) => String(resource.resource_id) === selectedResourceId)
    const quantity = Number(allocationQuantity)
    const mission = missions.find((item) => item.mission_id === selectedAllocationMissionId)

    if (missionAllocationLoading || missionUpdatingId) return

    if (!selectedAllocationMissionId) {
      setMissionAllocationError('Select a mission before allocating.')
      return
    }
    if (mission && ['COMPLETED', 'CANCELLED'].includes(mission.status)) {
      setMissionAllocationError('Resources cannot be allocated to a terminal mission.')
      return
    }

    if (!selectedResource) {
      setMissionAllocationError('Select a resource before allocating.')
      return
    }

    if (!Number.isInteger(quantity) || quantity < 1 || quantity > selectedResource.available_quantity) {
      setMissionAllocationError(`Enter a quantity from 1 to ${selectedResource.available_quantity}.`)
      return
    }

    setMissionAllocationLoading(true)
    setMissionAllocationError('')
    setMissionAllocationResult(null)

    try {
      const response = await fetch(apiUrl('/allocate-resource-to-mission'), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          mission_id: selectedAllocationMissionId,
          resource_id: selectedResourceId,
          quantity,
        }),
      })
      const data = await response.json().catch(() => null)

      if (!response.ok) {
        throw new Error(data?.detail || `Mission resource allocation request failed with status ${response.status}`)
      }

      setResources((currentResources) => currentResources.map((resource) => (
        String(resource.resource_id) === String(data.resource_id)
          ? { ...resource, available_quantity: resource.available_quantity - data.quantity }
          : resource
      )))
      setAllocationQuantity('')
      setMissionAllocationResult(data)
      await Promise.all([
        fetchMissionAllocations(selectedAllocationMissionId),
        refreshResourceInventory(),
        readinessRequirements && Object.values(readinessRequirements).some((item) => item.included)
          ? assessMissionReadiness()
          : Promise.resolve(),
      ])
    } catch (error) {
      setMissionAllocationError(error instanceof Error ? error.message : 'Unable to allocate resource to mission.')
    } finally {
      setMissionAllocationLoading(false)
    }
  }

  const releaseResourceAllocation = async (allocationId) => {
    setReleasingAllocationId(allocationId)
    setAllocationReleaseError('')

    try {
      const response = await fetch(apiUrl('/release-resource-allocation'), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ allocation_id: allocationId }),
      })
      const data = await response.json().catch(() => null)

      if (!response.ok) {
        throw new Error(data?.detail || `Resource release request failed with status ${response.status}`)
      }

      setResources((currentResources) => currentResources.map((resource) => (
        String(resource.resource_id) === String(data.resource_id)
          ? { ...resource, available_quantity: resource.available_quantity + data.quantity }
          : resource
      )))
      await Promise.all([
        fetchMissionAllocations(selectedAllocationMissionId),
        refreshResourceInventory(),
        Object.values(readinessRequirements).some((item) => item.included)
          ? assessMissionReadiness()
          : Promise.resolve(),
      ])
    } catch (error) {
      setAllocationReleaseError(error instanceof Error ? error.message : 'Unable to release resource allocation.')
    } finally {
      setReleasingAllocationId('')
    }
  }

  const cancelResourceAllocation = async (allocationId) => {
    setCancellingAllocationId(allocationId)
    setAllocationCancellationError('')

    try {
      const response = await fetch(apiUrl('/cancel-resource-allocation'), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ allocation_id: allocationId }),
      })
      const data = await response.json().catch(() => null)

      if (!response.ok) {
        throw new Error(data?.detail || `Resource cancellation request failed with status ${response.status}`)
      }

      setMissionAllocations((currentAllocations) => currentAllocations.map((allocation) => (
        allocation.allocation_id === data.allocation_id
          ? { ...allocation, status: data.status }
          : allocation
      )))
      await Promise.all([
        fetchMissionAllocations(selectedAllocationMissionId),
        refreshResourceInventory(),
        Object.values(readinessRequirements).some((item) => item.included)
          ? assessMissionReadiness()
          : Promise.resolve(),
      ])
    } catch (error) {
      setAllocationCancellationError(error instanceof Error ? error.message : 'Unable to cancel resource allocation.')
    } finally {
      setCancellingAllocationId('')
    }
  }

  const optimizeRoute = () => navigateTo('facilities')

  const calculateRiskPriority = async () => {
    const latitude = Number(riskForm.latitude)
    const longitude = Number(riskForm.longitude)
    const severity = Number(riskForm.severity)
    const affectedPopulation = Number(riskForm.affectedPopulation)
    if (!riskForm.disasterId.trim() || !riskForm.disasterType.trim()) {
      setRiskError('Enter the verified disaster ID and type.')
      return
    }
    if (!riskForm.latitude.trim() || !riskForm.longitude.trim() || !Number.isFinite(latitude) || latitude < -90 || latitude > 90 || !Number.isFinite(longitude) || longitude < -180 || longitude > 180) {
      setRiskError('Enter valid verified latitude and longitude.')
      return
    }
    if (!Number.isInteger(severity) || severity < 1 || severity > 5) {
      setRiskError('Enter a whole-number severity from 1 to 5.')
      return
    }
    if (!riskForm.affectedPopulation.trim() || !Number.isInteger(affectedPopulation) || affectedPopulation < 0) {
      setRiskError('Enter a non-negative whole-number affected population.')
      return
    }
    if (riskLoading) return

    setRiskLoading(true)
    setRiskError('')
    setRiskResult(null)

    try {
      const response = await fetch(apiUrl('/risk-priority'), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          disaster_id: riskForm.disasterId.trim(),
          disaster_type: riskForm.disasterType.trim(),
          latitude,
          longitude,
          severity,
          affected_population: affectedPopulation,
          critical_infrastructure: riskForm.criticalInfrastructure,
        }),
      })
      const data = await response.json().catch(() => null)

      if (!response.ok) {
        throw new Error(data?.detail || `Risk priority request failed with status ${response.status}`)
      }
      setRiskResult(data)
      setNotice(`Risk priority calculated for ${data.disaster_id}: ${data.priority_level}, score ${data.risk_score}.`)
      await fetchMissionRanking()
    } catch (error) {
      setRiskError(error instanceof Error ? error.message : 'Unable to calculate risk priority.')
    } finally {
      setRiskLoading(false)
    }
  }

  const planRescueRoute = async () => {
    const originLatitude = Number(routePlanningForm.originLatitude)
    const originLongitude = Number(routePlanningForm.originLongitude)
    const destinationLatitude = Number(routePlanningForm.destinationLatitude)
    const destinationLongitude = Number(routePlanningForm.destinationLongitude)
    const validLatitude = (value) => Number.isFinite(value) && value >= -90 && value <= 90
    const validLongitude = (value) => Number.isFinite(value) && value >= -180 && value <= 180
    if (!routePlanningForm.originLatitude.trim() || !routePlanningForm.originLongitude.trim() || !routePlanningForm.destinationLatitude.trim() || !routePlanningForm.destinationLongitude.trim() || !validLatitude(originLatitude) || !validLongitude(originLongitude) || !validLatitude(destinationLatitude) || !validLongitude(destinationLongitude)) {
      setRoutePlanningError('Enter valid origin and destination coordinates.')
      setRoutePlanningResult(null)
      return
    }

    setRoutePlanningLoading(true)
    setRoutePlanningError('')
    setRoutePlanningResult(null)
    try {
      const response = await fetch(apiUrl('/calculate-route'), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          origin_latitude: originLatitude,
          origin_longitude: originLongitude,
          destination_latitude: destinationLatitude,
          destination_longitude: destinationLongitude,
        }),
      })
      const data = await response.json().catch(() => null)
      if (!response.ok) {
        throw new Error(data?.detail || `Route planning request failed with status ${response.status}`)
      }
      setRoutePlanningResult(data)
    } catch (error) {
      setRoutePlanningResult(null)
      setRoutePlanningError(error instanceof Error ? error.message : 'Unable to plan rescue route.')
    } finally {
      setRoutePlanningLoading(false)
    }
  }

  const updateMissionStatus = async (missionId, newStatus) => {
    if (missionUpdatingId) return

    setMissionUpdatingId(missionId)
    setMissionStatusFeedback(null)

    try {
      const response = await fetch(apiUrl(`/mission/${missionId}/status`), {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ status: newStatus }),
      })

      if (!response.ok) {
        const data = await response.json().catch(() => null)
        throw new Error(data?.detail || `Mission update failed with status ${response.status}`)
      }

      const updatedMission = await response.json()
      setMissions((currentMissions) => currentMissions.map((mission) => (
        mission.mission_id === missionId ? updatedMission : mission
      )))
      setDeploymentResult((currentMission) => currentMission?.mission_id === missionId ? updatedMission : currentMission)
      setNotice(`Mission ${missionId} updated to ${newStatus}.`)
      setMissionStatusFeedback({
        type: 'success',
        message: `Mission ${missionId} updated to ${newStatus}.`,
      })
      if (['COMPLETED', 'CANCELLED'].includes(updatedMission.status)) {
        setReadinessAssessment(null)
        setRecommendedResources([])
        setRecommendationContext(null)
      } else if (Object.values(readinessRequirements).some((item) => item.included)) {
        await assessMissionReadiness()
      }
      await Promise.all([
        fetchMissions(),
        fetchAvailableTeams(),
        fetchMissionRanking(),
        fetchVehicles(),
        fetchMissionAllocations(missionId),
        refreshResourceInventory(),
        fetchAuditEvents(),
      ])
    } catch (error) {
      const message = error instanceof Error ? error.message : 'Unable to update mission status.'
      setMissionStatusFeedback({ type: 'error', message })
      setNotice(message)
    } finally {
      setMissionUpdatingId('')
    }
  }

  const selectedResource = resources.find((resource) => String(resource.resource_id) === selectedResourceId)
  const selectedMission = missions.find((mission) => mission.mission_id === selectedAllocationMissionId)
    || (deploymentResult?.mission_id === selectedAllocationMissionId ? deploymentResult : null)
  const selectedDetectionLink = detectionMissionLinks.find(
    (link) => link.mission_id === selectedMission?.mission_id,
  )
  const inventoryQuantity = Number(allocationQuantity)
  const inventoryAllocationDisabled = inventoryAllocationLoading
    || !selectedResource
    || !Number.isInteger(inventoryQuantity)
    || inventoryQuantity < 1
    || inventoryQuantity > selectedResource.available_quantity
  const missionAllocationDisabled = missionAllocationLoading
    || !selectedAllocationMissionId
    || ['COMPLETED', 'CANCELLED'].includes(selectedMission?.status)
    || Boolean(missionUpdatingId || releasingAllocationId || cancellingAllocationId)
    || !selectedResource
    || !Number.isInteger(inventoryQuantity)
    || inventoryQuantity < 1
    || inventoryQuantity > selectedResource.available_quantity

  const selectWorkflowMission = (missionId) => {
    setSelectedAllocationMissionId(missionId)
    setReadinessMissionId(missionId)
    setRecommendationMissionId(missionId)
    setReadinessAssessment(null)
    setReadinessError('')
    setRecommendedResources([])
    setRecommendationContext(null)
    setRecommendationError('')
    setMissionAllocationError('')
    setMissionAllocationResult(null)
  }

  useEffect(() => () => {
    if (imagePreviewUrl) URL.revokeObjectURL(imagePreviewUrl)
  }, [imagePreviewUrl])

  const clearSegmentation = () => {
    segmentationRequestId.current += 1
    setSegmentationLoading(false)
    setSegmentationError('')
    setSegmentationResult(null)
    setSegmentationMaskVisibility({})
  }

  const handleImageSelection = (event) => {
    const file = event.currentTarget.files?.[0]
    clearSegmentation()
    setImageUploadError('')
    setImageUploadResult(null)
    setImageClassificationError('')
    setImageClassificationResult(null)
    setObjectDetectionError('')
    setObjectDetectionModelUnavailable(false)
    setObjectDetectionResult(null)
    setObjectDetectionCoordinatesSupplied(false)
    setObjectDetectionLatitude('')
    setObjectDetectionLongitude('')
    setObjectDetectionLocation('')
    setHandoffDisasterId('')
    setHandoffDisasterType('')
    setHandoffSeverity('')
    setImagePreviewError(false)
    if (!file) {
      setSelectedImage(null)
      setImagePreviewUrl('')
      return
    }
    const hasSupportedExtension = /\.(jpg|jpeg|png|tif|tiff)$/i.test(file.name)
    if (!hasSupportedExtension || !acceptedImageTypes.has(file.type.toLowerCase())) {
      setSelectedImage(null)
      setImagePreviewUrl('')
      setImageUploadError('Choose a JPG, PNG, or TIFF image with a supported image MIME type.')
      event.currentTarget.value = ''
      return
    }
    setImagePreviewUrl(URL.createObjectURL(file))
    setSelectedImage(file)
  }

  const resetImageWorkflow = () => {
    if (imageUploadLoading || imageClassificationLoading) return
    clearSegmentation()
    if (imagePreviewUrl) URL.revokeObjectURL(imagePreviewUrl)
    setSelectedImage(null)
    setImagePreviewUrl('')
    setImagePreviewError(false)
    setImageUploadError('')
    setImageUploadResult(null)
    setImageClassificationError('')
    setImageClassificationResult(null)
    setObjectDetectionError('')
    setObjectDetectionModelUnavailable(false)
    setObjectDetectionResult(null)
    setObjectDetectionCoordinatesSupplied(false)
    setObjectDetectionLatitude('')
    setObjectDetectionLongitude('')
    setObjectDetectionLocation('')
    setHandoffDisasterId('')
    setHandoffDisasterType('')
    setHandoffSeverity('')
    if (imageInputRef.current) imageInputRef.current.value = ''
  }

  const uploadSelectedImage = async (event) => {
    event.preventDefault()
    if (!selectedImage || imageUploadLoading) return
    clearSegmentation()
    setImageUploadLoading(true)
    setImageUploadError('')
    setImageUploadResult(null)
    setImageClassificationError('')
    setImageClassificationResult(null)
    setObjectDetectionError('')
    setObjectDetectionModelUnavailable(false)
    setObjectDetectionResult(null)
    setObjectDetectionCoordinatesSupplied(false)
    setHandoffDisasterId('')
    setHandoffDisasterType('')
    setHandoffSeverity('')
    const formData = new FormData()
    formData.append('file', selectedImage)
    try {
      const response = await fetch(apiUrl('/upload-image'), { method: 'POST', body: formData })
      const data = await response.json().catch(() => null)
      if (!response.ok) {
        const detail = typeof data?.detail === 'string' ? data.detail : typeof data?.message === 'string' ? data.message : `Image upload failed with status ${response.status}.`
        throw new Error(detail)
      }
      if (typeof data?.asset_id !== 'string' || typeof data.filename !== 'string' || !Number.isFinite(data.bytes)) {
        throw new Error('The upload service returned an incomplete image response.')
      }
      setImageUploadResult({ assetId: data.asset_id, filename: data.filename, bytes: data.bytes })
    } catch (error) {
      setImageUploadError(error instanceof TypeError
        ? `Could not connect to the image upload service. ${error.message}`
        : error instanceof Error ? error.message : 'The image could not be uploaded.')
    } finally {
      setImageUploadLoading(false)
    }
  }

  const handleVideoSelection = (event) => {
    const file = event.currentTarget.files?.[0]
    setSelectedVideo(null)
    setVideoAssetId('')
    setVideoError('')
    setVideoTrackingResult(null)

    if (!file) return
    if (!/\.(mp4|mov|avi)$/i.test(file.name)) {
      setVideoError('Choose a video with an MP4, MOV, or AVI extension.')
      event.currentTarget.value = ''
      return
    }

    setSelectedVideo(file)
  }

  const videoResponseError = (data, fallback) => {
    const detail = data?.detail ?? data?.message
    if (typeof detail === 'string') return detail
    if (detail !== undefined && detail !== null) {
      return JSON.stringify(detail) || fallback
    }
    return fallback
  }

  const uploadSelectedVideo = async () => {
    if (!selectedVideo || videoUploadLoading || videoTrackingLoading) return

    setVideoUploadLoading(true)
    setVideoError('')
    setVideoAssetId('')
    setVideoTrackingResult(null)
    const formData = new FormData()
    formData.append('file', selectedVideo)

    try {
      const response = await fetch(apiUrl('/upload-video'), {
        method: 'POST',
        body: formData,
      })
      const data = await response.json().catch(() => null)
      if (!response.ok) {
        throw new Error(videoResponseError(data, `Video upload failed with status ${response.status}.`))
      }
      if (typeof data?.asset_id !== 'string' || !data.asset_id.trim()) {
        throw new Error('The video upload service returned an incomplete response.')
      }
      setVideoAssetId(data.asset_id)
    } catch (error) {
      setVideoError(error instanceof TypeError
        ? `Could not connect to the video upload service. ${error.message}`
        : error instanceof Error ? error.message : 'The video could not be uploaded.')
    } finally {
      setVideoUploadLoading(false)
    }
  }

  const runVideoTracking = async () => {
    if (!videoAssetId || videoUploadLoading || videoTrackingLoading) return

    const maxFrames = Number(videoMaxFrames)
    if (!Number.isInteger(maxFrames) || maxFrames < 1 || maxFrames > 3000) {
      setVideoError('Maximum frames must be a whole number between 1 and 3000.')
      setVideoTrackingResult(null)
      return
    }

    setVideoTrackingLoading(true)
    setVideoError('')
    setVideoTrackingResult(null)

    try {
      const response = await fetch(apiUrl('/track'), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ asset_id: videoAssetId, max_frames: maxFrames }),
      })
      const data = await response.json().catch(() => null)
      if (!response.ok) {
        throw new Error(videoResponseError(data, `Video tracking failed with status ${response.status}.`))
      }
      if (
        !data || typeof data !== 'object' || Array.isArray(data)
        || !Number.isInteger(data.frames_processed)
        || !Number.isInteger(data.frames_with_detections)
        || !Number.isInteger(data.unique_tracks)
        || !Array.isArray(data.detections)
      ) {
        throw new Error('The tracking service returned an incomplete response.')
      }
      setVideoTrackingResult(data)
    } catch (error) {
      setVideoError(error instanceof TypeError
        ? `Could not connect to the video tracking service. ${error.message}`
        : error instanceof Error ? error.message : 'Video tracking could not be completed.')
    } finally {
      setVideoTrackingLoading(false)
    }
  }

  const clearVideoWorkflow = () => {
    if (videoUploadLoading || videoTrackingLoading) return
    setSelectedVideo(null)
    setVideoAssetId('')
    setVideoError('')
    setVideoTrackingResult(null)
    setVideoMaxFrames('90')
    if (videoInputRef.current) videoInputRef.current.value = ''
  }

  const classifyUploadedImage = async () => {
    if (!imageUploadResult?.assetId || imageClassificationLoading) return
    setImageClassificationLoading(true)
    setImageClassificationError('')
    setImageClassificationResult(null)
    try {
      const response = await fetch(apiUrl('/classify-image'), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ asset_id: imageUploadResult.assetId }),
      })
      const data = await response.json().catch(() => null)
      if (!response.ok) {
        const detail = typeof data?.detail === 'string'
          ? data.detail
          : `Image classification failed with status ${response.status}.`
        throw new Error(detail)
      }
      if (
        typeof data?.predicted_class !== 'string'
        || !Number.isFinite(data.confidence)
        || typeof data.probabilities !== 'object'
        || data.probabilities === null
        || Array.isArray(data.probabilities)
        || typeof data.note !== 'string'
      ) {
        throw new Error('The classification service returned an incomplete image response.')
      }
      setImageClassificationResult({
        predictedClass: data.predicted_class,
        confidence: data.confidence,
        probabilities: data.probabilities,
        note: data.note,
      })
    } catch (error) {
      setImageClassificationError(error instanceof TypeError
        ? `Could not connect to the image classification service. ${error.message}`
        : error instanceof Error ? error.message : 'The image could not be classified.')
    } finally {
      setImageClassificationLoading(false)
    }
  }

  const runSegmentation = async () => {
    const assetId = imageUploadResult?.assetId?.trim()
    if (!assetId || segmentationLoading) return

    const requestId = ++segmentationRequestId.current
    setSegmentationLoading(true)
    setSegmentationError('')
    setSegmentationResult(null)
    setSegmentationMaskVisibility({})

    try {
      const response = await fetch(apiUrl('/segment'), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ asset_id: assetId }),
      })
      const data = await response.json().catch(() => null)
      if (requestId !== segmentationRequestId.current) return
      if (!response.ok) {
        throw new Error(typeof data?.detail === 'string'
          ? data.detail
          : `Segmentation request failed with status ${response.status}.`)
      }
      if (data === null) {
        throw new Error('The segmentation service returned invalid JSON.')
      }

      const validated = validateSegmentationResponse(data)
      setSegmentationResult({ assetId, ...validated })
      setSegmentationMaskVisibility(Object.fromEntries(data.masks.map((_, index) => [index, true])))
    } catch (error) {
      if (requestId !== segmentationRequestId.current) return
      setSegmentationResult(null)
      setSegmentationError(error instanceof TypeError
        ? `Could not connect to the segmentation service. ${error.message}`
        : error instanceof Error ? error.message : 'Segmentation could not be completed.')
    } finally {
      if (requestId === segmentationRequestId.current) setSegmentationLoading(false)
    }
  }

  const toggleSegmentationMask = (maskIndex) => {
    setSegmentationMaskVisibility((currentVisibility) => ({
      ...currentVisibility,
      [maskIndex]: !currentVisibility[maskIndex],
    }))
  }

  const runObjectDetection = async () => {
    if (!imageUploadResult?.assetId || objectDetectionLoading) return

    const latitudeText = objectDetectionLatitude.trim()
    const longitudeText = objectDetectionLongitude.trim()
    if (Boolean(latitudeText) !== Boolean(longitudeText)) {
      setObjectDetectionError('Enter both incident coordinates, or leave both blank.')
      setObjectDetectionResult(null)
      return
    }

    const coordinatesSupplied = Boolean(latitudeText && longitudeText)
    const latitude = Number(latitudeText)
    const longitude = Number(longitudeText)
    if (coordinatesSupplied && (
      !Number.isFinite(latitude) || latitude < -90 || latitude > 90
      || !Number.isFinite(longitude) || longitude < -180 || longitude > 180
    )) {
      setObjectDetectionError('Enter a latitude from -90 to 90 and longitude from -180 to 180.')
      setObjectDetectionResult(null)
      return
    }

    const payload = {
      asset_id: imageUploadResult.assetId,
      ...(coordinatesSupplied ? { coordinates: { lat: latitude, lng: longitude } } : {}),
      ...(objectDetectionLocation.trim() ? { location: objectDetectionLocation.trim() } : {}),
    }

    setObjectDetectionLoading(true)
    setObjectDetectionError('')
    setObjectDetectionModelUnavailable(false)
    setObjectDetectionResult(null)
    setObjectDetectionCoordinatesSupplied(false)
    setHandoffDisasterId('')
    setHandoffDisasterType('')
    setHandoffSeverity('')

    try {
      const response = await fetch(apiUrl('/detect'), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      })
      const data = await response.json().catch(() => null)
      if (!response.ok) {
        if (response.status === 503) {
          setObjectDetectionModelUnavailable(true)
          throw new Error('The object-detection model is unavailable. Check the backend configuration and try again.')
        }
        const detail = typeof data?.detail === 'string' ? data.detail : `Object detection failed with status ${response.status}.`
        throw new Error(detail)
      }
      if (
        !data || typeof data !== 'object' || Array.isArray(data)
        || typeof data.incident_id !== 'string'
        || typeof data.disaster !== 'string'
        || typeof data.coordinates !== 'object'
        || data.coordinates === null
      ) {
        throw new Error('The object-detection service returned an incomplete incident response.')
      }
      setObjectDetectionResult(data)
      setObjectDetectionCoordinatesSupplied(coordinatesSupplied)
      setHandoffDisasterType(data.disaster === 'Unclassified objects detected' ? '' : data.disaster)
      await Promise.all([fetchDetectionHistory(), fetchDetectionHeatmap()])
    } catch (error) {
      setObjectDetectionError(error instanceof TypeError
        ? `Could not connect to the object-detection service. ${error.message}`
        : error instanceof Error ? error.message : 'Object detection could not be completed.')
    } finally {
      setObjectDetectionLoading(false)
    }
  }

  const fetchDetectionHistory = async () => {
    setDetectionHistoryLoading(true)
    setDetectionHistoryError('')
    try {
      const response = await fetch(apiUrl('/detections?limit=100'))
      const data = await response.json().catch(() => null)
      if (!response.ok) {
        throw new Error(typeof data?.detail === 'string' ? data.detail : `Detection history request failed with status ${response.status}.`)
      }
      if (!Array.isArray(data)) {
        throw new Error('The detection history service returned an invalid response.')
      }
      setDetectionHistory(data)
    } catch (error) {
      setDetectionHistory([])
      setDetectionHistoryError(error instanceof Error ? error.message : 'Unable to load detection history.')
    } finally {
      setDetectionHistoryLoading(false)
    }
  }

  const fetchDetectionHeatmap = async () => {
    setDetectionHeatmapLoading(true)
    setDetectionHeatmapError('')
    try {
      const response = await fetch(apiUrl('/heatmap'))
      const data = await response.json().catch(() => null)
      if (!response.ok) {
        throw new Error(typeof data?.detail === 'string' ? data.detail : `Detection location request failed with status ${response.status}.`)
      }
      if (data?.type !== 'FeatureCollection' || !Array.isArray(data.features)) {
        throw new Error('The detection location service returned invalid GeoJSON.')
      }
      setDetectionHeatmapFeatures(data.features)
    } catch (error) {
      setDetectionHeatmapFeatures([])
      setDetectionHeatmapError(error instanceof Error ? error.message : 'Unable to load detection locations.')
    } finally {
      setDetectionHeatmapLoading(false)
    }
  }

  const prepareDetectionMissionHandoff = () => {
    const latitude = objectDetectionResult?.coordinates?.lat
    const longitude = objectDetectionResult?.coordinates?.lng
    if (
      !objectDetectionResult
      || !objectDetectionCoordinatesSupplied
      || !hasValidIncidentCoordinates(latitude, longitude)
      || !handoffDisasterId.trim()
      || !handoffDisasterType.trim()
      || !Number.isInteger(Number(handoffSeverity))
    ) return
    const detection = {
      detection_id: objectDetectionResult.incident_id,
      disaster_id: handoffDisasterId.trim(),
      disaster_type: handoffDisasterType.trim(),
      latitude,
      longitude,
      severity: Number(handoffSeverity),
      ...(objectDetectionResult.confidence !== undefined ? { confidence: objectDetectionResult.confidence } : {}),
      evidence: (objectDetectionResult.detected_objects || []).map((object) => ({
        class_name: object.class ?? object.class_name,
        confidence: object.confidence,
        ...(object.bbox ? { bbox: object.bbox } : {}),
        ...(object.track_id !== undefined && object.track_id !== null ? { track_id: object.track_id } : {}),
      })),
    }
    const adapterJson = JSON.stringify(detection, null, 2)
    setDetectionJson(adapterJson)
    if (!validateDetectionForPrefill(adapterJson)) return
    setTeamSearchLatitude(String(detection.latitude))
    setTeamSearchLongitude(String(detection.longitude))
    fetchAvailableTeams(detection.latitude, detection.longitude)
    setNotice('Detection prepared for mission review. Verify the disaster ID and incident details, select an available team, and confirm before creating a mission.')
    navigateTo('deployment')
  }

  useEffect(() => {
    if (activeModule !== 'analysis') return
    fetchDetectionHistory()
    fetchDetectionHeatmap()
  }, [activeModule])

  const navigateTo = (moduleId) => {
    const workspaceByModule = {
      dashboard: 'overview',
      deployment: 'missions',
      allocation: 'resources',
      hospital: 'facilities',
      route: 'facilities',
      teams: 'missions',
      vehicles: 'facilities',
    }
    setActiveModule(workspaceByModule[moduleId] || moduleId)
    setSidebarOpen(false)
    window.scrollTo({ top: 0, behavior: 'smooth' })
  }

  return (
    <main className="app-shell">
      <header className="topbar"><div className="brand-lockup"><div className="brand-mark"><Icon>✦</Icon></div><div><strong>GeoGuardian <em>AI</em></strong><span>Emergency Rescue Command Center</span></div></div><div className="topbar-meta"><div className="command-time"><span className="live-clock">LOCAL CLOCK</span><strong>{currentClock}</strong><small>{currentDate}</small></div><div className="system-status status-unverified"><span><small>SYSTEM HEALTH</small>Not assessed</span></div><button className="profile-button" type="button" aria-label="Open user profile">AC<span>▾</span></button></div></header>
      <div className="workspace-shell">
        <button className="sidebar-toggle" type="button" aria-expanded={sidebarOpen} aria-controls="command-sidebar" onClick={() => setSidebarOpen((open) => !open)}><Icon>☰</Icon> Workspaces</button>
        {sidebarOpen && <button className="sidebar-scrim" type="button" aria-label="Close workspace navigation" onClick={() => setSidebarOpen(false)} />}
        <aside id="command-sidebar" className={`command-sidebar ${sidebarOpen ? 'open' : ''}`} aria-label="Main navigation">
          <div className="sidebar-heading"><span className="eyebrow">WORKSPACES</span><strong>Response Desk</strong></div>
          <nav aria-label="Workspaces">{workspaceNavigationItems.map((item) => <button key={item.id} type="button" className={`sidebar-link ${activeModule === item.id ? 'active' : ''}`} aria-current={activeModule === item.id ? 'page' : undefined} onClick={() => navigateTo(item.id)}><Icon>{item.icon}</Icon><span>{item.label}</span></button>)}</nav>
          <div className="sidebar-note">Recommendations are advisory. Confirm incident details and operational data before action.</div>
        </aside>
        <div className={`dashboard-content workspace-${activeModule}`} hidden={activeModule === 'tactical-copilot'}>
        <section className="welcome-row"><div><span className="eyebrow">COMMAND CENTER / OVERVIEW</span><h1>Overview</h1><p>Local application records and estimated or external data; no live-feed health is implied.</p></div></section>
        <section className="panel image-analysis-panel" aria-labelledby="image-upload-title" style={{ marginBottom: 22 }}>
          <div className="panel-header"><div><span className="eyebrow">IMAGE INGESTION</span><h2 id="image-upload-title">Image Upload</h2></div></div>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', gap: 18, alignItems: 'start' }}>
            <form onSubmit={uploadSelectedImage} style={{ display: 'grid', gap: 12 }}>
              <label htmlFor="dashboard-image-file" style={{ display: 'grid', gap: 7, color: 'var(--muted)', font: "9px 'DM Mono', monospace" }}>Select one JPG, PNG, or TIFF image
                <input ref={imageInputRef} id="dashboard-image-file" type="file" accept=".jpg,.jpeg,.png,.tif,.tiff,image/jpeg,image/png,image/tiff,image/geotiff" onChange={handleImageSelection} disabled={imageUploadLoading} style={{ width: '100%', color: 'var(--text)', font: "10px 'DM Mono', monospace" }} />
              </label>
              {selectedImage && <span className="muted" style={{ overflowWrap: 'anywhere' }}>Selected: {selectedImage.name}</span>}
              <button className="inventory-allocation-button" type="submit" disabled={!selectedImage || imageUploadLoading} style={{ justifySelf: 'start' }}>{imageUploadLoading ? 'Uploading image...' : 'Upload Image'}</button>
              {imageUploadError && <span className="inventory-feedback inventory-feedback-error" role="alert">{imageUploadError}</span>}
              {imageUploadResult && <div className="inventory-feedback inventory-feedback-success" role="status" style={{ overflowWrap: 'anywhere' }}>
                <div>Image uploaded successfully.</div>
                <div>Asset ID: {imageUploadResult.assetId}</div>
                <div>Filename: {imageUploadResult.filename}</div>
                <div>Size: {imageUploadResult.bytes.toLocaleString()} bytes</div>
              </div>}
              <button className="inventory-allocation-button" type="button" onClick={classifyUploadedImage} disabled={!imageUploadResult || imageClassificationLoading} style={{ justifySelf: 'start' }}>{imageClassificationLoading ? 'Classifying image...' : 'Classify Image'}</button>
              <button className="text-button" type="button" onClick={resetImageWorkflow} disabled={imageUploadLoading || imageClassificationLoading}>Clear image workflow</button>
              {imageClassificationError && <span className="inventory-feedback inventory-feedback-error" role="alert">{imageClassificationError}</span>}
              {imageClassificationResult && <div className="inventory-feedback inventory-feedback-success" role="status" style={{ overflowWrap: 'anywhere' }}>
                <div>Predicted class: {imageClassificationResult.predictedClass}</div>
                <div>Model confidence (not accuracy): {(imageClassificationResult.confidence * 100).toFixed(2)}%</div>
                <div>Class probabilities:</div>
                {Object.entries(imageClassificationResult.probabilities).map(([className, probability]) => (
                  <div key={className}>{className}: {(probability * 100).toFixed(2)}%</div>
                ))}
                <div>{imageClassificationResult.note}</div>
              </div>}
            </form>
            <div aria-live="polite" style={{ minWidth: 0 }}>
              {selectedImage
                ? <><span className="muted" style={{ overflowWrap: 'anywhere' }}>{selectedImage.name}</span>{imagePreviewError ? <span className="muted" role="status">Preview is unavailable in this browser for this image format.</span> : imagePreviewUrl && <img src={imagePreviewUrl} alt={`Preview of ${selectedImage.name}`} onError={() => setImagePreviewError(true)} style={{ display: 'block', maxWidth: '100%', maxHeight: 180, marginTop: 8, objectFit: 'contain', objectPosition: 'left center' }} />}</>
                : <span className="muted">Choose an image to preview it before upload.</span>}
            </div>
          </div>
        </section>
        <nav className="module-nav" aria-label="Command center sections">{navigationItems.map((item) => <button key={item.id} type="button" className={activeModule === item.id ? 'active' : ''} aria-current={activeModule === item.id ? 'location' : undefined} onClick={() => navigateTo(item.id)}><Icon>{item.icon}</Icon><span>{item.label}</span></button>)}</nav>
        <RecentActivitySummary events={auditEvents} loading={auditLoading} error={auditError} onViewAll={() => navigateTo('audit')} />
        <section className="panel overview-map-panel"><PanelHeader eyebrow="GEOSPATIAL VIEW" title="Response Locations" /><div className="map-placeholder"><EmergencyMap hospitals={hospitals} vehicles={vehicles} missions={missions} teams={teams} nearbyFacilities={nearbyFacilityResponse?.facilities || []} focusCoordinates={nearbyFacilityResponse?.origin} now={vehicleFreshnessNow} /></div><div className="map-footer vehicle-map-legend"><span><i className="legend-dot vehicle-live" /> Live GPS</span><span><i className="legend-dot vehicle-stale" /> Stale GPS</span><span><i className="legend-dot vehicle-offline" /> Offline GPS</span><span><i className="legend-dot vehicle-demo" /> Demo coordinates · not live</span><span><i className="legend-dot osm" /> Geoapify facilities</span></div><div className="vehicle-dashboard-summary"><h3>Vehicle GPS Status</h3><VehicleCompactList vehicles={vehicles} loading={vehiclesLoading} error={vehiclesError} now={vehicleFreshnessNow} /></div><p className="recommendation-copy">Seeded coordinates are visibly marked as demo and are never presented as live GPS.</p></section>
        <section id="audit" className="page-section audit-workspace">
          <div className="module-header"><div><span className="eyebrow">OPERATIONAL RECORD</span><h1>Audit History</h1><p>Review recorded mission and resource events.</p></div></div>
          <AuditHistoryPanel missions={missions} events={auditEvents} total={auditTotal} offset={auditOffset} limit={10} loading={auditLoading} error={auditError} missionId={auditMissionId} onMissionChange={(missionId) => { setAuditMissionId(missionId); fetchAuditEvents(missionId, 0) }} onPageChange={(offset) => fetchAuditEvents(auditMissionId, offset)} onRefresh={() => fetchAuditEvents()} />
        </section>
        <section id="dashboard" className="page-section dashboard-section"><section className="metrics-grid" aria-label="Local record summary">
          <MetricCard label="Active Missions" value={missionRankingLoading ? '—' : missionRankingError || missionsError ? 'Unavailable' : String(missions.filter((mission) => !['COMPLETED', 'CANCELLED'].includes(mission.status)).length)} icon="⌁" tone="red" />
          <MetricCard label="Available Teams" value={!teamSearchPerformed ? '—' : teamsLoading ? '—' : teamsError ? 'Unavailable' : String(teams.filter((team) => team.availability === 'AVAILABLE').length)} icon="♙" tone="teal" />
          <MetricCard label="Response-Eligible Vehicles" value={vehiclesLoading ? '—' : vehiclesError ? 'Unavailable' : String(vehicles.filter((vehicle) => vehicle.eligible_for_response === true && vehicle.status === 'AVAILABLE').length)} icon="▣" tone="blue" />
          <MetricCard label="Available Resources" value={resourcesLoading ? '—' : resourcesError ? 'Unavailable' : String(resources.reduce((total, resource) => total + (Number(resource.available_quantity) || 0), 0))} icon="◈" tone="amber" />
        </section>
        <div className="command-grid"><MissionStatusPanel ranking={missionRanking} detectionMissionLinks={detectionMissionLinks} loading={missionRankingLoading} error={missionRankingError} updatingId={missionUpdatingId} operationInProgress={Boolean(missionAllocationLoading || releasingAllocationId || cancellingAllocationId)} feedback={missionStatusFeedback} onRefresh={() => Promise.all([fetchMissions(), fetchMissionRanking(), fetchDetectionMissionLinks()])} onStatusChange={updateMissionStatus} /><section className="panel map-panel"><PanelHeader eyebrow="GEOSPATIAL VIEW" title="Emergency Response Map" /><div className="map-placeholder"><EmergencyMap hospitals={hospitals} vehicles={vehicles} nearbyFacilities={nearbyFacilityResponse?.facilities || []} focusCoordinates={nearbyFacilityResponse?.origin} now={vehicleFreshnessNow} /></div><div className="map-footer vehicle-map-legend"><span><i className="legend-dot critical" /> Active incidents</span><span><i className="legend-dot hospital" /> Hospitals</span><span><i className="legend-dot team" /> Rescue teams</span><span><i className="legend-dot vehicle-live" /> Live GPS</span><span><i className="legend-dot vehicle-demo" /> Demo · not live</span><span><i className="legend-dot osm" /> Geoapify facilities</span></div></section></div>
        <MissionOperationsWorkflow missions={missions} selectedMissionId={selectedAllocationMissionId} onMissionChange={selectWorkflowMission} onNavigate={navigateTo} />
        <AuditHistoryPanel missions={missions} events={auditEvents} total={auditTotal} offset={auditOffset} limit={10} loading={auditLoading} error={auditError} missionId={auditMissionId} onMissionChange={(missionId) => { setAuditMissionId(missionId); fetchAuditEvents(missionId, 0) }} onPageChange={(offset) => fetchAuditEvents(auditMissionId, offset)} onRefresh={() => fetchAuditEvents()} />
        <div className="lower-grid"><section className="panel"><PanelHeader eyebrow="MEDICAL NETWORK" title="Nearby Hospitals" action="View network" /><div className="compact-list">{hospitalsLoading && <span className="muted">Loading nearby hospitals...</span>}{hospitalsError && <span className="muted">{hospitalsError}</span>}{!hospitalsLoading && !hospitalsError && hospitals.map((hospital) => <article className="compact-row" key={hospital.hospital_id}><div className={`facility-icon ${hospital.emergency_available ? 'green' : 'amber'}`}><Icon>✚</Icon></div><div className="compact-main"><strong>{hospital.name}</strong><span>{hospital.emergency_available ? 'Emergency Available' : 'Emergency Unavailable'} · {hospital.available_beds} beds available</span></div><span className="distance">Nearest<br /><small>away</small></span></article>)}</div></section><section className="panel"><PanelHeader eyebrow="FIELD PERSONNEL" title="Rescue Teams" action="Manage teams" /><div className="compact-list">{teamsLoading && <span className="muted">Loading rescue teams...</span>}{teamsError && <span className="muted">{teamsError}</span>}{!teamsLoading && !teamsError && teams.map((team) => <article className="compact-row" key={team.team_id}><div className={`avatar ${team.availability === 'AVAILABLE' ? 'teal' : 'orange'}`}>{(team.name || 'Team').split(' ').map((part) => part[0]).join('').slice(0, 2)}</div><div className="compact-main"><strong>{team.name}</strong><span>{(team.specialization || ['General Response']).join(' · ')} · {team.members} members</span></div><span className={`availability ${team.availability === 'AVAILABLE' ? 'available' : 'standby'}`}><i />{team.availability}</span></article>)}</div></section><section className="panel"><PanelHeader eyebrow="SUPPLY INVENTORY" title="Emergency Resources" action="View inventory" /><div className="inventory-allocation-controls"><label htmlFor="inventory-resource">Resource<select id="inventory-resource" value={selectedResourceId} onChange={(event) => { setSelectedResourceId(event.target.value); setInventoryAllocationError(''); setInventoryAllocationResult(null); setMissionAllocationError(''); setMissionAllocationResult(null) }}><option value="">Select a resource</option>{resources.map((resource) => <option value={resource.resource_id} key={resource.resource_id}>{resource.name} ({resource.available_quantity} available)</option>)}</select></label><label htmlFor="allocation-mission">Mission<select id="allocation-mission" value={selectedAllocationMissionId} onChange={(event) => { setSelectedAllocationMissionId(event.target.value); setMissionAllocationError(''); setMissionAllocationResult(null) }}><option value="">Select a mission</option>{missions.map((mission) => <option value={mission.mission_id} key={mission.mission_id}>{mission.mission_id} — {mission.disaster_id} — {mission.status}</option>)}</select></label><label htmlFor="inventory-quantity">Quantity<input id="inventory-quantity" type="number" min="1" max={selectedResource?.available_quantity} value={allocationQuantity} onChange={(event) => { setAllocationQuantity(event.target.value); setInventoryAllocationError(''); setInventoryAllocationResult(null); setMissionAllocationError(''); setMissionAllocationResult(null) }} /></label><button className="inventory-allocation-button" type="button" onClick={allocateResourceInventory} disabled={inventoryAllocationDisabled}>{inventoryAllocationLoading ? 'Allocating...' : 'Allocate inventory'}</button><button className="inventory-allocation-button" type="button" onClick={allocateResourceToMission} disabled={missionAllocationDisabled}>{missionAllocationLoading ? 'Allocating...' : 'Allocate to Mission'}</button></div>{inventoryAllocationError && <span className="inventory-feedback inventory-feedback-error">{inventoryAllocationError}</span>}{inventoryAllocationResult && <span className="inventory-feedback inventory-feedback-success">Allocated {inventoryAllocationResult.quantity} {inventoryAllocationResult.resourceName}.</span>}{missionAllocationError && <span className="inventory-feedback inventory-feedback-error">{missionAllocationError}</span>}{missionAllocationResult && <span className="inventory-feedback inventory-feedback-success">Allocated {missionAllocationResult.quantity} {selectedResource?.name || missionAllocationResult.resource_id} to {missionAllocationResult.mission_id}.</span>}<div className="resource-list">{resourcesLoading && <span className="muted">Loading emergency resources...</span>}{resourcesError && <span className="muted">{resourcesError}</span>}{!resourcesLoading && !resourcesError && resources.map((resource) => { const resourceType = (resource.resource_type || '').toUpperCase(); const tone = resourceType.includes('MEDICAL') ? 'red' : resourceType.includes('BLANKET') ? 'cyan' : 'blue'; const icon = resourceType.includes('MEDICAL') ? '✚' : resourceType.includes('WATER') ? '◒' : '▱'; return <article className="resource-row" key={resource.resource_id}><div className={`resource-icon ${tone}`}><Icon>{icon}</Icon></div><div><strong>{resource.name}</strong><span>{resource.resource_type}</span></div><b>{resource.available_quantity}</b></article>})}</div></section><section className="panel"><PanelHeader eyebrow="VEHICLE TRACKING" title="Emergency Vehicles" action="View fleet" /><div className="compact-list">{vehiclesLoading && <span className="muted">Loading emergency vehicles...</span>}{vehiclesError && <span className="muted">{vehiclesError}</span>}{!vehiclesLoading && !vehiclesError && vehicles.map((vehicle) => <article className="compact-row" key={vehicle.vehicle_id}><div className={`facility-icon ${vehicle.eligible_for_response && vehicle.status === 'AVAILABLE' && vehicle.data_source !== 'DEMO_SEED' ? 'green' : 'amber'}`}><Icon>▣</Icon></div><div className="compact-main"><strong>{vehicle.registration_number}</strong><span>{vehicle.vehicle_type} · {vehicle.data_source === 'DEMO_SEED' ? `DEMO PROFILE · status ${vehicle.status}` : `Operator profile · status ${vehicle.status}`} · {vehicle.eligible_for_response ? 'Eligible for response' : 'Not eligible for response'} · Mission: {vehicle.assigned_mission_id || 'Unassigned'}</span></div><span className={`availability ${vehicle.eligible_for_response && vehicle.status === 'AVAILABLE' && vehicle.data_source !== 'DEMO_SEED' ? 'available' : 'standby'}`}><i />{vehicle.data_source === 'DEMO_SEED' ? 'Demo' : vehicle.eligible_for_response ? vehicle.status : 'Unprovisioned'}</span></article>)}</div></section></div>
        <section className="quick-actions"><div><span className="eyebrow">COMMAND CONSOLE</span><h2>Quick Actions</h2><p className="notice"><span className="pulse-dot" />{notice}</p></div><div className="action-buttons">{['Allocate Resource', 'Deploy Team', 'Find Nearest Hospital', 'Find Nearest Vehicle', 'Optimize Route', 'Calculate Risk Priority'].map((action, index) => <button type="button" className={`action-button action-${index}`} onClick={() => action === 'Allocate Resource' ? allocateResource() : action === 'Deploy Team' ? deployTeam() : action === 'Find Nearest Hospital' ? findNearestHospital() : action === 'Find Nearest Vehicle' ? findNearestVehicle() : action === 'Optimize Route' ? optimizeRoute() : action === 'Calculate Risk Priority' ? calculateRiskPriority() : handleAction(action)} disabled={(action === 'Deploy Team' && deployLoading) || (action === 'Find Nearest Hospital' && nearestHospitalLoading) || (action === 'Find Nearest Vehicle' && nearestVehicleLoading) || (action === 'Calculate Risk Priority' && riskLoading)} key={action}><span>{['＋', '↗', '✚', '▣', '⌁', '⚠'][index]}</span>{action}<b>→</b></button>)}</div>{nearestHospitalLoading && <span className="muted">Finding nearest hospital...</span>}{nearestHospitalError && <span className="muted">{nearestHospitalError}</span>}{nearestHospitalResult && !nearestHospitalLoading && !nearestHospitalError && <div><strong>Nearest Hospital Result</strong><div><span>Hospital: {nearestHospitalResult.name}</span><span>Available beds: {nearestHospitalResult.available_beds}</span><span>Available ICU: {nearestHospitalResult.available_icu}</span><span>Emergency availability: {nearestHospitalResult.emergency_available ? 'Available' : 'Unavailable'}</span></div></div>}{nearestVehicleLoading && <span className="muted">Finding nearest vehicle...</span>}{nearestVehicleError && <span className="muted">{nearestVehicleError}</span>}{nearestVehicleResult && !nearestVehicleLoading && !nearestVehicleError && <div><strong>Nearest Vehicle Result</strong><div><span>Registration number: {nearestVehicleResult.registration_number}</span><span>Vehicle type: {nearestVehicleResult.vehicle_type}</span><span>Status: {nearestVehicleResult.status}</span><span>Capacity: {nearestVehicleResult.capacity}</span><span>Assigned mission: {nearestVehicleResult.assigned_mission_id || "Unassigned"}</span></div></div>}{allocationLoading && <span className="muted">Allocating resources...</span>}{allocationError && <span className="muted">{allocationError}</span>}{allocationResult && !allocationLoading && !allocationError && <div><strong>Allocation Result</strong><div><span>Hospital: {allocationResult.recommended_hospital.name}</span><span>Rescue Team: {allocationResult.recommended_rescue_team.name}</span><span>Priority Score: {allocationResult.priority_score}</span><span>Estimated Distance: {allocationResult.estimated_distance_km} km</span></div><p>{allocationResult.reasoning}</p></div>}{routeLoading && <span className="muted">Optimizing route...</span>}{routeError && <span className="muted">{routeError}</span>}{routeResult && !routeLoading && !routeError && <div><strong>Route Result</strong><div><span>{routeResult.distance_km} km</span><span>{routeResult.estimated_duration_minutes} min</span><span>{Number(routeResult.route_risk_score).toFixed(2)}</span><span>{routeResult.route_status}</span></div><p>{routeResult.explanation}</p></div>}{riskLoading && <span className="muted">Calculating risk priority...</span>}{riskError && <span className="muted">{riskError}</span>}{riskResult && !riskLoading && !riskError && <div><strong>Risk Priority Result</strong><div><span>{riskResult.risk_score}</span><span>{riskResult.priority_level}</span></div><p>{riskResult.reasoning}</p></div>}</section>
        </section>
        <section id="hospital" className="page-section"><ModuleHeader moduleId="hospital" /><NearestHospital latitude={nearestHospitalLatitude} longitude={nearestHospitalLongitude} onLatitudeChange={setNearestHospitalLatitude} onLongitudeChange={setNearestHospitalLongitude} onFind={findNearestHospital} loading={nearestHospitalLoading} error={nearestHospitalError} result={nearestHospitalResult} /><NearbyFacilitiesPanel missions={missions} missionsLoading={missionsLoading} missionsError={missionsError} selectedMissionId={nearbyFacilityMissionId} onMissionChange={(missionId) => { setNearbyFacilityMissionId(missionId); setNearbyFacilityResponse(null); setNearbyFacilityError(''); setNearbyFacilitySearched(false) }} radiusKm={nearbyFacilityRadius} onRadiusChange={(radiusKm) => { setNearbyFacilityRadius(radiusKm); setNearbyFacilityResponse(null); setNearbyFacilityError(''); setNearbyFacilitySearched(false) }} facilities={nearbyFacilityResponse?.facilities || []} response={nearbyFacilityResponse} loading={nearbyFacilityLoading} error={nearbyFacilityError} searched={nearbyFacilitySearched} onSearch={findNearbyFacilities} onViewMap={() => navigateTo('overview')} /></section>
        <section id="resources" className="page-section">
          <ModuleHeader moduleId="resources" />
          <RecommendedResources
            missions={missions.filter((mission) => !['COMPLETED', 'CANCELLED'].includes(mission.status))}
            missionId={recommendationMissionId}
            quantity={recommendationQuantity}
            latitude={recommendationLatitude}
            longitude={recommendationLongitude}
            resourceType={recommendationType}
            disasterId={recommendationDisasterId}
            disasterType={recommendationDisasterType}
            severity={recommendationSeverity}
            onMissionChange={selectWorkflowMission}
            onQuantityChange={(value) => { setRecommendationQuantity(value); setRecommendationError(''); setRecommendedResources([]); setRecommendationContext(null) }}
            onLatitudeChange={setRecommendationLatitude}
            onLongitudeChange={setRecommendationLongitude}
            onResourceTypeChange={setRecommendationType}
            onDisasterIdChange={setRecommendationDisasterId}
            onDisasterTypeChange={setRecommendationDisasterType}
            onSeverityChange={setRecommendationSeverity}
            onRecommend={recommendResources}
            loading={recommendationLoading}
            operationInProgress={Boolean(readinessLoading || missionAllocationLoading || missionUpdatingId)}
            error={recommendationError}
            resources={recommendedResources}
            recommendationContext={recommendationContext}
          />
          <MissionResourceReadiness missions={missions.filter((mission) => !['COMPLETED', 'CANCELLED'].includes(mission.status))} missionId={readinessMissionId} requirements={readinessRequirements} assessment={readinessAssessment} loading={readinessLoading} operationInProgress={Boolean(recommendationLoading || missionAllocationLoading || missionUpdatingId)} error={readinessError} onMissionChange={selectWorkflowMission} onRequirementChange={(type, field, value) => { setReadinessRequirements((current) => ({ ...current, [type]: { ...current[type], [field]: value } })); setReadinessAssessment(null); setReadinessError('') }} onAssess={assessMissionReadiness} />
        </section>
        <section id="route" className="page-section"><ModuleHeader moduleId="route" /><RescueRoutePlanning {...routePlanningForm} onChange={(field, value) => setRoutePlanningForm((currentForm) => ({ ...currentForm, [field]: value }))} onPlan={planRescueRoute} loading={routePlanningLoading} error={routePlanningError} result={routePlanningResult} /></section>
        <section id="teams" className="page-section"><ModuleHeader moduleId="teams" /><AvailableRescueTeams teams={teams} loading={teamsLoading} error={teamsError} onRefresh={fetchAvailableTeams} latitude={teamSearchLatitude} longitude={teamSearchLongitude} searched={teamSearchPerformed} onLatitudeChange={setTeamSearchLatitude} onLongitudeChange={setTeamSearchLongitude} /></section>
        <section id="deployment" className="page-section">
          <ModuleHeader moduleId="deployment" />
          <div className="mission-workspace">
            <TeamDeploymentPanel
              teams={teams}
              missions={missions}
              hospitals={hospitals}
              vehicles={vehicles}
              selectedTeamId={deploymentTeamId}
              onTeamChange={(teamId) => {
                setDeploymentTeamId(teamId)
                setDeploymentError('')
                setDeploymentSuccess('')
                setDetectionConfirmed(false)
                setAiHandoffConfirmed(false)
              }}
              form={deploymentForm}
              onFormChange={(field, value) => {
                setDeploymentForm((currentForm) => ({ ...currentForm, [field]: value }))
                setDetectionConfirmed(false)
                if (['disasterId', 'destinationLatitude', 'destinationLongitude'].includes(field)) {
                  setAiHandoffConfirmed(false)
                }
              }}
              onDeploy={deployTeam}
              loading={deployLoading}
              error={deploymentError}
              success={deploymentSuccess}
              result={deploymentResult}
              detectionJson={detectionJson}
              detectionPreview={detectionPreview}
              detectionError={detectionError}
              detectionConfirmed={detectionConfirmed}
              onDetectionJsonChange={(value) => {
                setDetectionJson(value)
                setDetectionPreview(null)
                setDetectionError('')
                setDetectionConfirmed(false)
              }}
              onValidateDetection={validateDetectionForPrefill}
              onClearDetection={() => {
                setDetectionJson('')
                setDetectionPreview(null)
                setDetectionError('')
                setDetectionConfirmed(false)
              }}
              onDetectionConfirmationChange={setDetectionConfirmed}
              aiHandoffNotice={aiHandoffNotice}
              aiHandoffConfirmed={aiHandoffConfirmed}
              onAiHandoffConfirmationChange={setAiHandoffConfirmed}
            />
            <MissionOperationsDetails mission={selectedMission} selectedTeam={teams.find((team) => team.team_id === selectedMission?.team_id)} hospitals={hospitals} vehicles={vehicles} detectionLink={selectedDetectionLink} detectionLinksLoading={detectionMissionLinksLoading} detectionLinksError={detectionMissionLinksError} routeResult={routePlanningResult || routeResult} allocations={missionAllocations} missionAllocationsLoading={missionAllocationsLoading} missionAllocationsError={missionAllocationsError} onStatusChange={updateMissionStatus} missionUpdatingId={missionUpdatingId} statusFeedback={missionStatusFeedback} onRelease={releaseResourceAllocation} onCancel={cancelResourceAllocation} releasingId={releasingAllocationId} cancellingId={cancellingAllocationId} />
          </div>
        </section>
        <section id="tactical-copilot" className="page-section">
          <div className="module-header"><div><span className="eyebrow">AI DISASTER ANALYSIS</span><h1>AI Disaster Analysis</h1><p>Review image classifications and advisory AI outputs before taking action.</p></div><span className="module-status">OPERATOR REVIEW REQUIRED</span></div>
          <ObjectDetectionPanel
            assetId={imageUploadResult?.assetId || ''}
            latitude={objectDetectionLatitude}
            longitude={objectDetectionLongitude}
            location={objectDetectionLocation}
            onLatitudeChange={(value) => { setObjectDetectionLatitude(value); setObjectDetectionResult(null); setObjectDetectionError('') }}
            onLongitudeChange={(value) => { setObjectDetectionLongitude(value); setObjectDetectionResult(null); setObjectDetectionError('') }}
            onLocationChange={(value) => { setObjectDetectionLocation(value); setObjectDetectionResult(null); setObjectDetectionError('') }}
            onDetect={runObjectDetection}
            loading={objectDetectionLoading}
            error={objectDetectionError}
            modelUnavailable={objectDetectionModelUnavailable}
          />
          <SegmentationPanel
            assetId={imageUploadResult?.assetId || ''}
            imageName={selectedImage?.name || ''}
            imagePreviewUrl={imagePreviewUrl}
            loading={segmentationLoading}
            error={segmentationError}
            result={segmentationResult?.assetId === imageUploadResult?.assetId ? segmentationResult : null}
            maskVisibility={segmentationMaskVisibility}
            onRun={runSegmentation}
            onToggleMask={toggleSegmentationMask}
          />
          <section className="panel video-tracking-panel" aria-labelledby="video-tracking-title">
            <div className="panel-header">
              <div><span className="eyebrow">VIDEO ANALYSIS</span><h2 id="video-tracking-title">Video Tracking</h2></div>
            </div>
            <div className="video-tracking-controls">
              <label htmlFor="video-tracking-file">Video file
                <input
                  ref={videoInputRef}
                  id="video-tracking-file"
                  type="file"
                  accept=".mp4,.mov,.avi,video/mp4,video/quicktime,video/x-msvideo"
                  onChange={handleVideoSelection}
                  disabled={videoUploadLoading || videoTrackingLoading}
                />
              </label>
              <label htmlFor="video-tracking-max-frames">Maximum frames
                <input
                  id="video-tracking-max-frames"
                  type="number"
                  min="1"
                  max="3000"
                  step="1"
                  value={videoMaxFrames}
                  onChange={(event) => setVideoMaxFrames(event.target.value)}
                  disabled={videoUploadLoading || videoTrackingLoading}
                />
              </label>
              <div className="video-tracking-actions">
                <button
                  className="inventory-allocation-button"
                  type="button"
                  onClick={uploadSelectedVideo}
                  disabled={!selectedVideo || videoUploadLoading || videoTrackingLoading}
                >
                  {videoUploadLoading ? 'Uploading video...' : 'Upload Video'}
                </button>
                <button
                  className="inventory-allocation-button"
                  type="button"
                  onClick={runVideoTracking}
                  disabled={!videoAssetId || videoUploadLoading || videoTrackingLoading}
                >
                  {videoTrackingLoading ? 'Running tracking...' : 'Run Tracking'}
                </button>
                <button
                  className="text-button"
                  type="button"
                  onClick={clearVideoWorkflow}
                  disabled={videoUploadLoading || videoTrackingLoading}
                >
                  Clear Video
                </button>
              </div>
            </div>
            {selectedVideo && <p className="muted">Selected: {selectedVideo.name}</p>}
            {videoUploadLoading && <p className="muted" role="status">Uploading selected video...</p>}
            {videoTrackingLoading && <p className="muted" role="status">Running object detection and tracking...</p>}
            {videoError && <p className="inventory-feedback inventory-feedback-error" role="alert">{videoError}</p>}
            {videoAssetId && <p className="inventory-feedback inventory-feedback-success" role="status">Video uploaded successfully. Asset ID: <strong>{videoAssetId}</strong></p>}
            {videoTrackingResult && <>
              <div className="video-tracking-summary">
                <div><small>FRAMES PROCESSED</small><strong>{videoTrackingResult.frames_processed}</strong></div>
                <div><small>FRAMES WITH DETECTIONS</small><strong>{videoTrackingResult.frames_with_detections}</strong></div>
                <div><small>UNIQUE TRACKS</small><strong>{videoTrackingResult.unique_tracks}</strong></div>
              </div>
              {videoTrackingResult.detections.length === 0
                ? <p className="muted" role="status">Tracking completed; no detections were returned.</p>
                : <div className="video-tracking-table-wrap">
                  <table className="video-tracking-table" aria-label="Video tracking detections">
                    <thead>
                      <tr><th scope="col">Class</th><th scope="col">Model confidence</th><th scope="col">Frame</th><th scope="col">Track ID</th><th scope="col">Bounding box</th></tr>
                    </thead>
                    <tbody>
                      {videoTrackingResult.detections.map((detection, index) => {
                        const className = typeof detection?.class === 'string'
                          ? detection.class
                          : typeof detection?.class_name === 'string' ? detection.class_name : 'Unknown'
                        const boundingBox = detection?.bbox
                        const boundingBoxText = boundingBox && typeof boundingBox === 'object' && !Array.isArray(boundingBox)
                          ? ['x1', 'y1', 'x2', 'y2'].map((coordinate) => `${coordinate}: ${Number.isFinite(boundingBox[coordinate]) ? boundingBox[coordinate] : '—'}`).join(', ')
                          : '—'
                        return <tr key={`${detection?.frame_index ?? 'frame'}-${detection?.track_id ?? 'unassigned'}-${index}`}>
                          <td>{className}</td>
                          <td>{Number.isFinite(detection?.confidence) ? detection.confidence.toFixed(4) : '—'}</td>
                          <td>{detection?.frame_index ?? '—'}</td>
                          <td>{detection?.track_id ?? 'Unassigned'}</td>
                          <td>{boundingBoxText}</td>
                        </tr>
                      })}
                    </tbody>
                  </table>
                </div>}
            </>}
          </section>
          <section className="panel detection-results-panel" aria-labelledby="detection-results-title">
            <div className="panel-header"><div><span className="eyebrow">OBJECT DETECTION RESPONSE</span><h2 id="detection-results-title">Detection Results</h2></div></div>
            {objectDetectionResult
              ? <DetectionIncidentDetails
                incident={objectDetectionResult}
                coordinatesSupplied={objectDetectionCoordinatesSupplied}
                disasterId={handoffDisasterId}
                onDisasterIdChange={setHandoffDisasterId}
                confirmedDisasterType={handoffDisasterType}
                onConfirmedDisasterTypeChange={setHandoffDisasterType}
                severity={handoffSeverity}
                onSeverityChange={setHandoffSeverity}
                existingMissionId={detectionMissionLinks.find((link) => link.detection?.detection_id === objectDetectionResult.incident_id)?.mission_id}
                onPrepareMission={prepareDetectionMissionHandoff}
              />
              : <p className="muted">Run object detection on the uploaded asset to display an incident response. Image classification results are shown separately above.</p>}
          </section>
          <DetectionHistoryPanel incidents={detectionHistory} missionLinks={detectionMissionLinks} missionLinksLoading={detectionMissionLinksLoading} missionLinksError={detectionMissionLinksError} loading={detectionHistoryLoading} error={detectionHistoryError} onRefresh={() => Promise.all([fetchDetectionHistory(), fetchDetectionMissionLinks()])} />
          <DetectionHeatmapPanel features={detectionHeatmapFeatures} loading={detectionHeatmapLoading} error={detectionHeatmapError} onRefresh={fetchDetectionHeatmap} />
          <DisasterRiskAssessment form={riskForm} onChange={(field, value) => { setRiskForm((current) => ({ ...current, [field]: value })); setRiskResult(null); setRiskError('') }} onCalculate={calculateRiskPriority} loading={riskLoading} error={riskError} result={riskResult} />
          <section className="panel flood-prediction-notice" aria-labelledby="flood-prediction-title">
            <div className="panel-header"><div><span className="eyebrow">PREDICTION STATUS</span><h2 id="flood-prediction-title">Flood Prediction</h2></div><span className="recommendation-status">Temporarily unavailable</span></div>
            <p>The API returns HTTP 503 until the original model preprocessing and feature contract are verified. No flood prediction is available or generated.</p>
          </section>
        </section>
        <WeatherIntelligenceWorkspace />
        <HistoricalAnalyticsWorkspace active={activeModule === 'historical-analytics'} />
        <section id="vehicles" className="page-section"><ModuleHeader moduleId="vehicles" /><DriverGpsSharing onStopRecorded={() => { setAuditMissionId(''); return fetchAuditEvents('', 0) }} /><NearestVehicleSearch latitude={nearestVehicleLatitude} longitude={nearestVehicleLongitude} onLatitudeChange={setNearestVehicleLatitude} onLongitudeChange={setNearestVehicleLongitude} onFind={findNearestVehicle} loading={nearestVehicleLoading} error={nearestVehicleError} result={nearestVehicleResult} /><EmergencyVehicleTracking vehicles={vehicles} loading={vehiclesLoading} error={vehiclesError} now={vehicleFreshnessNow} selectedVehicleId={selectedVehicleId} onVehicleChange={selectVehicle} status={vehicleStatus} onStatusChange={setVehicleStatus} onRefresh={fetchVehicles} onUpdateStatus={updateVehicleStatus} updateLoading={vehicleUpdateLoading} success={vehicleUpdateSuccess} updateError={vehicleUpdateError} /></section>
        <section id="allocation" className="page-section"><ModuleHeader moduleId="allocation" /><ResourceAllocationWorkspace resources={resources} missions={missions} selectedResourceId={selectedResourceId} allocationQuantity={allocationQuantity} onResourceChange={(resourceId) => { setSelectedResourceId(resourceId); setInventoryAllocationError(''); setMissionAllocationError('') }} onQuantityChange={setAllocationQuantity} onAllocateInventory={allocateResourceInventory} onAllocateMission={allocateResourceToMission} inventoryAllocationDisabled={inventoryAllocationDisabled} missionAllocationDisabled={missionAllocationDisabled} inventoryLoading={inventoryAllocationLoading} missionLoading={missionAllocationLoading} inventoryError={inventoryAllocationError} missionError={missionAllocationError} inventoryResult={inventoryAllocationResult} missionResult={missionAllocationResult} selectedMissionId={selectedAllocationMissionId} onMissionChange={selectWorkflowMission}><ResourceAllocationDashboard missions={missions} selectedMissionId={selectedAllocationMissionId} onMissionChange={selectWorkflowMission} allocations={missionAllocations} loading={missionAllocationsLoading} error={missionAllocationsError} onRefresh={() => fetchMissionAllocations(selectedAllocationMissionId)} onRelease={releaseResourceAllocation} onCancel={cancelResourceAllocation} releasingId={releasingAllocationId} cancellingId={cancellingAllocationId} releaseError={allocationReleaseError} cancellationError={allocationCancellationError} /></ResourceAllocationWorkspace></section>
      </div>
      <TacticalCopilotPage
        hidden={activeModule !== 'tactical-copilot'}
        onApproveRecommendation={handleAiRecommendation}
        approvalDisabled={deployLoading}
      />
      <footer><span>GEOGUARDIAN AI <b>•</b> RESCUE MANAGEMENT MODULE</span><span>Local time: {currentClock} <i className="pulse-dot" /></span></footer>
      <section className="panel mission-allocation-history"><PanelHeader eyebrow="RESOURCE AUDIT" title="Mission Allocation History" />{allocationReleaseError && <span className="inventory-feedback inventory-feedback-error">{allocationReleaseError}</span>}{allocationCancellationError && <span className="inventory-feedback inventory-feedback-error">{allocationCancellationError}</span>}{!selectedAllocationMissionId && <span className="muted">Select a mission to view allocation history.</span>}{selectedAllocationMissionId && missionAllocationsLoading && <span className="muted">Loading mission allocations...</span>}{selectedAllocationMissionId && missionAllocationsError && <span className="muted">{missionAllocationsError}</span>}{selectedAllocationMissionId && !missionAllocationsLoading && !missionAllocationsError && missionAllocations.length === 0 && <span className="muted">No resource allocations for this mission.</span>}{selectedAllocationMissionId && !missionAllocationsLoading && !missionAllocationsError && missionAllocations.length > 0 && <div className="compact-list">{missionAllocations.map((allocation) => <article className="compact-row" key={allocation.allocation_id}><div className="compact-main"><strong>{allocation.allocation_id}</strong><span>{allocation.resource_id} · {allocation.quantity} units · {allocation.disaster_id}</span><span>{allocation.status} · {allocation.allocated_at}</span></div>{allocation.status === 'ALLOCATED' && <div className="allocation-actions"><button className="allocation-release-button" type="button" onClick={() => releaseResourceAllocation(allocation.allocation_id)} disabled={releasingAllocationId === allocation.allocation_id || cancellingAllocationId === allocation.allocation_id}>{releasingAllocationId === allocation.allocation_id ? 'Releasing...' : 'Release'}</button><button className="allocation-cancel-button" type="button" onClick={() => cancelResourceAllocation(allocation.allocation_id)} disabled={cancellingAllocationId === allocation.allocation_id || releasingAllocationId === allocation.allocation_id}>{cancellingAllocationId === allocation.allocation_id ? 'Cancelling...' : 'Cancel'}</button></div>}</article>)}</div>}</section>
      </div>
    </main>
  )
}

export default App
