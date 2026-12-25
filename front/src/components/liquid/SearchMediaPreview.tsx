import { useEffect, useRef, useState } from 'react'

export interface VisualSearchQueryState {
  kind: 'image' | 'video'
  files: File[]
  thumbnails: string[]
  videoDurationLabel?: string
  status: 'loading' | 'success' | 'empty' | 'error'
  title: string
  subtitle: string
  resultCount: number
}

function formatVideoDuration(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds <= 0) return ''
  const total = Math.round(seconds)
  const mins = Math.floor(total / 60)
  const secs = total % 60
  return `${mins}:${secs.toString().padStart(2, '0')}`
}

function resizeImageToDataUrl(file: File, maxSize = 220): Promise<string | null> {
  return new Promise((resolve) => {
    const objectUrl = URL.createObjectURL(file)
    const img = new Image()
    img.onload = () => {
      try {
        const scale = Math.min(1, maxSize / Math.max(img.width || 1, img.height || 1))
        const w = Math.max(1, Math.round(img.width * scale))
        const h = Math.max(1, Math.round(img.height * scale))
        const canvas = document.createElement('canvas')
        canvas.width = w
        canvas.height = h
        const ctx = canvas.getContext('2d')
        if (ctx) {
          ctx.drawImage(img, 0, 0, w, h)
          resolve(canvas.toDataURL('image/jpeg', 0.8))
        } else {
          resolve(null)
        }
      } catch {
        resolve(null)
      } finally {
        URL.revokeObjectURL(objectUrl)
      }
    }
    img.onerror = () => {
      URL.revokeObjectURL(objectUrl)
      resolve(null)
    }
    img.src = objectUrl
  })
}

function extractVideoFramePreview(
  file: File,
  maxSize = 220,
): Promise<{ thumb: string | null; durationLabel?: string }> {
  return new Promise((resolve) => {
    const objectUrl = URL.createObjectURL(file)
    const video = document.createElement('video')
    video.muted = true
    video.playsInline = true
    video.preload = 'metadata'

    let settled = false
    const finish = (thumb: string | null, durationLabel?: string) => {
      if (settled) return
      settled = true
      video.pause()
      video.removeAttribute('src')
      video.load()
      URL.revokeObjectURL(objectUrl)
      resolve({ thumb, durationLabel })
    }

    const timeout = setTimeout(() => finish(null, undefined), 4000)

    video.onloadedmetadata = () => {
      const dur = video.duration
      const seekTo = Number.isFinite(dur) && dur > 0 ? Math.min(0.5, dur / 2) : 0
      try {
        video.currentTime = seekTo
      } catch {
        clearTimeout(timeout)
        finish(null, formatVideoDuration(dur))
      }
    }

    video.onseeked = () => {
      clearTimeout(timeout)
      const durationLabel = formatVideoDuration(video.duration)
      try {
        const vw = video.videoWidth || 160
        const vh = video.videoHeight || 160
        const scale = Math.min(1, maxSize / Math.max(vw, vh))
        const canvas = document.createElement('canvas')
        canvas.width = Math.max(1, Math.round(vw * scale))
        canvas.height = Math.max(1, Math.round(vh * scale))
        const ctx = canvas.getContext('2d')
        if (ctx) {
          ctx.drawImage(video, 0, 0, canvas.width, canvas.height)
          finish(canvas.toDataURL('image/jpeg', 0.78), durationLabel)
          return
        }
      } catch {
        // ignore canvas error
      }
      finish(null, durationLabel)
    }

    video.onerror = () => {
      clearTimeout(timeout)
      finish(null, undefined)
    }

    video.src = objectUrl
  })
}

/**
 * Tạo thumbnail gọn (~220px) cho 1..N ảnh hoặc trích 1 frame + thời lượng cho 1 video,
 * sau đó giải phóng ngay ObjectURL để không tốn RAM/CPU và không tạo trình phát video thứ 2.
 */
export async function buildMediaPreview(
  files: File[],
  kind: 'image' | 'video',
): Promise<{ thumbnails: string[]; videoDurationLabel?: string }> {
  if (kind === 'video' && files[0]) {
    const { thumb, durationLabel } = await extractVideoFramePreview(files[0])
    return {
      thumbnails: thumb ? [thumb] : [],
      videoDurationLabel: durationLabel,
    }
  }
  const sample = files.slice(0, 3)
  const urls = await Promise.all(sample.map((f) => resizeImageToDataUrl(f)))
  return {
    thumbnails: urls.filter((u): u is string => Boolean(u)),
  }
}

interface SearchMediaPreviewProps {
  state: VisualSearchQueryState
  onChangeMedia: () => void
  onCancel: () => void
  onRetry: () => void
  onClear: () => void
}

export default function SearchMediaPreview({
  state,
  onChangeMedia,
  onCancel,
  onRetry,
  onClear,
}: SearchMediaPreviewProps) {
  const [popoverOpen, setPopoverOpen] = useState(false)
  const wrapRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!popoverOpen) return
    const handleOutside = (e: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) {
        setPopoverOpen(false)
      }
    }
    document.addEventListener('mousedown', handleOutside)
    return () => document.removeEventListener('mousedown', handleOutside)
  }, [popoverOpen])

  const extraCount = state.kind === 'image' ? Math.max(0, state.files.length - 3) : 0
  const primaryThumb = state.thumbnails[0]
  const fileLabel =
    state.kind === 'video'
      ? state.files[0]?.name || '1 video'
      : state.files.length === 1
        ? state.files[0]?.name || '1 ảnh'
        : `${state.files.length} ảnh đã tải lên`

  return (
    <div
      ref={wrapRef}
      style={{
        position: 'relative',
        display: 'flex',
        alignItems: 'center',
        gap: '10px',
        padding: '2px 2px 10px 2px',
        marginBottom: '8px',
        borderBottom: '1px solid rgba(47, 75, 54, 0.1)',
      }}
    >
      {/* Popover xem lại ảnh / khung hình đại diện (không có trình phát video thứ 2) */}
      {popoverOpen && (
        <div
          style={{
            position: 'absolute',
            bottom: 'calc(100% + 8px)',
            left: 0,
            width: '250px',
            padding: '10px',
            borderRadius: '16px',
            background: '#ffffff',
            border: '1px solid rgba(47, 75, 54, 0.16)',
            boxShadow: '0 14px 36px rgba(15, 23, 42, 0.18)',
            zIndex: 50,
          }}
        >
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              marginBottom: '8px',
            }}
          >
            <strong style={{ fontSize: '12.5px', color: '#1b4332' }}>
              {state.kind === 'video' ? 'Khung hình video tìm kiếm' : 'Ảnh tìm kiếm'}
            </strong>
            <button
              type="button"
              onClick={() => setPopoverOpen(false)}
              aria-label="Đóng xem trước"
              style={{
                border: 'none',
                background: 'rgba(15, 23, 42, 0.06)',
                borderRadius: '999px',
                width: '22px',
                height: '22px',
                cursor: 'pointer',
                color: '#334155',
                fontSize: '13px',
                lineHeight: 1,
              }}
            >
              ×
            </button>
          </div>

          {state.thumbnails.length > 0 ? (
            <div
              style={{
                display: 'grid',
                gridTemplateColumns: state.thumbnails.length > 1 ? 'repeat(2, 1fr)' : '1fr',
                gap: '6px',
                marginBottom: '8px',
              }}
            >
              {state.thumbnails.map((src, idx) => (
                <div
                  key={idx}
                  style={{
                    position: 'relative',
                    borderRadius: '10px',
                    overflow: 'hidden',
                    background: '#f1f5f9',
                    aspectRatio: state.thumbnails.length > 1 ? '1 / 1' : '16 / 10',
                  }}
                >
                  <img
                    src={src}
                    alt={`Preview ${idx + 1}`}
                    style={{ width: '100%', height: '100%', objectFit: 'cover', display: 'block' }}
                  />
                  {state.kind === 'video' && state.videoDurationLabel && (
                    <span
                      style={{
                        position: 'absolute',
                        right: '6px',
                        bottom: '6px',
                        padding: '2px 6px',
                        borderRadius: '6px',
                        background: 'rgba(15, 23, 42, 0.78)',
                        color: '#fff',
                        fontSize: '10.5px',
                        fontWeight: 600,
                      }}
                    >
                      ▶ {state.videoDurationLabel}
                    </span>
                  )}
                </div>
              ))}
            </div>
          ) : (
            <div
              style={{
                padding: '18px 10px',
                borderRadius: '10px',
                background: '#f1f5f9',
                textAlign: 'center',
                fontSize: '12px',
                color: '#475569',
                marginBottom: '8px',
              }}
            >
              {state.kind === 'video' ? '🎬 Video đã chọn' : '🖼️ Ảnh đã chọn'}
            </div>
          )}

          <div
            style={{
              fontSize: '11.5px',
              color: '#64748b',
              marginBottom: '8px',
              whiteSpace: 'nowrap',
              overflow: 'hidden',
              textOverflow: 'ellipsis',
            }}
            title={fileLabel}
          >
            {fileLabel}
          </div>

          <div style={{ display: 'flex', gap: '6px' }}>
            <button
              type="button"
              onClick={() => {
                setPopoverOpen(false)
                onChangeMedia()
              }}
              style={{
                flex: 1,
                padding: '6px 8px',
                borderRadius: '10px',
                border: '1px solid rgba(47, 75, 54, 0.25)',
                background: '#f4f8f5',
                color: '#1b4332',
                fontSize: '12px',
                fontWeight: 600,
                cursor: 'pointer',
              }}
            >
              {state.kind === 'video' ? 'Đổi video' : 'Đổi ảnh'}
            </button>
            <button
              type="button"
              onClick={() => {
                setPopoverOpen(false)
                onClear()
              }}
              style={{
                flex: 1,
                padding: '6px 8px',
                borderRadius: '10px',
                border: '1px solid rgba(220, 38, 38, 0.22)',
                background: '#fef2f2',
                color: '#b91c1c',
                fontSize: '12px',
                fontWeight: 600,
                cursor: 'pointer',
              }}
            >
              Xóa lọc
            </button>
          </div>
        </div>
      )}

      {/* Thumbnail bấm được để mở Popover */}
      <button
        type="button"
        onClick={() => setPopoverOpen((v) => !v)}
        title="Nhấn để xem lại ảnh / đổi tệp"
        style={{
          position: 'relative',
          display: 'flex',
          alignItems: 'center',
          padding: 0,
          border: 'none',
          background: 'transparent',
          cursor: 'pointer',
          flexShrink: 0,
        }}
      >
        {state.kind === 'image' && state.thumbnails.length > 1 ? (
          <div style={{ display: 'flex', alignItems: 'center' }}>
            {state.thumbnails.slice(0, 3).map((src, i) => (
              <img
                key={i}
                src={src}
                alt={`Ảnh ${i + 1}`}
                style={{
                  width: '32px',
                  height: '32px',
                  borderRadius: '8px',
                  objectFit: 'cover',
                  border: '2px solid #fff',
                  marginLeft: i === 0 ? 0 : '-10px',
                  boxShadow: '0 2px 6px rgba(15,23,42,0.14)',
                }}
              />
            ))}
            {extraCount > 0 && (
              <span
                style={{
                  marginLeft: '-8px',
                  width: '24px',
                  height: '24px',
                  borderRadius: '999px',
                  background: '#1b4332',
                  color: '#fff',
                  fontSize: '10.5px',
                  fontWeight: 700,
                  display: 'inline-flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                  border: '2px solid #fff',
                }}
              >
                +{extraCount}
              </span>
            )}
          </div>
        ) : (
          <div
            style={{
              position: 'relative',
              width: '44px',
              height: '44px',
              borderRadius: '11px',
              overflow: 'hidden',
              background: '#e2e8f0',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              border: '1px solid rgba(47, 75, 54, 0.14)',
            }}
          >
            {primaryThumb ? (
              <img
                src={primaryThumb}
                alt="Media tìm kiếm"
                style={{ width: '100%', height: '100%', objectFit: 'cover' }}
              />
            ) : (
              <span style={{ fontSize: '16px' }}>{state.kind === 'video' ? '🎬' : '🖼️'}</span>
            )}
            {state.kind === 'video' && (
              <span
                style={{
                  position: 'absolute',
                  inset: 'auto 2px 2px 2px',
                  borderRadius: '5px',
                  background: 'rgba(15, 23, 42, 0.78)',
                  color: '#fff',
                  fontSize: '9px',
                  fontWeight: 700,
                  textAlign: 'center',
                  lineHeight: '13px',
                }}
              >
                ▶ {state.videoDurationLabel || 'Video'}
              </span>
            )}
          </div>
        )}
      </button>

      {/* Thông tin kết quả (theo mẫu: icon quét + số quán tương tự / dòng phụ dựa trên ảnh/video) */}
      <div style={{ flex: 1, minWidth: 0 }}>
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: '5px',
            fontSize: '13.5px',
            fontWeight: 700,
            color: state.status === 'error' ? '#b91c1c' : '#1b4332',
            whiteSpace: 'nowrap',
            overflow: 'hidden',
            textOverflow: 'ellipsis',
          }}
        >
          <svg
            viewBox="0 0 24 24"
            width="14"
            height="14"
            fill="none"
            stroke="currentColor"
            strokeWidth="2.1"
            strokeLinecap="round"
            strokeLinejoin="round"
            style={{ flexShrink: 0, opacity: 0.85 }}
          >
            <path d="M4 8V6a2 2 0 0 1 2-2h2" />
            <path d="M4 16v2a2 2 0 0 0 2 2h2" />
            <path d="M16 4h2a2 2 0 0 1 2 2v2" />
            <path d="M16 20h2a2 2 0 0 0 2-2v-2" />
            <circle cx="11.5" cy="11.5" r="2.5" />
            <path d="M13.5 13.5L15.5 15.5" />
          </svg>
          <span style={{ overflow: 'hidden', textOverflow: 'ellipsis' }}>{state.title}</span>
        </div>
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: '4px',
            fontSize: '11.5px',
            color: '#64748b',
            marginTop: '2px',
            whiteSpace: 'nowrap',
            overflow: 'hidden',
            textOverflow: 'ellipsis',
          }}
        >
          {state.kind === 'video' && (
            <svg
              viewBox="0 0 24 24"
              width="12"
              height="12"
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              style={{ flexShrink: 0 }}
            >
              <polygon points="23 7 16 12 23 17 23 7" />
              <rect x="1" y="5" width="15" height="14" rx="2" ry="2" />
            </svg>
          )}
          <span style={{ overflow: 'hidden', textOverflow: 'ellipsis' }}>{state.subtitle}</span>
        </div>
      </div>

      {/* Nút hành động: Đổi ảnh/video (↻) hoặc Thử lại + nút × */}
      {state.status === 'loading' ? (
        <button
          type="button"
          onClick={onCancel}
          style={{
            padding: '4px 10px',
            borderRadius: '999px',
            border: '1px solid rgba(100, 116, 139, 0.28)',
            background: '#f8fafc',
            color: '#334155',
            fontSize: '11.5px',
            fontWeight: 600,
            cursor: 'pointer',
            flexShrink: 0,
          }}
        >
          Hủy
        </button>
      ) : (
        <div style={{ display: 'flex', alignItems: 'center', gap: '4px', flexShrink: 0 }}>
          <button
            type="button"
            onClick={state.status === 'error' ? onRetry : onChangeMedia}
            title={state.status === 'error' ? 'Thử lại' : state.kind === 'video' ? 'Đổi video' : 'Đổi ảnh'}
            aria-label={state.status === 'error' ? 'Thử lại' : 'Đổi tệp'}
            style={{
              width: '28px',
              height: '28px',
              borderRadius: '999px',
              border: '1px solid rgba(47, 75, 54, 0.16)',
              background: '#ffffff',
              color: '#334155',
              cursor: 'pointer',
              display: 'inline-flex',
              alignItems: 'center',
              justifyContent: 'center',
            }}
          >
            <svg
              viewBox="0 0 24 24"
              width="13"
              height="13"
              fill="none"
              stroke="currentColor"
              strokeWidth="2.1"
              strokeLinecap="round"
              strokeLinejoin="round"
            >
              <polyline points="23 4 23 10 17 10" />
              <polyline points="1 20 1 14 7 14" />
              <path d="M3.51 9a9 9 0 0 1 14.85-3.36L23 10M1 14l4.64 4.36A9 9 0 0 0 20.49 15" />
            </svg>
          </button>
          <button
            type="button"
            onClick={onClear}
            title="Xóa bộ lọc hình ảnh"
            aria-label="Xóa bộ lọc hình ảnh"
            style={{
              width: '24px',
              height: '24px',
              borderRadius: '999px',
              border: 'none',
              background: 'transparent',
              color: '#64748b',
              fontSize: '16px',
              lineHeight: 1,
              cursor: 'pointer',
              display: 'inline-flex',
              alignItems: 'center',
              justifyContent: 'center',
            }}
          >
            ×
          </button>
        </div>
      )}
    </div>
  )
}
