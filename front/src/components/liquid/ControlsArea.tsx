import { useEffect, useRef, useState, type FormEvent } from 'react'
import type { LocationHub } from './geoUtils'
import { POPULAR_HUBS, RADIUS_OPTIONS } from './geoUtils'
import SearchMediaPreview, { type VisualSearchQueryState } from './SearchMediaPreview'

interface ControlsAreaProps {
  inputValue: string
  onInputChange: (val: string) => void
  onSubmit: (url: string) => void
  hasError: boolean
  filterMode: 'trending' | 'nearby'
  onFilterModeChange: (mode: 'trending' | 'nearby') => void
  selectedRadius: number
  onRadiusChange: (radiusKm: number) => void
  currentHub: LocationHub
  onSelectHub: (hub: LocationHub) => void
  onUseCurrentLocation: () => void
  isLocating: boolean
  matchedCount: number
  unitLabel?: 'quán' | 'video'
  isAuthenticated?: boolean
  onRequireLogin?: () => void
  activeSearchQuery?: string
  onClearSearch?: () => void
  onVisualSearch?: (files: File[]) => void
  isVisualSearching?: boolean
  visualSearchState?: VisualSearchQueryState | null
  onCancelVisualSearch?: () => void
  onRetryVisualSearch?: () => void
  onClearVisualSearch?: () => void
}

export default function ControlsArea({
  inputValue,
  onInputChange,
  onSubmit,
  hasError,
  filterMode,
  onFilterModeChange,
  selectedRadius,
  onRadiusChange,
  currentHub,
  onSelectHub,
  onUseCurrentLocation,
  isLocating,
  matchedCount,
  unitLabel = 'quán',
  isAuthenticated = false,
  onRequireLogin,
  activeSearchQuery = '',
  onClearSearch,
  onVisualSearch,
  isVisualSearching = false,
  visualSearchState = null,
  onCancelVisualSearch,
  onRetryVisualSearch,
  onClearVisualSearch,
}: ControlsAreaProps) {
  const [isCollapsed, setIsCollapsed] = useState(false)
  const [openMenu, setOpenMenu] = useState<'hub' | 'radius' | null>(null)
  const menuWrapRef = useRef<HTMLDivElement>(null)
  const visualFileInputRef = useRef<HTMLInputElement>(null)

  useEffect(() => {
    if (!openMenu) return
    const handleClickOutside = (e: MouseEvent) => {
      if (menuWrapRef.current && !menuWrapRef.current.contains(e.target as Node)) {
        setOpenMenu(null)
      }
    }
    document.addEventListener('mousedown', handleClickOutside)
    return () => document.removeEventListener('mousedown', handleClickOutside)
  }, [openMenu])

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault()
    const val = inputValue.trim()
    const isVideoUrl = /(tiktok\.com|youtu\.?be)/i.test(val)
    if (isVideoUrl && !isAuthenticated) {
      onRequireLogin?.()
      return
    }
    onSubmit(inputValue)
  }

  const handleClear = () => {
    onInputChange('')
  }

  // Nếu người dùng chọn thu gọn để ngắm trọn bản đồ rộng rãi
  if (isCollapsed) {
    return (
      <section className="controls-area is-collapsed" aria-label="Bảng điều khiển thu gọn">
        <button
          type="button"
          className="controls-collapsed-pill liquid-glass"
          onClick={() => setIsCollapsed(false)}
          title="Mở rộng tìm kiếm & bộ lọc"
          aria-label="Mở rộng bảng điều khiển"
        >
          <span className="collapsed-pill-icon">🔍</span>
          <span className="collapsed-pill-text">Tìm kiếm & Lọc quán</span>
          <span className="collapsed-pill-badge">{matchedCount} quán</span>
          <span className="collapsed-pill-chevron" aria-hidden="true">
            <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="2.5">
              <polyline points="18 15 12 9 6 15" />
            </svg>
          </span>
        </button>
      </section>
    )
  }

  return (
    <section className="controls-area" aria-label="Khu vực điều khiển và khám phá">
      {/* Thanh công cụ Khám phá Thông minh & Bộ lọc Bán kính (gộp liền mạch với preview ảnh/video) */}
      <div className="discovery-filter-toolbar liquid-glass">
        {visualSearchState && (
          <SearchMediaPreview
            state={visualSearchState}
            onChangeMedia={() => visualFileInputRef.current?.click()}
            onCancel={() => onCancelVisualSearch?.()}
            onRetry={() => onRetryVisualSearch?.()}
            onClear={() => onClearVisualSearch?.()}
          />
        )}
        {/* Hàng 1: Chuyển đổi chế độ (🔥 Nổi tiếng vs 📍 Quanh vị trí) + Nút Thu gọn */}
        <div className="filter-header-row">
          <div className="filter-mode-pills">
            <button
              type="button"
              className={`mode-pill-btn ${filterMode === 'trending' ? 'active' : ''}`}
              onClick={() => onFilterModeChange('trending')}
              title="Top 20 quán ăn nổi bật nhất hệ thống"
            >
              <span className="mode-pill-icon">🔥</span>
              <span className="mode-pill-label">Nổi bật</span>
            </button>
            <button
              type="button"
              className={`mode-pill-btn ${filterMode === 'nearby' ? 'active' : ''}`}
              onClick={() => onFilterModeChange('nearby')}
              title="Lọc các quán ăn theo bán kính quanh vị trí đang đứng"
            >
              <span className="mode-pill-icon">📍</span>
              <span className="mode-pill-label">Quanh đây</span>
            </button>
          </div>

          <div className="filter-right-tools">
            {activeSearchQuery && (
              <button
                type="button"
                className="controls-collapse-toggle-btn"
                onClick={() => onClearSearch?.()}
                title="Xóa bộ lọc từ khóa"
                style={{ background: 'rgba(22, 101, 52, 0.12)', color: '#166534', fontWeight: 600 }}
              >
                <span>🔍 {activeSearchQuery}</span>
                <span style={{ marginLeft: 4 }}>×</span>
              </button>
            )}
            {/* Badge hiển thị số lượng quán tìm thấy */}
            <div className="matched-spots-badge">
              <span className="spots-pulse" />
              <span className="spots-count">
                {matchedCount} {unitLabel} {filterMode === 'nearby' ? `(${selectedRadius}km)` : ''}
              </span>
            </div>

            {/* Nút Thu gọn bảng điều khiển */}
            <button
              type="button"
              className="controls-collapse-toggle-btn"
              onClick={() => setIsCollapsed(true)}
              title="Thu gọn để xem bản đồ rộng hơn"
              aria-label="Thu gọn"
              style={{ padding: '5px 8px' }}
            >
              <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="2.5">
                <polyline points="6 9 12 15 18 9" />
              </svg>
            </button>
          </div>
        </div>

        {/* Hàng 2: Khi ở chế độ 'Quanh đây' -> 1 dòng gọn gồm GPS + Custom Dropdown Khu vực + Custom Dropdown Bán kính */}
        {filterMode === 'nearby' && (
          <div
            ref={menuWrapRef}
            className="radius-control-panel"
            style={{
              display: 'flex',
              flexDirection: 'row',
              alignItems: 'center',
              gap: '8px',
              flexWrap: 'wrap',
              paddingTop: '8px',
            }}
          >
            <button
              type="button"
              className={`hub-chip ${currentHub.id === 'user-gps' ? 'active' : ''}`}
              onClick={() => {
                setOpenMenu(null)
                onUseCurrentLocation()
              }}
              disabled={isLocating}
              title="Lấy vị trí GPS hiện tại của bạn"
            >
              <span className="chip-ico">{isLocating ? '⏳' : '📍'}</span>
              <span>{isLocating ? 'Định vị...' : 'GPS tôi'}</span>
            </button>

            {/* Custom Dropdown: Khu vực */}
            <div style={{ position: 'relative' }}>
              <button
                type="button"
                className={`hub-chip ${currentHub.id !== 'user-gps' ? 'active' : ''}`}
                onClick={() => setOpenMenu((prev) => (prev === 'hub' ? null : 'hub'))}
                aria-expanded={openMenu === 'hub'}
              >
                <span className="chip-ico">{currentHub.icon || '📍'}</span>
                <span>{currentHub.name}</span>
                <span style={{ fontSize: '10px', marginLeft: '2px', opacity: 0.75 }}>▾</span>
              </button>

              {openMenu === 'hub' && (
                <div
                  style={{
                    position: 'absolute',
                    bottom: 'calc(100% + 8px)',
                    left: 0,
                    minWidth: '175px',
                    background: 'rgba(255, 255, 255, 0.97)',
                    backdropFilter: 'blur(16px)',
                    border: '1px solid rgba(27, 67, 50, 0.14)',
                    borderRadius: '14px',
                    boxShadow: '0 10px 28px rgba(15, 23, 42, 0.14)',
                    padding: '6px',
                    display: 'flex',
                    flexDirection: 'column',
                    gap: '2px',
                    zIndex: 80,
                  }}
                >
                  {POPULAR_HUBS.map((hub) => {
                    const isSelected = currentHub.id === hub.id
                    return (
                      <button
                        key={hub.id}
                        type="button"
                        onClick={() => {
                          onSelectHub(hub)
                          setOpenMenu(null)
                        }}
                        style={{
                          display: 'flex',
                          alignItems: 'center',
                          justifyContent: 'space-between',
                          gap: '8px',
                          width: '100%',
                          padding: '7px 10px',
                          borderRadius: '10px',
                          border: 'none',
                          background: isSelected ? 'rgba(27, 67, 50, 0.1)' : 'transparent',
                          color: isSelected ? '#1b4332' : '#334155',
                          fontWeight: isSelected ? 700 : 500,
                          fontSize: '12.5px',
                          cursor: 'pointer',
                          textAlign: 'left',
                        }}
                      >
                        <span>
                          {hub.icon} {hub.name}
                        </span>
                        {isSelected && <span style={{ color: '#1b4332' }}>✓</span>}
                      </button>
                    )
                  })}
                  <div
                    style={{
                      fontSize: '11px',
                      color: '#64748b',
                      padding: '6px 10px 3px',
                      borderTop: '1px dashed rgba(148, 163, 184, 0.35)',
                      marginTop: '3px',
                    }}
                  >
                    💡 Chạm hoặc kéo ghim hồng trên bản đồ để đổi tâm
                  </div>
                </div>
              )}
            </div>

            {/* Custom Dropdown: Bán kính */}
            <div style={{ position: 'relative' }}>
              <button
                type="button"
                className="hub-chip"
                onClick={() => setOpenMenu((prev) => (prev === 'radius' ? null : 'radius'))}
                aria-expanded={openMenu === 'radius'}
              >
                <span className="chip-ico">📏</span>
                <span>{selectedRadius} km</span>
                <span style={{ fontSize: '10px', marginLeft: '2px', opacity: 0.75 }}>▾</span>
              </button>

              {openMenu === 'radius' && (
                <div
                  style={{
                    position: 'absolute',
                    bottom: 'calc(100% + 8px)',
                    left: 0,
                    minWidth: '115px',
                    background: 'rgba(255, 255, 255, 0.97)',
                    backdropFilter: 'blur(16px)',
                    border: '1px solid rgba(27, 67, 50, 0.14)',
                    borderRadius: '14px',
                    boxShadow: '0 10px 28px rgba(15, 23, 42, 0.14)',
                    padding: '6px',
                    display: 'flex',
                    flexDirection: 'column',
                    gap: '2px',
                    zIndex: 80,
                  }}
                >
                  {RADIUS_OPTIONS.map((km) => {
                    const isSelected = selectedRadius === km
                    return (
                      <button
                        key={km}
                        type="button"
                        onClick={() => {
                          onRadiusChange(km)
                          setOpenMenu(null)
                        }}
                        style={{
                          display: 'flex',
                          alignItems: 'center',
                          justifyContent: 'space-between',
                          width: '100%',
                          padding: '7px 10px',
                          borderRadius: '10px',
                          border: 'none',
                          background: isSelected ? 'rgba(27, 67, 50, 0.1)' : 'transparent',
                          color: isSelected ? '#1b4332' : '#334155',
                          fontWeight: isSelected ? 700 : 500,
                          fontSize: '12.5px',
                          cursor: 'pointer',
                        }}
                      >
                        <span>📏 {km} km</span>
                        {isSelected && <span style={{ color: '#1b4332' }}>✓</span>}
                      </button>
                    )
                  })}
                </div>
              )}
            </div>
          </div>
        )}
      </div>

      {/* Pill Input & Circular Search Button Row */}
      <form className="input-action-group" onSubmit={handleSubmit}>
        <div className={`input-pill-wrapper liquid-glass ${hasError ? 'shake-error' : ''}`}>
          <div className="input-icon-slot">
            <svg
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinecap="round"
              strokeLinejoin="round"
              className="link-svg"
              width="18"
              height="18"
            >
              <path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71" />
              <path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71" />
            </svg>
          </div>

          <input
            type="text"
            className="video-input"
            value={inputValue}
            onChange={(e) => onInputChange(e.target.value)}
            placeholder={
              isAuthenticated
                ? 'Tìm quán hoặc dán link TikTok...'
                : 'Tìm quán ăn, món ngon...'
            }
            autoComplete="off"
            spellCheck="false"
            aria-label="Tìm quán ăn hoặc dán link video TikTok"
          />

          {inputValue.length > 0 && (
            <button
              type="button"
              className="clear-btn"
              onClick={handleClear}
              title="Xóa nội dung"
              aria-label="Xóa nội dung"
            >
              <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="2">
                <line x1="18" y1="6" x2="6" y2="18" />
                <line x1="6" y1="6" x2="18" y2="18" />
              </svg>
            </button>
          )}

          {onVisualSearch && (
            <>
              <input
                ref={visualFileInputRef}
                type="file"
                accept="image/*,video/*"
                multiple
                style={{ display: 'none' }}
                onChange={(e) => {
                  const list = e.target.files ? Array.from(e.target.files) : []
                  e.target.value = ''
                  if (list.length > 0) {
                    onVisualSearch(list)
                  }
                }}
              />
              <button
                type="button"
                className="paste-btn"
                onClick={() => {
                  if (!isAuthenticated) {
                    onRequireLogin?.()
                    return
                  }
                  visualFileInputRef.current?.click()
                }}
                title={
                  isVisualSearching
                    ? 'Đang tìm quán... (Nhấn để chọn ảnh/video khác)'
                    : 'Chọn 1 video hoặc nhiều ảnh cùng quán'
                }
                aria-label="Tìm bằng ảnh hoặc video"
                style={isVisualSearching ? { opacity: 0.7 } : undefined}
              >
                {isVisualSearching ? (
                  <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="2.2">
                    <circle cx="12" cy="12" r="9" strokeDasharray="28 18" />
                  </svg>
                ) : (
                  <svg
                    viewBox="0 0 24 24"
                    width="15"
                    height="15"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="2"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                  >
                    <path d="M23 19a2 2 0 0 1-2 2H3a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4l2-3h6l2 3h4a2 2 0 0 1 2 2z" />
                    <circle cx="12" cy="13" r="4" />
                  </svg>
                )}
              </button>
            </>
          )}
        </div>

        {/* Circular search button */}
        <button
          type="submit"
          className="search-btn-circle liquid-glass"
          title="Tìm kiếm & Tải Video"
          aria-label="Tìm kiếm"
        >
          <div className="search-icon-wrapper">
            <svg
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2.5"
              strokeLinecap="round"
              strokeLinejoin="round"
              width="18"
              height="18"
            >
              <circle cx="11" cy="11" r="8" />
              <line x1="21" y1="21" x2="16.65" y2="16.65" />
            </svg>
          </div>
        </button>
      </form>
    </section>
  )
}
