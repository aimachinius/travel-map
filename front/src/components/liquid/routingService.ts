/**
 * Dịch vụ chỉ đường và tính toán lộ trình OSRM (Open Source Routing Machine)
 * Tích hợp đa server dự phòng (FOSSGIS OSM DE + OSRM Public API)
 * Hoàn toàn miễn phí, không yêu cầu API Key.
 */

export type RouteVehicle = 'motorcycle' | 'car' | 'foot'

export interface RouteStep {
  instruction: string
  streetName: string
  distanceMeters: number
  durationSeconds: number
  icon: string
}

export interface RouteEstimates {
  motorcycleMinutes: number
  carMinutes: number
  footMinutes: number
}

export interface RouteResult {
  coordinates: [number, number][] // [lat, lng] chuẩn của Leaflet
  distanceMeters: number
  distanceKm: number
  durationSeconds: number
  estimates: RouteEstimates
  summaryStreet: string
  steps: RouteStep[]
  vehicle: RouteVehicle
}

export interface RoutePoint {
  lat: number
  lng: number
  name?: string
}

// Bộ nhớ đệm Route Cache (giới hạn 200 phần tử) để tránh gọi lặp lại khi người dùng bấm qua lại giữa các quán
const MAX_ROUTE_CACHE_SIZE = 200
const routeCache = new Map<string, RouteResult>()

/**
 * Dịch các bước chỉ dẫn ngã rẽ của OSRM sang Tiếng Việt tự nhiên, thân thiện
 */
function formatStepInstruction(
  type: string,
  modifier: string | undefined,
  name: string,
  destName?: string,
): { text: string; icon: string } {
  const street = name && name.trim() ? name.trim() : 'đoạn đường'

  if (type === 'depart') {
    return { text: `Bắt đầu xuất phát trên ${street}`, icon: '🟢' }
  }
  if (type === 'arrive') {
    return { text: `Đã đến đích: ${destName || street}`, icon: '🏁' }
  }
  if (type === 'roundabout' || type === 'rotary') {
    return { text: `Đi vào vòng xuyến, rẽ vào ${street}`, icon: '🔄' }
  }
  if (type === 'fork') {
    if (modifier?.includes('left')) return { text: `Rẽ theo nhánh bên trái vào ${street}`, icon: '↖️' }
    if (modifier?.includes('right')) return { text: `Rẽ theo nhánh bên phải vào ${street}`, icon: '↗️' }
    return { text: `Đi theo nhánh rẽ vào ${street}`, icon: '🔀' }
  }
  if (type === 'turn' || type === 'new name' || type === 'end of road') {
    if (modifier === 'sharp left') return { text: `Rẽ ngoặt sang trái vào ${street}`, icon: '⬅️' }
    if (modifier === 'left') return { text: `Rẽ trái vào ${street}`, icon: '↩️' }
    if (modifier === 'slight left') return { text: `Chếch sang trái vào ${street}`, icon: '↖️' }
    if (modifier === 'sharp right') return { text: `Rẽ ngoặt sang phải vào ${street}`, icon: '➡️' }
    if (modifier === 'right') return { text: `Rẽ phải vào ${street}`, icon: '↪️' }
    if (modifier === 'slight right') return { text: `Chếch sang phải vào ${street}`, icon: '↗️' }
    if (modifier === 'uturn') return { text: `Quay đầu xe trên ${street}`, icon: '🔄' }
    if (modifier === 'straight') return { text: `Tiếp tục đi thẳng trên ${street}`, icon: '⬆️' }
  }
  if (type === 'continue') {
    return { text: `Tiếp tục đi trên ${street}`, icon: '⬆️' }
  }
  return { text: `Đi tiếp theo ${street}`, icon: '➡️' }
}

/**
 * Định dạng thời gian di chuyển dễ đọc theo chuẩn Tiếng Việt:
 * - < 60 phút: "14 phút"
 * - 1 giờ .. < 24 giờ: "2 giờ" hoặc "15g 20p"
 * - >= 24 giờ: "7 ngày 10g"
 */
export function formatDurationVi(totalMinutes: number): string {
  const mins = Math.max(1, Math.round(totalMinutes))
  if (mins < 60) {
    return `${mins} phút`
  }
  if (mins < 24 * 60) {
    const h = Math.floor(mins / 60)
    const m = mins % 60
    return m === 0 ? `${h} giờ` : `${h}g ${m}p`
  }
  const days = Math.floor(mins / (24 * 60))
  const hours = Math.floor((mins % (24 * 60)) / 60)
  return hours === 0 ? `${days} ngày` : `${days} ngày ${hours}g`
}

/**
 * Tính toán thời gian di chuyển thực tế theo 2 chế độ:
 * 1. Nội đô (<= 15 km): Xe máy (~26 km/h + đèn đỏ) nhanh hơn Ô tô (~20 km/h + ùn ứ).
 * 2. Liên tỉnh / đường dài (> 15 km): Dựa trên duration thật của OSRM (theo tốc độ từng đoạn quốc lộ/cao tốc),
 *    Ô tô (~58-65 km/h) nhanh hơn Xe máy (~45-48 km/h), tránh lỗi ô tô chậm hơn xe máy khi đi xuyên tỉnh.
 */
function calculateVietnamEstimates(
  distanceMeters: number,
  durationSeconds: number,
  stepsCount: number,
  vehicle: RouteVehicle,
): RouteEstimates {
  const km = distanceMeters / 1000
  const footMinutes = Math.max(1, Math.round((km / 4.8) * 60))

  if (km <= 15) {
    const motorcycleMinutes = Math.max(1, Math.round((km / 26) * 60 + stepsCount * 0.25))
    const carMinutes = Math.max(2, Math.round((km / 20) * 60 + stepsCount * 0.4))
    return { motorcycleMinutes, carMinutes, footMinutes }
  }

  // Đường dài / liên tỉnh (> 15 km)
  const osrmDriveMin = vehicle !== 'foot' && durationSeconds > 0 ? durationSeconds / 60 : (km / 55) * 60
  const carMinutes = Math.max(
    Math.round(osrmDriveMin * 1.12),
    Math.round((km / 65) * 60),
  )
  const motorcycleMinutes = Math.max(
    Math.round(carMinutes * 1.25),
    Math.round((km / 46) * 60),
  )

  return {
    motorcycleMinutes,
    carMinutes,
    footMinutes,
  }
}

/**
 * Gọi OSRM API với cơ chế dự phòng đa server (Fallback Server)
 */
async function fetchOsrmRaw(
  origin: RoutePoint,
  dest: RoutePoint,
  vehicle: RouteVehicle,
): Promise<any> {
  // LƯU Ý OSRM: Kinh độ (lng) trước, Vĩ độ (lat) sau
  const coordParam = `${origin.lng.toFixed(6)},${origin.lat.toFixed(6)};${dest.lng.toFixed(6)},${dest.lat.toFixed(6)}`

  // Danh sách URL ưu tiên và fallback đúng theo profile phương tiện (không fallback đi bộ sang tuyến ô tô)
  const endpoints: string[] = []
  if (vehicle === 'foot') {
    endpoints.push(
      `https://routing.openstreetmap.de/routed-foot/route/v1/walking/${coordParam}?overview=full&geometries=geojson&steps=true`,
      `https://router.project-osrm.org/route/v1/foot/${coordParam}?overview=full&geometries=geojson&steps=true`,
    )
  } else {
    endpoints.push(
      `https://routing.openstreetmap.de/routed-car/route/v1/driving/${coordParam}?overview=full&geometries=geojson&steps=true`,
      `https://router.project-osrm.org/route/v1/driving/${coordParam}?overview=full&geometries=geojson&steps=true`,
    )
  }

  let lastError: Error | null = null

  for (const url of endpoints) {
    try {
      const controller = new AbortController()
      const timeoutId = setTimeout(() => controller.abort(), 4500) // Timeout 4.5s

      const res = await fetch(url, {
        signal: controller.signal,
        headers: {
          Accept: 'application/json',
        },
      })
      clearTimeout(timeoutId)

      if (!res.ok) {
        throw new Error(`HTTP Error ${res.status}`)
      }

      const json = await res.json()
      if (json.code === 'Ok' && json.routes && json.routes.length > 0) {
        return json
      }
    } catch (err: any) {
      lastError = err
      // Thử endpoint tiếp theo
    }
  }

  throw lastError || new Error('Không thể kết nối máy chủ chỉ đường OSRM')
}

/**
 * Lấy lộ trình hoàn chỉnh giữa 2 điểm
 */
export async function getRouteDirections(
  origin: RoutePoint,
  dest: RoutePoint,
  vehicle: RouteVehicle = 'motorcycle',
): Promise<RouteResult> {
  const cacheKey = `${origin.lat.toFixed(4)},${origin.lng.toFixed(4)}_${dest.lat.toFixed(4)},${dest.lng.toFixed(4)}_${vehicle}`
  if (routeCache.has(cacheKey)) {
    return routeCache.get(cacheKey)!
  }

  const raw = await fetchOsrmRaw(origin, dest, vehicle)
  const route = raw.routes[0]
  const leg = route.legs?.[0]

  // Đảo ngược [lng, lat] thành [lat, lng] cho Leaflet
  const coordinates: [number, number][] = route.geometry.coordinates.map(
    (c: [number, number]) => [c[1], c[0]],
  )

  const distanceMeters = Math.round(route.distance || 0)
  const distanceKm = Math.round((distanceMeters / 1000) * 10) / 10
  const durationSeconds = Math.round(route.duration || 0)

  // Danh sách các ngã rẽ
  const rawSteps = leg?.steps || []
  const steps: RouteStep[] = rawSteps.map((s: any) => {
    const formatted = formatStepInstruction(
      s.maneuver?.type || '',
      s.maneuver?.modifier,
      s.name,
      dest.name,
    )
    return {
      instruction: formatted.text,
      streetName: s.name || '',
      distanceMeters: Math.round(s.distance || 0),
      durationSeconds: Math.round(s.duration || 0),
      icon: formatted.icon,
    }
  })

  // Đoạn đường tiêu biểu (ví dụ: "Qua Lê Thánh Tôn, Nguyễn Huệ")
  const mainStreets = steps
    .map((s) => s.streetName.trim())
    .filter((name, idx, arr) => name && arr.indexOf(name) === idx)
    .slice(0, 2)
  const summaryStreet = mainStreets.length > 0 ? `Qua ${mainStreets.join(' • ')}` : 'Đường phố nội đô'

  const estimates = calculateVietnamEstimates(distanceMeters, durationSeconds, steps.length, vehicle)

  const result: RouteResult = {
    coordinates,
    distanceMeters,
    distanceKm,
    durationSeconds,
    estimates,
    summaryStreet,
    steps,
    vehicle,
  }

  // Lưu vào cache (giới hạn dung lượng để không rò rỉ bộ nhớ)
  if (routeCache.size >= MAX_ROUTE_CACHE_SIZE) {
    const oldestKey = routeCache.keys().next().value
    if (oldestKey) routeCache.delete(oldestKey)
  }
  routeCache.set(cacheKey, result)
  return result
}

