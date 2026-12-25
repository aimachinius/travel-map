import { useCallback, useEffect, useRef, useState } from 'react'
import {
  formatDurationVi,
  type RoutePoint,
  type RouteResult,
  type RouteVehicle,
} from './routingService'
import type { LandmarkPreset } from './geoUtils'
import { placesApi } from '../../services/api'

interface GeocodeSuggestion {
  label: string
  short_name: string
  latitude: number
  longitude: number
  score?: number | null
}

interface LiquidRouteCardProps {
  routeData: RouteResult | null
  isLoading: boolean
  error: string | null
  origin: RoutePoint
  destination: RoutePoint
  searchBias?: { lat: number; lng: number }
  vehicle: RouteVehicle
  onChangeVehicle: (v: RouteVehicle) => void
  landmarks: LandmarkPreset[]
  onSelectLandmark: (lm: LandmarkPreset) => void
  onSelectOrigin: (point: RoutePoint) => void
  onUseMyLocation: () => void
  isLocatingOrigin?: boolean
  isPickingOnMap?: boolean
  onTogglePickOnMap: () => void
  onResetHubOrigin: () => void
  onClose: () => void
  isAuthenticated?: boolean
}

export default function LiquidRouteCard({
  routeData,
  isLoading,
  error,
  origin,
  destination,
  searchBias,
  vehicle,
  onChangeVehicle,
  landmarks = [],
  onSelectLandmark,
  onSelectOrigin,
  onUseMyLocation,
  isLocatingOrigin = false,
  isPickingOnMap = false,
  onTogglePickOnMap,
  onResetHubOrigin,
  onClose,
  isAuthenticated = false,
}: LiquidRouteCardProps) {
  const [showSteps, setShowSteps] = useState<boolean>(false)
  const [showLandmarks, setShowLandmarks] = useState<boolean>(false)

  // State tìm kiếm địa chỉ xuất phát (Forward Geocoding)
  const [originInput, setOriginInput] = useState<string>(origin.name || '')
  const [isDraftDirty, setIsDraftDirty] = useState<boolean>(false)
  const [suggestions, setSuggestions] = useState<GeocodeSuggestion[]>([])
  const [isSearchingAddr, setIsSearchingAddr] = useState<boolean>(false)
  const [searchError, setSearchError] = useState<string | null>(null)
  const [hasSearchedEmpty, setHasSearchedEmpty] = useState<boolean>(false)
  const [dropdownOpen, setDropdownOpen] = useState<boolean>(false)
  const [highlightIdx, setHighlightIdx] = useState<number>(-1)

  const debounceTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const abortCtrlRef = useRef<AbortController | null>(null)
  const searchSeqRef = useRef<number>(0)
  const originBoxRef = useRef<HTMLDivElement | null>(null)

  // Hủy toàn bộ yêu cầu tra cứu đang chờ (GEO-05, GEO-07)
  const cancelPendingSearch = useCallback(() => {
    searchSeqRef.current += 1
    if (debounceTimerRef.current) {
      clearTimeout(debounceTimerRef.current)
      debounceTimerRef.current = null
    }
    if (abortCtrlRef.current) {
      abortCtrlRef.current.abort()
      abortCtrlRef.current = null
    }
    setIsSearchingAddr(false)
    setSuggestions([])
    setSearchError(null)
    setHasSearchedEmpty(false)
    setDropdownOpen(false)
    setHighlightIdx(-1)
  }, [])

  // Đồng bộ ô nhập khi origin thay đổi từ bên ngoài (GPS, kéo marker, Reverse Geocode, điểm gợi ý)
  useEffect(() => {
    setOriginInput(origin.name || '')
    setIsDraftDirty(false)
  }, [origin.name, origin.lat, origin.lng])

  // Dọn dẹp timer & request khi unmount
  useEffect(() => {
    return () => {
      if (debounceTimerRef.current) clearTimeout(debounceTimerRef.current)
      if (abortCtrlRef.current) abortCtrlRef.current.abort()
    }
  }, [])

  // Đóng dropdown khi click ra ngoài ô địa chỉ
  useEffect(() => {
    const handleOutsideClick = (e: MouseEvent) => {
      if (originBoxRef.current && !originBoxRef.current.contains(e.target as Node)) {
        setDropdownOpen(false)
      }
    }
    document.addEventListener('mousedown', handleOutsideClick)
    return () => document.removeEventListener('mousedown', handleOutsideClick)
  }, [])

  // Xử lý gõ địa chỉ xuất phát (debounce 350ms + AbortController + seq counter)
  const handleOriginInputChange = (rawVal: string) => {
    setOriginInput(rawVal)
    const trimmed = rawVal.trim()
    setIsDraftDirty(trimmed !== (origin.name || '').trim())
    setSearchError(null)
    setHasSearchedEmpty(false)
    setHighlightIdx(-1)

    if (debounceTimerRef.current) {
      clearTimeout(debounceTimerRef.current)
      debounceTimerRef.current = null
    }
    if (abortCtrlRef.current) {
      abortCtrlRef.current.abort()
      abortCtrlRef.current = null
    }

    if (trimmed.length < 2) {
      searchSeqRef.current += 1
      setSuggestions([])
      setIsSearchingAddr(false)
      setDropdownOpen(false)
      return
    }

    setDropdownOpen(true)
    setIsSearchingAddr(true)
    const seq = ++searchSeqRef.current

    debounceTimerRef.current = setTimeout(async () => {
      const controller = new AbortController()
      abortCtrlRef.current = controller
      try {
        const list = await placesApi.searchAddress(
          {
            q: trimmed,
            lat: searchBias?.lat ?? destination.lat,
            lon: searchBias?.lng ?? destination.lng,
            limit: 5,
          },
          controller.signal,
        )
        if (seq !== searchSeqRef.current) return
        setSuggestions(list || [])
        setHasSearchedEmpty(!list || list.length === 0)
        setIsSearchingAddr(false)
        setDropdownOpen(true)
      } catch (err: any) {
        if (err?.name === 'AbortError' || seq !== searchSeqRef.current) return
        setSuggestions([])
        setIsSearchingAddr(false)
        setSearchError('Không thể tra cứu địa chỉ lúc này. Bạn vẫn có thể chọn trên bản đồ hoặc dùng GPS.')
        setDropdownOpen(true)
      }
    }, 350)
  }

  const handlePickSuggestion = (cand: GeocodeSuggestion) => {
    cancelPendingSearch()
    const cleanName = cand.label || cand.short_name
    setOriginInput(cleanName)
    setIsDraftDirty(false)
    onSelectOrigin({
      lat: cand.latitude,
      lng: cand.longitude,
      name: cleanName,
    })
  }

  const handleInputKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'ArrowDown' && suggestions.length > 0) {
      e.preventDefault()
      setDropdownOpen(true)
      setHighlightIdx((prev) => (prev + 1) % suggestions.length)
    } else if (e.key === 'ArrowUp' && suggestions.length > 0) {
      e.preventDefault()
      setHighlightIdx((prev) => (prev <= 0 ? suggestions.length - 1 : prev - 1))
    } else if (e.key === 'Enter') {
      e.preventDefault()
      if (suggestions.length > 0) {
        const picked = suggestions[highlightIdx >= 0 ? highlightIdx : 0]
        if (picked) handlePickSuggestion(picked)
      }
    } else if (e.key === 'Escape') {
      setDropdownOpen(false)
    }
  }

  const handleUseGpsClick = () => {
    cancelPendingSearch()
    setIsDraftDirty(false)
    onUseMyLocation()
  }

  const handleToggleMapPickClick = () => {
    cancelPendingSearch()
    onTogglePickOnMap()
  }

  const handleLandmarkClick = (lm: LandmarkPreset) => {
    cancelPendingSearch()
    setIsDraftDirty(false)
    onSelectLandmark(lm)
  }

  const handleResetHubClick = () => {
    cancelPendingSearch()
    setIsDraftDirty(false)
    onResetHubOrigin()
  }

  // Link điều hướng trực tiếp bằng Google Maps (GEO-10)
  const travelMode =
    vehicle === 'foot' ? 'walking' : vehicle === 'motorcycle' ? 'two-wheeler' : 'driving'
  const gmapsNavUrl = `https://www.google.com/maps/dir/?api=1&origin=${origin.lat},${origin.lng}&destination=${destination.lat},${destination.lng}&travelmode=${travelMode}`

  const distanceText = routeData
    ? `${routeData.distanceKm.toFixed(1).replace('.', ',')} km`
    : '--'
  const isVeryFarRoute = Boolean(routeData && routeData.distanceKm > 100)

  return (
    <aside
      className={`nav-route-panel ${isAuthenticated ? 'with-left-dock' : 'without-left-dock'}`}
      aria-label="Bảng chỉ đường đến quán"
    >
      {/* Header 1 dòng gọn gàng */}
      <div className="nav-panel-header">
        <div className="nav-panel-header-left">
          <span className="nav-panel-logo-badge" aria-hidden="true">
            <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
              <circle cx="6" cy="19" r="3" />
              <path d="M9 19h8.5a3.5 3.5 0 0 0 0-7h-11a3.5 3.5 0 0 1 0-7H15" />
              <circle cx="18" cy="5" r="3" />
            </svg>
          </span>
          <h3 className="nav-panel-title">Chỉ đường</h3>
        </div>
        <button
          type="button"
          className="nav-panel-close"
          onClick={onClose}
          aria-label="Đóng bảng chỉ đường"
        >
          <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="2.1" strokeLinecap="round" strokeLinejoin="round">
            <line x1="18" y1="6" x2="6" y2="18" />
            <line x1="6" y1="6" x2="18" y2="18" />
          </svg>
        </button>
      </div>

      {/* Điểm xuất phát (ô nhập địa chỉ trực tiếp) -> Điểm đến */}
      <div className="nav-endpoints-block">
        <div className="nav-endpoints-rail" aria-hidden="true">
          <span className="nav-rail-origin-dot" />
          <span className="nav-rail-dashed" />
          <svg className="nav-rail-dest-pin" viewBox="0 0 24 24" width="14" height="14" fill="currentColor">
            <path d="M12 2C8.13 2 5 5.13 5 9c0 5.25 7 13 7 13s7-7.75 7-13c0-3.87-3.13-7-7-7zm0 9.5a2.5 2.5 0 0 1 0-5 2.5 2.5 0 0 1 0 5z" />
          </svg>
        </div>

        <div className="nav-endpoints-fields">
          {/* Ô nhập địa chỉ xuất phát + Dropdown gợi ý */}
          <div className="nav-origin-autocomplete-wrap" ref={originBoxRef}>
            <div className={`nav-endpoint-box is-editable ${dropdownOpen ? 'is-focused' : ''}`}>
              <div className="nav-endpoint-text">
                <label className="nav-endpoint-label" htmlFor="routeOriginInput">
                  Điểm xuất phát
                </label>
                <input
                  id="routeOriginInput"
                  type="text"
                  className="nav-origin-input"
                  value={originInput}
                  onChange={(e) => handleOriginInputChange(e.target.value)}
                  onFocus={() => {
                    if (suggestions.length > 0 || hasSearchedEmpty || searchError) {
                      setDropdownOpen(true)
                    }
                  }}
                  onKeyDown={handleInputKeyDown}
                  placeholder="Nhập địa chỉ xuất phát..."
                  autoComplete="off"
                />
              </div>

              {isSearchingAddr ? (
                <span className="nav-input-spinner" aria-label="Đang tìm địa chỉ" />
              ) : originInput ? (
                <button
                  type="button"
                  className="nav-origin-clear-btn"
                  onClick={() => {
                    cancelPendingSearch()
                    setOriginInput('')
                    setIsDraftDirty(true)
                  }}
                  aria-label="Xóa địa chỉ đang nhập"
                  title="Xóa để nhập địa chỉ mới"
                >
                  ×
                </button>
              ) : null}
            </div>

            {/* Danh sách gợi ý Forward Geocoding */}
            {dropdownOpen && (
              <div className="nav-geocode-dropdown" role="listbox" aria-label="Gợi ý địa chỉ">
                {isSearchingAddr && (
                  <div className="nav-geocode-state">Đang tìm địa chỉ...</div>
                )}

                {!isSearchingAddr && searchError && (
                  <div className="nav-geocode-state is-error">{searchError}</div>
                )}

                {!isSearchingAddr && !searchError && hasSearchedEmpty && (
                  <div className="nav-geocode-state">
                    Không tìm thấy địa chỉ phù hợp. Hãy thử thêm tên quận/thành phố hoặc chọn trên bản đồ.
                  </div>
                )}

                {!isSearchingAddr &&
                  !searchError &&
                  suggestions.map((cand, idx) => (
                    <button
                      key={`${cand.latitude}-${cand.longitude}-${idx}`}
                      type="button"
                      role="option"
                      aria-selected={idx === highlightIdx}
                      className={`nav-geocode-option ${idx === highlightIdx ? 'is-highlighted' : ''}`}
                      onMouseDown={(e) => {
                        e.preventDefault()
                        handlePickSuggestion(cand)
                      }}
                    >
                      <svg className="nav-geocode-pin" viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                        <path d="M21 10c0 7-9 13-9 13s-9-6-9-13a9 9 0 0 1 18 0z" />
                        <circle cx="12" cy="10" r="3" />
                      </svg>
                      <div className="nav-geocode-text">
                        <strong className="nav-geocode-short">{cand.short_name}</strong>
                        {cand.label !== cand.short_name && (
                          <span className="nav-geocode-full">{cand.label}</span>
                        )}
                      </div>
                    </button>
                  ))}
              </div>
            )}
          </div>

          <div className="nav-endpoint-box">
            <div className="nav-endpoint-text">
              <span className="nav-endpoint-label">Điểm đến</span>
              <strong className="nav-endpoint-value">{destination.name || 'Quán ăn'}</strong>
            </div>
          </div>
        </div>
      </div>

      {/* Nhắc rõ khi người dùng mới gõ địa chỉ nhưng chưa chọn gợi ý (GEO-11) */}
      {isDraftDirty && !dropdownOpen && (
        <div className="nav-draft-warning">
          Chưa chọn địa chỉ gợi ý — tuyến hiện tại đang tính từ: <strong>{origin.name}</strong>
        </div>
      )}

      {/* 2 nút chọn điểm đi nhanh: Vị trí của tôi + Chọn trên bản đồ */}
      <div className="nav-origin-actions">
        <button
          type="button"
          className="nav-origin-action-btn"
          onClick={handleUseGpsClick}
          disabled={isLocatingOrigin}
        >
          <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
            <circle cx="12" cy="12" r="3" />
            <path d="M12 2v3m0 14v3M2 12h3m14 0h3" />
          </svg>
          <span>{isLocatingOrigin ? 'Đang định vị...' : 'Vị trí của tôi'}</span>
        </button>

        <button
          type="button"
          className={`nav-origin-action-btn ${isPickingOnMap ? 'is-active' : ''}`}
          onClick={handleToggleMapPickClick}
        >
          <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
            <path d="M21 10c0 7-9 13-9 13s-9-6-9-13a9 9 0 0 1 18 0z" />
            <circle cx="12" cy="10" r="3" />
          </svg>
          <span>{isPickingOnMap ? 'Đang chọn...' : 'Chọn trên bản đồ'}</span>
        </button>
      </div>

      {isPickingOnMap && (
        <div className="nav-pick-hint">
          Chạm vào một điểm bất kỳ trên bản đồ để đặt điểm xuất phát.
        </div>
      )}

      {/* Accordion Điểm xuất phát gợi ý (thu gọn mặc định) */}
      {landmarks.length > 0 && (
        <div className="nav-accordion">
          <button
            type="button"
            className="nav-accordion-trigger"
            onClick={() => setShowLandmarks((v) => !v)}
            aria-expanded={showLandmarks}
          >
            <span>Điểm xuất phát gợi ý</span>
            <svg
              className={`nav-chevron-icon ${showLandmarks ? 'is-open' : ''}`}
              viewBox="0 0 24 24"
              width="14"
              height="14"
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinecap="round"
              strokeLinejoin="round"
            >
              <polyline points="6 9 12 15 18 9" />
            </svg>
          </button>

          {showLandmarks && (
            <div className="nav-landmarks-grid">
              <button
                type="button"
                className="nav-landmark-chip"
                onClick={handleResetHubClick}
              >
                Trung tâm khu vực
              </button>
              {landmarks.map((lm) => {
                const isSelected = origin.name === lm.name
                return (
                  <button
                    key={lm.id}
                    type="button"
                    className={`nav-landmark-chip ${isSelected ? 'is-selected' : ''}`}
                    onClick={() => handleLandmarkClick(lm)}
                  >
                    {lm.name}
                  </button>
                )
              })}
            </div>
          )}
        </div>
      )}

      {/* 3 phương tiện di chuyển (chiều cao gọn ~64px, chỉ hiện thời gian ở đây để không lặp) */}
      <div className="nav-vehicle-grid">
        <button
          type="button"
          className={`nav-vehicle-card ${vehicle === 'motorcycle' ? 'is-active' : ''}`}
          onClick={() => onChangeVehicle('motorcycle')}
        >
          <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round">
            <circle cx="5.5" cy="17.5" r="3" />
            <circle cx="18.5" cy="17.5" r="3" />
            <path d="M15 6h3l2 5h-5l-3 4H8.5" />
            <path d="M6 14.5 9 10h3.5" />
          </svg>
          <span className="nav-vehicle-label">Xe máy</span>
          <strong className="nav-vehicle-eta">
            {routeData ? formatDurationVi(routeData.estimates.motorcycleMinutes) : '--'}
          </strong>
        </button>

        <button
          type="button"
          className={`nav-vehicle-card ${vehicle === 'car' ? 'is-active' : ''}`}
          onClick={() => onChangeVehicle('car')}
        >
          <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round">
            <path d="M5 17h14v-5l-2-5H7l-2 5v5z" />
            <circle cx="7.5" cy="17.5" r="1.5" />
            <circle cx="16.5" cy="17.5" r="1.5" />
            <path d="M5 12h14" />
          </svg>
          <span className="nav-vehicle-label">Ô tô</span>
          <strong className="nav-vehicle-eta">
            {routeData ? formatDurationVi(routeData.estimates.carMinutes) : '--'}
          </strong>
        </button>

        <button
          type="button"
          className={`nav-vehicle-card ${vehicle === 'foot' ? 'is-active' : ''}`}
          onClick={() => onChangeVehicle('foot')}
        >
          <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round">
            <circle cx="13" cy="4.5" r="1.8" />
            <path d="m10 21 1.5-5.5L9 13l2-4.5 3.5 1.5 2 3" />
            <path d="m14 15 2.5 6" />
          </svg>
          <span className="nav-vehicle-label">Đi bộ</span>
          <strong className="nav-vehicle-eta">
            {routeData ? formatDurationVi(routeData.estimates.footMinutes) : '--'}
          </strong>
        </button>
      </div>

      {/* Trạng thái Loading / Error */}
      {isLoading && (
        <div className="nav-status-row is-loading">
          <span className="nav-status-spinner" />
          <span>Đang tính tuyến đường...</span>
        </div>
      )}

      {error && !isLoading && (
        <div className="nav-status-row is-error">
          <span>{error}</span>
        </div>
      )}

      {/* Tóm tắt gọn: chỉ hiện quãng đường + tuyến đường chính (không lặp thời gian, không badge thừa) */}
      {routeData && !isLoading && (
        <div className="nav-summary-block">
          <div className="nav-summary-compact-row">
            <strong className="nav-summary-dist-main">{distanceText}</strong>
            <span className="nav-summary-dot">·</span>
            <span className="nav-summary-via-inline" title={routeData.summaryStreet}>
              {routeData.summaryStreet}
            </span>
          </div>

          {isVeryFarRoute && (
            <div className="nav-far-note">
              Điểm xuất phát cách quán khá xa ({distanceText}, khác khu vực).
            </div>
          )}

          {routeData.steps.length > 0 && (
            <div className="nav-steps-accordion">
              <button
                type="button"
                className="nav-accordion-trigger is-strong"
                onClick={() => setShowSteps((v) => !v)}
                aria-expanded={showSteps}
              >
                <span>Chi tiết tuyến đường ({routeData.steps.length} đoạn)</span>
                <svg
                  className={`nav-chevron-icon ${showSteps ? 'is-open' : ''}`}
                  viewBox="0 0 24 24"
                  width="14"
                  height="14"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                >
                  <polyline points="6 9 12 15 18 9" />
                </svg>
              </button>

              {showSteps && (
                <ol className="nav-steps-list">
                  {routeData.steps.map((step, idx) => (
                    <li key={idx} className="nav-step-row">
                      <span className="nav-step-index">{idx + 1}</span>
                      <div className="nav-step-content">
                        <p className="nav-step-text">{step.instruction}</p>
                        {step.distanceMeters > 0 && (
                          <span className="nav-step-dist">
                            {step.distanceMeters >= 1000
                              ? `${(step.distanceMeters / 1000).toFixed(1).replace('.', ',')} km`
                              : `${step.distanceMeters} m`}
                          </span>
                        )}
                      </div>
                    </li>
                  ))}
                </ol>
              )}
            </div>
          )}

          {/* Nút điều hướng Google Maps */}
          <a
            href={gmapsNavUrl}
            target="_blank"
            rel="noopener noreferrer"
            className="nav-gmaps-cta"
          >
            <svg viewBox="0 0 24 24" width="13" height="13" fill="currentColor" aria-hidden="true">
              <path d="M21 3L3 10.53v.98l6.84 2.65L12.48 21h.98L21 3z" />
            </svg>
            <span>Mở Google Maps ↗</span>
          </a>
        </div>
      )}
    </aside>
  )
}
