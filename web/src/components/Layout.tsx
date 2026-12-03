import { useEffect, useRef, useState } from "react";
import { NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import { useGetIdentity } from "@refinedev/core";
import { authProvider } from "../authProvider";
import { useWuxing } from "../wuxing";
import type { OpcUser } from "../types";
import AssistantWidget from "./AssistantWidget";
import { WuxingBadge, WuxingLogo } from "./WuxingLogo";

// 主导航顺序：总览 → 热点 → 素材 → 加工厂 → 成品仓库 → 知识库 → 消息中心 → 运维监控
// 消息中心与运维监控在末尾动态追加（前者仅老板可见）
const PRIMARY_NAV = [
  { to: "/", label: "总览", end: true },
  { to: "/hotspots", label: "热点" },
  { to: "/materials", label: "素材" },
  { to: "/factory", label: "加工厂" },
  { to: "/works", label: "成品仓库" },
  { to: "/knowledge", label: "知识库" },
];

export function Layout() {
  const { data: identity } = useGetIdentity<OpcUser>();
  const wx = useWuxing();
  const location = useLocation();
  const navigate = useNavigate();
  const [menuOpen, setMenuOpen] = useState(false);
  const menuRef = useRef<HTMLDivElement>(null);
  // 统一消息只对老板开放，后端 /api/chat/* 对其他角色返回 403，这里同步隐藏入口
  const isOwner = String(identity?.role ?? "").includes("老板");
  const isScene =
    location.pathname.startsWith("/office") || location.pathname.startsWith("/meeting");

  const displayName = identity?.name ?? identity?.user ?? "未登录";
  const initial = displayName.slice(0, 1).toUpperCase();

  // 点击菜单外部 / 切换路由时收起下拉
  useEffect(() => {
    const onDown = (e: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) setMenuOpen(false);
    };
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, []);
  useEffect(() => setMenuOpen(false), [location.pathname]);

  const handleLogout = async () => {
    await authProvider.logout({});
    window.location.assign("/app/login");
  };

  const navItems = [...PRIMARY_NAV];
  if (isOwner) navItems.push({ to: "/messages", label: "消息中心", end: false });
  navItems.push({ to: "/ops", label: "运维监控", end: false });

  return (
    <div className="app">
      <header className="topbar">
        <div className="topbar-inner">
          <NavLink to="/" className="brand-block" aria-label="同心元首页">
            <WuxingLogo element={wx.element} size={42} className="brand-logo" />
            <span className="brand-text">
              <b>同心元</b>
              <small>A2A 服务体系</small>
            </span>
          </NavLink>

          <nav className="nav nav-main" aria-label="主导航">
            {navItems.map((item) => (
              <NavLink key={item.to} to={item.to} end={item.end}>
                {item.label}
              </NavLink>
            ))}
          </nav>

          <nav className="nav nav-extra" aria-label="场景入口">
            <span className="nav-divider" aria-hidden="true" />
            {/* 办公室改为从会议室进入，此处让位给工具箱（单技能手工验证） */}
            <NavLink to="/toolbox" className="nav-icon-btn" title="工具箱">
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94l-3.76 3.76z" />
              </svg>
            </NavLink>
            <NavLink to="/meeting" className="nav-icon-btn" title="会议室">
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2" />
                <circle cx="9" cy="7" r="4" />
                <path d="M23 21v-2a4 4 0 0 0-3-3.87" />
                <path d="M16 3.13a4 4 0 0 1 0 7.75" />
              </svg>
            </NavLink>
          </nav>

          <WuxingBadge />

          <div className="userbox" ref={menuRef}>
            <button
              type="button"
              className="user-entry"
              title="个人菜单（基本信息 / 组织配置 / GEO 配置 / 退出登录）"
              aria-haspopup="menu"
              aria-expanded={menuOpen}
              onClick={() => setMenuOpen((v) => !v)}
            >
              {identity?.avatar ? (
                <img className="user-avatar-img" src={identity.avatar} alt="" />
              ) : (
                <span className="user-avatar" aria-hidden="true">{initial}</span>
              )}
              <span className="user-meta">
                <b>{displayName}</b>
                <small>{identity?.role || "成员"}</small>
              </span>
              <span className="user-caret" aria-hidden="true">▾</span>
            </button>
            {menuOpen && (
              <div className="user-menu" role="menu">
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => { setMenuOpen(false); navigate("/account"); }}
                >
                  个人信息
                </button>
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => { setMenuOpen(false); navigate("/account/assets"); }}
                >
                  数据资产
                </button>
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => { setMenuOpen(false); navigate("/account/settings"); }}
                >
                  系统配置
                </button>
                <div className="user-menu-sep" aria-hidden="true" />
                {isOwner && (
                  <>
                    <button
                      type="button"
                      role="menuitem"
                      onClick={() => { setMenuOpen(false); navigate("/models"); }}
                    >
                      模型管理
                    </button>
                    <button
                      type="button"
                      role="menuitem"
                      onClick={() => { setMenuOpen(false); navigate("/org"); }}
                    >
                      组织配置
                    </button>
                    <button
                      type="button"
                      role="menuitem"
                      onClick={() => { setMenuOpen(false); navigate("/geo"); }}
                    >
                      GEO 配置
                    </button>
                  </>
                )}
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => { setMenuOpen(false); navigate("/account/help"); }}
                >
                  帮助
                </button>
                <button type="button" role="menuitem" className="user-menu-danger"
                        onClick={() => void handleLogout()}>
                  退出
                </button>
              </div>
            )}
          </div>
        </div>
      </header>
      <main className={isScene ? "content content-scene" : "content"}>
        <Outlet />
      </main>
      {isOwner && <AssistantWidget />}
    </div>
  );
}
