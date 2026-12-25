import { useEffect, useMemo, useState } from 'react'
import type { DrawerMode, SavedFoodSpotItem, VideoPlaylistItem } from './types'
import { videosApi } from '../../services/api'

interface HistoryEntry {
  id: string
  submitted_url: string
  status: string
  created_at: string
  error_message?: string | null
  restaurant?: {
    id: string
    name: string
    address?: string | null
    latitude?: number | null
    longitude?: number | null
    category?: string | null
  } | null
}

export interface SavedPlaceItem {
  id: string
  placeId?: string
  name: string
  address: string
  lat: number
  lng: number
  category: string
  icon: string
  thumbnailUrl?: string
  videoCount?: number
  videos: SavedFoodSpotItem[]
}

interface LiquidDrawerProps {
  mode: DrawerMode | null
  playlist: VideoPlaylistItem[]
  savedSpots?: SavedFoodSpotItem[]
  savedPlaces?: SavedPlaceItem[]
  onClose: () => void
  onSelectPlaylistItem: (index: number) => void
  onSelectSavedSpot?: (spot: SavedFoodSpotItem) => void
  onSelectSavedPlace?: (place: SavedPlaceItem) => void
  onUnsaveSpot?: (spotId: string) => void
  onUnsavePlace?: (placeId: string) => void
  onSelectHistoryPlace?: (item: {
    url: string
    name: string
    address: string
    lat: number
    lng: number
    placeId: string
  }) => void
}

export default function LiquidDrawer({
  mode,
  playlist,
  savedSpots = [],
  savedPlaces = [],
  onClose,
  onSelectPlaylistItem,
  onSelectSavedSpot,
  onSelectSavedPlace,
  onUnsaveSpot,
  onUnsavePlace,
  onSelectHistoryPlace,
}: LiquidDrawerProps) {
  // 2 Option lựa chọn xem trong Bảng lưu: Video đã lưu HOẶC Địa điểm đã lưu (lọc ngược từ video)
  const [viewOption, setViewOption] = useState<'videos' | 'places'>('videos')
  const [historyItems, setHistoryItems] = useState<HistoryEntry[]>([])
  const [historyLoading, setHistoryLoading] = useState(false)
  const isOpen = mode !== null

  useEffect(() => {
    if (mode !== 'history') return
    let cancelled = false
    setHistoryLoading(true)
    videosApi
      .getAnalysisHistory()
      .then((rows) => {
        if (!cancelled && Array.isArray(rows)) {
          setHistoryItems(rows as unknown as HistoryEntry[])
        }
      })
      .catch(() => {})
      .finally(() => {
        if (!cancelled) setHistoryLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [mode])

  // Danh sách Địa điểm đã lưu độc lập 100% từ bảng saved_places (tách bạch với Video đã lưu)
  const savedPlacesList = useMemo<SavedPlaceItem[]>(() => {
    return savedPlaces
      .filter((p) => Boolean(p.placeId || p.id))
      .map((p) => {
        const key = p.placeId || p.id
        const matchFromPlaylist = playlist.find((item) => item.placeId === key)
        return {
          ...p,
          thumbnailUrl: p.thumbnailUrl || matchFromPlaylist?.thumbnailUrl,
          videoCount: p.videoCount || matchFromPlaylist?.videoCount || 0,
        }
      })
  }, [savedPlaces, playlist])

  const getHeaderInfo = () => {
    switch (mode) {
      case 'saved-spots':
        return {
          title: 'Đã lưu',
          subtitle: '',
          icon: (
            <svg
              viewBox="0 0 24 24"
              width="20"
              height="20"
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinecap="round"
              strokeLinejoin="round"
            >
              <path d="M19 21l-7-5-7 5V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2z" />
            </svg>
          ),
        }
      case 'liked-videos':
        return {
          title: 'Các Video Đã Thích',
          subtitle: `${playlist.length} video thịnh hành đã lưu trong bộ sưu tập`,
          icon: (
            <svg viewBox="0 0 24 24" width="20" height="20" fill="currentColor">
              <path d="M12 21.35l-1.45-1.32C5.4 15.36 2 12.28 2 8.5 2 5.42 4.42 3 7.5 3c1.74 0 3.41.81 4.5 2.09C13.09 3.81 14.76 3 16.5 3 19.58 3 22 5.42 22 8.5c0 3.78-3.4 6.86-8.55 11.54L12 21.35z" />
            </svg>
          ),
        }
      case 'liked-places':
        return {
          title: 'Các Địa Điểm Đã Thích',
          subtitle: 'Quán ăn & địa danh đã lưu trên bản đồ',
          icon: (
            <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" strokeWidth="2">
              <path d="M21 10c0 7-9 13-9 13s-9-6-9-13a9 9 0 0 1 18 0z" />
              <circle cx="12" cy="10" r="3" />
            </svg>
          ),
        }
      case 'history':
        return {
          title: 'Lịch Sử Tìm Kiếm',
          subtitle: `${historyItems.length} video bạn từng dán link tìm kiếm`,
          icon: (
            <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" strokeWidth="2">
              <polyline points="1 4 1 10 7 10" />
              <path d="M3.51 15a9 9 0 1 0 2.13-9.36L1 10" />
              <polyline points="12 6 12 12 16 14" />
            </svg>
          ),
        }
      default:
        return { title: '', subtitle: '', icon: null }
    }
  }

  const { title, subtitle, icon } = getHeaderInfo()

  return (
    <>
      <div
        className={`drawer-backdrop ${isOpen ? 'active' : ''}`}
        onClick={onClose}
        aria-hidden="true"
      />
      <aside className={`liquid-glass-drawer ${isOpen ? 'active' : ''}`} aria-hidden={!isOpen}>
        <div className="drawer-header">
          <div className="drawer-title-group">
            <div className="drawer-icon-badge">{icon}</div>
            <div>
              <h3 className="drawer-title">{title}</h3>
              {subtitle && <p className="drawer-subtitle">{subtitle}</p>}
            </div>
          </div>
          <button
            type="button"
            className="drawer-close-btn liquid-glass"
            onClick={onClose}
            aria-label="Đóng"
          >
            <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="2">
              <line x1="18" y1="6" x2="6" y2="18" />
              <line x1="6" y1="6" x2="18" y2="18" />
            </svg>
          </button>
        </div>

        {/* 2 Tab phân tách rõ: Video (saved_videos) vs Địa điểm (saved_places) */}
        {mode === 'saved-spots' && (
          <div className="drawer-filter-pills" role="tablist" aria-label="Danh mục đã lưu">
            <button
              type="button"
              role="tab"
              aria-selected={viewOption === 'videos'}
              className={`drawer-pill ${viewOption === 'videos' ? 'active' : ''}`}
              onClick={() => setViewOption('videos')}
            >
              <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                <path d="M20.84 4.61a5.5 5.5 0 0 0-7.78 0L12 5.67l-1.06-1.06a5.5 5.5 0 0 0-7.78 7.78l1.06 1.06L12 21.23l7.78-7.78 1.06-1.06a5.5 5.5 0 0 0 0-7.78z" />
              </svg>
              <span>Video ({savedSpots.length})</span>
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={viewOption === 'places'}
              className={`drawer-pill ${viewOption === 'places' ? 'active' : ''}`}
              onClick={() => setViewOption('places')}
            >
              <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                <path d="M19 21l-7-5-7 5V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2z" />
              </svg>
              <span>Địa điểm ({savedPlacesList.length})</span>
            </button>
          </div>
        )}

        <div className="drawer-body">
          {/* ============================================================== */}
          {/* 1. TAB VIDEO ĐÃ LƯU                                            */}
          {/* ============================================================== */}
          {mode === 'saved-spots' && viewOption === 'videos' && (
            <>
              {savedSpots.length === 0 ? (
                <div className="drawer-empty-state">
                  <h4 className="empty-title">Chưa có video nào được lưu</h4>
                  <p className="empty-desc">
                    Khi đang xem video review, bấm biểu tượng <strong>trái tim</strong> ở cạnh khung video để lưu lại tại đây.
                  </p>
                </div>
              ) : (
                savedSpots.map((spot) => {
                  const thumb =
                    spot.thumbnailUrl ||
                    playlist.find((p) => p.id === spot.id || (spot.placeId && p.placeId === spot.placeId))
                      ?.thumbnailUrl
                  return (
                    <div
                      key={spot.id}
                      className="drawer-card saved-spot-card is-clean-card"
                      onClick={() => {
                        if (onSelectSavedSpot) {
                          onSelectSavedSpot(spot)
                        }
                        onClose()
                      }}
                    >
                      {thumb ? (
                        <img
                          src={thumb}
                          alt={spot.locationName || spot.title}
                          className="drawer-card-thumb"
                          referrerPolicy="no-referrer"
                          onError={(e) => {
                            ;(e.currentTarget as HTMLImageElement).style.display = 'none'
                          }}
                        />
                      ) : (
                        <div className="drawer-card-icon-svg" aria-hidden="true">
                          <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="2">
                            <polygon points="5 3 19 12 5 21 5 3" />
                          </svg>
                        </div>
                      )}
                      <div className="drawer-card-info">
                        <div className="drawer-card-title">{spot.locationName || spot.title}</div>
                        {spot.desc && <div className="drawer-card-desc is-multiline">{spot.desc}</div>}
                        {spot.author && (
                          <div className="drawer-card-meta">
                            <span className="drawer-author-tag">@{spot.author.replace(/^@/, '')}</span>
                          </div>
                        )}
                      </div>
                      {onUnsaveSpot && (
                        <button
                          type="button"
                          className="drawer-action-btn unsave-btn"
                          title="Bỏ lưu video"
                          aria-label="Bỏ lưu video"
                          onClick={(e) => {
                            e.stopPropagation()
                            onUnsaveSpot(spot.id)
                          }}
                        >
                          ✕
                        </button>
                      )}
                    </div>
                  )
                })
              )}
            </>
          )}

          {/* ============================================================== */}
          {/* 2. TAB ĐỊA ĐIỂM ĐÃ LƯU                                         */}
          {/* ============================================================== */}
          {mode === 'saved-spots' && viewOption === 'places' && (
            <>
              {savedPlacesList.length === 0 ? (
                <div className="drawer-empty-state">
                  <h4 className="empty-title">Chưa có địa điểm nào được lưu</h4>
                  <p className="empty-desc">
                    Bấm vào ghim quán trên bản đồ rồi chọn biểu tượng <strong>đánh dấu</strong> trên thẻ thông tin để lưu quán tại đây.
                  </p>
                </div>
              ) : (
                savedPlacesList.map((place) => {
                  const vidCount = place.videoCount || 0
                  return (
                    <div
                      key={place.id}
                      className="drawer-card saved-spot-card is-clean-card"
                      onClick={() => {
                        if (onSelectSavedPlace) {
                          onSelectSavedPlace(place)
                        }
                        onClose()
                      }}
                    >
                      {place.thumbnailUrl ? (
                        <img
                          src={place.thumbnailUrl}
                          alt={place.name}
                          className="drawer-card-thumb"
                          referrerPolicy="no-referrer"
                          onError={(e) => {
                            ;(e.currentTarget as HTMLImageElement).style.display = 'none'
                          }}
                        />
                      ) : (
                        <div className="drawer-card-icon-svg" aria-hidden="true">
                          <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="2">
                            <path d="M21 10c0 7-9 13-9 13s-9-6-9-13a9 9 0 0 1 18 0z" />
                            <circle cx="12" cy="10" r="3" />
                          </svg>
                        </div>
                      )}
                      <div className="drawer-card-info">
                        <div className="drawer-card-title">{place.name}</div>
                        <div className="drawer-card-desc is-multiline">{place.address}</div>
                        {vidCount >= 2 && (
                          <div className="drawer-card-meta">
                            <span className="drawer-video-count-badge">{vidCount} video review</span>
                          </div>
                        )}
                      </div>
                      {onUnsavePlace && place.placeId && (
                        <button
                          type="button"
                          className="drawer-action-btn unsave-btn"
                          title="Bỏ lưu địa điểm"
                          aria-label="Bỏ lưu địa điểm"
                          onClick={(e) => {
                            e.stopPropagation()
                            onUnsavePlace(place.placeId!)
                          }}
                        >
                          ✕
                        </button>
                      )}
                    </div>
                  )
                })
              )}
            </>
          )}

          {/* ============================================================== */}
          {/* 3. CÁC VIEW KHÁC (BẢO TOÀN LỊCH SỬ PHÂN TÍCH & VIEW PHỤ)       */}
          {/* ============================================================== */}
          {mode === 'liked-places' &&
            playlist.map((item, idx) => (
              <div
                key={item.id}
                className="drawer-card liquid-glass"
                onClick={() => {
                  onSelectPlaylistItem(idx)
                  onClose()
                }}
              >
                <div className="drawer-card-icon">📍</div>
                <div className="drawer-card-info">
                  <div className="drawer-card-title">{item.locationName}</div>
                  <div className="drawer-card-desc">{item.desc}</div>
                </div>
                <span
                  className="drawer-card-badge"
                  style={{ background: 'rgba(0, 223, 162, 0.15)', color: '#00dfa2' }}
                >
                  Bay tới Map
                </span>
              </div>
            ))}

          {mode === 'history' && (
            <>
              {historyLoading ? (
                <div className="drawer-empty-state">
                  <div className="empty-icon">⏳</div>
                  <h4 className="empty-title">Đang tải lịch sử tìm kiếm...</h4>
                </div>
              ) : historyItems.length === 0 ? (
                <div className="drawer-empty-state">
                  <div className="empty-icon">🔎</div>
                  <h4 className="empty-title">Chưa có lịch sử tìm kiếm</h4>
                  <p className="empty-desc">
                    Các quán ăn bạn từng dán link TikTok tìm kiếm sẽ tự động lưu lại tại đây để dễ tìm lại.
                  </p>
                </div>
              ) : (
                historyItems.map((item) => {
                  const rest = item.restaurant
                  const hasCoords =
                    rest && typeof rest.latitude === 'number' && typeof rest.longitude === 'number'
                  const isUnknown = item.status === 'COMPLETED' && !rest
                  const timeStr = item.created_at
                    ? new Date(item.created_at).toLocaleString('vi-VN', {
                        hour: '2-digit',
                        minute: '2-digit',
                        day: '2-digit',
                        month: '2-digit',
                      })
                    : ''

                  let badgeText = 'Đang xử lý'
                  let badgeBg = 'rgba(2, 132, 199, 0.12)'
                  let badgeColor = '#0284c7'
                  if (item.status === 'COMPLETED' && rest) {
                    badgeText = 'Đã tìm thấy'
                    badgeBg = 'rgba(22, 163, 74, 0.14)'
                    badgeColor = '#15803d'
                  } else if (isUnknown) {
                    badgeText = 'Không rõ quán'
                    badgeBg = 'rgba(217, 119, 6, 0.14)'
                    badgeColor = '#b45309'
                  } else if (item.status === 'FAILED') {
                    badgeText = 'Thất bại'
                    badgeBg = 'rgba(220, 38, 38, 0.14)'
                    badgeColor = '#dc2626'
                  }

                  return (
                    <div
                      key={item.id}
                      className="drawer-card liquid-glass"
                      style={{ cursor: hasCoords ? 'pointer' : 'default' }}
                      onClick={() => {
                        if (hasCoords && rest && onSelectHistoryPlace) {
                          onSelectHistoryPlace({
                            url: item.submitted_url,
                            name: rest.name,
                            address: rest.address || '',
                            lat: rest.latitude as number,
                            lng: rest.longitude as number,
                            placeId: rest.id,
                          })
                          onClose()
                        }
                      }}
                    >
                      <div className="drawer-card-icon">{rest ? '🍜' : isUnknown ? '❓' : '⚡'}</div>
                      <div className="drawer-card-info">
                        <div className="drawer-card-title">
                          {rest ? rest.name : isUnknown ? 'Không tìm thấy địa điểm' : item.submitted_url}
                        </div>
                        <div className="drawer-card-desc">
                          {rest?.address ? `📍 ${rest.address}` : item.submitted_url}
                          {timeStr ? ` • ${timeStr}` : ''}
                        </div>
                      </div>
                      <span
                        className="drawer-card-badge"
                        style={{ background: badgeBg, color: badgeColor, flexShrink: 0 }}
                      >
                        {badgeText}
                      </span>
                    </div>
                  )
                })
              )}
            </>
          )}

          {mode === 'liked-videos' &&
            playlist.map((item, idx) => (
              <div
                key={item.id}
                className="drawer-card liquid-glass"
                onClick={() => {
                  onSelectPlaylistItem(idx)
                  onClose()
                }}
              >
                <div className="drawer-card-icon">{item.icon}</div>
                <div className="drawer-card-info">
                  <div className="drawer-card-title">{item.title}</div>
                  <div className="drawer-card-desc">
                    {item.author} • {item.locationName}
                  </div>
                </div>
                <span className="drawer-card-badge">{item.category}</span>
              </div>
            ))}
        </div>
      </aside>
    </>
  )
}

