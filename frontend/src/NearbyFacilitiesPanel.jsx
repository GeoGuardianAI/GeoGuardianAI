import {
  facilityAddressLabel,
  facilityDisplayName,
  facilityDistanceLabel,
  facilitySourceLabel,
  nearbyFacilityKey,
} from './nearbyFacilities.js'

const FACILITY_CATEGORY_LABELS = {
  hospital: 'Hospital',
  clinic: 'Clinic',
  shelter: 'Shelter',
}

export default function NearbyFacilitiesPanel({
  missions,
  missionsLoading,
  missionsError,
  selectedMissionId,
  onMissionChange,
  radiusKm,
  onRadiusChange,
  facilities,
  response,
  loading,
  error,
  searched,
  onSearch,
  onViewMap,
}) {
  const selectedMission = missions.find((mission) => mission.mission_id === selectedMissionId)
  const safeFacilities = facilities.filter(
    (facility) => facility && typeof facility === 'object' && !Array.isArray(facility),
  )
  const hospitals = safeFacilities.filter((facility) => ['hospital', 'clinic'].includes(facility.facility_type))
  const shelters = safeFacilities.filter((facility) => facility.facility_type === 'shelter')
  const otherFacilities = safeFacilities.filter(
    (facility) => !['hospital', 'clinic', 'shelter'].includes(facility.facility_type),
  )
  const groups = [
    { title: 'Hospitals & clinics', facilities: hospitals },
    { title: 'Shelters', facilities: shelters },
    { title: 'Other mapped facilities', facilities: otherFacilities },
  ].filter((group) => group.facilities.length > 0)
  const numericRadius = Number(radiusKm)

  return (
    <section className="panel nearby-facilities-panel" aria-labelledby="nearby-facilities-title">
      <div className="panel-header">
        <div><span className="eyebrow">GEOAPIFY PLACES SEARCH</span><h2 id="nearby-facilities-title">Nearby Hospitals & Shelters</h2></div>
      </div>
      <form className="nearby-facility-controls" onSubmit={(event) => { event.preventDefault(); onSearch() }}>
        <label htmlFor="nearby-facility-mission">Mission
          <select
            id="nearby-facility-mission"
            value={selectedMissionId}
            onChange={(event) => onMissionChange(event.target.value)}
            disabled={loading}
          >
            <option value="">Select a mission</option>
            {missions.map((mission) => (
              <option value={mission.mission_id} key={mission.mission_id}>
                {mission.mission_id} · {mission.disaster_id} · {mission.status}
              </option>
            ))}
          </select>
        </label>
        <label htmlFor="nearby-facility-radius">Search radius (km)
          <input
            id="nearby-facility-radius"
            type="number"
            min="1"
            max="50"
            step="1"
            value={radiusKm}
            onChange={(event) => onRadiusChange(event.target.value)}
            disabled={loading}
          />
        </label>
        <button
          className="inventory-allocation-button"
          type="submit"
          disabled={loading || !selectedMission || !Number.isFinite(numericRadius) || numericRadius <= 0 || numericRadius > 50}
        >
          {loading ? 'Searching...' : 'Search nearby facilities'}
        </button>
      </form>
      {selectedMission && (
        <p className="nearby-facility-origin">
          Search origin: {selectedMission.destination_latitude}, {selectedMission.destination_longitude}
        </p>
      )}
      {missionsLoading && !missions.length && <span className="muted" role="status">Loading missions...</span>}
      {!missionsLoading && missionsError && <span className="inventory-feedback inventory-feedback-error" role="alert">{missionsError}</span>}
      {!missionsLoading && !missionsError && !missions.length && <span className="muted">No missions are available to search.</span>}
      {loading && <span className="muted" role="status">Searching Geoapify for nearby facilities...</span>}
      {error && <span className="inventory-feedback inventory-feedback-error" role="alert">{error}</span>}
      {searched && !loading && !error && safeFacilities.length === 0 && (
        <span className="muted" role="status">
          No mapped hospitals, clinics, or shelters were found within {numericRadius} km.
        </span>
      )}
      {!loading && !error && groups.map((group) => (
        <section className="nearby-facility-group" aria-label={group.title} key={group.title}>
          <h3>{group.title}</h3>
          <div className="nearby-facility-list">
            {group.facilities.map((facility, index) => {
              const normalizedName = typeof facility.name === 'string' ? facility.name.trim() : ''
              const originalName = typeof facility.original_name === 'string'
                ? facility.original_name.trim()
                : ''
              const distance = facilityDistanceLabel(facility.distance_km)

              return (
                <article className="nearby-facility-card" key={nearbyFacilityKey(facility, index)}>
                  <div className="nearby-facility-card-heading">
                    <div className="nearby-facility-card-main">
                      <span className="nearby-facility-category">
                        {FACILITY_CATEGORY_LABELS[facility.facility_type] || 'Facility type unavailable'}
                      </span>
                      <strong className="nearby-facility-name">{facilityDisplayName(facility.name)}</strong>
                      {originalName && originalName !== normalizedName && (
                        <p className="nearby-facility-original-name">
                          <strong>Original name:</strong> {originalName}
                        </p>
                      )}
                    </div>
                    <span className="nearby-facility-distance">
                      {distance}{distance === 'Distance unavailable' ? '' : ' away'}
                    </span>
                  </div>
                  <p className="nearby-facility-address">
                    {facilityAddressLabel(facility.address) || 'Address unavailable'}
                  </p>
                  <small>Source: {facilitySourceLabel(facility.source)}</small>
                </article>
              )
            })}
          </div>
        </section>
      ))}
      {response?.attribution && (
        <p className="nearby-facility-attribution">{response.attribution}</p>
      )}
      {searched && !loading && !error && safeFacilities.length > 0 && (
        <div className="nearby-facility-result-actions">
          <span role="status">Found {safeFacilities.length} mapped {safeFacilities.length === 1 ? 'facility' : 'facilities'}.</span>
          <button className="text-button" type="button" onClick={onViewMap}>View on existing map</button>
        </div>
      )}
    </section>
  )
}
