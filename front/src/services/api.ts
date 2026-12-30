/**
 * Food Spot Frontend API Client
 *
 * Kết nối trực tiếp tới FastAPI Backend (Base URL: VITE_API_BASE_URL || 'http://localhost:8000')
 * Hỗ trợ tự động đính kèm JWT Bearer Token, chuẩn hóa tham số URL và xử lý lỗi đồng nhất.
 */

import type {
  AnalysisStatusResponse,
  CurrentUserResponse,
  GetPlacesParams,
  HealthResponse,
  LoginRequest,
  LoginResponse,
  PlaceResponse,
  RegisterRequest,
  RegisterResponse,
  SavedPlaceResponse,
  SavedVideoResponse,
  VideoResponse,
  VideoSubmitRequest,
  VideoSubmitResponse,
  VisualSearchResponse,
} from '../types/api'

// Re-export toàn bộ kiểu dữ liệu để dễ dàng import từ '@services/api'
export type * from '../types/api'

export const TOKEN_STORAGE_KEY = 'foodspot_token'
export const USER_STORAGE_KEY = 'foodspot_user'
export const AUTH_CHANGE_EVENT = 'foodspot_auth_changed'

export class ApiError extends Error {
  status: number
  detail: string | unknown

  constructor(status: number, message: string, detail?: unknown) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.detail = detail
  }
}

/** Lấy Base URL: nếu truy cập qua domain công khai (vd Cloudflare Tunnel), dùng relative path qua Nginx /api/ */
export function getApiBaseUrl(): string {
  if (typeof window !== 'undefined') {
    const host = window.location.hostname
    if (host && host !== 'localhost' && host !== '127.0.0.1') {
      return ''
    }
  }
  const envUrl = import.meta.env.VITE_API_BASE_URL
  if (typeof envUrl === 'string' && envUrl.trim().length > 0) {
    return envUrl.replace(/\/+$/, '')
  }
  return ''
}

/** Lấy Auth Token từ LocalStorage */
export function getAuthToken(): string | null {
  try {
    return localStorage.getItem(TOKEN_STORAGE_KEY)
  } catch {
    return null
  }
}

/** Lấy Thông tin Người dùng đã lưu từ LocalStorage */
export function getStoredUser(): CurrentUserResponse | null {
  try {
    const raw = localStorage.getItem(USER_STORAGE_KEY)
    return raw ? JSON.parse(raw) : null
  } catch {
    return null
  }
}

/** Cập nhật hoặc xóa Thông tin Người dùng trong LocalStorage */
export function setStoredUser(user: CurrentUserResponse | null): void {
  try {
    if (user) {
      localStorage.setItem(USER_STORAGE_KEY, JSON.stringify(user))
    } else {
      localStorage.removeItem(USER_STORAGE_KEY)
    }
    if (typeof window !== 'undefined') {
      window.dispatchEvent(new CustomEvent(AUTH_CHANGE_EVENT, { detail: user }))
    }
  } catch {
    // ignore
  }
}

/** Cập nhật hoặc xóa Auth Token trong LocalStorage */
export function setAuthToken(token: string | null): void {
  try {
    if (token) {
      localStorage.setItem(TOKEN_STORAGE_KEY, token)
    } else {
      localStorage.removeItem(TOKEN_STORAGE_KEY)
      localStorage.removeItem(USER_STORAGE_KEY)
    }
    if (typeof window !== 'undefined') {
      window.dispatchEvent(new CustomEvent(AUTH_CHANGE_EVENT, { detail: null }))
    }
  } catch {
    // Không chặn luồng nếu môi trường không cho phép truy cập LocalStorage
  }
}

/** Request helper xử lý Header, Token, Body JSON và Parse lỗi trả về */
async function request<T>(
  endpoint: string,
  options: RequestInit = {},
  queryParams?: Record<string, string | number | boolean | null | undefined>,
): Promise<T> {
  const baseUrl = getApiBaseUrl()
  let url = `${baseUrl}${endpoint.startsWith('/') ? endpoint : `/${endpoint}`}`

  if (queryParams) {
    const searchParams = new URLSearchParams()
    for (const [key, val] of Object.entries(queryParams)) {
      if (val !== undefined && val !== null && val !== '') {
        searchParams.append(key, String(val))
      }
    }
    const queryString = searchParams.toString()
    if (queryString) {
      url += (url.includes('?') ? '&' : '?') + queryString
    }
  }

  const token = getAuthToken()
  const headers = new Headers(options.headers || {})

  if (!headers.has('Content-Type') && !(options.body instanceof FormData)) {
    headers.set('Content-Type', 'application/json')
  }

  if (token && !headers.has('Authorization')) {
    headers.set('Authorization', `Bearer ${token}`)
  }

  let timeoutId: ReturnType<typeof setTimeout> | undefined
  let fetchSignal = options.signal
  if (!fetchSignal) {
    const controller = new AbortController()
    timeoutId = setTimeout(() => controller.abort(), 30000)
    fetchSignal = controller.signal
  }

  let response: Response
  try {
    response = await fetch(url, {
      ...options,
      headers,
      signal: fetchSignal,
    })
  } finally {
    if (timeoutId !== undefined) clearTimeout(timeoutId)
  }

  // Nếu trả về 204 No Content (ví dụ các hàm DELETE/Unsave)
  if (response.status === 204) {
    return undefined as unknown as T
  }

  let responseData: unknown
  const contentType = response.headers.get('content-type')
  if (contentType && contentType.includes('application/json')) {
    try {
      responseData = await response.json()
    } catch {
      responseData = null
    }
  } else {
    responseData = await response.text()
  }

  if (!response.ok) {
    let errorMessage = `Yêu cầu thất bại (${response.status})`
    if (
      responseData &&
      typeof responseData === 'object' &&
      'detail' in responseData
    ) {
      const detail = (responseData as { detail: unknown }).detail
      errorMessage = typeof detail === 'string' ? detail : JSON.stringify(detail)
    } else if (typeof responseData === 'string' && responseData.length > 0) {
      errorMessage = responseData
    }

    throw new ApiError(response.status, errorMessage, responseData)
  }

  return responseData as T
}

// ============================================================================
// 1. AUTH API (/api/v1/auth)
// ============================================================================
export const authApi = {
  /** Đăng ký tài khoản người dùng mới */
  async register(data: RegisterRequest): Promise<RegisterResponse> {
    return request<RegisterResponse>('/api/v1/auth/register', {
      method: 'POST',
      body: JSON.stringify(data),
    })
  },

  /** Đăng nhập lấy Bearer Access Token, tự lưu vào LocalStorage và nạp User Profile thật */
  async login(
    data: LoginRequest,
    autoStoreToken = true,
  ): Promise<LoginResponse> {
    const res = await request<LoginResponse>('/api/v1/auth/login', {
      method: 'POST',
      body: JSON.stringify(data),
    })

    if (autoStoreToken && res.access_token) {
      setAuthToken(res.access_token)
      try {
        const user = await this.getMe()
        setStoredUser(user)
      } catch {
        // Nếu getMe tạm thời lỗi, vẫn giữ token để người dùng tiếp tục thao tác
      }
    }

    return res
  },

  /** Lấy thông tin tài khoản hiện tại thông qua Access Token */
  async getMe(): Promise<CurrentUserResponse> {
    const user = await request<CurrentUserResponse>('/api/v1/auth/me', {
      method: 'GET',
    })
    setStoredUser(user)
    return user
  },

  /** Đăng xuất: xóa token và phiên đăng nhập khỏi LocalStorage */
  logout(): void {
    setAuthToken(null)
    setStoredUser(null)
  },

  /** Kiểm tra trạng thái đã đăng nhập hay chưa */
  isAuthenticated(): boolean {
    return Boolean(getAuthToken())
  },

  /** Lấy profile người dùng hiện tại từ bộ nhớ local */
  getCurrentUser(): CurrentUserResponse | null {
    return getStoredUser()
  },
}

// ============================================================================
// 2. PLACES API (/api/v1/places)
// ============================================================================
export const placesApi = {
  /** Lấy danh sách địa điểm theo từ khóa tìm kiếm hoặc thể loại */
  async getPlaces(params?: GetPlacesParams): Promise<PlaceResponse[]> {
    return request<PlaceResponse[]>(
      '/api/v1/places',
      { method: 'GET' },
      params as Record<string, string | number | boolean | null | undefined>,
    )
  },

  /** Lấy danh sách video review quanh tọa độ (phân trang theo địa điểm, mỗi quán 1 video đại diện) */
  async getNearbyVideos(params: {
    lat: number
    lon: number
    radius_m?: number
    q?: string
    ignore_radius?: boolean
    limit?: number
    offset?: number
  }): Promise<
    Array<{
      video: {
        id: string
        platform: string
        platform_video_id?: string | null
        video_url: string
        title?: string | null
        caption?: string | null
        thumbnail_url?: string | null
        mp4_url?: string | null
        author_name?: string | null
        is_saved?: boolean
      }
      place: {
        id: string
        name: string
        address?: string | null
        latitude?: number | null
        longitude?: number | null
        category?: string | null
        video_count?: number
        matched_video_count?: number | null
        is_saved?: boolean
      }
      distance_m?: number | null
    }>
  > {
    return request(
      '/api/v1/places/nearby-videos',
      { method: 'GET' },
      params as Record<string, string | number | boolean | null | undefined>,
    )
  },

  /** Lấy toàn bộ video review của một địa điểm cụ thể (Place Review Mode) */
  async getPlaceVideos(
    placeId: string,
    params?: { q?: string; limit?: number; offset?: number },
  ): Promise<
    Array<{
      video: {
        id: string
        platform: string
        platform_video_id?: string | null
        video_url: string
        title?: string | null
        caption?: string | null
        thumbnail_url?: string | null
        mp4_url?: string | null
        author_name?: string | null
        is_saved?: boolean
      }
      confidence_status: string
      matched_at: string
    }>
  > {
    return request(
      `/api/v1/places/${placeId}/videos`,
      { method: 'GET' },
      params as Record<string, string | number | boolean | null | undefined>,
    )
  },

  /** Lấy danh sách Địa điểm Hot xếp theo số video review và lượt lưu (hỗ trợ phân trang offset) */
  async getHotPlaces(limit = 20, offset = 0): Promise<
    Array<{
      id: string
      name: string
      address?: string | null
      latitude?: number | null
      longitude?: number | null
      category?: string | null
      description?: string | null
      video_count: number
      video_place_count?: number
      save_count: number
      hot_score: number
      platform_video_id?: string | null
      video_url?: string | null
      author_name?: string | null
      video_caption?: string | null
      thumbnail_url?: string | null
      mp4_url?: string | null
    }>
  > {
    return request('/api/v1/places/hot', { method: 'GET' }, { limit, offset })
  },

  /** Lấy danh sách Địa điểm Hot kèm tổng số mục thực tế trong DB (qua header X-Total-Count) */
  async getHotPlacesWithTotal(limit = 20, offset = 0, dedupeVideo = false): Promise<{
    items: Array<{
      id: string
      name: string
      address?: string | null
      latitude?: number | null
      longitude?: number | null
      category?: string | null
      description?: string | null
      video_count: number
      video_place_count?: number
      save_count: number
      hot_score: number
      platform_video_id?: string | null
      video_url?: string | null
      author_name?: string | null
      video_caption?: string | null
      thumbnail_url?: string | null
      mp4_url?: string | null
    }>
    total: number
  }> {
    const baseUrl = getApiBaseUrl()
    const qs = `limit=${encodeURIComponent(String(limit))}&offset=${encodeURIComponent(String(offset))}${dedupeVideo ? '&dedupe_video=true' : ''}`
    const url = `${baseUrl}/api/v1/places/hot?${qs}`
    const controller = new AbortController()
    const timeoutId = setTimeout(() => controller.abort(), 30000)
    try {
      const res = await fetch(url, { method: 'GET', signal: controller.signal })
      if (!res.ok) {
        throw new ApiError(res.status, `Yêu cầu thất bại (${res.status})`)
      }
      const items = await res.json()
      const rawTotal = res.headers.get('X-Total-Count')
      const parsedTotal = rawTotal ? Number.parseInt(rawTotal, 10) : NaN
      return {
        items: Array.isArray(items) ? items : [],
        total: Number.isFinite(parsedTotal) ? parsedTotal : Array.isArray(items) ? items.length : 0,
      }
    } finally {
      clearTimeout(timeoutId)
    }
  },

  /** Lấy danh sách địa điểm người dùng đã lưu */
  async getSavedPlaces(): Promise<SavedPlaceResponse[]> {
    return request<SavedPlaceResponse[]>('/api/v1/saved/places', {
      method: 'GET',
    })
  },

  /** Xem chi tiết một địa điểm theo ID */
  async getPlaceDetail(placeId: string): Promise<PlaceResponse> {
    return request<PlaceResponse>(`/api/v1/places/${placeId}`, {
      method: 'GET',
    })
  },

  /** Lưu một địa điểm vào danh sách yêu thích */
  async savePlace(placeId: string): Promise<{ status: string; saved_id: string }> {
    return request<{ status: string; saved_id: string }>(`/api/v1/saved/places/${placeId}`, {
      method: 'POST',
    })
  },

  /** Bỏ lưu địa điểm khỏi danh sách yêu thích */
  async unsavePlace(placeId: string): Promise<void> {
    return request<void>(`/api/v1/saved/places/${placeId}`, {
      method: 'DELETE',
    })
  },

  /** Forward Geocoding: Tìm danh sách gợi ý địa chỉ xuất phát (hỗ trợ AbortSignal chống race-condition) */
  async searchAddress(
    params: { q: string; lat?: number; lon?: number; limit?: number },
    signal?: AbortSignal,
  ): Promise<
    Array<{
      label: string
      short_name: string
      latitude: number
      longitude: number
      score?: number | null
    }>
  > {
    return request(
      '/api/v1/places/geocode/search',
      { method: 'GET', signal },
      params as Record<string, string | number | boolean | null | undefined>,
    )
  },

  /** Reverse Geocoding: Đổi tọa độ (lat, lon) thành địa chỉ tiếng Việt gần đúng */
  async reverseGeocode(
    lat: number,
    lon: number,
    signal?: AbortSignal,
  ): Promise<{
    label: string
    street?: string | null
    district?: string | null
    city?: string | null
  }> {
    return request(
      '/api/v1/places/geocode/reverse',
      { method: 'GET', signal },
      { lat, lon },
    )
  },

  /** Tìm quán ăn bằng 1 tệp video hoặc 1..N ảnh chụp không gian quán (AI Module 2 - VPR) */
  async visualSearch(
    files: File[],
    topM = 15,
    externalSignal?: AbortSignal,
  ): Promise<VisualSearchResponse> {
    const formData = new FormData()
    formData.append('top_m', String(topM))

    const isVideoFile = (f: File) =>
      f.type.startsWith('video/') || /\.(mp4|mov|mkv|webm|avi)$/i.test(f.name)
    const isVideo = files.length === 1 && isVideoFile(files[0])
    if (isVideo) {
      formData.append('file', files[0])
    } else {
      files.forEach((f) => formData.append('images', f))
    }

    const controller = new AbortController()
    const onExternalAbort = () => controller.abort()
    if (externalSignal) {
      if (externalSignal.aborted) {
        controller.abort()
      } else {
        externalSignal.addEventListener('abort', onExternalAbort, { once: true })
      }
    }
    const timeoutId = setTimeout(() => controller.abort(), 125000)
    try {
      return await request<VisualSearchResponse>('/api/v1/places/visual-search', {
        method: 'POST',
        body: formData,
        signal: controller.signal,
      })
    } finally {
      clearTimeout(timeoutId)
      externalSignal?.removeEventListener('abort', onExternalAbort)
    }
  },
}

// ============================================================================
// 3. VIDEOS & ANALYSIS API (/api/v1/videos)
// ============================================================================
export const videosApi = {
  /** Gửi URL video TikTok/Facebook/YouTube để phân tích và trích xuất địa điểm */
  async submitVideo(data: VideoSubmitRequest): Promise<VideoSubmitResponse> {
    return request<VideoSubmitResponse>('/api/v1/videos/submit', {
      method: 'POST',
      body: JSON.stringify(data),
    })
  },

  /** Lấy danh sách video mà tài khoản hiện tại đã gửi */
  async getMyVideos(): Promise<VideoResponse[]> {
    return request<VideoResponse[]>('/api/v1/videos', {
      method: 'GET',
    })
  },

  /** Lấy danh sách video mà tài khoản hiện tại đã lưu */
  async getSavedVideos(): Promise<SavedVideoResponse[]> {
    return request<SavedVideoResponse[]>('/api/v1/saved/videos', {
      method: 'GET',
    })
  },

  /** Xem chi tiết một video theo ID */
  async getVideoDetail(videoId: string): Promise<VideoResponse> {
    return request<VideoResponse>(`/api/v1/videos/${videoId}`, {
      method: 'GET',
    })
  },

  /** Lưu một video */
  async saveVideo(videoId: string): Promise<{ status: string; saved_id: string }> {
    return request<{ status: string; saved_id: string }>(`/api/v1/saved/videos/${videoId}`, {
      method: 'POST',
    })
  },

  /** Bỏ lưu một video */
  async unsaveVideo(videoId: string): Promise<void> {
    return request<void>(`/api/v1/saved/videos/${videoId}`, {
      method: 'DELETE',
    })
  },

  /** Lịch sử các lần submit phân tích video */
  async getAnalysisHistory(): Promise<AnalysisStatusResponse[]> {
    return request<AnalysisStatusResponse[]>('/api/v1/videos/analysis', {
      method: 'GET',
    })
  },

  /** Kiểm tra trạng thái phân tích của một tác vụ cụ thể */
  async getAnalysisStatus(
    analysisRunId: string,
  ): Promise<AnalysisStatusResponse> {
    return request<AnalysisStatusResponse>(
      `/api/v1/videos/analysis/${analysisRunId}`,
      { method: 'GET' },
    )
  },
}

// ============================================================================
// 4. SAVED ITEMS API (/api/v1/saved) - BỘ SƯU TẬP QUÁN & VIDEO HỢP NHẤT
// ============================================================================
export const savedApi = {
  /** Lấy danh sách video đã lưu (Backend tự động JOIN kèm thông tin quán ăn nếu có) */
  async getSavedVideos(limit = 50, offset = 0): Promise<SavedVideoResponse[]> {
    return request<SavedVideoResponse[]>(
      '/api/v1/saved/videos',
      { method: 'GET' },
      { limit, offset },
    )
  },

  /** Lấy danh sách địa điểm đã lưu */
  async getSavedPlaces(limit = 50, offset = 0): Promise<SavedPlaceResponse[]> {
    return request<SavedPlaceResponse[]>(
      '/api/v1/saved/places',
      { method: 'GET' },
      { limit, offset },
    )
  },

  /** Lưu video vào bộ sưu tập */
  async saveVideo(videoId: string): Promise<{ status: string; saved_id: string }> {
    return request<{ status: string; saved_id: string }>(
      `/api/v1/saved/videos/${videoId}`,
      { method: 'POST' },
    )
  },

  /** Bỏ lưu video */
  async unsaveVideo(videoId: string): Promise<void> {
    return request<void>(
      `/api/v1/saved/videos/${videoId}`,
      { method: 'DELETE' },
    )
  },

  /** Lưu địa điểm quán ăn vào bộ sưu tập */
  async savePlace(placeId: string): Promise<{ status: string; saved_id: string }> {
    return request<{ status: string; saved_id: string }>(
      `/api/v1/saved/places/${placeId}`,
      { method: 'POST' },
    )
  },

  /** Bỏ lưu địa điểm quán ăn */
  async unsavePlace(placeId: string): Promise<void> {
    return request<void>(
      `/api/v1/saved/places/${placeId}`,
      { method: 'DELETE' },
    )
  },

  /**
   * Lưu / Bỏ lưu Video (Video vốn dĩ luôn đi kèm Địa điểm quán ăn từ kết quả phân tích)
   */
  async toggleSaveVideo(videoId: string, isSaved: boolean): Promise<boolean> {
    if (isSaved) {
      await this.unsaveVideo(videoId)
      return false
    } else {
      await this.saveVideo(videoId)
      return true
    }
  },

  /**
   * Hợp nhất 1 chạm: Lưu / Bỏ lưu Video (kèm địa điểm)
   */
  async toggleSaveSpot(params: {
    videoId?: string
    isSaved: boolean
  }): Promise<boolean> {
    const { videoId, isSaved } = params
    if (!videoId) return isSaved
    return this.toggleSaveVideo(videoId, isSaved)
  },
}

// ============================================================================
// 5. HEALTH API (/api/v1/health & /health)
// ============================================================================
export const healthApi = {
  /** Kiểm tra trạng thái hoạt động của Backend */
  async check(): Promise<HealthResponse> {
    return request<HealthResponse>('/api/v1/health', {
      method: 'GET',
    })
  },
}

// Default export tập hợp toàn bộ API client
export const api = {
  auth: authApi,
  places: placesApi,
  videos: videosApi,
  saved: savedApi,
  health: healthApi,
  getAuthToken,
  setAuthToken,
  getStoredUser,
  setStoredUser,
  getApiBaseUrl,
  AUTH_CHANGE_EVENT,
}

export default api

