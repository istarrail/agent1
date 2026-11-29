import { lazy, Suspense } from "react";
import {
  NavLink,
  Navigate,
  Route,
  Routes,
  useLocation,
  useNavigate,
} from "react-router-dom";
import {
  Map,
  BookOpen,
  Route as RouteIcon,
  Sparkles,
  LogOut,
  Compass,
  UserRound,
  ArrowUpRight,
} from "lucide-react";
import { useApp } from "./context";
import AuthPage from "./pages/AuthPage";
import { PageHeader } from "./components";

const MapPage = lazy(() => import("./pages/MapPage"));
const PlansPage = lazy(() => import("./pages/PlansPage"));
const ChatPage = lazy(() => import("./pages/ChatPage"));
const TripsPage = lazy(() =>
  import("./pages/TripsPage").then((m) => ({ default: m.TripsPage })),
);
const TripDetailPage = lazy(() =>
  import("./pages/TripsPage").then((m) => ({ default: m.TripDetailPage })),
);

export default function App() {
  const { session, logout, geoError, reloadGeo } = useApp();
  const location = useLocation();
  const navigate = useNavigate();
  if (!session)
    return location.pathname === "/login" ? (
      <AuthPage />
    ) : (
      <Navigate to="/login" replace />
    );
  if (location.pathname === "/login") return <Navigate to="/map" replace />;
  const links = [
    { to: "/map", label: "足迹地图", icon: Map, caption: "探索你的世界" },
    {
      to: "/trips",
      label: "旅行手账",
      icon: BookOpen,
      caption: "收集沿途故事",
    },
    {
      to: "/plans",
      label: "行程与预算",
      icon: RouteIcon,
      caption: "期待下一次出发",
    },
    {
      to: "/assistant",
      label: "AI 旅行助手",
      icon: Sparkles,
      caption: "灵感随时在线",
    },
  ];
  return (
    <div className="app-shell">
      <aside className="sidebar">
        <NavLink className="brand" to="/map">
          <span className="brand-symbol">
            <Compass size={27} strokeWidth={1.5} />
          </span>
          <span>
            迹录<small>TRACORD / WEB</small>
          </span>
        </NavLink>
        <div className="nav-label">我的旅行空间</div>
        <nav aria-label="主导航">
          {links.map((item) => (
            <NavLink
              key={item.to}
              to={item.to}
              className={({ isActive }) =>
                `nav-item ${isActive ? "active" : ""}`
              }
            >
              <item.icon size={20} />
              <span>
                {item.label}
                <small>{item.caption}</small>
              </span>
              <span className="nav-indicator" />
            </NavLink>
          ))}
        </nav>
        <div className="sidebar-note">
          <span className="eyebrow">A LITTLE REMINDER</span>
          <p>
            世界很大，
            <br />
            留一点时间给出发。
          </p>
          <span className="drawn-route">· · · · · · · ↗</span>
        </div>
        <div className="sidebar-bottom">
          <NavLink className="user-link" to="/profile">
            <span className="avatar">
              {session.user.username.slice(0, 1).toUpperCase()}
            </span>
            <span>
              {session.user.username}
              <small>我的旅行档案</small>
            </span>
          </NavLink>
          <button
            className="icon-btn"
            aria-label="退出登录"
            title="退出登录"
            onClick={logout}
          >
            <LogOut size={18} />
          </button>
        </div>
      </aside>
      <main className="main-content">
        <div className="topbar">
          <span>
            个人旅行空间 <span>/</span>{" "}
            {links.find((l) => location.pathname.startsWith(l.to))?.label ||
              "我的档案"}
          </span>
          <NavLink
            to="/profile"
            className="topbar-profile"
            aria-label="我的档案"
          >
            <UserRound size={15} />
            {session.user.username}
          </NavLink>
          <span className="topbar-tag">
            <span /> 每一程，都值得记住
          </span>
        </div>
        {geoError && (
          <div className="error-panel" role="alert">
            城市名称数据加载失败。
            <button className="link" onClick={reloadGeo}>
              重试
            </button>
          </div>
        )}
        <Suspense
          fallback={
            <div className="loading" role="status">
              正在打开旅行空间…
            </div>
          }
        >
          <Routes>
            <Route path="/map" element={<MapPage key={session.user.id} />} />
            <Route
              path="/trips"
              element={<TripsPage key={session.user.id} />}
            />
            <Route
              path="/trips/:id"
              element={<TripDetailPage key={session.user.id} />}
            />
            <Route
              path="/plans"
              element={<PlansPage key={session.user.id} />}
            />
            <Route
              path="/assistant"
              element={<ChatPage key={session.user.id} />}
            />
            <Route
              path="/profile"
              element={
                <>
                  <PageHeader
                    eyebrow="MY PROFILE"
                    title="我的旅行档案"
                    description="关于你，以及正在继续的旅程。"
                  />
                  <section className="panel profile">
                    <UserRound size={44} />
                    <h2>{session.user.username}</h2>
                    <p>{session.user.email}</p>
                    <span className="chip">旅行者 #{session.user.id}</span>
                    <p className="muted">
                      登录信息保存在当前浏览器；AI 聊天记录按账号独立保存。
                      <br />
                      旅行、预算与笔记通过原后端持久化。
                    </p>
                    <button
                      className="btn secondary"
                      onClick={() => navigate("/trips")}
                    >
                      查看我的旅程 <ArrowUpRight size={16} />
                    </button>
                    <button className="link danger" onClick={logout}>
                      退出登录
                    </button>
                  </section>
                </>
              }
            />
            <Route path="*" element={<Navigate to="/map" replace />} />
          </Routes>
        </Suspense>
        <footer className="page-footer">
          迹录 TRACORD <span>把生活，写成一段旅程。</span>
        </footer>
      </main>
    </div>
  );
}
