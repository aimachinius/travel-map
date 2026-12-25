import { useEffect, useState } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import {
  authApi,
  getStoredUser,
  AUTH_CHANGE_EVENT,
  type CurrentUserResponse,
} from '../../services/api'
import './UnifiedHeader.css'

export default function UnifiedHeader() {
  const [user, setUser] = useState<CurrentUserResponse | null>(() => getStoredUser())
  const [mobileMenu, setMobileMenu] = useState(false)
  const [prevPath, setPrevPath] = useState(() => (typeof window !== 'undefined' ? window.location.pathname : '/'))
  const [activeSection, setActiveSection] = useState<'home' | 'discover' | 'features' | 'contact'>('home')
  const location = useLocation()
  const navigate = useNavigate()

  // Đồng bộ trạng thái đăng nhập và tự động đăng xuất nếu JWT token đã hết hạn
  useEffect(() => {
    const handleAuthChange = () => {
      setUser(getStoredUser())
    }
    window.addEventListener(AUTH_CHANGE_EVENT, handleAuthChange)
    window.addEventListener('storage', handleAuthChange)

    if (authApi.isAuthenticated()) {
      authApi
        .getMe()
        .then((me) => setUser(me))
        .catch(() => {
          authApi.logout()
          setUser(null)
        })
    } else if (getStoredUser()) {
      authApi.logout()
      setUser(null)
    }

    return () => {
      window.removeEventListener(AUTH_CHANGE_EVENT, handleAuthChange)
      window.removeEventListener('storage', handleAuthChange)
    }
  }, [])

  // Reset menu if route changed
  if (prevPath !== location.pathname) {
    setPrevPath(location.pathname)
    setMobileMenu(false)
  }

  const isExplore = location.pathname === '/explore'
  const isHome = location.pathname === '/'

  // Theo dõi vị trí cuộn trên Trang chủ để tô đậm đúng mục trên thanh menu
  useEffect(() => {
    if (!isHome) return
    const pane = document.querySelector('.pane-home')
    if (!pane) return

    const handleScroll = () => {
      const scrollTop = pane.scrollTop
      const discoverEl = document.getElementById('discover')
      const featuresEl = document.getElementById('features')
      const contactEl = document.getElementById('contact')
      const offset = 160

      if (contactEl && scrollTop + pane.clientHeight >= pane.scrollHeight - 80) {
        setActiveSection('contact')
      } else if (contactEl && scrollTop >= contactEl.offsetTop - offset) {
        setActiveSection('contact')
      } else if (featuresEl && scrollTop >= featuresEl.offsetTop - offset) {
        setActiveSection('features')
      } else if (discoverEl && scrollTop >= discoverEl.offsetTop - offset) {
        setActiveSection('discover')
      } else {
        setActiveSection('home')
      }
    }

    pane.addEventListener('scroll', handleScroll, { passive: true })
    return () => pane.removeEventListener('scroll', handleScroll)
  }, [isHome])

  const handleGoHome = (e: React.MouseEvent) => {
    e.preventDefault()
    setMobileMenu(false)
    setActiveSection('home')
    if (isHome) {
      const pane = document.querySelector('.pane-home')
      if (pane) pane.scrollTo({ top: 0, behavior: 'smooth' })
    } else {
      navigate('/')
    }
  }

  const handleGoExplore = (e: React.MouseEvent) => {
    e.preventDefault()
    setMobileMenu(false)
    if (!isExplore) {
      navigate('/explore')
    }
  }

  const handleSectionScroll = (
    e: React.MouseEvent,
    targetId: 'discover' | 'features' | 'contact',
  ) => {
    e.preventDefault()
    setMobileMenu(false)
    setActiveSection(targetId)
    if (isHome) {
      const el = document.getElementById(targetId)
      if (el) el.scrollIntoView({ behavior: 'smooth' })
    } else {
      navigate('/')
      setTimeout(() => {
        const el = document.getElementById(targetId)
        if (el) el.scrollIntoView({ behavior: 'smooth' })
      }, 450)
    }
  }

  const handleLogout = () => {
    authApi.logout()
    setUser(null)
  }

  return (
    <header className="unified-header">
      <div className="unified-header-inner">
        {/* Logo Food Spot dùng chung */}
        <a
          href="/"
          onClick={handleGoHome}
          className="unified-brand-link"
          aria-label="Food Spot — Về Trang chủ"
        >
          <img className="unified-logo-img" src="/food-spot.svg" alt="Food Spot" />
        </a>

        {/* Mobile menu toggle */}
        <button
          type="button"
          className="unified-mobile-btn"
          onClick={() => setMobileMenu(!mobileMenu)}
          aria-label={mobileMenu ? 'Đóng menu' : 'Mở menu'}
        >
          <svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" strokeWidth="2">
            {mobileMenu ? (
              <>
                <line x1="18" y1="6" x2="6" y2="18" />
                <line x1="6" y1="6" x2="18" y2="18" />
              </>
            ) : (
              <>
                <line x1="3" y1="12" x2="21" y2="12" />
                <line x1="3" y1="6" x2="21" y2="6" />
                <line x1="3" y1="18" x2="21" y2="18" />
              </>
            )}
          </svg>
        </button>

        {/* Điều hướng chung */}
        <nav className={`unified-nav-links ${mobileMenu ? 'open' : ''}`}>
          <a
            href="/"
            onClick={handleGoHome}
            className={`unified-nav-item ${isHome && activeSection === 'home' ? 'is-active' : ''}`}
          >
            Trang chủ
          </a>
          <a
            href="#discover"
            onClick={(e) => handleSectionScroll(e, 'discover')}
            className={`unified-nav-item ${isHome && activeSection === 'discover' ? 'is-active' : ''}`}
          >
            Địa điểm Hot
          </a>
          <a
            href="#features"
            onClick={(e) => handleSectionScroll(e, 'features')}
            className={`unified-nav-item ${isHome && activeSection === 'features' ? 'is-active' : ''}`}
          >
            Tính năng
          </a>
          <a
            href="#contact"
            onClick={(e) => handleSectionScroll(e, 'contact')}
            className={`unified-nav-item ${isHome && activeSection === 'contact' ? 'is-active' : ''}`}
          >
            Liên hệ
          </a>
          <a
            href="/explore"
            onClick={handleGoExplore}
            className={`unified-nav-item ${isExplore ? 'is-active' : ''}`}
          >
            Bản đồ Review ⌖
          </a>

          {/* Tài khoản người dùng */}
          {user ? (
            <div className="unified-auth-slot">
              <div className="unified-user-badge">
                <span className="unified-user-avatar">
                  {user.full_name
                    ? user.full_name.charAt(0).toUpperCase()
                    : user.username
                      ? user.username.charAt(0).toUpperCase()
                      : 'U'}
                </span>
                <span className="unified-user-name">{user.full_name || user.username}</span>
                <button
                  type="button"
                  className="unified-logout-btn"
                  onClick={handleLogout}
                  title="Đăng xuất tài khoản"
                >
                  Đăng xuất
                </button>
              </div>
            </div>
          ) : (
            <div className="unified-auth-slot not-logged-in">
              <button
                type="button"
                className="unified-login-btn"
                onClick={() => navigate('/login')}
                title="Đăng nhập tài khoản"
              >
                Đăng nhập
              </button>
              <button
                type="button"
                className="unified-register-btn"
                onClick={() => navigate('/register')}
                title="Tạo tài khoản mới"
              >
                Đăng ký
              </button>
            </div>
          )}
        </nav>
      </div>
    </header>
  )
}
