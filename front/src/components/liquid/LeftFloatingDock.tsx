import type { DrawerMode } from './types'

interface LeftFloatingDockProps {
  onOpenDrawer: (mode: DrawerMode) => void
  savedCount?: number
}

export default function LeftFloatingDock({
  onOpenDrawer,
}: LeftFloatingDockProps) {
  return (
    <aside className="left-floating-dock" aria-label="Cụm phím tác vụ nhanh">
      {/* 1. Danh sách Đã lưu (Video & Địa điểm) */}
      <button
        type="button"
        className="glass-circle-btn liquid-glass"
        onClick={() => onOpenDrawer('saved-spots')}
        title="Đã lưu"
        aria-label="Đã lưu"
      >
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
        <span className="dock-tooltip">Đã lưu</span>
      </button>

      {/* 2. Lịch sử tìm kiếm */}
      <button
        type="button"
        className="glass-circle-btn liquid-glass"
        onClick={() => onOpenDrawer('history')}
        title="Lịch sử tìm kiếm"
        aria-label="Lịch sử tìm kiếm"
      >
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
          <polyline points="1 4 1 10 7 10" />
          <path d="M3.51 15a9 9 0 1 0 2.13-9.36L1 10" />
          <polyline points="12 6 12 12 16 14" />
        </svg>
        <span className="dock-tooltip">Lịch sử tìm kiếm</span>
      </button>
    </aside>
  )
}
