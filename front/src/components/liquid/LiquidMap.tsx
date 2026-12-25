import { useEffect, useRef, useState } from 'react'
import L from 'leaflet'
import type { VideoPlaylistItem } from './types'
import type { RoutePoint, RouteResult } from './routingService'

interface LiquidMapProps {
  center?: [number, number]
  zoom?: number
  tileStyle: 'dark' | 'standard'
  targetLocation?: { lat: number; lng: number } | null
  locationName?: string
  selectedItem?: VideoPlaylistItem | null
  playlist?: VideoPlaylistItem[]
  onSelectPlaylistItem?: (index: number) => void
  onOpenPlaceReviews?: (item: VideoPlaylistItem) => void
  isPlaceReviewMode?: boolean
  placeReviewIndex?: number
  placeReviewTotal?: number
  isAuthenticated?: boolean
  isCurrentSaved?: boolean
  onToggleSaveCurrent?: () => void
  radiusCircle?: {
    lat: number
    lng: number
    radiusKm: number
  } | null
  fromCloudTransition?: boolean
  transitionTimestamp?: number
  routeData?: RouteResult | null
  routeOrigin?: RoutePoint | null
  isPickingOrigin?: boolean
  onStartRouting?: (item: VideoPlaylistItem) => void
  onSelectOrigin?: (point: RoutePoint) => void
  onMoveScanCenter?: (lat: number, lng: number) => void
}

const FALLBACK_FOOD_IMAGES = [
  'https://images.unsplash.com/photo-1555939594-58d7cb561ad1?w=360&auto=format&fit=crop&q=80',
  'https://images.unsplash.com/photo-1504674900247-0877df9cc836?w=360&auto=format&fit=crop&q=80',
  'https://images.unsplash.com/photo-1565299624946-b28f40a0ae38?w=360&auto=format&fit=crop&q=80',
  'https://images.unsplash.com/photo-1546069901-ba9599a7e63c?w=360&auto=format&fit=crop&q=80',
]

function getFallbackFoodPhoto(seed: string): string {
  let hash = 0
  for (let i = 0; i < seed.length; i += 1) {
    hash = (hash * 31 + seed.charCodeAt(i)) >>> 0
  }
  return FALLBACK_FOOD_IMAGES[hash % FALLBACK_FOOD_IMAGES.length]
}

function isSafeHttpUrl(raw?: string | null): boolean {
  return Boolean(raw && /^https?:\/\//i.test(raw.trim()))
}

function escapeHtml(raw: string): string {
  return raw
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;')
}

function cleanDisplayAddress(raw?: string): string {
  return (raw || '')
    .replace(/,\s*\d{5,6}\s*,\s*VNM$/i, '')
    .replace(/,\s*VNM$/i, '')
    .trim()
}

export default function LiquidMap({
  center = [16.0678, 108.2208], // Default Đà Nẵng / Việt Nam
  zoom = 14.5,
  tileStyle,
  targetLocation,
  locationName,
  selectedItem,
  playlist = [],
  onSelectPlaylistItem,
  onOpenPlaceReviews,
  isPlaceReviewMode = false,
  placeReviewIndex = 0,
  placeReviewTotal = 0,
  isAuthenticated = false,
  isCurrentSaved = false,
  onToggleSaveCurrent,
  radiusCircle = null,
  fromCloudTransition = false,
  transitionTimestamp,
  routeData = null,
  routeOrigin = null,
  isPickingOrigin = false,
  onStartRouting: _onStartRouting,
  onSelectOrigin,
  onMoveScanCenter,
}: LiquidMapProps) {
  const containerRef = useRef<HTMLDivElement>(null)
  const mapInstanceRef = useRef<L.Map | null>(null)
  const tileLayerRef = useRef<L.TileLayer | null>(null)
  const markersLayerRef = useRef<L.LayerGroup | null>(null)
  const radiusLayerRef = useRef<L.LayerGroup | null>(null)
  const routeLayerRef = useRef<L.LayerGroup | null>(null)
  const onOpenPlaceReviewsRef = useRef(onOpenPlaceReviews)
  const onToggleSaveCurrentRef = useRef(onToggleSaveCurrent)
  const shouldOpenPopupForKeyRef = useRef<string | null>(null)
  const wasActivePopupOpenRef = useRef<boolean>(false)

  useEffect(() => {
    onOpenPlaceReviewsRef.current = onOpenPlaceReviews
  }, [onOpenPlaceReviews])

  useEffect(() => {
    onToggleSaveCurrentRef.current = onToggleSaveCurrent
  }, [onToggleSaveCurrent])
  const initialCenterRef = useRef<[number, number]>(
    targetLocation ? [targetLocation.lat, targetLocation.lng] : center,
  )
  const initialZoomRef = useRef(zoom)

  // Quản lý hiển thị các nút địa điểm:
  // Nếu đến từ chuyển cảnh mây thì ban đầu không hiện sẵn,
  // chỉ khi mây tan ra tầm 50% màn hình thì mới bắt đầu bật hiển thị và nhảy lên
  const [prevTimestamp, setPrevTimestamp] = useState<number | undefined>(transitionTimestamp)
  const [markersVisible, setMarkersVisible] = useState<boolean>(() => !fromCloudTransition)
  const [mapZoom, setMapZoom] = useState<number>(zoom)
  const hasEntranceAnimationPlayedRef = useRef(false)
  const lastHandledTransitionRef = useRef<number | undefined>(undefined)

  if (transitionTimestamp !== prevTimestamp) {
    setPrevTimestamp(transitionTimestamp)
    if (fromCloudTransition) {
      setMarkersVisible(false)
    }
  }

  useEffect(() => {
    if (!fromCloudTransition) return
    hasEntranceAnimationPlayedRef.current = false

    // Lắng nghe sự kiện mây tan ra tầm 50% từ CloudTransitionOverlay
    const handleHalfway = () => {
      setMarkersVisible(true)
    }

    window.addEventListener('cloud-uncover-halfway', handleHalfway)

    // Fallback an toàn phòng khi event bị trễ hoặc lỡ: ~1100ms sau khi chuyển trang
    const fallbackTimer = setTimeout(() => {
      setMarkersVisible(true)
    }, 1100)

    return () => {
      window.removeEventListener('cloud-uncover-halfway', handleHalfway)
      clearTimeout(fallbackTimer)
    }
  }, [fromCloudTransition, transitionTimestamp])

  // Đã hợp nhất điều hướng bản đồ vào một useEffect duy nhất phía dưới để tránh xung đột panTo/flyTo

  // Khởi tạo Leaflet Map
  useEffect(() => {
    if (!containerRef.current || mapInstanceRef.current) return

    const map = L.map(containerRef.current, {
      center: initialCenterRef.current,
      zoom: initialZoomRef.current,
      zoomControl: false,
      attributionControl: false,
      zoomSnap: 0.5,
      zoomDelta: 0.5,
      maxZoom: 20,
    })

    L.control
      .zoom({
        position: 'bottomright',
      })
      .addTo(map)

    const osmLayer = L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
      maxNativeZoom: 19,
      maxZoom: 20,
      keepBuffer: 6,
      updateWhenIdle: false,
    }).addTo(map)
    tileLayerRef.current = osmLayer

    const markersGroup = L.layerGroup().addTo(map)
    markersLayerRef.current = markersGroup
    const radiusGroup = L.layerGroup().addTo(map)
    radiusLayerRef.current = radiusGroup
    const routeGroup = L.layerGroup().addTo(map)
    routeLayerRef.current = routeGroup
    mapInstanceRef.current = map

    const handleZoomEnd = () => {
      setMapZoom(map.getZoom())
    }
    map.on('zoomend', handleZoomEnd)

    const handleResize = () => {
      map.invalidateSize()
    }
    const onLocationChange = () => {
      setTimeout(() => map.invalidateSize(), 450)
    }
    window.addEventListener('resize', handleResize)
    window.addEventListener('popstate', onLocationChange)
    const timer = setTimeout(() => {
      map.invalidateSize()
    }, 450)

    return () => {
      window.removeEventListener('resize', handleResize)
      window.removeEventListener('popstate', onLocationChange)
      clearTimeout(timer)
      map.remove()
      mapInstanceRef.current = null
      markersLayerRef.current = null
      radiusLayerRef.current = null
      routeLayerRef.current = null
    }
  }, [])

  // Không xóa/nạp lại tileLayer khi đổi Sáng/Tối — chỉ đổi CSS filter tức thì (0ms, không bị trắng màn hình)

  // Cập nhật Markers trên bản đồ đồng bộ phong cách Food Spot
  useEffect(() => {
    const map = mapInstanceRef.current
    const markersGroup = markersLayerRef.current
    if (!map || !markersGroup) return

    markersGroup.clearLayers()

    // Nếu đang trong quá trình chuyển mây, các nút địa điểm ban đầu chưa hiện
    // Chỉ khi mây tan tầm 50% thì markersVisible bật true và các địa điểm nhảy lên
    if (!markersVisible) {
      return
    }

    // 1. Thêm các markers từ playlist (màu xanh lá/matcha)
    // Chỉ nhảy lên (bounce) ở lần đầu tiên vào map từ mây; khi đang ở trong map thì giữ tĩnh (static)
    const isInitialEntrance = !hasEntranceAnimationPlayedRef.current
    if (markersVisible && !hasEntranceAnimationPlayedRef.current) {
      hasEntranceAnimationPlayedRef.current = true
    }

    const shouldCluster = mapZoom < 14 && playlist.length > 1
    const nonActiveItems: Array<{ item: VideoPlaylistItem; index: number }> = []

    playlist.forEach((item, index) => {
      const isActive =
        selectedItem?.placeId && item.placeId
          ? item.placeId === selectedItem.placeId
          : Boolean(
              targetLocation &&
                Math.abs(item.lat - targetLocation.lat) < 0.0001 &&
                Math.abs(item.lng - targetLocation.lng) < 0.0001,
            )

      if (!isActive) {
        nonActiveItems.push({ item, index })
      }
    })

    const buildPlacePopupHtml = (
      item: VideoPlaylistItem,
      opts: {
        isActivePin: boolean
        inPlaceReview: boolean
        reviewIdx: number
        reviewTotal: number
        showSaveBtn: boolean
        saved: boolean
      },
    ) => {
      let itemName = item.locationName || item.title || 'Quán ăn ngon'
      let itemAddr = cleanDisplayAddress(item.address || item.desc)
      if (itemName.includes(' — ')) {
        const parts = itemName.split(' — ')
        itemName = parts[0].trim()
        if (!itemAddr) itemAddr = cleanDisplayAddress(parts[1])
      }

      const fallbackImg = getFallbackFoodPhoto(item.placeId || item.id || itemName)
      const imgSrc = isSafeHttpUrl(item.thumbnailUrl) ? item.thumbnailUrl!.trim() : fallbackImg
      const gmapUrl = `https://www.google.com/maps/search/?api=1&query=${encodeURIComponent(
        `${itemName} ${itemAddr}`,
      )}`
      const videoCount = Math.max(1, item.videoCount || (opts.inPlaceReview ? opts.reviewTotal : 1))
      const distanceLabel =
        typeof item.distanceKm === 'number' && Number.isFinite(item.distanceKm)
          ? `${item.distanceKm.toFixed(1).replace('.', ',')} km`
          : ''

      let reviewRowHtml = ''
      if (opts.inPlaceReview && opts.reviewTotal >= 2) {
        reviewRowHtml = `
          <div class="fsp-popup-meta-row">
            <span class="fsp-popup-review-active">🎬 Đang xem video ${opts.reviewIdx + 1}/${opts.reviewTotal}</span>
            ${distanceLabel ? `<span class="fsp-popup-dist">· ${escapeHtml(distanceLabel)}</span>` : ''}
          </div>
        `
      } else if (videoCount >= 2 && item.placeId) {
        reviewRowHtml = `
          <div class="fsp-popup-meta-row">
            <button type="button" class="fsp-popup-reviews-btn">
              <span>🎬 ${videoCount} video review</span>
              <span class="fsp-chevron">›</span>
            </button>
            ${distanceLabel ? `<span class="fsp-popup-dist">· ${escapeHtml(distanceLabel)}</span>` : ''}
          </div>
        `
      } else if (distanceLabel) {
        reviewRowHtml = `
          <div class="fsp-popup-meta-row">
            <span class="fsp-popup-dist">📍 Cách bạn ${escapeHtml(distanceLabel)}</span>
          </div>
        `
      }

      const saveBtnHtml = opts.showSaveBtn
        ? `
          <button
            type="button"
            class="fsp-popup-save-btn ${opts.saved ? 'is-saved' : ''}"
            title="${opts.saved ? 'Đã lưu địa điểm này (Bấm để bỏ lưu)' : 'Lưu địa điểm này'}"
            aria-label="${opts.saved ? 'Bỏ lưu địa điểm' : 'Lưu địa điểm'}"
          >
            <svg viewBox="0 0 24 24" width="16" height="16" fill="${opts.saved ? 'currentColor' : 'none'}" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
              <path d="M19 21l-7-5-7 5V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2z"></path>
            </svg>
          </button>
        `
        : ''

      return `
        <div class="fsp-map-popup-card">
          <div class="fsp-popup-top">
            <img
              src="${escapeHtml(imgSrc)}"
              data-fallback="${escapeHtml(fallbackImg)}"
              alt="${escapeHtml(itemName)}"
              class="fsp-popup-thumb"
              referrerpolicy="no-referrer"
            />
            <div class="fsp-popup-info">
              <strong class="fsp-popup-title">${escapeHtml(itemName)}</strong>
              <div class="fsp-popup-address">
                <svg viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round" style="flex-shrink:0;margin-top:2px;">
                  <path d="M21 10c0 7-9 13-9 13s-9-6-9-13a9 9 0 0 1 18 0z"></path>
                  <circle cx="12" cy="10" r="3"></circle>
                </svg>
                <span>${escapeHtml(itemAddr || 'Đã định vị trên bản đồ')}</span>
              </div>
              ${reviewRowHtml}
            </div>
          </div>
          <div class="fsp-popup-actions">
            <a href="${gmapUrl}" target="_blank" rel="noopener noreferrer" class="fsp-popup-gmaps-btn">
              <svg viewBox="0 0 24 24" width="13" height="13" fill="currentColor" style="flex-shrink:0;">
                <path d="M21 3L3 10.53v.98l6.84 2.65L12.48 21h.98L21 3z"></path>
              </svg>
              <span>Mở Google Maps ↗</span>
            </a>
            ${saveBtnHtml}
          </div>
        </div>
      `
    }

    const bindInteractivePopupEvents = (marker: L.Marker, item: VideoPlaylistItem) => {
      marker.on('popupopen', (e) => {
        const el = e.popup.getElement()
        if (!el) return
        const thumbImg = el.querySelector<HTMLImageElement>('.fsp-popup-thumb')
        if (thumbImg) {
          const fallbackSrc = thumbImg.getAttribute('data-fallback')
          const applyFallback = () => {
            if (fallbackSrc && thumbImg.src !== fallbackSrc) {
              thumbImg.src = fallbackSrc
            }
          }
          if (thumbImg.complete && thumbImg.naturalWidth === 0) {
            applyFallback()
          } else {
            thumbImg.addEventListener('error', applyFallback, { once: true })
          }
        }
        const reviewsBtn = el.querySelector('.fsp-popup-reviews-btn')
        if (reviewsBtn) {
          reviewsBtn.addEventListener('click', (ev) => {
            ev.preventDefault()
            ev.stopPropagation()
            wasActivePopupOpenRef.current = true
            onOpenPlaceReviewsRef.current?.(item)
          })
        }
        const saveBtn = el.querySelector('.fsp-popup-save-btn')
        if (saveBtn) {
          saveBtn.addEventListener('click', (ev) => {
            ev.preventDefault()
            ev.stopPropagation()
            onToggleSaveCurrentRef.current?.()
          })
        }
      })
    }

    const renderSinglePin = (item: VideoPlaylistItem, index: number) => {
      const wrapperClass = isInitialEntrance ? 'foodspot-marker-bounce' : 'foodspot-marker-static'
      const delayStyle = isInitialEntrance
        ? `style="animation-delay: ${(0.04 + index * 0.04).toFixed(2)}s;"`
        : ''

      const spotIcon = L.divIcon({
        className: 'foodspot-marker-container',
        html: `
          <div class="${wrapperClass}" ${delayStyle}>
            <div class="foodspot-marker-pin" style="background: #2f4b36;">
              <span style="position: absolute; font-size: 11px; transform: rotate(45deg);">${escapeHtml(item.icon || '📍')}</span>
            </div>
          </div>
        `,
        iconSize: [30, 30],
        iconAnchor: [15, 30],
        popupAnchor: [0, -30],
      })

      const marker = L.marker([item.lat, item.lng], { icon: spotIcon })

      marker.bindPopup(
        buildPlacePopupHtml(item, {
          isActivePin: false,
          inPlaceReview: false,
          reviewIdx: 0,
          reviewTotal: item.videoCount || 1,
          showSaveBtn: false,
          saved: Boolean(item.isSaved),
        }),
        { maxWidth: 310, className: 'foodspot-rich-popup' },
      )
      bindInteractivePopupEvents(marker, item)

      if (onSelectPlaylistItem) {
        marker.on('click', () => {
          shouldOpenPopupForKeyRef.current = item.placeId || item.id
          onSelectPlaylistItem(index)
        })
      }
      markersGroup.addLayer(marker)
    }

    if (shouldCluster && nonActiveItems.length > 1) {
      const cellDeg = mapZoom <= 11 ? 0.04 : mapZoom <= 12.5 ? 0.02 : 0.01
      const buckets = new Map<string, Array<{ item: VideoPlaylistItem; index: number }>>()
      for (const entry of nonActiveItems) {
        const key = `${Math.floor(entry.item.lat / cellDeg)}:${Math.floor(entry.item.lng / cellDeg)}`
        const list = buckets.get(key)
        if (list) list.push(entry)
        else buckets.set(key, [entry])
      }

      buckets.forEach((entries) => {
        if (entries.length === 1) {
          renderSinglePin(entries[0].item, entries[0].index)
          return
        }
        const avgLat = entries.reduce((sum, e) => sum + e.item.lat, 0) / entries.length
        const avgLng = entries.reduce((sum, e) => sum + e.item.lng, 0) / entries.length
        const clusterIcon = L.divIcon({
          className: 'foodspot-cluster-container',
          html: `
            <div style="width: 38px; height: 38px; border-radius: 999px; background: linear-gradient(135deg, #1b4332, #2d6a4f); color: #fff; font-weight: 800; font-size: 13px; display: flex; align-items: center; justify-content: center; border: 3px solid #ffffff; box-shadow: 0 6px 16px rgba(27, 67, 50, 0.35); cursor: pointer;">
              ${entries.length}
            </div>
          `,
          iconSize: [38, 38],
          iconAnchor: [19, 19],
        })
        const clusterMarker = L.marker([avgLat, avgLng], { icon: clusterIcon })
        clusterMarker.on('click', () => {
          map.setView([avgLat, avgLng], Math.min(16, mapZoom + 2), { animate: true })
        })
        markersGroup.addLayer(clusterMarker)
      })
    } else {
      nonActiveItems.forEach(({ item, index }) => renderSinglePin(item, index))
    }

    // 2. Thêm Active Target Marker — LUÔN dùng chung tọa độ của selectedItem (Single Source of Truth với đường chỉ đường!)
    const activeLat = selectedItem ? selectedItem.lat : targetLocation?.lat
    const activeLng = selectedItem ? selectedItem.lng : targetLocation?.lng
    if (typeof activeLat === 'number' && typeof activeLng === 'number' && playlist.length > 0) {
      const activeWrapperClass = isInitialEntrance ? 'foodspot-marker-bounce' : 'foodspot-marker-active-pulse'
      const activeDelayStyle = isInitialEntrance ? 'style="animation-delay: 0.16s;"' : ''

      const activeIcon = L.divIcon({
        className: 'foodspot-marker-container is-active-container',
        html: `
          <div class="${activeWrapperClass}" ${activeDelayStyle}>
            <div class="foodspot-marker-cyan-glow"></div>
            <div class="foodspot-marker-pulse is-cyan"></div>
            <div class="foodspot-marker-pin is-active is-cyan">
              <span style="position: absolute; font-size: 12px; transform: rotate(45deg);">🍜</span>
            </div>
          </div>
        `,
        iconSize: [36, 36],
        iconAnchor: [18, 36],
        popupAnchor: [0, -36],
      })

      const targetMarker = L.marker([activeLat, activeLng], {
        icon: activeIcon,
        zIndexOffset: 1000,
      })

      if (locationName || selectedItem) {
        const activeItem: VideoPlaylistItem = selectedItem || {
          id: 'active-target',
          url: '',
          title: locationName || 'Địa điểm đang chọn',
          author: '@foodspot',
          locationName: locationName || 'Địa điểm đang chọn',
          lat: activeLat,
          lng: activeLng,
          category: 'Quán ăn',
          icon: '🍜',
          desc: 'Đã định vị trên bản đồ',
          videoCount: 1,
        }

        targetMarker.bindPopup(
          buildPlacePopupHtml(activeItem, {
            isActivePin: true,
            inPlaceReview: isPlaceReviewMode,
            reviewIdx: placeReviewIndex,
            reviewTotal: placeReviewTotal || activeItem.videoCount || 1,
            showSaveBtn: isAuthenticated,
            saved: isCurrentSaved,
          }),
          { maxWidth: 310, className: 'foodspot-rich-popup' },
        )
        bindInteractivePopupEvents(targetMarker, activeItem)
        targetMarker.on('popupopen', () => {
          wasActivePopupOpenRef.current = true
        })
        targetMarker.on('popupclose', () => {
          wasActivePopupOpenRef.current = false
        })
      }

      markersGroup.addLayer(targetMarker)

      const activeKey = selectedItem?.placeId || selectedItem?.id || null
      if (
        (activeKey && shouldOpenPopupForKeyRef.current === activeKey) ||
        (wasActivePopupOpenRef.current && isPlaceReviewMode)
      ) {
        shouldOpenPopupForKeyRef.current = null
        targetMarker.openPopup()
      }
    }
  }, [
    playlist,
    targetLocation,
    locationName,
    selectedItem,
    onSelectPlaylistItem,
    markersVisible,
    mapZoom,
    isPlaceReviewMode,
    placeReviewIndex,
    placeReviewTotal,
    isAuthenticated,
    isCurrentSaved,
  ])

  // Vẽ vòng tròn bán kính quét radar khi ở chế độ khám phá quanh vị trí
  useEffect(() => {
    const map = mapInstanceRef.current
    const radiusGroup = radiusLayerRef.current
    if (!map || !radiusGroup) return

    radiusGroup.clearLayers()

    if (radiusCircle) {
      // Vòng tròn bán kính Leaflet (đơn vị meters = radiusKm * 1000)
      const circle = L.circle([radiusCircle.lat, radiusCircle.lng], {
        radius: radiusCircle.radiusKm * 1000,
        color: '#2e7d32',
        weight: 1.5,
        fillColor: '#4ade80',
        fillOpacity: 0.08,
        dashArray: '6, 6',
      })
      radiusGroup.addLayer(circle)

      // Chỉ vẽ ghim tâm bán kính khi KHÔNG bật chỉ đường (tránh chồng 2 ghim lên nhau ở điểm xuất phát)
      if (!routeOrigin) {
        const centerPin = L.divIcon({
          className: 'center-hub-pin-container',
          html: `
            <div class="center-hub-beacon"></div>
            <div class="center-hub-pin" style="cursor: grab;">📍</div>
          `,
          iconSize: [28, 28],
          iconAnchor: [14, 14],
        })
        const centerMarker = L.marker([radiusCircle.lat, radiusCircle.lng], {
          icon: centerPin,
          draggable: Boolean(onMoveScanCenter),
          zIndexOffset: 500,
        }).bindPopup(`
          <div style="font-family: system-ui; padding: 4px;">
            <strong style="color: #1b4332;">📍 Tâm bán kính quét</strong>
            <p style="margin: 2px 0 0; font-size: 11px; color: #555;">Bán kính: ${radiusCircle.radiusKm} km • Kéo ghim hoặc chạm bản đồ để đổi tâm</p>
          </div>
        `)
        if (onMoveScanCenter) {
          centerMarker.on('dragend', (e) => {
            const pos = (e.target as L.Marker).getLatLng()
            onMoveScanCenter(pos.lat, pos.lng)
          })
        }
        radiusGroup.addLayer(centerMarker)
      }

      // Tự động zoom sát vừa vòng tròn bán kính nét đứt và chừa khoảng trống bên phải né khung điện thoại
      if (!routeData && !routeOrigin) {
        map.fitBounds(circle.getBounds(), {
          paddingTopLeft: [24, 24],
          paddingBottomRight: [window.innerWidth > 900 ? 410 : 24, 30],
          maxZoom: 15.5,
          animate: true,
          duration: 0.6,
        })
      }
    }
  }, [radiusCircle, onMoveScanCenter, routeData, routeOrigin])

  // Cho phép click bất kỳ điểm nào trên bản đồ để đổi tâm quét khi đang ở chế độ Quanh đây (và không bật chỉ đường)
  useEffect(() => {
    const map = mapInstanceRef.current
    if (!map || !radiusCircle || routeOrigin || !onMoveScanCenter) return

    const handlePickScanCenter = (e: L.LeafletMouseEvent) => {
      onMoveScanCenter(e.latlng.lat, e.latlng.lng)
    }

    map.on('click', handlePickScanCenter)
    return () => {
      map.off('click', handlePickScanCenter)
    }
  }, [radiusCircle, routeOrigin, onMoveScanCenter])

  // Điều hướng bản đồ thông minh khi lướt video:
  // - Cùng thành phố (<= 15km): trượt ngang panTo mượt, giữ nguyên zoom (không tải lại tile, không trắng màn hình)
  // - Khác thành phố (> 15km, vd Đà Nẵng -> TP.HCM): nhảy dứt khoát setView, không bay qua 900km khoảng trắng
  const isFirstRenderRef = useRef(true)
  useEffect(() => {
    const map = mapInstanceRef.current
    if (!map || !targetLocation || routeData) return

    if (transitionTimestamp && transitionTimestamp !== lastHandledTransitionRef.current) {
      lastHandledTransitionRef.current = transitionTimestamp
      map.setView([targetLocation.lat, targetLocation.lng], 14.5, { animate: false })
      isFirstRenderRef.current = false
      return
    }

    if (isFirstRenderRef.current) {
      isFirstRenderRef.current = false
      return
    }

    try {
      const distMeters = map.distance(map.getCenter(), [targetLocation.lat, targetLocation.lng])
      if (distMeters <= 15000) {
        map.panTo([targetLocation.lat, targetLocation.lng], {
          animate: true,
          duration: 0.45,
          easeLinearity: 0.35,
        })
      } else {
        map.setView([targetLocation.lat, targetLocation.lng], 14.5, { animate: false })
      }
    } catch (e) {
      console.warn('Map navigate error:', e)
    }
  }, [transitionTimestamp, targetLocation, routeData])

  // Lắng nghe sự kiện click trên bản đồ CHỈ KHI người dùng đang bật chế độ "Chọn trên bản đồ"
  useEffect(() => {
    const map = mapInstanceRef.current
    if (!map || !routeOrigin || !onSelectOrigin || !isPickingOrigin) return

    const handleMapClick = (e: L.LeafletMouseEvent) => {
      onSelectOrigin({
        lat: e.latlng.lat,
        lng: e.latlng.lng,
        name: 'Vị trí bạn đã chấm trên bản đồ',
      })
    }

    map.on('click', handleMapClick)
    return () => {
      map.off('click', handleMapClick)
    }
  }, [routeOrigin, onSelectOrigin, isPickingOrigin])

  // Vẽ lộ trình đường đi OSRM và điểm xuất phát
  useEffect(() => {
    const map = mapInstanceRef.current
    const routeGroup = routeLayerRef.current
    if (!map || !routeGroup) return

    routeGroup.clearLayers()

    if (!routeData || !routeOrigin) return

    // 1. Chấm định vị điểm xuất phát tối giản (không nhãn to che tuyến đường, kéo thả được)
    const originPin = L.divIcon({
      className: 'route-origin-marker-container',
      html: `
        <div class="route-origin-beacon"></div>
        <div class="route-origin-clean-dot" title="Điểm xuất phát (kéo để đổi)"></div>
      `,
      iconSize: [24, 24],
      iconAnchor: [12, 12],
      popupAnchor: [0, -14],
    })

    const originMarker = L.marker([routeOrigin.lat, routeOrigin.lng], {
      icon: originPin,
      draggable: true,
      zIndexOffset: 950,
    }).bindPopup(`
      <div style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; padding: 4px 2px;">
        <span style="font-size: 10px; font-weight:700; color:#2f4b36; text-transform:uppercase; letter-spacing:0.4px;">Điểm xuất phát</span>
        <strong style="display:block; color: #1b3626; font-size: 13px; margin: 2px 0;">${escapeHtml(routeOrigin.name || 'Vị trí của tôi')}</strong>
        <p style="margin: 3px 0 0; font-size: 11px; color: #64748b;">Kéo chấm xanh hoặc chạm bản đồ để đổi điểm đi.</p>
      </div>
    `)

    originMarker.on('dragend', (e) => {
      const newLatLng = (e.target as L.Marker).getLatLng()
      onSelectOrigin?.({
        lat: newLatLng.lat,
        lng: newLatLng.lng,
        name: 'Điểm đã chọn trên bản đồ',
      })
    })

    routeGroup.addLayer(originMarker)

    // 2. Đường vẽ lộ trình: Outer Casing + Core Line
    if (routeData.coordinates && routeData.coordinates.length > 1) {
      const casing = L.polyline(routeData.coordinates, {
        color: '#ffffff',
        weight: 8,
        opacity: 0.85,
        lineCap: 'round',
        lineJoin: 'round',
      })
      routeGroup.addLayer(casing)

      const core = L.polyline(routeData.coordinates, {
        color: '#0891b2',
        weight: 4.5,
        opacity: 0.95,
        dashArray: routeData.vehicle === 'foot' ? '6, 8' : undefined,
        lineCap: 'round',
        lineJoin: 'round',
        className: 'foodspot-route-core-line',
      })
      routeGroup.addLayer(core)

      // Căn giữa tuyến đường vào khoảng trống giữa panel trái (310px) và khung TikTok phải (410px)
      const bounds = L.latLngBounds(routeData.coordinates)
      map.fitBounds(bounds, {
        paddingTopLeft: [window.innerWidth > 1024 ? 360 : 50, 65],
        paddingBottomRight: [window.innerWidth > 1024 ? 420 : 40, 75],
        maxZoom: 16,
        animate: true,
        duration: 0.7,
      })
    }
  }, [routeData, routeOrigin, onSelectOrigin])

  const isUsingCssDarkFilter = tileStyle === 'dark'

  // Quan trọng: KHÔNG gắn className động trực tiếp lên div ref của Leaflet (React sẽ ghi đè mất class .leaflet-container!)
  return (
    <div
      className={`map-theme-wrapper ${isUsingCssDarkFilter ? 'map-dark-tiles' : ''} ${
        isPickingOrigin ? 'is-picking-origin' : ''
      }`}
    >
      <div ref={containerRef} className="map-background-container" />
    </div>
  )
}
