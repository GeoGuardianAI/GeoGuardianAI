import { useEffect, useRef, useState } from 'react'
import { apiUrl } from './apiConfig.js'
import {
  createDriverGpsController,
  DEFAULT_GPS_UPDATE_INTERVAL_SECONDS,
  GPS_UPDATE_INTERVAL_OPTIONS,
} from './driverGpsSharing.js'
import './DriverGpsSharing.css'

const initialGpsState = {
  sharing: false,
  stopping: false,
  permissionStatus: 'not-requested',
  latitude: null,
  longitude: null,
  accuracyMeters: null,
  lastSuccessfulUpdateAt: null,
  error: '',
}

const permissionLabels = {
  'not-requested': 'Not requested',
  requesting: 'Waiting for browser permission',
  granted: 'Granted',
  denied: 'Denied',
  unavailable: 'Unavailable',
}

function formatCoordinate(value) {
  return Number.isFinite(value) ? value.toFixed(6) : '—'
}

function formatAccuracy(value) {
  return Number.isFinite(value) ? `${value.toFixed(1)} m` : '—'
}

function formatLocalTime(timestamp) {
  if (!Number.isFinite(timestamp)) return 'No successful update yet'
  return new Date(timestamp).toLocaleString()
}

export default function DriverGpsSharing({ onStopRecorded }) {
  const [credential, setCredential] = useState('')
  const [device, setDevice] = useState(null)
  const [verifying, setVerifying] = useState(false)
  const [stopNotice, setStopNotice] = useState('')
  const [intervalSeconds, setIntervalSeconds] = useState(
    DEFAULT_GPS_UPDATE_INTERVAL_SECONDS,
  )
  const [gpsState, setGpsState] = useState(initialGpsState)
  const controllerRef = useRef(null)
  const mountedRef = useRef(false)

  useEffect(() => {
    mountedRef.current = true
    const controller = createDriverGpsController({
      fetchImpl: (...args) => globalThis.fetch(...args),
      geolocation: globalThis.navigator?.geolocation,
      urlFor: apiUrl,
      onState: (patch) => {
        if (mountedRef.current) {
          setGpsState((current) => ({ ...current, ...patch }))
        }
      },
    })
    controllerRef.current = controller

    const stopWhenPageHidden = () => {
      if (document.visibilityState === 'hidden') controller.stopLocally()
    }
    document.addEventListener('visibilitychange', stopWhenPageHidden)

    return () => {
      mountedRef.current = false
      document.removeEventListener('visibilitychange', stopWhenPageHidden)
      controller.destroy()
      controllerRef.current = null
    }
  }, [])

  const verifyDevice = async (event) => {
    event.preventDefault()
    const candidate = credential.trim()
    if (!candidate) {
      setGpsState((current) => ({
        ...current,
        error: 'Enter the provisioned device credential.',
      }))
      return
    }

    setVerifying(true)
    setGpsState((current) => ({ ...current, error: '' }))
    const controller = controllerRef.current
    try {
      const verifiedDevice = await controller.verifyDevice(candidate)
      if (!mountedRef.current) return
      setCredential(candidate)
      setDevice(verifiedDevice)
      setGpsState((current) => ({ ...current, error: '' }))
    } catch (error) {
      if (!mountedRef.current) return
      setDevice(null)
      setGpsState((current) => ({
        ...current,
        error: error instanceof Error
          ? error.message
          : 'Unable to verify this device.',
      }))
    } finally {
      if (mountedRef.current) setVerifying(false)
    }
  }

  const startSharing = () => {
    setStopNotice('')
    controllerRef.current?.startSharing({
      deviceCredential: credential,
      assignedVehicleId: device?.vehicleId,
      intervalSeconds,
    })
  }

  const stopSharing = async () => {
    setStopNotice('')
    const result = await controllerRef.current?.stopSharing()
    if (!mountedRef.current) return

    setCredential('')
    setDevice(null)
    setGpsState({
      ...initialGpsState,
      error: result?.confirmed
        ? ''
        : 'Sharing stopped locally, but the backend stop event was not confirmed. Check your connection and refresh audit history.',
    })
    if (result?.confirmed) {
      setStopNotice('GPS sharing stopped and the backend stop event was recorded.')
      try {
        await onStopRecorded?.()
      } catch {
        if (mountedRef.current) {
          setStopNotice('GPS sharing stop was recorded, but Recent Activity could not be refreshed.')
        }
      }
    }
  }

  const forgetDevice = () => {
    controllerRef.current?.stopLocally()
    setCredential('')
    setDevice(null)
    setGpsState(initialGpsState)
    setStopNotice('')
  }

  return (
    <section className="panel driver-gps-panel" aria-labelledby="driver-gps-title">
      <div className="panel-header">
        <div>
          <span className="eyebrow">CONSENT-BASED DEVICE TELEMETRY</span>
          <h2 id="driver-gps-title">Driver GPS Sharing</h2>
        </div>
        <span className={`driver-gps-state ${gpsState.sharing ? 'sharing' : ''}`}>
          {gpsState.sharing ? 'Sharing' : 'Stopped'}
        </span>
      </div>

      <p className="driver-gps-guidance">
        Verify the credential issued for your device. GPS permission is requested
        only after you select <strong>Start Sharing</strong>. Keep this page active;
        browser tracking is not reliable in the background.
      </p>
      <p className="driver-gps-guidance">
        Use HTTPS in deployment. Browser location and credential transmission
        require a secure context; localhost is allowed for development.
      </p>

      <form className="driver-gps-credential-form" onSubmit={verifyDevice}>
        <label htmlFor="driver-device-credential">
          Provisioned device credential
          <input
            id="driver-device-credential"
            type="password"
            autoComplete="off"
            spellCheck="false"
            value={credential}
            onChange={(event) => {
              setCredential(event.target.value)
              setDevice(null)
              if (gpsState.sharing) controllerRef.current?.stopLocally()
            }}
            disabled={gpsState.sharing || gpsState.stopping || verifying}
            placeholder="Paste the one-time device credential"
          />
        </label>
        {!device ? (
          <button
            className="inventory-allocation-button"
            type="submit"
            disabled={verifying || !credential.trim()}
          >
            {verifying ? 'Verifying device...' : 'Verify device'}
          </button>
        ) : (
          <div className="driver-gps-device" role="status">
            <span>Authorized vehicle</span>
            <strong>{device.vehicleId}</strong>
            <button
              className="text-button"
              type="button"
              onClick={forgetDevice}
              disabled={gpsState.sharing || gpsState.stopping}
            >
              Forget device
            </button>
          </div>
        )}
      </form>

      {device && (
        <>
          <div className="driver-gps-controls">
            <label htmlFor="driver-gps-interval">
              Update interval
              <select
                id="driver-gps-interval"
                value={intervalSeconds}
                onChange={(event) => setIntervalSeconds(Number(event.target.value))}
                disabled={gpsState.sharing}
              >
                {GPS_UPDATE_INTERVAL_OPTIONS.map((seconds) => (
                  <option value={seconds} key={seconds}>{seconds} seconds</option>
                ))}
              </select>
            </label>
            {!gpsState.sharing && !gpsState.stopping ? (
              <button
                className="inventory-allocation-button"
                type="button"
                onClick={startSharing}
              >
                Start Sharing
              </button>
            ) : (
              <button
                className="inventory-allocation-button driver-gps-stop"
                type="button"
                onClick={stopSharing}
                disabled={gpsState.stopping}
              >
                {gpsState.stopping ? 'Confirming stop...' : 'Stop Sharing'}
              </button>
            )}
          </div>
        </>
      )}

      <div className="driver-gps-details" aria-live="polite">
        <div>
          <small>GPS PERMISSION</small>
          <strong>{permissionLabels[gpsState.permissionStatus] || 'Unknown'}</strong>
        </div>
        <div>
          <small>CURRENT COORDINATES</small>
          <strong>{formatCoordinate(gpsState.latitude)}, {formatCoordinate(gpsState.longitude)}</strong>
        </div>
        <div>
          <small>GPS ACCURACY</small>
          <strong>{formatAccuracy(gpsState.accuracyMeters)}</strong>
        </div>
        <div>
          <small>LAST SUCCESSFUL UPDATE</small>
          <strong>{formatLocalTime(gpsState.lastSuccessfulUpdateAt)}</strong>
        </div>
      </div>

      {gpsState.error && (
        <p className="inventory-feedback inventory-feedback-error" role="alert">
          {gpsState.error}
        </p>
      )}
      {stopNotice && (
        <p className="inventory-feedback inventory-feedback-success" role="status">
          {stopNotice}
        </p>
      )}
      <p className="driver-gps-separation">
        Driver GPS telemetry is shown separately from the seeded demo vehicle
        registry. It does not change vehicle status or mission assignment.
      </p>
    </section>
  )
}
