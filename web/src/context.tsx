import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { api, getSession, setSession } from "./api";
import type { City, CityGeo, Session } from "./types";

interface AppContext {
  session: Session | null;
  logout: () => void;
  cities: City[];
  geo: CityGeo | null;
  geoError: string;
  reloadGeo: () => void;
  cityName: (code: string) => string;
  categories: Record<string, string>;
  notify: (message: string, error?: boolean) => void;
  version: number;
  invalidate: () => void;
}
const Context = createContext<AppContext>(null!);
export const useApp = () => useContext(Context);
export function AppProvider({ children }: { children: ReactNode }) {
  const [session, changeSession] = useState(getSession);
  const [geo, setGeo] = useState<CityGeo | null>(null);
  const [geoError, setGeoError] = useState("");
  const [geoVersion, reload] = useState(0);
  const [version, update] = useState(0);
  const [categories, setCategories] = useState<Record<string, string>>({
    1: "交通",
    2: "餐饮",
    3: "购物",
    4: "住宿",
    5: "娱乐",
    6: "其他",
  });
  const [toast, setToast] = useState<{
    message: string;
    error: boolean;
  } | null>(null);
  const notify = useCallback(
    (message: string, error = false) => setToast({ message, error }),
    [],
  );
  useEffect(() => {
    const listener = () => changeSession(getSession());
    window.addEventListener("session-change", listener);
    window.addEventListener("storage", listener);
    return () => {
      window.removeEventListener("session-change", listener);
      window.removeEventListener("storage", listener);
    };
  }, []);
  useEffect(() => {
    const controller = new AbortController();
    setGeoError("");
    fetch("/data/china-cities.geojson", { signal: controller.signal })
      .then((r) => {
        if (!r.ok) throw new Error("城市数据加载失败");
        return r.json();
      })
      .then((value) =>
        setGeo({
          ...value,
          type: "FeatureCollection",
          features: value.features.map((f: CityGeo["features"][number]) => ({
            ...f,
            type: "Feature",
          })),
        }),
      )
      .catch((e) => {
        if (!controller.signal.aborted) setGeoError(String(e.message));
      });
    return () => controller.abort();
  }, [geoVersion]);
  useEffect(() => {
    if (!session) return;
    let active = true;
    api
      .categories()
      .then((data) => {
        if (active) setCategories(data);
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, [session?.user.id]);
  useEffect(() => {
    if (toast) {
      const timer = setTimeout(() => setToast(null), 5500);
      return () => clearTimeout(timer);
    }
  }, [toast]);
  const cities: City[] = geo
    ? geo.features
        .map((f) => ({
          code: String(f.properties?.gb || "").slice(-6),
          name: String(f.properties?.name || "").replace(/市$/, ""),
        }))
        .filter((c) => c.code.length === 6)
        .sort((a, b) => a.name.localeCompare(b.name, "zh-CN"))
    : [];
  return (
    <Context.Provider
      value={{
        session,
        logout: () => setSession(null),
        geo,
        geoError,
        reloadGeo: () => reload((n) => n + 1),
        cities,
        cityName: (code) => cities.find((c) => c.code === code)?.name || code,
        categories,
        notify,
        version,
        invalidate: () => update((v) => v + 1),
      }}
    >
      {children}
      {toast && (
        <div
          className={`toast ${toast.error ? "error" : ""}`}
          role={toast.error ? "alert" : "status"}
        >
          <span>{toast.message}</span>
          <button aria-label="关闭提示" onClick={() => setToast(null)}>
            ×
          </button>
        </div>
      )}
    </Context.Provider>
  );
}

export function useResource<T>(load: () => Promise<T>, deps: unknown[]) {
  const [data, setData] = useState<T>();
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [retry, setRetry] = useState(0);
  const loader = useRef(load);
  loader.current = load;
  useEffect(() => {
    let alive = true;
    setLoading(true);
    setError("");
    setData(undefined);
    loader
      .current()
      .then((value) => {
        if (alive) setData(value);
      })
      .catch((e) => {
        if (alive) setError(e instanceof Error ? e.message : "加载失败");
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [...deps, retry]);
  return { data, error, loading, reload: () => setRetry((n) => n + 1) };
}
