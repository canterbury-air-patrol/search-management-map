import { useEffect, useRef, useState } from 'react'
import L from 'leaflet'

import { smmGetJSON, smmPost } from '../ajax'
import { FormInputGroup } from '../components/FormInputGroup'
import { DialogActions } from '../components/DialogActions'

type SearchType = 'sector' | 'expanding-box' | 'track-line' | 'shore-line' | 'creeping-line'

interface AssetType {
  id: number
  name: string
}

interface Props {
  map: L.Map
  objectType: 'point' | 'line' | 'polygon'
  objectID: number
  onClose: () => void
}

function initialSearchType(objectType: Props['objectType']): SearchType {
  if (objectType === 'point') return 'sector'
  if (objectType === 'line') return 'track-line'
  return 'creeping-line'
}

function getUrl(searchType: SearchType, objectType: Props['objectType']): string {
  switch (searchType) {
    case 'sector':
      return '/search/sector/create/'
    case 'expanding-box':
      return '/search/expandingbox/create/'
    case 'track-line':
      return '/search/trackline/create/'
    case 'shore-line':
      return '/search/shoreline/create/'
    case 'creeping-line':
      return objectType === 'line' ? '/search/creepingline/create/track/' : '/search/creepingline/create/polygon/'
  }
}

function retrySignature(url: string, data: Record<string, string | number>, searchType: SearchType) {
  // Match the parsed values used by search/views.py without changing the submitted fields.
  return JSON.stringify([url, data], (field, value) => {
    if (typeof value !== 'string') return value
    if (field === 'sweep_width' && searchType === 'expanding-box' && value !== '') {
      return String(Math.trunc(Number(value)))
    }
    if (/^[+-]?\d+$/.test(value)) return BigInt(value).toString()
    return field === 'first_bearing' ? '0' : value
  })
}

export function SearchAdderDialog({ map, objectType, objectID, onClose }: Props) {
  const [searchType, setSearchType] = useState<SearchType>(() => initialSearchType(objectType))
  const [assetTypes, setAssetTypes] = useState<AssetType[]>([])
  const [sweepWidth, setSweepWidth] = useState('')
  const [assetTypeId, setAssetTypeId] = useState('')
  const [iterations, setIterations] = useState('')
  const [firstBearing, setFirstBearing] = useState('0')
  const [width, setWidth] = useState('')
  const [creating, setCreating] = useState(false)
  const [error, setError] = useState('')
  const retryKeysRef = useRef(new Map<string, string>())
  const previewRef = useRef<L.GeoJSON | null>(null)

  useEffect(() => {
    smmGetJSON<{ asset_types: AssetType[] }>('/assets/assettypes/', {}).then((data) => {
      const types = data.asset_types ?? []
      setAssetTypes(types)
      const firstType = types[0]
      if (firstType) setAssetTypeId(String(firstType.id))
    })
    return () => {
      previewRef.current?.remove()
    }
  }, [])

  function getData() {
    const data: Record<string, string | number> = {
      sweep_width: sweepWidth,
      asset_type_id: assetTypeId
    }
    if (showIterations) {
      data.iterations = iterations
      data.first_bearing = firstBearing
    }
    if (showWidth) data.width = width
    if (objectType === 'point') data.poi_id = objectID
    else if (objectType === 'line') data.line_id = objectID
    else data.poly_id = objectID
    return data
  }

  async function handlePreview() {
    const data = await smmGetJSON<GeoJSON.GeoJsonObject>(getUrl(searchType, objectType), getData())
    previewRef.current?.remove()
    previewRef.current = L.geoJSON(data, { style: { color: 'yellow' } }).addTo(map)
  }

  async function handleCreate() {
    if (creating) return
    const url = getUrl(searchType, objectType)
    const data = getData()
    // Keep failed attempts distinct even if the user edits the form and then reverts it.
    const signature = retrySignature(url, data, searchType)
    let key = retryKeysRef.current.get(signature)
    if (!key) {
      // getRandomValues also works on maps served over local HTTP.
      key = crypto.getRandomValues(new Uint32Array(4)).join('-')
      retryKeysRef.current.set(signature, key)
    }

    setCreating(true)
    setError('')
    try {
      const body = await smmPost(url, data, undefined, undefined, { 'Idempotency-Key': key })
      // A login redirect can also end in HTTP 200.
      const result = JSON.parse(body) as GeoJSON.FeatureCollection
      const feature = result?.features?.[0]
      if (result?.type !== 'FeatureCollection' || !Array.isArray(result.features) || result.features.length !== 1 || feature?.type !== 'Feature' || feature.id == null) {
        throw new Error('Missing created search')
      }
    } catch {
      setError('Could not confirm search creation. Retry with the same settings to avoid a duplicate.')
      setCreating(false)
      return
    }
    onClose()
  }

  function handleCancel() {
    previewRef.current?.remove()
    onClose()
  }

  const showIterations = searchType === 'expanding-box'
  const showWidth = searchType === 'creeping-line' && objectType === 'line'

  return (
    <fieldset disabled={creating}>
      <FormInputGroup label="Search Type">
        <select className="form-control" value={searchType} onChange={(e) => setSearchType(e.target.value as SearchType)}>
          {objectType === 'point' && (
            <>
              <option value="sector">Sector</option>
              <option value="expanding-box">Expanding Box</option>
            </>
          )}
          {objectType === 'line' && (
            <>
              <option value="track-line">Track Line</option>
              <option value="shore-line">Shore Line</option>
              <option value="creeping-line">Creeping Line Ahead</option>
            </>
          )}
          {objectType === 'polygon' && <option value="creeping-line">Creeping Line Ahead</option>}
        </select>
      </FormInputGroup>
      <FormInputGroup label="Asset Type">
        <select className="form-control" value={assetTypeId} onChange={(e) => setAssetTypeId(e.target.value)}>
          {assetTypes.map((at) => (
            <option key={at.id} value={at.id}>
              {at.name}
            </option>
          ))}
        </select>
      </FormInputGroup>
      <FormInputGroup label="Sweep Width">
        <input className="form-control form-control-sm" type="number" value={sweepWidth} onChange={(e) => setSweepWidth(e.target.value)} />
      </FormInputGroup>
      {showIterations && (
        <FormInputGroup label="Iterations">
          <input className="form-control form-control-sm" type="number" value={iterations} onChange={(e) => setIterations(e.target.value)} />
        </FormInputGroup>
      )}
      {showIterations && (
        <FormInputGroup label="First Bearing">
          <input className="form-control form-control-sm" type="number" min={0} max={359} value={firstBearing} onChange={(e) => setFirstBearing(e.target.value)} />
        </FormInputGroup>
      )}
      {showWidth && (
        <FormInputGroup label="Width (across line)">
          <input className="form-control form-control-sm" type="number" min={0} value={width} onChange={(e) => setWidth(e.target.value)} />
        </FormInputGroup>
      )}
      {error && (
        <div className="text-danger mb-2" role="alert">
          {error}
        </div>
      )}
      <DialogActions>
        <button className="btn btn-warning" onClick={handlePreview}>
          Preview
        </button>
        <button className="btn btn-primary" onClick={handleCreate}>
          {creating ? 'Creating…' : 'Create'}
        </button>
        <button className="btn btn-danger" onClick={handleCancel}>
          Cancel
        </button>
      </DialogActions>
    </fieldset>
  )
}
