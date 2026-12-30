import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { useLocation, useNavigate } from 'react-router-dom'
import './liquid-glass.css'
import type {
  DrawerMode,
  EngineType,
  PlaceReviewState,
  SavedFoodSpotItem,
  VideoPlaylistItem,
} from './types'
import {
  extractTikTokVideoId,
} from './mockData'
import { useToast } from './hooks/useToast'
import LiquidMap from './LiquidMap'
import LeftFloatingDock from './LeftFloatingDock'
import LiquidDrawer, { type SavedPlaceItem } from './LiquidDrawer'
import ControlsArea from './ControlsArea'
import { buildMediaPreview, type VisualSearchQueryState } from './SearchMediaPreview'
import LiquidVideoPlayer from './LiquidVideoPlayer'
import LiquidToast from './LiquidToast'
import BottomUtilityBar from './BottomUtilityBar'
import {
  POPULAR_HUBS,
  QUICK_LANDMARKS,
  filterVideosByRadius,
  type LandmarkPreset,
  type LocationHub,
} from './geoUtils'
import LiquidRouteCard from './LiquidRouteCard'
import {
  getRouteDirections,
  type RoutePoint,
  type RouteResult,
  type RouteVehicle,
} from './routingService'
import { authApi, placesApi, savedApi, videosApi } from '../../services/api'
import type { PlaceResponse } from '../../types/api'

const cleanSavedAddr = (raw?: string | null): string =>
  (raw || '')
    .replace(/,\s*\d{5,6}\s*,\s*VNM$/i, '')
    .replace(/,\s*VNM$/i, '')
    .trim()

interface LiquidGlassExperienceProps {
  isActive?: boolean
}

export default function LiquidGlassExperience({ isActive = true }: LiquidGlassExperienceProps) {
  const [isAuthenticated, setIsAuthenticated] = useState<boolean>(() => authApi.isAuthenticated())
  const token = isAuthenticated ? 'authenticated' : null
  const logout = () => {
    authApi.logout()
    setIsAuthenticated(false)
  }
  const navigate = useNavigate()

  useEffect(() => {
    const syncAuth = () => setIsAuthenticated(authApi.isAuthenticated())
    window.addEventListener('foodspot_auth_changed', syncAuth)
    window.addEventListener('storage', syncAuth)
    return () => {
      window.removeEventListener('foodspot_auth_changed', syncAuth)
      window.removeEventListener('storage', syncAuth)
    }
  }, [])
  const [playlist, setPlaylist] = useState<VideoPlaylistItem[]>([])
  const [currentIndex, setCurrentIndex] = useState<number>(0)
  const [currentVideo, setCurrentVideo] = useState<VideoPlaylistItem | null>(null)
  const [inputValue, setInputValue] = useState<string>('')
  const [activeSearchQuery, setActiveSearchQuery] = useState<string>('')
  const [engine, setEngine] = useState<EngineType>('mp4')
  const [drawerMode, setDrawerMode] = useState<DrawerMode | null>(null)
  const [tileStyle, setTileStyle] = useState<'dark' | 'standard'>('standard')
  const [targetLocation, setTargetLocation] = useState<{ lat: number; lng: number } | null>({
    lat: POPULAR_HUBS[0].lat,
    lng: POPULAR_HUBS[0].lng,
  })
  const [hasError, setHasError] = useState<boolean>(false)

  // Tự động tắt viền đỏ cảnh báo ở ô tìm kiếm sau 2.2s để không gây nhầm lỗi kéo dài
  useEffect(() => {
    if (!hasError) return
    const timer = setTimeout(() => setHasError(false), 2200)
    return () => clearTimeout(timer)
  }, [hasError])

  // Bộ lọc Khám phá Thông minh: Nổi tiếng (trending) vs Quanh vị trí (nearby)
  const [filterMode, setFilterMode] = useState<'trending' | 'nearby'>('trending')
  const [selectedRadius, setSelectedRadius] = useState<number>(5)
  const [currentHub, setCurrentHub] = useState<LocationHub>(POPULAR_HUBS[0])
  const [isLocating, setIsLocating] = useState<boolean>(false)
  const [isVisualSearching, setIsVisualSearching] = useState<boolean>(false)
  const [visualSearchState, setVisualSearchState] = useState<VisualSearchQueryState | null>(null)
  const [reloadTick, setReloadTick] = useState<number>(0)
  const visualSearchActiveRef = useRef<boolean>(false)
  const visualSearchAbortRef = useRef<AbortController | null>(null)
  const visualSearchReqIdRef = useRef<number>(0)

  // Phân trang cuốn chiếu (Infinite Feed) cho tab Khám phá Nổi bật
  const [hotTotalCount, setHotTotalCount] = useState<number | null>(null)
  const hotHasMoreRef = useRef<boolean>(true)
  const hotLoadingMoreRef = useRef<boolean>(false)
  const hotOffsetRef = useRef<number>(0)

  // Trì hoãn gọi /places/hot của Explore cho tới lần đầu thực sự vào /explore (tránh gọi kép lúc mở /)
  const [hasEnteredExplore, setHasEnteredExplore] = useState<boolean>(isActive)
  useEffect(() => {
    if (isActive && !hasEnteredExplore) {
      setHasEnteredExplore(true)
    }
  }, [isActive, hasEnteredExplore])

  // Giữ mục quán được chọn từ Drawer (Đã lưu / Lịch sử) hoặc danh sách Foodtour khi chuyển từ Quanh đây -> Nổi bật để không bị ghi đè về Top 1
  const pendingTargetItemRef = useRef<VideoPlaylistItem | null>(null)
  const pendingFoodtourItemsRef = useRef<VideoPlaylistItem[] | null>(null)

  // Chế độ Place Review Mode (xem toàn bộ video review của 1 quán duy nhất)
  const [placeReviewState, setPlaceReviewState] = useState<PlaceReviewState | null>(null)
  const placeReviewReqIdRef = useRef<number>(0)

  // Chế độ Foodtour Mode (chỉ hiện và lướt qua đúng N quán thuộc 1 video Foodtour)
  const [foodtourState, setFoodtourState] = useState<{
    videoId: string
    items: VideoPlaylistItem[]
    currentIndex: number
  } | null>(null)
  const foodtourStateRef = useRef(foodtourState)
  useEffect(() => {
    foodtourStateRef.current = foodtourState
  }, [foodtourState])

  // Chế độ Chỉ đường OSRM (Miễn phí 100%)
  const [isRoutingActive, setIsRoutingActive] = useState<boolean>(false)
  const [routeVehicle, setRouteVehicle] = useState<RouteVehicle>('motorcycle')
  const [customOrigin, setCustomOrigin] = useState<RoutePoint | null>(null)
  const [routeData, setRouteData] = useState<RouteResult | null>(null)
  const [isRouteLoading, setIsRouteLoading] = useState<boolean>(false)
  const [routeError, setRouteError] = useState<string | null>(null)
  const [isPickingOriginOnMap, setIsPickingOriginOnMap] = useState<boolean>(false)
  const [isLocatingOrigin, setIsLocatingOrigin] = useState<boolean>(false)
  const reverseGeoReqIdRef = useRef<number>(0)

  // Reverse Geocoding tự động khi kéo marker / chấm bản đồ / lấy GPS (GEO-06, GEO-09)
  const resolveOriginAddressName = useCallback(
    async (lat: number, lng: number, fallbackLabel: string) => {
      const reqId = ++reverseGeoReqIdRef.current
      try {
        const res = await placesApi.reverseGeocode(lat, lng)
        if (reqId !== reverseGeoReqIdRef.current) return
        if (res?.label && res.label.trim()) {
          setCustomOrigin((prev) => {
            if (!prev) return prev
            if (Math.abs(prev.lat - lat) > 0.0005 || Math.abs(prev.lng - lng) > 0.0005) {
              return prev
            }
            return { ...prev, name: res.label.trim() }
          })
        }
      } catch {
        if (reqId !== reverseGeoReqIdRef.current) return
        setCustomOrigin((prev) => {
          if (!prev) return prev
          if (Math.abs(prev.lat - lat) > 0.0005 || Math.abs(prev.lng - lng) > 0.0005) {
            return prev
          }
          return { ...prev, name: fallbackLabel }
        })
      }
    },
    [],
  )

  const [videoAnalysisBanner, setVideoAnalysisBanner] = useState<{
    kind: 'loading' | 'not_found' | 'error'
    text: string
    elapsedSec?: number
  } | null>(null)
  const videoSubmitReqIdRef = useRef(0)

  // Điểm xuất phát: Ưu tiên điểm người dùng tự chọn/kéo thả, mặc định lấy tâm khu vực
  const routeOrigin = useMemo<RoutePoint>(() => {
    if (customOrigin) {
      return customOrigin
    }
    return {
      lat: currentHub.lat,
      lng: currentHub.lng,
      name: currentHub.id === 'user-gps' ? 'Vị trí của tôi' : `Trung tâm ${currentHub.name}`,
    }
  }, [customOrigin, currentHub])

  // Danh sách các địa điểm xuất phát nhanh quen thuộc cho khu vực hiện tại
  const currentLandmarks = useMemo(() => {
    return QUICK_LANDMARKS.filter((lm) => lm.hubId === currentHub.id)
  }, [currentHub.id])

  // Người dùng chọn điểm trên bản đồ, kéo thả marker, hoặc chọn từ gợi ý Forward Geocoding
  const handleSelectOrigin = useCallback(
    (point: RoutePoint) => {
      const isGenericName =
        !point.name ||
        /đã chọn|đã chấm|kéo thả/i.test(point.name)
      setIsPickingOriginOnMap(false)

      if (isGenericName) {
        const coordFallback = `${point.lat.toFixed(4)}, ${point.lng.toFixed(4)}`
        setCustomOrigin({
          lat: point.lat,
          lng: point.lng,
          name: 'Đang xác định địa chỉ...',
        })
        resolveOriginAddressName(point.lat, point.lng, coordFallback)
      } else {
        reverseGeoReqIdRef.current += 1
        setCustomOrigin(point)
      }
    },
    [resolveOriginAddressName],
  )

  // Người dùng bấm vào gợi ý điểm xuất phát nhanh
  const handleSelectLandmark = useCallback((lm: LandmarkPreset) => {
    reverseGeoReqIdRef.current += 1
    setCustomOrigin({
      lat: lm.lat,
      lng: lm.lng,
      name: lm.name,
    })
    setIsPickingOriginOnMap(false)
  }, [])

  // Đặt lại điểm xuất phát về tâm khu vực đang chọn
  const handleResetHubOrigin = useCallback(() => {
    reverseGeoReqIdRef.current += 1
    setCustomOrigin(null)
    setIsPickingOriginOnMap(false)
  }, [])

  // Bật/tắt chế độ chỉ đường
  const handleToggleRouting = () => {
    setHasError(false)
    setIsRoutingActive((prev) => {
      if (prev) {
        setRouteData(null)
        setRouteError(null)
        setIsPickingOriginOnMap(false)
      }
      return !prev
    })
  }

  const handleCloseRouting = () => {
    setIsRoutingActive(false)
    setRouteData(null)
    setRouteError(null)
    setIsPickingOriginOnMap(false)
  }

  // Tự động tính toán lộ trình OSRM khi chế độ chỉ đường bật hoặc đổi quán/phương tiện
  const routeTargetItem = placeReviewState
    ? placeReviewState.videos[placeReviewState.currentIndex] || placeReviewState.placeItem
    : currentVideo

  useEffect(() => {
    if (!isRoutingActive || !routeTargetItem) return

    let isCancelled = false
    queueMicrotask(() => {
      if (!isCancelled) {
        setIsRouteLoading(true)
        setRouteError(null)
      }
    })

    const destPoint: RoutePoint = {
      lat: routeTargetItem.lat,
      lng: routeTargetItem.lng,
      name: routeTargetItem.locationName || routeTargetItem.title,
    }

    getRouteDirections(routeOrigin, destPoint, routeVehicle)
      .then((res) => {
        if (!isCancelled) {
          setRouteData(res)
          setIsRouteLoading(false)
        }
      })
      .catch((err: any) => {
        if (!isCancelled) {
          setRouteError(err?.message || 'Không thể kết nối máy chủ chỉ đường OSRM.')
          setIsRouteLoading(false)
        }
      })

    return () => {
      isCancelled = true
    }
  }, [isRoutingActive, routeTargetItem, routeOrigin, routeVehicle])

  const { toast, showToast } = useToast()

  // Đảm bảo 1 địa điểm (placeId) luôn tương ứng tối đa 1 ghim trong Explore Mode
  const dedupeByPlaceId = useCallback((items: VideoPlaylistItem[]): VideoPlaylistItem[] => {
    const seen = new Set<string>()
    const out: VideoPlaylistItem[] = []
    for (const item of items) {
      const key = item.placeId || `${item.lat.toFixed(5)}:${item.lng.toFixed(5)}:${item.locationName}`
      if (!seen.has(key)) {
        seen.add(key)
        out.push(item)
      }
    }
    return out
  }, [])

  // Lọc playlist theo chế độ: Nổi bật HOẶC Quanh vị trí bán kính R km (đã gom 1 quán = 1 ghim)
  const activePlaylist = useMemo(() => {
    const unique = dedupeByPlaceId(playlist)
    if (filterMode === 'trending') {
      return unique
    }
    return filterVideosByRadius(unique, currentHub.lat, currentHub.lng, selectedRadius)
  }, [playlist, filterMode, currentHub, selectedRadius, dedupeByPlaceId])

  // Video và danh sách thực tế đang hiển thị (tách biệt Explore Mode vs Foodtour Mode vs Place Review Mode)
  const isPlaceReviewMode = placeReviewState !== null
  const isFoodtourMode = !isPlaceReviewMode && foodtourState !== null
  const displayedPlaylist = isPlaceReviewMode
    ? placeReviewState.videos
    : isFoodtourMode
      ? foodtourState.items
      : activePlaylist
  const displayedIndex = isPlaceReviewMode
    ? placeReviewState.currentIndex
    : isFoodtourMode
      ? foodtourState.currentIndex
      : currentIndex
  const displayedVideo = isPlaceReviewMode
    ? placeReviewState.videos[placeReviewState.currentIndex] || placeReviewState.placeItem
    : isFoodtourMode
      ? foodtourState.items[foodtourState.currentIndex] || foodtourState.items[0]
      : currentVideo

  // Đồng bộ video đang phát khi activePlaylist thay đổi mà không gây cascading render
  // Đảm bảo luôn có video hiển thị hợp lệ khi đổi playlist ở Explore Mode
  // Lưu ý: ở chế độ 'nearby' giữ nguyên tâm camera tại ghim hồng (GPS / tâm khu vực), không tự kéo sang quán đầu tiên
  useEffect(() => {
    if (
      !isPlaceReviewMode &&
      !videoAnalysisBanner &&
      activePlaylist.length > 0 &&
      !activePlaylist.some((p) => p.id === currentVideo?.id)
    ) {
      const first = activePlaylist[0]
      setCurrentIndex(0)
      setCurrentVideo(first)
      if (filterMode !== 'nearby') {
        setTargetLocation({ lat: first.lat, lng: first.lng })
      }
    }
  }, [isPlaceReviewMode, activePlaylist, currentVideo?.id, filterMode])

  // Tải thêm trang tiếp theo cho tab Nổi bật khi người dùng lướt gần cuối danh sách
  const loadMoreHotPlaces = useCallback(async () => {
    if (
      filterMode !== 'trending' ||
      activeSearchQuery ||
      !hotHasMoreRef.current ||
      hotLoadingMoreRef.current
    ) {
      return
    }
    hotLoadingMoreRef.current = true
    try {
      const pageSize = 20
      const { items: nextPage, total } = await placesApi.getHotPlacesWithTotal(pageSize, hotOffsetRef.current, true)
      setHotTotalCount(total)
      const valid = (nextPage || []).filter(
        (p): p is typeof p & { latitude: number; longitude: number } =>
          typeof p.latitude === 'number' && typeof p.longitude === 'number',
      )
      hotOffsetRef.current += nextPage.length
      if (nextPage.length < pageSize) {
        hotHasMoreRef.current = false
      }
      if (valid.length > 0) {
        const mapped: VideoPlaylistItem[] = valid.map((p) => {
          const effectiveVideoId =
            p.platform_video_id || extractTikTokVideoId(p.video_url || '') || p.id
          return {
            id: effectiveVideoId,
            placeId: p.id,
            url: p.video_url || '',
            title: p.name,
            author: p.author_name ? `@${p.author_name}` : '@foodspot',
            locationName: p.name,
            address: p.address || undefined,
            lat: p.latitude,
            lng: p.longitude,
            category: p.category || 'Quán ăn',
            icon: '🍜',
            desc: p.address || p.description || 'Địa điểm nổi bật trên Food Spot',
            gmapQuery: `${p.name}, ${p.address || ''}`,
            thumbnailUrl: p.thumbnail_url || undefined,
            mp4Url: p.mp4_url || undefined,
            videoCount: Math.max(1, Number(p.video_count || 1)),
            videoPlaceCount: Math.max(1, Number(p.video_place_count || 1)),
          }
        })
        setPlaylist((prev) => dedupeByPlaceId([...prev, ...mapped]))
      }
    } catch {
      // ignore transient pagination errors
    } finally {
      hotLoadingMoreRef.current = false
    }
  }, [filterMode, activeSearchQuery, dedupeByPlaceId])

  // Chuyển quán theo vị trí trong Explore Mode
  const playVideoByIndex = useCallback(
    (index: number) => {
      if (activePlaylist.length === 0) return
      const nextIndex = (index + activePlaylist.length) % activePlaylist.length
      const item = activePlaylist[nextIndex]
      setVideoAnalysisBanner(null)
      setCurrentIndex(nextIndex)
      setCurrentVideo(item)
      setTargetLocation({ lat: item.lat, lng: item.lng })
      setHasError(false)
      // Khi lướt gần hết trang hiện tại ở tab Nổi bật -> tự nạp thêm trang kế tiếp
      if (activePlaylist.length - nextIndex <= 3) {
        loadMoreHotPlaces()
      }
    },
    [activePlaylist, loadMoreHotPlaces],
  )

  // Thoát Place Review Mode -> khôi phục nguyên trạng thái Explore Mode trước đó
  const exitPlaceReviewMode = useCallback(() => {
    placeReviewReqIdRef.current += 1
    setPlaceReviewState(null)
    if (currentVideo) {
      setTargetLocation({ lat: currentVideo.lat, lng: currentVideo.lng })
    }
  }, [currentVideo])

  // Thoát Foodtour Mode -> quay lại bản đồ Explore đầy đủ
  const exitFoodtourMode = useCallback(() => {
    setFoodtourState(null)
    if (currentVideo) {
      setTargetLocation({ lat: currentVideo.lat, lng: currentVideo.lng })
    }
  }, [currentVideo])

  // Vào Place Review Mode: nạp toàn bộ video review của 1 quán (ưu tiên video khớp từ khóa)
  const openPlaceReviewMode = useCallback(
    async (placeItem: VideoPlaylistItem, keywordOverride?: string) => {
      if (!placeItem.placeId) return
      const reqId = ++placeReviewReqIdRef.current
      const kw = (keywordOverride !== undefined ? keywordOverride : activeSearchQuery).trim()

      // Đồng bộ quán đang chọn ở Explore để khi bấm "Quay lại" đứng đúng quán này
      const idxInExplore = activePlaylist.findIndex(
        (p) => (p.placeId && p.placeId === placeItem.placeId) || p.id === placeItem.id,
      )
      if (idxInExplore >= 0) {
        setCurrentIndex(idxInExplore)
        setCurrentVideo(activePlaylist[idxInExplore])
      }
      setTargetLocation({ lat: placeItem.lat, lng: placeItem.lng })

      // Hiện ngay trạng thái Place Review với video hiện tại trong lúc tải toàn bộ danh sách
      setPlaceReviewState({
        placeId: placeItem.placeId,
        placeName: placeItem.locationName,
        placeItem,
        videos: [placeItem],
        currentIndex: 0,
        isLoading: true,
      })

      try {
        const res = await placesApi.getPlaceVideos(placeItem.placeId, {
          q: kw || undefined,
          limit: 50,
        })
        if (reqId !== placeReviewReqIdRef.current) return

        const mapped: VideoPlaylistItem[] = (res || []).map((row) => ({
          id: row.video.platform_video_id || extractTikTokVideoId(row.video.video_url || '') || row.video.id,
          placeId: placeItem.placeId,
          videoId: row.video.id,
          url: row.video.video_url,
          title: row.video.title || placeItem.locationName,
          author: row.video.author_name ? `@${row.video.author_name}` : '@foodspot',
          locationName: placeItem.locationName,
          address: placeItem.address,
          lat: placeItem.lat,
          lng: placeItem.lng,
          gmapQuery: placeItem.gmapQuery || `${placeItem.locationName}, ${placeItem.address || ''}`,
          category: placeItem.category || 'Quán ăn',
          icon: placeItem.icon || '🍜',
          desc: placeItem.address || placeItem.desc,
          thumbnailUrl: row.video.thumbnail_url || placeItem.thumbnailUrl,
          mp4Url: row.video.mp4_url || undefined,
          distanceKm: placeItem.distanceKm,
          videoCount: res.length,
          matchedVideoCount: placeItem.matchedVideoCount,
          isSaved: Boolean(row.video.is_saved),
        }))

        if (mapped.length > 0) {
          setPlaceReviewState({
            placeId: placeItem.placeId,
            placeName: placeItem.locationName,
            placeItem: { ...placeItem, videoCount: mapped.length },
            videos: mapped,
            currentIndex: 0,
            isLoading: false,
          })
        } else {
          setPlaceReviewState((prev) => (prev ? { ...prev, isLoading: false } : null))
        }
      } catch (err) {
        if (reqId !== placeReviewReqIdRef.current) return
        console.warn('Lỗi tải danh sách video của quán:', err)
        setPlaceReviewState((prev) => (prev ? { ...prev, isLoading: false } : null))
        showToast('error', 'Không tải được video', 'Không thể lấy toàn bộ video review của quán này.')
      }
    },
    [activePlaylist, activeSearchQuery, showToast],
  )

  // Điều hướng Lên/Xuống thống nhất cho Explore Mode, Foodtour Mode và Place Review Mode
  const stepVideo = useCallback(
    (delta: number) => {
      if (placeReviewState) {
        const total = placeReviewState.videos.length
        if (total <= 1) return
        setPlaceReviewState((prev) => {
          if (!prev || prev.videos.length <= 1) return prev
          const nextIdx = (prev.currentIndex + delta + prev.videos.length) % prev.videos.length
          return { ...prev, currentIndex: nextIdx }
        })
        return
      }
      if (foodtourState) {
        const total = foodtourState.items.length
        if (total <= 1) return
        const nextIdx = (foodtourState.currentIndex + delta + total) % total
        const nextItem = foodtourState.items[nextIdx]
        setFoodtourState((prev) => (prev ? { ...prev, currentIndex: nextIdx } : prev))
        setTargetLocation({ lat: nextItem.lat, lng: nextItem.lng })
        return
      }
      playVideoByIndex(currentIndex + delta)
    },
    [placeReviewState, foodtourState, currentIndex, playVideoByIndex],
  )

  // Nhấn vào 1 ghim trên bản đồ: nếu đang ở Foodtour Mode thì nhảy trong N quán Foodtour
  const handleSelectMapPin = useCallback(
    (index: number) => {
      if (placeReviewState) {
        placeReviewReqIdRef.current += 1
        setPlaceReviewState(null)
      }
      if (foodtourState) {
        const item = foodtourState.items[index]
        if (!item) return
        setFoodtourState((prev) => (prev ? { ...prev, currentIndex: index } : prev))
        setTargetLocation({ lat: item.lat, lng: item.lng })
        return
      }
      playVideoByIndex(index)
    },
    [placeReviewState, foodtourState, playVideoByIndex],
  )

  // ============================================================================
  // Bộ Sưu Tập Món & Quán Đã Lưu (100% dữ liệu thật theo tài khoản từ Backend)
  // ============================================================================
  const [savedSpots, setSavedSpots] = useState<SavedFoodSpotItem[]>([])
  const [savedPlaces, setSavedPlaces] = useState<SavedPlaceItem[]>([])

  // Video hiện tại đã được lưu trong bảng saved_videos hay chưa (Tách bạch 100% với Lưu địa điểm)
  const isCurrentVideoSaved = useMemo(() => {
    if (!displayedVideo || !isAuthenticated) return false
    return savedSpots.some(
      (s) =>
        s.id === displayedVideo.id ||
        (s.videoId && displayedVideo.videoId && s.videoId === displayedVideo.videoId) ||
        (s.url && displayedVideo.url && s.url === displayedVideo.url),
    )
  }, [displayedVideo, savedSpots, isAuthenticated])

  // Địa điểm hiện tại đã được lưu trong bảng saved_places hay chưa (Tách bạch 100% với Lưu video)
  const isCurrentPlaceSaved = useMemo(() => {
    if (!displayedVideo?.placeId || !isAuthenticated) return false
    return savedPlaces.some((p) => p.placeId === displayedVideo.placeId)
  }, [displayedVideo, savedPlaces, isAuthenticated])

  // 1. Thao tác Lưu / Bỏ lưu VIDEO (Nút 🔖 cạnh khung video -> chỉ tác động saved_videos)
  const handleToggleSaveVideo = useCallback(() => {
    if (!displayedVideo) return
    if (!authApi.isAuthenticated()) {
      showToast('info', 'Yêu cầu đăng nhập', 'Vui lòng đăng nhập để lưu video yêu thích.')
      return
    }

    const existingVidIdx = savedSpots.findIndex(
      (s) =>
        s.id === displayedVideo.id ||
        (s.videoId && displayedVideo.videoId && s.videoId === displayedVideo.videoId) ||
        (s.url && displayedVideo.url && s.url === displayedVideo.url),
    )

    if (existingVidIdx >= 0) {
      const targetSpot = savedSpots[existingVidIdx]
      const prevSpots = savedSpots
      setSavedSpots((prev) => prev.filter((_, idx) => idx !== existingVidIdx))
      showToast(
        'info',
        'Đã bỏ lưu video',
        `Đã gỡ video review "${displayedVideo.locationName || displayedVideo.title}" khỏi danh sách`,
      )
      savedApi.toggleSaveVideo(targetSpot.videoId || targetSpot.id, true).catch((err: any) => {
        setSavedSpots(prevSpots)
        showToast(
          'error',
          'Không thể bỏ lưu video',
          err?.status === 401
            ? 'Phiên đăng nhập đã hết hạn, vui lòng đăng nhập lại.'
            : 'Đã khôi phục lại trạng thái trước đó do lỗi kết nối.',
        )
      })
    } else {
      const cleanAddr = cleanSavedAddr(displayedVideo.address || displayedVideo.desc)
      const cleanAuthor = displayedVideo.author
        ? displayedVideo.author.replace(/^@/, '')
        : undefined
      const newSpot: SavedFoodSpotItem = {
        id: displayedVideo.id,
        savedAt: new Date().toISOString(),
        title: displayedVideo.locationName || displayedVideo.title,
        locationName: displayedVideo.locationName || displayedVideo.title,
        lat: displayedVideo.lat,
        lng: displayedVideo.lng,
        category: displayedVideo.category || 'Quán ăn',
        icon: '🍜',
        desc: cleanAddr,
        url: displayedVideo.url,
        mp4Url: displayedVideo.mp4Url,
        videoId: displayedVideo.videoId,
        placeId: displayedVideo.placeId,
        author: cleanAuthor,
        thumbnailUrl: displayedVideo.thumbnailUrl,
      }
      const prevSpots = savedSpots
      setSavedSpots((prev) => [newSpot, ...prev])
      showToast(
        'success',
        'Đã lưu video',
        `Đã thêm video review "${displayedVideo.locationName || displayedVideo.title}" vào mục Video đã lưu`,
      )
      savedApi.toggleSaveVideo(displayedVideo.videoId || displayedVideo.id, false).catch((err: any) => {
        setSavedSpots(prevSpots)
        showToast(
          'error',
          'Không thể lưu video',
          err?.status === 401
            ? 'Phiên đăng nhập đã hết hạn, vui lòng đăng nhập lại.'
            : err?.status === 404
              ? 'Video này chưa tồn tại trong hệ thống để lưu.'
              : 'Đã hoàn tác do lỗi kết nối máy chủ.',
        )
      })
    }
  }, [displayedVideo, savedSpots, showToast])

  // 2. Thao tác Lưu / Bỏ lưu ĐỊA ĐIỂM (Nút 🔖 trên Popup ghim -> chỉ tác động saved_places)
  const handleToggleSavePlace = useCallback(() => {
    if (!displayedVideo?.placeId) return
    if (!authApi.isAuthenticated()) {
      showToast('info', 'Yêu cầu đăng nhập', 'Vui lòng đăng nhập để lưu địa điểm yêu thích.')
      return
    }

    const placeId = displayedVideo.placeId
    const exists = savedPlaces.some((p) => p.placeId === placeId)
    const prevPlaces = savedPlaces

    if (exists) {
      setSavedPlaces((prev) => prev.filter((p) => p.placeId !== placeId))
      showToast(
        'info',
        'Đã bỏ lưu địa điểm',
        `Đã gỡ "${displayedVideo.locationName}" khỏi mục Địa điểm đã lưu`,
      )
      placesApi.unsavePlace(placeId).catch((err: any) => {
        setSavedPlaces(prevPlaces)
        showToast(
          'error',
          'Không thể bỏ lưu địa điểm',
          err?.status === 401
            ? 'Phiên đăng nhập đã hết hạn, vui lòng đăng nhập lại.'
            : 'Đã hoàn tác do lỗi kết nối máy chủ.',
        )
      })
    } else {
      const cleanAddr = cleanSavedAddr(displayedVideo.address || displayedVideo.desc)
      setSavedPlaces((prev) => [
        {
          id: placeId,
          placeId,
          name: displayedVideo.locationName || displayedVideo.title,
          address: cleanAddr || 'Đã định vị trên bản đồ',
          lat: displayedVideo.lat,
          lng: displayedVideo.lng,
          category: displayedVideo.category || 'Quán ăn',
          icon: '📍',
          thumbnailUrl: displayedVideo.thumbnailUrl,
          videoCount: displayedVideo.videoCount || 1,
          videos: [],
        },
        ...prev,
      ])
      showToast(
        'success',
        'Đã lưu địa điểm',
        `Đã thêm "${displayedVideo.locationName}" vào mục Địa điểm đã lưu`,
      )
      placesApi.savePlace(placeId).catch((err: any) => {
        setSavedPlaces(prevPlaces)
        showToast(
          'error',
          'Không thể lưu địa điểm',
          err?.status === 401
            ? 'Phiên đăng nhập đã hết hạn, vui lòng đăng nhập lại.'
            : 'Đã hoàn tác do lỗi kết nối máy chủ.',
        )
      })
    }
  }, [displayedVideo, savedPlaces, showToast])

  // Bỏ lưu trực tiếp video từ tab "Video đã lưu" trong Drawer (chỉ tác động saved_videos)
  const handleUnsaveSpot = useCallback(
    (spotId: string) => {
      const target = savedSpots.find((s) => s.id === spotId || s.videoId === spotId)
      const prevSpots = savedSpots
      setSavedSpots((prev) => prev.filter((s) => s.id !== spotId && s.videoId !== spotId))
      if (target) {
        showToast('info', 'Đã bỏ lưu video', `Đã gỡ video "${target.locationName || target.title}"`)
        savedApi.toggleSaveVideo(target.videoId || target.id, true).catch(() => {
          setSavedSpots(prevSpots)
          showToast('error', 'Lỗi bỏ lưu video', 'Không thể cập nhật trên máy chủ, đã khôi phục lại.')
        })
      }
    },
    [savedSpots, showToast],
  )

  // Bỏ lưu trực tiếp địa điểm từ tab "Địa điểm đã lưu" trong Drawer (chỉ tác động saved_places)
  const handleUnsavePlace = useCallback(
    (placeId: string) => {
      const target = savedPlaces.find((p) => p.placeId === placeId || p.id === placeId)
      const prevPlaces = savedPlaces
      setSavedPlaces((prev) => prev.filter((p) => p.placeId !== placeId && p.id !== placeId))
      if (target) {
        showToast('info', 'Đã bỏ lưu địa điểm', `Đã gỡ "${target.name}" khỏi Địa điểm đã lưu`)
      }
      placesApi.unsavePlace(placeId).catch(() => {
        setSavedPlaces(prevPlaces)
        showToast('error', 'Lỗi bỏ lưu địa điểm', 'Không thể cập nhật trên máy chủ, đã khôi phục lại.')
      })
    },
    [savedPlaces, showToast],
  )

  // Chọn video từ Drawer: Bay tới tọa độ và phát video
  const handleSelectSavedSpot = useCallback(
    (spot: SavedFoodSpotItem) => {
      placeReviewReqIdRef.current += 1
      setPlaceReviewState(null)
      const foundIdx = activePlaylist.findIndex(
        (item) =>
          item.id === spot.id ||
          (spot.placeId && item.placeId === spot.placeId) ||
          (spot.url && item.url === spot.url),
      )
      if (foundIdx >= 0) {
        playVideoByIndex(foundIdx)
      } else {
        const fallbackItem: VideoPlaylistItem = {
          id: spot.id,
          placeId: spot.placeId,
          videoId: spot.videoId,
          url: spot.url || '',
          title: spot.title || spot.locationName,
          author: spot.author || '@foodspot',
          locationName: spot.locationName,
          address: spot.desc || undefined,
          lat: spot.lat,
          lng: spot.lng,
          category: spot.category || 'Quán ăn',
          icon: spot.icon || '🍜',
          desc: spot.desc || 'Video review đã lưu',
          gmapQuery: `${spot.locationName}, ${spot.desc || ''}`,
          thumbnailUrl: spot.thumbnailUrl,
          mp4Url: spot.mp4Url,
          videoCount: 1,
          isSaved: true,
        }
        if (filterMode === 'trending' && !activeSearchQuery) {
          setPlaylist((prev) => [
            fallbackItem,
            ...prev.filter((p) => p.id !== fallbackItem.id && (!fallbackItem.placeId || p.placeId !== fallbackItem.placeId)),
          ])
          setCurrentIndex(0)
          setCurrentVideo(fallbackItem)
          setTargetLocation({ lat: fallbackItem.lat, lng: fallbackItem.lng })
        } else {
          pendingTargetItemRef.current = fallbackItem
          setActiveSearchQuery('')
          setFilterMode('trending')
          setTargetLocation({ lat: spot.lat, lng: spot.lng })
        }
      }
    },
    [activePlaylist, playVideoByIndex, filterMode, activeSearchQuery],
  )

  // Chọn địa điểm quán ăn từ tab "Địa điểm" trong Đã lưu:
  // - Nếu quán có >= 2 video review -> bay tới quán và tự mở Place Review Mode (xem đủ toàn bộ review)
  // - Nếu quán có 1 video -> bay tới ghim quán ở Explore Mode
  const handleSelectSavedPlace = useCallback(
    (place: SavedPlaceItem) => {
      const foundIdx = activePlaylist.findIndex(
        (item) =>
          (place.placeId && item.placeId === place.placeId) ||
          (Math.abs(item.lat - place.lat) < 0.0002 && Math.abs(item.lng - place.lng) < 0.0002),
      )

      if ((place.videoCount || 1) >= 2 && place.placeId) {
        const baseItem: VideoPlaylistItem =
          foundIdx >= 0
            ? activePlaylist[foundIdx]
            : {
                id: place.placeId,
                placeId: place.placeId,
                url: '',
                title: place.name,
                author: '@foodspot',
                locationName: place.name,
                address: place.address,
                lat: place.lat,
                lng: place.lng,
                category: place.category || 'Quán ăn',
                icon: '🍜',
                desc: place.address,
                thumbnailUrl: place.thumbnailUrl,
                videoCount: place.videoCount,
              }
        openPlaceReviewMode(baseItem)
        return
      }

      placeReviewReqIdRef.current += 1
      setPlaceReviewState(null)
      if (foundIdx >= 0) {
        playVideoByIndex(foundIdx)
      } else {
        const fallbackItem: VideoPlaylistItem = {
          id: place.placeId || place.id,
          placeId: place.placeId || place.id,
          url: '',
          title: place.name,
          author: '@foodspot',
          locationName: place.name,
          address: place.address || undefined,
          lat: place.lat,
          lng: place.lng,
          category: place.category || 'Quán ăn',
          icon: '🍜',
          desc: place.address || 'Địa điểm đã lưu',
          gmapQuery: `${place.name}, ${place.address || ''}`,
          thumbnailUrl: place.thumbnailUrl,
          videoCount: place.videoCount || 1,
          isSaved: true,
        }
        if (filterMode === 'trending' && !activeSearchQuery) {
          setPlaylist((prev) => [
            fallbackItem,
            ...prev.filter((p) => p.placeId !== fallbackItem.placeId),
          ])
          setCurrentIndex(0)
          setCurrentVideo(fallbackItem)
          setTargetLocation({ lat: fallbackItem.lat, lng: fallbackItem.lng })
        } else {
          pendingTargetItemRef.current = fallbackItem
          setActiveSearchQuery('')
          setFilterMode('trending')
          setTargetLocation({ lat: place.lat, lng: place.lng })
        }
      }
    },
    [activePlaylist, playVideoByIndex, openPlaceReviewMode, filterMode, activeSearchQuery],
  )

  // ============================================================================
  // TẢI DỮ LIỆU THẬT TỪ BACKEND (/places và /saved/videos)
  // ============================================================================
  // 1. Tải danh sách quán theo chế độ: Nổi bật (Top 20 Hot) vs Quanh đây (PostGIS bán kính X km)
  useEffect(() => {
    if (!hasEnteredExplore) return
    if (activeSearchQuery || visualSearchActiveRef.current) return
    let isCancelled = false

    async function loadPlacesByMode() {
      try {
        if (filterMode === 'trending') {
          const pageSize = 20
          hotOffsetRef.current = 0
          hotHasMoreRef.current = true
          const { items: hot, total } = await placesApi.getHotPlacesWithTotal(pageSize, 0, true)
          if (isCancelled) return
          setHotTotalCount(total)
          hotOffsetRef.current = hot.length
          hotHasMoreRef.current = hot.length >= pageSize
          const valid = (hot || []).filter(
            (p): p is typeof p & { latitude: number; longitude: number } =>
              typeof p.latitude === 'number' && typeof p.longitude === 'number',
          )
          const mapped: VideoPlaylistItem[] = valid.map((p) => {
            const effectiveVideoId =
              p.platform_video_id || extractTikTokVideoId(p.video_url || '') || p.id
            const effectiveUrl = p.video_url || ''
            return {
              id: effectiveVideoId,
              placeId: p.id,
              url: effectiveUrl,
              title: p.name,
              author: p.author_name ? `@${p.author_name}` : '@foodspot',
              locationName: p.name,
              address: p.address || undefined,
              lat: p.latitude,
              lng: p.longitude,
              category: p.category || 'Quán ăn',
              icon: '🍜',
              desc: p.address || p.description || 'Địa điểm nổi bật trên Food Spot',
              gmapQuery: `${p.name}, ${p.address || ''}`,
              thumbnailUrl: p.thumbnail_url || undefined,
              mp4Url: p.mp4_url || undefined,
              videoCount: Math.max(1, Number(p.video_count || 1)),
              videoPlaceCount: Math.max(1, Number(p.video_place_count || 1)),
            }
          })
          const uniqueMapped = dedupeByPlaceId(mapped)
          const pendingFoodtour = pendingFoodtourItemsRef.current
          pendingFoodtourItemsRef.current = null
          const pendingItem = pendingTargetItemRef.current
          pendingTargetItemRef.current = null
          if (pendingFoodtour && pendingFoodtour.length > 0) {
            const ftPlaceIds = new Set(pendingFoodtour.map((it) => it.placeId).filter(Boolean))
            const merged = [
              ...pendingFoodtour,
              ...uniqueMapped.filter((p) => !p.placeId || !ftPlaceIds.has(p.placeId)),
            ]
            setPlaylist(merged)
            setCurrentIndex(0)
            setCurrentVideo(pendingFoodtour[0])
            setTargetLocation({ lat: pendingFoodtour[0].lat, lng: pendingFoodtour[0].lng })
          } else if (foodtourStateRef.current) {
            // Đang trong Foodtour Mode -> không để /places/hot nền ghi đè video/quán hiện tại
            return
          } else if (pendingItem) {
            const matchIdx = uniqueMapped.findIndex(
              (p) =>
                (pendingItem.placeId && p.placeId === pendingItem.placeId) ||
                p.id === pendingItem.id,
            )
            if (matchIdx >= 0) {
              setPlaylist(uniqueMapped)
              setCurrentIndex(matchIdx)
              setCurrentVideo(uniqueMapped[matchIdx])
              setTargetLocation({ lat: uniqueMapped[matchIdx].lat, lng: uniqueMapped[matchIdx].lng })
            } else {
              const merged = [pendingItem, ...uniqueMapped]
              setPlaylist(merged)
              setCurrentIndex(0)
              setCurrentVideo(pendingItem)
              setTargetLocation({ lat: pendingItem.lat, lng: pendingItem.lng })
            }
          } else {
            setPlaylist(uniqueMapped)
            if (uniqueMapped.length > 0) {
              setCurrentIndex(0)
              setCurrentVideo(uniqueMapped[0])
              setTargetLocation({ lat: uniqueMapped[0].lat, lng: uniqueMapped[0].lng })
            } else {
              setCurrentIndex(0)
              setCurrentVideo(null)
            }
          }
        } else {
          const items = await placesApi.getNearbyVideos({
            lat: currentHub.lat,
            lon: currentHub.lng,
            radius_m: selectedRadius * 1000,
            limit: 50,
          })
          if (isCancelled) return
          const mapped: VideoPlaylistItem[] = (items || []).map((it) => ({
            id: it.video.platform_video_id || it.video.id,
            placeId: it.place.id,
            videoId: it.video.id,
            url: it.video.video_url,
            title: it.video.title || it.place.name,
            author: it.video.author_name ? `@${it.video.author_name}` : '@foodspot',
            locationName: it.place.name,
            address: it.place.address || undefined,
            lat: it.place.latitude || currentHub.lat,
            lng: it.place.longitude || currentHub.lng,
            category: it.place.category || 'Quán ăn',
            icon: '🍜',
            desc: it.place.address || 'Địa điểm ẩm thực quanh đây',
            gmapQuery: `${it.place.name}, ${it.place.address || ''}`,
            thumbnailUrl: it.video.thumbnail_url || undefined,
            mp4Url: it.video.mp4_url || undefined,
            distanceKm:
              typeof it.distance_m === 'number'
                ? Number((it.distance_m / 1000).toFixed(1))
                : undefined,
            videoCount: Math.max(1, Number(it.place.video_count || 1)),
            matchedVideoCount: it.place.matched_video_count ?? undefined,
            isSaved: Boolean(it.video.is_saved || it.place.is_saved),
          }))
          const uniqueMapped = dedupeByPlaceId(mapped)
          setPlaylist(uniqueMapped)
          if (uniqueMapped.length > 0) {
            setCurrentIndex(0)
            setCurrentVideo(uniqueMapped[0])
            // Không gọi setTargetLocation ở đây để giữ ghim hồng (GPS / tâm bán kính) ở chính giữa bản đồ
          } else {
            setCurrentIndex(0)
            setCurrentVideo(null)
          }
        }
      } catch (err) {
        console.warn('Lỗi tải danh sách quán từ backend:', err)
      }
    }

    loadPlacesByMode()
    return () => {
      isCancelled = true
    }
  }, [hasEnteredExplore, filterMode, currentHub.lat, currentHub.lng, selectedRadius, activeSearchQuery, reloadTick])

  // 2. Tải đồng bộ cả Video đã lưu (/saved/videos) lẫn Địa điểm đã lưu (/saved/places) theo tài khoản đăng nhập
  useEffect(() => {
    if (!isAuthenticated) {
      setSavedSpots([])
      setSavedPlaces([])
      return
    }
    let isCancelled = false
    async function loadSavedFromBackend() {
      const [videosResult, placesResult] = await Promise.allSettled([
        savedApi.getSavedVideos(50, 0),
        placesApi.getSavedPlaces(),
      ])
      if (isCancelled) return

      if (videosResult.status === 'fulfilled' && Array.isArray(videosResult.value)) {
        const loadedVideos: SavedFoodSpotItem[] = videosResult.value.map((item) => {
          const cleanAddr = cleanSavedAddr(
            item.place?.normalized_address || item.place?.address || item.video.caption,
          )
          const displayTitle =
            item.place?.name ||
            (item.video.title && item.video.title !== 'Video review ẩm thực'
              ? item.video.title
              : '') ||
            item.video.caption ||
            'Video review'
          return {
            id:
              item.video.platform_video_id ||
              extractTikTokVideoId(item.video.video_url || '') ||
              item.video.id,
            savedAt: item.saved_at,
            title: displayTitle,
            locationName: item.place?.name || displayTitle,
            lat:
              typeof item.place?.latitude === 'number'
                ? item.place.latitude
                : currentHub.lat,
            lng:
              typeof item.place?.longitude === 'number'
                ? item.place.longitude
                : currentHub.lng,
            category: item.place?.category || 'Quán ăn',
            icon: '🍜',
            desc: cleanAddr,
            url: item.video.video_url,
            author: item.video.author_name
              ? item.video.author_name.replace(/^@/, '')
              : undefined,
            videoId: item.video.id,
            placeId: item.place?.id,
            thumbnailUrl: item.video.thumbnail_url || undefined,
          }
        })
        setSavedSpots(loadedVideos)
      }

      if (placesResult.status === 'fulfilled' && Array.isArray(placesResult.value)) {
        const loadedPlaces: SavedPlaceItem[] = placesResult.value
          .filter((row) => row.place && row.place.name)
          .map((row) => ({
            id: row.place.id,
            placeId: row.place.id,
            name: row.place.name,
            address:
              cleanSavedAddr(row.place.normalized_address || row.place.address) ||
              'Đã định vị trên bản đồ',
            lat:
              typeof row.place.latitude === 'number'
                ? row.place.latitude
                : currentHub.lat,
            lng:
              typeof row.place.longitude === 'number'
                ? row.place.longitude
                : currentHub.lng,
            category: row.place.category || 'Quán ăn',
            icon: '📍',
            videoCount: row.video_count || 0,
            videos: [],
          }))
        setSavedPlaces(loadedPlaces)
      }
    }
    loadSavedFromBackend()
    return () => {
      isCancelled = true
    }
    // Chỉ tải lại danh sách đã lưu khi trạng thái đăng nhập thay đổi (không refetch khi kéo bản đồ)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isAuthenticated])

  // Đồng bộ và nhảy đến video/tọa độ tương ứng khi điều hướng từ Trang chủ
  const location = useLocation()
  const handledKeyRef = useRef<string | number | null>(null)

  useEffect(() => {
    const searchParams = new URLSearchParams(location.search)
    const stateObj = location.state as {
      targetVideoId?: string
      lat?: number
      lng?: number
      fromCloudTransition?: boolean
      transitionTimestamp?: number
    } | null

    const targetVid = searchParams.get('vid') || stateObj?.targetVideoId
    const incomingKey = stateObj?.transitionTimestamp || targetVid || null

    if (targetVid && incomingKey !== handledKeyRef.current) {
      const foundIdx = activePlaylist.findIndex(
        (item) => item.id === targetVid || item.placeId === targetVid,
      )
      const foundGlobalIdx =
        foundIdx === -1
          ? playlist.findIndex((item) => item.id === targetVid || item.placeId === targetVid)
          : -1

      // Chỉ đánh dấu đã xử lý khi thực sự tìm thấy video (tránh bỏ sót nếu playlist từ /places/hot chưa kịp tải về)
      if (foundIdx === -1 && foundGlobalIdx === -1) return

      handledKeyRef.current = incomingKey

      const timer = setTimeout(() => {
        if (foundIdx !== -1) {
          playVideoByIndex(foundIdx)
          if (stateObj?.lat && stateObj?.lng) {
            setTargetLocation({ lat: stateObj.lat, lng: stateObj.lng })
          }
        } else if (foundGlobalIdx !== -1) {
          const item = playlist[foundGlobalIdx]
          if (filterMode !== 'trending') {
            pendingTargetItemRef.current = item
            setFilterMode('trending')
          }
          setCurrentIndex(foundGlobalIdx)
          setCurrentVideo(item)
          setInputValue(item.url)
          setTargetLocation({
            lat: stateObj?.lat ?? item.lat,
            lng: stateObj?.lng ?? item.lng,
          })
        }
      }, 0)
      return () => clearTimeout(timer)
    }
  }, [location.search, location.state, activePlaylist, playlist, filterMode, playVideoByIndex])

  // Vòng bán kính vẽ trên Leaflet map (chỉ hiện khi ở chế độ 'nearby')
  const radiusCircle = useMemo(() => {
    if (filterMode !== 'nearby') return null
    return {
      lat: currentHub.lat,
      lng: currentHub.lng,
      radiusKm: selectedRadius,
    }
  }, [filterMode, currentHub, selectedRadius])

  // Chuyển đổi giữa chế độ Nổi tiếng và Quanh đây (luôn về Explore Mode)
  const handleFilterModeChange = (mode: 'trending' | 'nearby') => {
    if (visualSearchActiveRef.current) {
      visualSearchAbortRef.current?.abort()
      visualSearchReqIdRef.current += 1
      visualSearchActiveRef.current = false
      setVisualSearchState(null)
      setIsVisualSearching(false)
      if (mode === filterMode) {
        setReloadTick((t) => t + 1)
      }
    }
    placeReviewReqIdRef.current += 1
    setPlaceReviewState(null)
    setFoodtourState(null)
    setFilterMode(mode)
    if (mode === 'trending') {
      showToast('info', 'Khám phá Nổi bật', 'Xếp theo độ nổi bật — lướt tiếp để xem thêm quán')
    } else {
      showToast(
        'info',
        'Quanh đây',
        `Đang quét trong bán kính ${selectedRadius} km quanh ${currentHub.name}`,
      )
    }
  }

  // Đổi bán kính km
  const handleRadiusChange = (km: number) => {
    placeReviewReqIdRef.current += 1
    setPlaceReviewState(null)
    setSelectedRadius(km)
    showToast('info', 'Thay đổi bán kính', `Bán kính quét: ${km} km quanh ${currentHub.name}`)
  }

  // Đổi thành phố / tâm vị trí
  const handleSelectHub = (hub: LocationHub) => {
    placeReviewReqIdRef.current += 1
    setPlaceReviewState(null)
    setCurrentHub(hub)
    showToast('info', 'Đổi khu vực', `Đã chuyển tâm điểm tới ${hub.name}`)
  }

  // Lấy vị trí GPS hiện tại của thiết bị
  const handleUseCurrentLocation = () => {
    if (!navigator.geolocation) {
      showToast('error', 'Không hỗ trợ GPS', 'Trình duyệt không hỗ trợ Geolocation.')
      return
    }
    placeReviewReqIdRef.current += 1
    setPlaceReviewState(null)
    setIsLocating(true)
    showToast('info', 'Đang định vị...', 'Đang lấy tọa độ GPS từ thiết bị của bạn')
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        setIsLocating(false)
        const userHub: LocationHub = {
          id: 'user-gps',
          name: 'Vị trí của bạn',
          lat: pos.coords.latitude,
          lng: pos.coords.longitude,
          city: 'Vị trí hiện tại',
          icon: '📍',
        }
        setCurrentHub(userHub)
        setFilterMode('nearby')
        showToast(
          'success',
          'Định vị thành công',
          `Tọa độ: ${pos.coords.latitude.toFixed(4)}, ${pos.coords.longitude.toFixed(4)}`,
        )
      },
      () => {
        setIsLocating(false)
        showToast('info', 'Vị trí mặc định', `Không thể lấy GPS, dùng mốc trung tâm ${POPULAR_HUBS[0].name}.`)
        setCurrentHub(POPULAR_HUBS[0])
        setFilterMode('nearby')
      },
      { timeout: 8000 },
    )
  }

  const handleRequireLogin = useCallback(() => {
    showToast(
      'info',
      'Yêu cầu đăng nhập',
      'Vui lòng đăng nhập để dùng AI phân tích video.',
    )
    setTimeout(() => navigate('/login'), 600)
  }, [showToast, navigate])

  // Bộ đếm request tránh race-condition khi tìm kiếm nhiều từ khóa liên tiếp
  const searchReqIdRef = useRef<number>(0)

  // Tìm kiếm quán ăn theo từ khóa (tìm trên Tên quán, Địa chỉ, Caption, Lời thoại STT)
  const runKeywordSearch = useCallback(
    async (keyword: string) => {
      const reqId = ++searchReqIdRef.current
      placeReviewReqIdRef.current += 1
      setPlaceReviewState(null)
      setFoodtourState(null)
      try {
        const items = await placesApi.getNearbyVideos({
          lat: currentHub.lat,
          lon: currentHub.lng,
          radius_m: selectedRadius * 1000,
          q: keyword,
          ignore_radius: filterMode === 'trending',
          limit: 50,
        })
        if (reqId !== searchReqIdRef.current) return
        if (items && items.length > 0) {
          const mapped: VideoPlaylistItem[] = items.map((it) => ({
            id: it.video.platform_video_id || it.video.id,
            placeId: it.place.id,
            videoId: it.video.id,
            url: it.video.video_url,
            title: it.video.title || it.place.name,
            author: it.video.author_name ? `@${it.video.author_name}` : '@foodspot',
            locationName: it.place.name,
            address: it.place.address || '',
            lat: it.place.latitude || currentHub.lat,
            lng: it.place.longitude || currentHub.lng,
            gmapQuery: `${it.place.name}, ${it.place.address || ''}`,
            category: it.place.category || 'Quán ăn',
            icon: '🍜',
            desc: it.place.address || 'Địa điểm ẩm thực',
            thumbnailUrl: it.video.thumbnail_url || undefined,
            mp4Url: it.video.mp4_url || undefined,
            distanceKm:
              typeof it.distance_m === 'number'
                ? Number((it.distance_m / 1000).toFixed(1))
                : undefined,
            videoCount: Math.max(1, Number(it.place.video_count || 1)),
            matchedVideoCount: it.place.matched_video_count ?? undefined,
            isSaved: Boolean(it.video.is_saved || it.place.is_saved),
          }))
          const uniqueMapped = dedupeByPlaceId(mapped)
          setPlaylist(uniqueMapped)
          setCurrentIndex(0)
          setCurrentVideo(uniqueMapped[0])
          setTargetLocation({ lat: uniqueMapped[0].lat, lng: uniqueMapped[0].lng })

          // Nếu tìm ra ĐÚNG 1 quán và quán đó có >= 2 video review -> tự động mở Place Review Mode
          if (uniqueMapped.length === 1 && (uniqueMapped[0].videoCount || 1) >= 2 && uniqueMapped[0].placeId) {
            showToast(
              'success',
              uniqueMapped[0].locationName,
              `Đang mở toàn bộ ${uniqueMapped[0].videoCount} video review của quán này`,
            )
            await openPlaceReviewMode(uniqueMapped[0], keyword)
          } else {
            showToast(
              'success',
              `Tìm thấy ${uniqueMapped.length} địa điểm`,
              `Các quán khớp từ khóa "${keyword}"`,
            )
          }
        } else {
          setPlaylist([])
          setCurrentIndex(0)
          setCurrentVideo(null)
          showToast(
            'info',
            'Không tìm thấy quán phù hợp',
            `Không có quán nào khớp "${keyword}"${filterMode === 'trending' ? '' : ` trong bán kính ${selectedRadius} km`}.`,
          )
        }
      } catch (err) {
        if (reqId !== searchReqIdRef.current) return
        console.warn('Lỗi tìm kiếm từ khóa:', err)
        showToast('error', 'Lỗi tìm kiếm', 'Không thể tìm kiếm quán ăn lúc này.')
      }
    },
    [
      currentHub.lat,
      currentHub.lng,
      selectedRadius,
      filterMode,
      dedupeByPlaceId,
      openPlaceReviewMode,
      showToast,
    ],
  )

  // Khi đang lọc theo từ khóa mà người dùng đổi tab (Nổi bật <-> Quanh đây), bán kính hoặc tâm khu vực -> tìm lại đồng bộ
  const prevSearchFiltersRef = useRef({
    filterMode,
    selectedRadius,
    lat: currentHub.lat,
    lng: currentHub.lng,
  })
  useEffect(() => {
    const prev = prevSearchFiltersRef.current
    const changed =
      prev.filterMode !== filterMode ||
      prev.selectedRadius !== selectedRadius ||
      prev.lat !== currentHub.lat ||
      prev.lng !== currentHub.lng
    prevSearchFiltersRef.current = {
      filterMode,
      selectedRadius,
      lat: currentHub.lat,
      lng: currentHub.lng,
    }
    if (changed && activeSearchQuery.trim()) {
      runKeywordSearch(activeSearchQuery.trim())
    }
  }, [activeSearchQuery, filterMode, selectedRadius, currentHub.lat, currentHub.lng, runKeywordSearch])

  // Xóa / hủy bộ lọc tìm kiếm bằng ảnh hoặc video và khôi phục danh sách quán trước đó
  const handleClearVisualSearch = useCallback(() => {
    visualSearchAbortRef.current?.abort()
    visualSearchAbortRef.current = null
    visualSearchReqIdRef.current += 1
    visualSearchActiveRef.current = false
    setIsVisualSearching(false)
    setVisualSearchState(null)
    placeReviewReqIdRef.current += 1
    setPlaceReviewState(null)
    setFoodtourState(null)
    setReloadTick((t) => t + 1)
  }, [])

  // Tìm kiếm quán ăn trực tiếp bằng Ảnh / Video không gian (AI Module 2 - VPR)
  const handleVisualSearch = useCallback(
    async (files: File[]) => {
      if (!authApi.isAuthenticated()) {
        handleRequireLogin()
        return
      }
      if (!files.length) return

      const isVideoFile = (f: File) =>
        f.type.startsWith('video/') || /\.(mp4|mov|mkv|webm|avi)$/i.test(f.name)
      const isImageFile = (f: File) =>
        f.type.startsWith('image/') || /\.(jpg|jpeg|png|webp|bmp)$/i.test(f.name)

      const hasVideo = files.some(isVideoFile)
      const hasImage = files.some((f) => !isVideoFile(f) && isImageFile(f))
      if (hasVideo && hasImage) {
        showToast('error', 'Không trộn ảnh và video', 'Chỉ chọn 1 video hoặc các ảnh chụp.')
        return
      }
      if (hasVideo && files.length > 1) {
        showToast('error', 'Chỉ chọn 1 video', 'Tải lên tối đa 1 tệp video mỗi lần.')
        return
      }
      const totalBytes = files.reduce((sum, f) => sum + f.size, 0)
      if (totalBytes > 100 * 1024 * 1024) {
        showToast('error', 'Tệp quá lớn', 'Tổng dung lượng tối đa 100 MB.')
        return
      }

      // Hủy phiên tìm bằng ảnh/video cũ nếu đang chạy (tránh race-condition khi upload ảnh B lúc A chưa xong)
      visualSearchAbortRef.current?.abort()
      const controller = new AbortController()
      visualSearchAbortRef.current = controller
      const reqId = ++visualSearchReqIdRef.current
      visualSearchActiveRef.current = true

      // Chỉ dùng 1 loại truy vấn tại 1 thời điểm: xóa từ khóa chữ và chuyển sang Nổi bật
      if (activeSearchQuery) {
        setActiveSearchQuery('')
        setInputValue('')
      }
      if (filterMode !== 'trending') {
        setFilterMode('trending')
      }

      const kind: 'image' | 'video' = hasVideo ? 'video' : 'image'
      setIsVisualSearching(true)
      setVisualSearchState({
        kind,
        files,
        thumbnails: [],
        status: 'loading',
        title: 'Đang tìm quán...',
        subtitle: hasVideo ? 'Đang xử lý video của bạn' : `Đang xử lý ${files.length} ảnh`,
        resultCount: 0,
      })

      // Tạo thumbnail gọn (~220px) + thời lượng video rồi giải phóng ngay file gốc khỏi bộ nhớ preview
      const preview = await buildMediaPreview(files, kind)
      if (reqId !== visualSearchReqIdRef.current) return
      setVisualSearchState((prev) =>
        prev
          ? {
              ...prev,
              thumbnails: preview.thumbnails,
              videoDurationLabel: preview.videoDurationLabel,
            }
          : prev,
      )

      try {
        const res = await placesApi.visualSearch(files, 15, controller.signal)
        if (reqId !== visualSearchReqIdRef.current) return

        const toPlaylistItem = (p: (typeof res.similar_places)[number]): VideoPlaylistItem | null => {
          if (typeof p.latitude !== 'number' || typeof p.longitude !== 'number') return null
          const vid = p.platform_video_id || extractTikTokVideoId(p.video_url || '') || p.place_id || p.group_id
          return {
            id: vid,
            placeId: p.place_id || undefined,
            url: p.video_url || '',
            title: p.name,
            author: '@foodspot',
            locationName: p.name,
            address: p.address || undefined,
            lat: p.latitude,
            lng: p.longitude,
            gmapQuery: `${p.name}, ${p.address || ''}`,
            category: p.category || 'Quán ăn',
            icon: '🍜',
            desc: p.address || 'Địa điểm trên bản đồ',
            thumbnailUrl: p.thumbnail_url || undefined,
            mp4Url: p.mp4_url || undefined,
            videoCount: Math.max(1, Number(p.video_count || 1)),
          }
        }

        if (res.decision === 'MATCHED' && res.matched_place) {
          const matchedItem = toPlaylistItem(res.matched_place)
          if (matchedItem) {
            const extraSimilar = dedupeByPlaceId(
              (res.similar_places || [])
                .map(toPlaylistItem)
                .filter(
                  (item): item is VideoPlaylistItem =>
                    item !== null &&
                    item.placeId !== matchedItem.placeId &&
                    item.id !== matchedItem.id,
                ),
            )
            const combinedList = [matchedItem, ...extraSimilar]
            placeReviewReqIdRef.current += 1
            setPlaceReviewState(null)
            setFoodtourState(null)
            setPlaylist(combinedList)
            setCurrentIndex(0)
            setCurrentVideo(matchedItem)
            setTargetLocation({ lat: matchedItem.lat, lng: matchedItem.lng })
            setVisualSearchState((prev) =>
              prev
                ? {
                    ...prev,
                    status: 'success',
                    title: res.matched_place!.name,
                    subtitle:
                      extraSimilar.length > 0
                        ? `Khớp chính xác • kèm ${extraSimilar.length} quán tương tự`
                        : kind === 'video'
                          ? 'Dựa trên video đã tải lên'
                          : `Dựa trên ${files.length} ảnh đã tải lên`,
                    resultCount: combinedList.length,
                  }
                : prev,
            )
            showToast(
              'success',
              'Đã tìm thấy quán',
              extraSimilar.length > 0
                ? `${res.matched_place.name} (kèm ${extraSimilar.length} quán tương tự)`
                : `${res.matched_place.name}${res.matched_place.address ? ` — ${res.matched_place.address}` : ''}`,
            )
            return
          }
        }

        const similarMapped = (res.similar_places || [])
          .map(toPlaylistItem)
          .filter((item): item is VideoPlaylistItem => item !== null)
        if (similarMapped.length > 0) {
          const uniqueSimilar = dedupeByPlaceId(similarMapped)
          placeReviewReqIdRef.current += 1
          setPlaceReviewState(null)
          setFoodtourState(null)
          setPlaylist(uniqueSimilar)
          setCurrentIndex(0)
          setCurrentVideo(uniqueSimilar[0])
          setTargetLocation({ lat: uniqueSimilar[0].lat, lng: uniqueSimilar[0].lng })
          setVisualSearchState((prev) =>
            prev
              ? {
                  ...prev,
                  status: 'success',
                  title: `${uniqueSimilar.length} quán tương tự`,
                  subtitle:
                    kind === 'video'
                      ? 'Dựa trên video đã tải lên'
                      : `Dựa trên ${files.length} ảnh đã tải lên`,
                  resultCount: uniqueSimilar.length,
                }
              : prev,
          )
          showToast(
            'info',
            'Gợi ý quán tương tự',
            `Tìm thấy ${uniqueSimilar.length} quán có không gian gần giống`,
          )
        } else {
          // Không có kết quả -> xóa ghim cũ để không gây nhầm lẫn, vẫn giữ thumbnail cho người dùng đổi ảnh
          placeReviewReqIdRef.current += 1
          setPlaceReviewState(null)
          setFoodtourState(null)
          setPlaylist([])
          setCurrentIndex(0)
          setCurrentVideo(null)
          setVisualSearchState((prev) =>
            prev
              ? {
                  ...prev,
                  status: 'empty',
                  title: 'Chưa tìm thấy quán tương tự',
                  subtitle: 'Thử dùng ảnh hoặc video rõ nét hơn',
                  resultCount: 0,
                }
              : prev,
          )
        }
      } catch (err: any) {
        if (reqId !== visualSearchReqIdRef.current) return
        if (err?.status === 401) {
          handleClearVisualSearch()
          authApi.logout()
          showToast('error', 'Phiên đăng nhập hết hạn', 'Vui lòng đăng nhập lại.')
          setTimeout(() => navigate('/login'), 800)
          return
        }
        const isTimeout = err?.name === 'AbortError'
        const errMsg = isTimeout
          ? 'Tìm kiếm mất quá nhiều thời gian'
          : err?.message || 'Vui lòng thử lại'
        setVisualSearchState((prev) =>
          prev
            ? {
                ...prev,
                status: 'error',
                title: 'Chưa thể tìm kiếm',
                subtitle: errMsg,
                resultCount: 0,
              }
            : prev,
        )
      } finally {
        if (reqId === visualSearchReqIdRef.current) {
          setIsVisualSearching(false)
        }
      }
    },
    [
      handleRequireLogin,
      dedupeByPlaceId,
      showToast,
      filterMode,
      activeSearchQuery,
      navigate,
      handleClearVisualSearch,
    ],
  )

  const handleRetryVisualSearch = useCallback(() => {
    if (visualSearchState?.files?.length) {
      handleVisualSearch(visualSearchState.files)
    }
  }, [visualSearchState, handleVisualSearch])

  // Xử lý gửi link tìm kiếm / phân tích AI HOẶC tìm quán theo từ khóa
  const handleSearchSubmit = async (url: string) => {
    let trimmed = url.trim()
    if (!trimmed) {
      if (activeSearchQuery) {
        setActiveSearchQuery('')
        showToast('info', 'Đã xóa lọc từ khóa', 'Đang hiển thị lại danh sách quán.')
        return
      }
      setHasError(true)
      showToast('error', 'Chưa nhập nội dung', 'Vui lòng dán link TikTok hoặc gõ tên quán, món ăn.')
      return
    }

    const looksLikeVideoUrl =
      /^https?:\/\//i.test(trimmed) || /(tiktok\.com|youtu\.?be)/i.test(trimmed)

    // 1. Từ khóa thường -> Tìm quán trong DB (không cần đăng nhập)
    if (!looksLikeVideoUrl) {
      if (visualSearchActiveRef.current) {
        visualSearchAbortRef.current?.abort()
        visualSearchReqIdRef.current += 1
        visualSearchActiveRef.current = false
        setVisualSearchState(null)
        setIsVisualSearching(false)
      }
      setHasError(false)
      setActiveSearchQuery(trimmed)
      await runKeywordSearch(trimmed)
      return
    }

    // 2. Link video -> Phân tích AI (yêu cầu đăng nhập)
    if (!token) {
      handleRequireLogin()
      return
    }
    if (!/^https?:\/\//i.test(trimmed) && /(tiktok\.com|youtu\.?be)/i.test(trimmed)) {
      trimmed = `https://${trimmed}`
      setInputValue(trimmed)
    }

    // Chặn người dùng vãng lai - Bắt buộc đăng nhập để sử dụng tài nguyên AI
    if (!authApi.isAuthenticated()) {
      showToast(
        'error',
        'Yêu cầu đăng nhập 🔒',
        'Vui lòng đăng nhập tài khoản để gửi video phân tích AI và ghim quán ăn!',
      )
      setTimeout(() => {
        navigate('/login')
      }, 1200)
      return
    }

    const videoId = extractTikTokVideoId(trimmed) || `vid_${Date.now()}`

    // Kiểm tra xem đã có trong playlist chưa (nếu đã từng xem và chỉ có 1 quán thì nhảy nhanh;
    // với link có thể là Foodtour nhiều quán, cứ gọi submit cached ~15ms để mở đủ toàn bộ ghim trong Foodtour Mode)
    const matchingInPlaylist = playlist.filter(
      (item) =>
        item.id === videoId ||
        item.id.startsWith(`${videoId}__`) ||
        (item.url && item.url === trimmed),
    )
    if (matchingInPlaylist.length >= 2) {
      placeReviewReqIdRef.current += 1
      setPlaceReviewState(null)
      setFoodtourState({
        videoId: matchingInPlaylist[0].videoId || videoId,
        items: matchingInPlaylist,
        currentIndex: 0,
      })
      setTargetLocation({ lat: matchingInPlaylist[0].lat, lng: matchingInPlaylist[0].lng })
      showToast(
        'info',
        `Foodtour ${matchingInPlaylist.length} quán`,
        `Đang hiển thị ${matchingInPlaylist.length} quán thuộc video này`,
      )
      return
    }

    const submitReqId = ++videoSubmitReqIdRef.current
    placeReviewReqIdRef.current += 1
    setPlaceReviewState(null)
    setCurrentVideo(null)
    setVideoAnalysisBanner({ kind: 'loading', text: 'Đang định vị...' })

    try {
      // 1. Gửi video tới Backend API
      const submitRes = await videosApi.submitVideo({ video_url: trimmed })
      if (videoSubmitReqIdRef.current !== submitReqId) return
      const runId = submitRes.analysis_run_id

      // 2. Nếu video đã có kết quả trong hệ thống (cached), dùng ngay không cần polling
      let finalPlace: PlaceResponse | null = null
      let foodtourPlaces: Array<{
        id: string
        name: string
        address?: string | null
        latitude?: number | null
        longitude?: number | null
        category?: string | null
      }> = []
      if (submitRes.cached && submitRes.restaurant?.id) {
        if (Array.isArray(submitRes.restaurants) && submitRes.restaurants.length > 0) {
          foodtourPlaces = submitRes.restaurants
        }
        try {
          finalPlace = await placesApi.getPlaceDetail(submitRes.restaurant.id)
        } catch {
          const r = submitRes.restaurant
          finalPlace = {
            id: r.id,
            name: r.name,
            address: r.address ?? null,
            normalized_address: r.address ?? null,
            latitude: r.latitude ?? null,
            longitude: r.longitude ?? null,
            category: r.category ?? null,
            description: null,
            source: 'cached',
            phone_number: null,
            website_url: null,
            created_at: submitRes.created_at,
            updated_at: submitRes.created_at,
          }
        }
      } else {
        // Polling kết quả phân tích từ Background Queue Worker
        let attempts = 0
        const maxAttempts = 90 // Tối đa ~180s cho GPU Colab (OCR + STT)
        const startedAt = Date.now()
        setVideoAnalysisBanner({ kind: 'loading', text: 'Đang định vị...', elapsedSec: 0 })

        while (attempts < maxAttempts) {
          await new Promise((r) => setTimeout(r, 2000))
          if (videoSubmitReqIdRef.current !== submitReqId) return
          attempts++
          const elapsedSec = Math.max(1, Math.round((Date.now() - startedAt) / 1000))

          let statusRes: Awaited<ReturnType<typeof videosApi.getAnalysisStatus>>
          try {
            statusRes = await videosApi.getAnalysisStatus(runId)
          } catch (pollErr: any) {
            const httpStatus = pollErr?.status
            if (httpStatus === 401 || httpStatus === 403 || httpStatus === 404) {
              throw pollErr
            }
            continue
          }

          if (statusRes.status === 'PENDING' || statusRes.status === 'PROCESSING') {
            setVideoAnalysisBanner({ kind: 'loading', text: 'Đang định vị...', elapsedSec })
          }

          if (statusRes.status === 'COMPLETED') {
            setVideoAnalysisBanner({ kind: 'loading', text: 'Đang định vị...', elapsedSec })
            if (Array.isArray(statusRes.restaurants) && statusRes.restaurants.length > 0) {
              foodtourPlaces = statusRes.restaurants
            }
            if (statusRes.result_place_id) {
              finalPlace = await placesApi.getPlaceDetail(statusRes.result_place_id)
            }
            break
          }
          if (statusRes.status === 'FAILED') {
            throw new Error(
              statusRes.error_message || 'Video chưa có thông tin địa chỉ rõ ràng.',
            )
          }
        }
      }

      if (videoSubmitReqIdRef.current !== submitReqId) return

      if (finalPlace && finalPlace.name) {
        // Lọc toàn bộ quán có tọa độ hợp lệ (hỗ trợ video Foodtour nhiều quán)
        const candidatePlaces =
          foodtourPlaces.length >= 2
            ? foodtourPlaces.filter(
                (p): p is typeof p & { latitude: number; longitude: number } =>
                  Boolean(p.id && p.name) &&
                  typeof p.latitude === 'number' &&
                  typeof p.longitude === 'number',
              )
            : typeof finalPlace.latitude === 'number' && typeof finalPlace.longitude === 'number'
              ? [
                  {
                    id: finalPlace.id,
                    name: finalPlace.name,
                    address: finalPlace.normalized_address || finalPlace.address,
                    latitude: finalPlace.latitude,
                    longitude: finalPlace.longitude,
                    category: finalPlace.category,
                  },
                ]
              : []

        if (candidatePlaces.length === 0) {
          throw new Error(`Đã nhận diện quán "${finalPlace.name}" nhưng chưa xác định được tọa độ chính xác trên bản đồ.`)
        }
        const primaryPlace = candidatePlaces[0]
        const placeName = primaryPlace.name
        const placeAddr = primaryPlace.address || 'Chưa có địa chỉ chi tiết'

        // Gọi nhanh /places/{id}/videos để lấy link .mp4 trực tiếp từ TikWM (tránh bị màn hình "Xem trên TikTok")
        let resolvedMp4 = finalPlace.mp4_url || undefined
        let resolvedThumb = finalPlace.thumbnail_url || undefined
        let resolvedAuthor = finalPlace.author_name ? `@${finalPlace.author_name}` : '@foodspot'
        let resolvedVideoCount = Math.max(1, Number(finalPlace.video_count || 1))
        if (!resolvedMp4) {
          try {
            const placeVideos = await placesApi.getPlaceVideos(primaryPlace.id)
            if (videoSubmitReqIdRef.current !== submitReqId) return
            if (Array.isArray(placeVideos) && placeVideos.length > 0) {
              resolvedVideoCount = Math.max(resolvedVideoCount, placeVideos.length)
              const matched =
                placeVideos.find((v) => v.video?.id === submitRes.video_id || v.video?.video_url === trimmed) ||
                placeVideos[0]
              if (matched?.video?.mp4_url) resolvedMp4 = matched.video.mp4_url
              if (matched?.video?.thumbnail_url) resolvedThumb = matched.video.thumbnail_url
              if (matched?.video?.author_name) {
                resolvedAuthor = matched.video.author_name.startsWith('@')
                  ? matched.video.author_name
                  : `@${matched.video.author_name}`
              }
            }
          } catch {
            // Bỏ qua nếu TikWM tạm lỗi, fallback về iframe
          }
        }

        const effectiveVideoId = finalPlace.platform_video_id || videoId
        const effectiveUrl = finalPlace.video_url || trimmed

        const newItems: VideoPlaylistItem[] = candidatePlaces.map((p, idx) => {
          const addr = p.address || 'Chưa có địa chỉ chi tiết'
          return {
            id: idx === 0 ? effectiveVideoId : `${effectiveVideoId}__${p.id}`,
            placeId: p.id,
            videoId: submitRes.video_id,
            url: effectiveUrl,
            title: `Review ${p.name}`,
            author: resolvedAuthor,
            locationName: p.name,
            address: addr,
            lat: p.latitude,
            lng: p.longitude,
            gmapQuery: `${p.name}, ${addr}`,
            category: p.category || 'Quán ăn',
            icon: '🍜',
            desc: addr,
            thumbnailUrl: resolvedThumb,
            mp4Url: resolvedMp4,
            videoCount: idx === 0 ? resolvedVideoCount : 1,
          }
        })

        const newPlaceIds = new Set(newItems.map((it) => it.placeId).filter(Boolean))

        const isMultiPlace = newItems.length >= 2
        const repItem: VideoPlaylistItem = isMultiPlace
          ? { ...newItems[0], videoPlaceCount: newItems.length }
          : newItems[0]
        const exploreItems = [repItem]

        placeReviewReqIdRef.current += 1
        setPlaceReviewState(null)
        if (isMultiPlace) {
          setFoodtourState({
            videoId: submitRes.video_id,
            items: newItems,
            currentIndex: 0,
          })
        } else {
          setFoodtourState(null)
        }
        if (filterMode !== 'trending' || activeSearchQuery) {
          // Chuyển về Nổi bật và chỉ chèn 1 mục đại diện vào playlist chung (các ghim còn lại nằm gọn trong foodtourState)
          pendingFoodtourItemsRef.current = exploreItems
          setActiveSearchQuery('')
          setFilterMode('trending')
          setCurrentIndex(0)
          setCurrentVideo(repItem)
          setTargetLocation({ lat: repItem.lat, lng: repItem.lng })
        } else {
          setPlaylist((prev) => [
            ...exploreItems,
            ...prev.filter((p) =>
              p.placeId
                ? !newPlaceIds.has(p.placeId)
                : p.videoId !== submitRes.video_id && p.url !== effectiveUrl,
            ),
          ])
          setCurrentIndex(0)
          setCurrentVideo(repItem)
          setTargetLocation({ lat: repItem.lat, lng: repItem.lng })
          if (isMultiPlace && !submitRes.cached) {
            setHotTotalCount((c) => (c !== null ? c + 1 : null))
          }
        }
        setHasError(false)
        setVideoAnalysisBanner(null)
        showToast(
          'success',
          newItems.length >= 2
            ? `Tìm thấy ${newItems.length} quán trong video!`
            : 'Đã tìm thấy quán',
          newItems.length >= 2
            ? `${placeName} và ${newItems.length - 1} quán khác đã được ghim lên bản đồ`
            : `${placeName} — ${placeAddr}`,
        )
        return
      }

      // Fallback nếu chưa xác định được địa chỉ cụ thể -> giữ thanh thông báo cố định để người dùng không bỏ lỡ
      setVideoAnalysisBanner({
        kind: 'not_found',
        text: 'Không thể định vị, vui lòng thử lại',
      })
      return
    } catch (err: any) {
      if (videoSubmitReqIdRef.current !== submitReqId) return
      const msg = (err as Error)?.message || ''
      if (/401|xác thực|unauthorized/i.test(msg)) {
        setVideoAnalysisBanner(null)
        logout()
        showToast(
          'info',
          'Phiên đăng nhập đã hết hạn',
          'Vui lòng đăng nhập lại để tiếp tục phân tích video.',
        )
        setTimeout(() => navigate('/login'), 800)
        return
      }
      setVideoAnalysisBanner({
        kind: 'error',
        text: 'Không thể định vị, vui lòng thử lại',
      })
    }
  }

  // Đổi style bản đồ (Sáng / Tối) - Chuyển đổi trực tiếp, không hiện toast thừa
  const handleToggleTileStyle = () => {
    const nextStyle = tileStyle === 'dark' ? 'standard' : 'dark'
    setTileStyle(nextStyle)
  }

  // Chuyển Engine phát video
  const handleToggleEngine = () => {
    if (engine === 'mp4') {
      setEngine('v1')
      showToast('info', 'Trình phát TikTok', 'Chế độ Player v1 (Iframe chính thức)')
    } else if (engine === 'v1') {
      setEngine('v2')
      showToast('info', 'Trình phát TikTok', 'Chế độ Embed v2 (Iframe nhúng)')
    } else {
      setEngine('mp4')
      showToast('success', 'Trình phát TikTok', 'Chế độ .MP4 phần cứng 60 FPS (Đồng bộ màu trực tiếp)')
    }
  }

  // Lấy GPS hiện tại làm điểm xuất phát cho chế độ Chỉ đường (kèm Reverse Geocode tên đường thật)
  const handleUseMyLocationForRoute = useCallback(() => {
    if (!navigator.geolocation) {
      showToast('error', 'Không hỗ trợ GPS', 'Trình duyệt không hỗ trợ định vị GPS.')
      return
    }
    setIsLocatingOrigin(true)
    setIsPickingOriginOnMap(false)
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        setIsLocatingOrigin(false)
        const lat = pos.coords.latitude
        const lng = pos.coords.longitude
        setCustomOrigin({
          lat,
          lng,
          name: 'Vị trí của tôi',
        })
        resolveOriginAddressName(lat, lng, 'Vị trí của tôi')
        showToast('success', 'Đã lấy vị trí GPS', 'Đang tính lại tuyến đường từ vị trí của bạn.')
      },
      () => {
        setIsLocatingOrigin(false)
        showToast('info', 'Không thể lấy GPS', 'Bạn có thể nhập địa chỉ hoặc chọn trực tiếp trên bản đồ.')
      },
      { timeout: 8000 },
    )
  }, [showToast, resolveOriginAddressName])

  // Người dùng kéo ghim tâm hồng hoặc click lên bản đồ để dời tâm quét bán kính
  const handleMoveScanCenter = useCallback(
    (lat: number, lng: number) => {
      placeReviewReqIdRef.current += 1
      setPlaceReviewState(null)
      setCurrentHub({
        id: 'custom-pin',
        name: 'Điểm đã chọn',
        lat,
        lng,
        city: 'Tùy chọn',
        icon: '📌',
      })
      showToast(
        'info',
        'Đã đổi tâm quét',
        `Đang quét quán trong bán kính ${selectedRadius} km quanh điểm bạn chọn.`,
      )
    },
    [selectedRadius, showToast],
  )

  // Bắt phím tắt toàn cục: ArrowUp/PageUp, ArrowDown/PageDown, Escape
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (document.activeElement?.tagName === 'INPUT') {
        if (e.key === 'Escape') {
          ;(document.activeElement as HTMLElement).blur()
        }
        return
      }

      if (e.key === 'ArrowUp' || e.key === 'PageUp') {
        e.preventDefault()
        stepVideo(-1)
      } else if (e.key === 'ArrowDown' || e.key === 'PageDown') {
        e.preventDefault()
        stepVideo(1)
      } else if (e.key === 'Escape') {
        if (drawerMode) {
          setDrawerMode(null)
        } else if (placeReviewState) {
          exitPlaceReviewMode()
        } else if (foodtourState) {
          exitFoodtourMode()
        }
      }
    }

    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [stepVideo, drawerMode, placeReviewState, foodtourState, exitPlaceReviewMode, exitFoodtourMode])

  return (
    <div className="liquid-experience-root">
      {/* Background Interactive Map */}
      <LiquidMap
        center={[currentHub.lat, currentHub.lng]}
        tileStyle={tileStyle}
        targetLocation={displayedVideo ? targetLocation : null}
        locationName={displayedVideo?.locationName}
        selectedItem={displayedVideo}
        playlist={isFoodtourMode ? foodtourState.items : activePlaylist}
        onSelectPlaylistItem={handleSelectMapPin}
        onOpenPlaceReviews={(item) => openPlaceReviewMode(item)}
        isPlaceReviewMode={isPlaceReviewMode}
        placeReviewIndex={placeReviewState?.currentIndex ?? 0}
        placeReviewTotal={placeReviewState?.videos.length ?? 0}
        isAuthenticated={isAuthenticated}
        isCurrentSaved={isCurrentPlaceSaved}
        onToggleSaveCurrent={handleToggleSavePlace}
        radiusCircle={radiusCircle}
        fromCloudTransition={Boolean(
          (location.state as { fromCloudTransition?: boolean } | null)?.fromCloudTransition,
        )}
        transitionTimestamp={
          (location.state as { transitionTimestamp?: number } | null)?.transitionTimestamp
        }
        routeData={isRoutingActive ? routeData : null}
        routeOrigin={isRoutingActive ? routeOrigin : null}
        isPickingOrigin={isRoutingActive && isPickingOriginOnMap}
        onSelectOrigin={handleSelectOrigin}
        onMoveScanCenter={filterMode === 'nearby' ? handleMoveScanCenter : undefined}
      />

      {/* Thẻ Lộ trình & Đo thời gian OSRM (Hiển thị khi bật chỉ đường) */}
      {isRoutingActive && displayedVideo && (
        <LiquidRouteCard
          routeData={routeData}
          isLoading={isRouteLoading}
          error={routeError}
          origin={routeOrigin}
          destination={{
            lat: displayedVideo.lat,
            lng: displayedVideo.lng,
            name: displayedVideo.locationName || displayedVideo.title,
          }}
          searchBias={{ lat: currentHub.lat, lng: currentHub.lng }}
          vehicle={routeVehicle}
          onChangeVehicle={(v) => setRouteVehicle(v)}
          landmarks={currentLandmarks}
          onSelectLandmark={handleSelectLandmark}
          onSelectOrigin={handleSelectOrigin}
          onUseMyLocation={handleUseMyLocationForRoute}
          isLocatingOrigin={isLocatingOrigin}
          isPickingOnMap={isPickingOriginOnMap}
          onTogglePickOnMap={() => setIsPickingOriginOnMap((p) => !p)}
          onResetHubOrigin={handleResetHubOrigin}
          onClose={handleCloseRouting}
          isAuthenticated={isAuthenticated}
        />
      )}

      {/* Cụm công cụ Sáng/Tối & Đo FPS đưa xuống dưới (dịch sang trái không bị điện thoại che) */}
      <BottomUtilityBar
        tileStyle={tileStyle}
        onToggleTileStyle={handleToggleTileStyle}
      />

      {/* Left Dock (Chỉ hiện khi đã đăng nhập) */}
      {token && (
        <LeftFloatingDock
          onOpenDrawer={(mode) => setDrawerMode(mode)}
        />
      )}

      {/* Slide-in Drawer */}
      {token && (
        <LiquidDrawer
          mode={drawerMode}
          playlist={activePlaylist}
          savedSpots={savedSpots}
          savedPlaces={savedPlaces}
          onClose={() => setDrawerMode(null)}
          onSelectSavedSpot={handleSelectSavedSpot}
          onSelectSavedPlace={handleSelectSavedPlace}
          onUnsaveSpot={handleUnsaveSpot}
          onUnsavePlace={handleUnsavePlace}
          onSelectHistoryPlace={(hist) => {
            placeReviewReqIdRef.current += 1
            setPlaceReviewState(null)
            const vid = extractTikTokVideoId(hist.url) || hist.placeId
            const validRests = (hist.restaurants || []).filter(
              (r): r is typeof r & { latitude: number; longitude: number } =>
                Boolean(r.id && r.name) &&
                typeof r.latitude === 'number' &&
                typeof r.longitude === 'number',
            )

            if (validRests.length >= 2) {
              const foodtourItems: VideoPlaylistItem[] = validRests.map((r, idx) => {
                const addr = r.address || 'Chưa có địa chỉ chi tiết'
                return {
                  id: idx === 0 ? vid : `${vid}__${r.id}`,
                  placeId: r.id,
                  videoId: hist.videoId ?? undefined,
                  url: hist.url,
                  title: `Review ${r.name}`,
                  author: '@foodspot',
                  locationName: r.name,
                  address: addr,
                  lat: r.latitude,
                  lng: r.longitude,
                  category: r.category || 'Quán ăn',
                  icon: '🍜',
                  desc: addr,
                  gmapQuery: `${r.name}, ${addr}`,
                }
              })
              const ftIds = new Set(foodtourItems.map((it) => it.placeId).filter(Boolean))
              const repHistoryItem: VideoPlaylistItem = {
                ...foodtourItems[0],
                videoPlaceCount: foodtourItems.length,
              }
              setFoodtourState({
                videoId: hist.videoId || vid,
                items: foodtourItems,
                currentIndex: 0,
              })
              if (filterMode === 'trending' && !activeSearchQuery) {
                setPlaylist((prev) => [
                  repHistoryItem,
                  ...prev.filter((p) =>
                    p.placeId
                      ? !ftIds.has(p.placeId)
                      : p.videoId !== hist.videoId && p.url !== hist.url,
                  ),
                ])
                setCurrentIndex(0)
                setCurrentVideo(repHistoryItem)
                setTargetLocation({ lat: repHistoryItem.lat, lng: repHistoryItem.lng })
              } else {
                pendingFoodtourItemsRef.current = [repHistoryItem]
                setActiveSearchQuery('')
                setFilterMode('trending')
                setCurrentIndex(0)
                setCurrentVideo(repHistoryItem)
                setTargetLocation({ lat: repHistoryItem.lat, lng: repHistoryItem.lng })
              }
              showToast('info', `Foodtour ${foodtourItems.length} quán`, `Đang hiển thị ${foodtourItems.length} quán thuộc video này`)
              return
            }

            setFoodtourState(null)
            const item: VideoPlaylistItem = {
              id: vid,
              placeId: hist.placeId,
              videoId: hist.videoId ?? undefined,
              url: hist.url,
              title: hist.name,
              author: '@foodspot',
              locationName: hist.name,
              address: hist.address,
              lat: hist.lat,
              lng: hist.lng,
              category: 'Quán ăn',
              icon: '🍜',
              desc: hist.address || 'Địa điểm từ lịch sử tìm kiếm',
              gmapQuery: `${hist.name}, ${hist.address}`,
            }
            if (filterMode === 'trending' && !activeSearchQuery) {
              setPlaylist((prev) => [item, ...prev.filter((p) => p.id !== item.id && p.placeId !== item.placeId)])
              setCurrentIndex(0)
              setCurrentVideo(item)
              setTargetLocation({ lat: hist.lat, lng: hist.lng })
            } else {
              pendingTargetItemRef.current = item
              setActiveSearchQuery('')
              setFilterMode('trending')
              setTargetLocation({ lat: hist.lat, lng: hist.lng })
            }
            showToast('info', 'Bay tới quán', hist.name)
          }}
        />
      )}

      {/* Thanh tiến trình & thông báo kết quả phân tích AI (Portal thẳng lên body để luôn căn giữa 100%) */}
      {videoAnalysisBanner &&
        createPortal(
          <div
            style={{
              position: 'fixed',
              top: 86,
              left: 0,
              right: 0,
              width: '100vw',
              zIndex: 9999,
              display: 'flex',
              justifyContent: 'center',
              pointerEvents: 'none',
              padding: '0 16px',
              boxSizing: 'border-box',
            }}
          >
            <div
              style={{
                pointerEvents: 'auto',
                display: 'inline-flex',
                alignItems: 'center',
                gap: 10,
                padding: '9px 14px 9px 16px',
                borderRadius: 999,
                background: 'rgba(255, 255, 255, 0.95)',
                color: '#1f2d22',
                fontSize: 13.5,
                fontWeight: 500,
                border:
                  videoAnalysisBanner.kind === 'loading'
                    ? '1px solid rgba(45, 74, 52, 0.16)'
                    : videoAnalysisBanner.kind === 'not_found'
                      ? '1px solid rgba(217, 119, 6, 0.28)'
                      : '1px solid rgba(220, 38, 38, 0.25)',
                boxShadow: '0 10px 28px rgba(18, 36, 22, 0.16)',
                backdropFilter: 'blur(14px)',
                WebkitBackdropFilter: 'blur(14px)',
                maxWidth: 'min(520px, 100%)',
              }}
            >
              {videoAnalysisBanner.kind === 'loading' ? (
                <span
                  style={{
                    width: 15,
                    height: 15,
                    borderRadius: '50%',
                    border: '2px solid rgba(45, 74, 52, 0.18)',
                    borderTopColor: '#2d4a34',
                    flexShrink: 0,
                    display: 'inline-block',
                    animation: 'spin 0.8s linear infinite',
                  }}
                />
              ) : (
                <span
                  style={{
                    width: 9,
                    height: 9,
                    borderRadius: '50%',
                    flexShrink: 0,
                    background: videoAnalysisBanner.kind === 'not_found' ? '#d97706' : '#dc2626',
                  }}
                />
              )}

              <span style={{ whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                {videoAnalysisBanner.text}
              </span>

              {videoAnalysisBanner.kind === 'loading' && typeof videoAnalysisBanner.elapsedSec === 'number' && (
                <span
                  style={{
                    padding: '2px 8px',
                    borderRadius: 999,
                    background: 'rgba(45, 74, 52, 0.09)',
                    color: '#2d4a34',
                    fontSize: 12,
                    fontWeight: 600,
                    fontVariantNumeric: 'tabular-nums',
                    flexShrink: 0,
                  }}
                >
                  {videoAnalysisBanner.elapsedSec}s
                </span>
              )}

              {videoAnalysisBanner.kind !== 'loading' && (
                <button
                  type="button"
                  aria-label="Đóng thông báo"
                  onClick={() => setVideoAnalysisBanner(null)}
                  style={{
                    border: 'none',
                    background: 'transparent',
                    color: '#64748b',
                    fontSize: 17,
                    lineHeight: 1,
                    padding: '2px 4px',
                    cursor: 'pointer',
                    flexShrink: 0,
                  }}
                >
                  ×
                </button>
              )}
            </div>
          </div>,
          document.body,
        )}

      {/* Controls Area (Bottom-Left) — Tạm ẩn khi đang mở Panel Chỉ đường để không bị đè lên nhau */}
      {!isRoutingActive && (
        <ControlsArea
          inputValue={inputValue}
          onInputChange={(val) => {
            setInputValue(val)
            if (hasError) setHasError(false)
          }}
          onSubmit={handleSearchSubmit}
          hasError={hasError}
          filterMode={filterMode}
          onFilterModeChange={handleFilterModeChange}
          selectedRadius={selectedRadius}
          onRadiusChange={handleRadiusChange}
          currentHub={currentHub}
          onSelectHub={handleSelectHub}
          onUseCurrentLocation={handleUseCurrentLocation}
          isLocating={isLocating}
          matchedCount={
            isFoodtourMode
              ? foodtourState.items.length
              : filterMode === 'trending' && !activeSearchQuery && !visualSearchState && hotTotalCount !== null
                ? Math.max(hotTotalCount, activePlaylist.length)
                : activePlaylist.length
          }
          unitLabel={
            !isFoodtourMode && filterMode === 'trending' && !activeSearchQuery && !visualSearchState
              ? 'video'
              : 'quán'
          }
          isAuthenticated={Boolean(token)}
          onRequireLogin={handleRequireLogin}
          activeSearchQuery={activeSearchQuery}
          onClearSearch={() => {
            searchReqIdRef.current += 1
            videoSubmitReqIdRef.current += 1
            placeReviewReqIdRef.current += 1
            setPlaceReviewState(null)
            setVideoAnalysisBanner(null)
            setActiveSearchQuery('')
            setInputValue('')
          }}
          onVisualSearch={handleVisualSearch}
          isVisualSearching={isVisualSearching}
          visualSearchState={visualSearchState}
          onCancelVisualSearch={handleClearVisualSearch}
          onRetryVisualSearch={handleRetryVisualSearch}
          onClearVisualSearch={handleClearVisualSearch}
        />
      )}

      {/* Video Display Area (Right Side 9:16 Frame) */}
      <LiquidVideoPlayer
        currentVideo={displayedVideo}
        isActive={isActive}
        engine={engine}
        onToggleEngine={handleToggleEngine}
        onRefresh={() => {
          if (displayedVideo) {
            showToast('info', 'Tải lại', `Đang tải lại video: ${displayedVideo.title}`)
          }
        }}
        onPrevVideo={() => stepVideo(-1)}
        onNextVideo={() => stepVideo(1)}
        playlist={displayedPlaylist}
        currentIndex={displayedIndex}
        displayTotalCount={
          !isPlaceReviewMode &&
          !isFoodtourMode &&
          filterMode === 'trending' &&
          !activeSearchQuery &&
          !visualSearchState &&
          hotTotalCount !== null
            ? hotTotalCount
            : undefined
        }
        exploreCounterLabel={
          !isPlaceReviewMode &&
          !isFoodtourMode &&
          filterMode === 'trending' &&
          !activeSearchQuery &&
          !visualSearchState
            ? 'Video'
            : 'Quán'
        }
        viewMode={isPlaceReviewMode ? 'place-review' : isFoodtourMode ? 'foodtour' : 'explore'}
        placeReviewName={
          isPlaceReviewMode
            ? placeReviewState?.placeName
            : isFoodtourMode
              ? `Foodtour • ${displayedVideo?.locationName || ''}`
              : undefined
        }
        placeReviewLoading={isPlaceReviewMode ? placeReviewState?.isLoading : false}
        onExitPlaceReview={isPlaceReviewMode ? exitPlaceReviewMode : exitFoodtourMode}
        onOpenPlaceReviews={
          !isPlaceReviewMode && !isFoodtourMode && displayedVideo && (displayedVideo.videoCount || 1) >= 2
            ? () => openPlaceReviewMode(displayedVideo)
            : undefined
        }
        onOpenFoodtour={
          !isPlaceReviewMode &&
          !isFoodtourMode &&
          displayedVideo &&
          (displayedVideo.videoPlaceCount || 1) >= 2 &&
          displayedVideo.url
            ? () => {
                // Mở ngay chế độ Foodtour từ các ghim đã có sẵn trong playlist (0ms) hoặc gọi submit cached
                const rawVid = displayedVideo.id.split('__')[0]
                const siblings = activePlaylist.filter(
                  (it) =>
                    it.url === displayedVideo.url ||
                    it.id === rawVid ||
                    it.id.startsWith(`${rawVid}__`),
                )
                if (siblings.length >= (displayedVideo.videoPlaceCount || 2)) {
                  setFoodtourState({
                    videoId: displayedVideo.videoId || rawVid,
                    items: siblings,
                    currentIndex: Math.max(
                      0,
                      siblings.findIndex((s) => s.placeId === displayedVideo.placeId),
                    ),
                  })
                  setTargetLocation({ lat: displayedVideo.lat, lng: displayedVideo.lng })
                } else {
                  handleSearchSubmit(displayedVideo.url)
                }
              }
            : undefined
        }
        isRoutingActive={isRoutingActive}
        onToggleRouting={handleToggleRouting}
        isSaved={isCurrentVideoSaved}
        onToggleSave={handleToggleSaveVideo}
        isAuthenticated={isAuthenticated}
        isDrawerOpen={drawerMode !== null}
      />

      {/* Toast Notification */}
      <LiquidToast toast={toast} />
    </div>
  )
}


