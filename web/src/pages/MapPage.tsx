import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import L from "leaflet";
import {
  ArrowUpRight,
  MapPin,
  Search,
  Sparkles,
  Flag,
  Maximize2,
} from "lucide-react";
import { api, json } from "../api";
import { useApp, useResource } from "../context";
import { Confirm, Empty, PageHeader, Status } from "../components";
import type { CityGeo } from "../types";

export default function MapPage() {
  const { geo, geoError, cities, cityName, version, invalidate, notify } =
    useApp();
  const resource = useResource(async () => {
    const [lighted, trips] = await Promise.all([api.cities(), api.trips()]);
    return { lighted: lighted.adcode, trips: trips.trips };
  }, [version]);
  const [selected, setSelected] = useState("330100");
  const [search, setSearch] = useState("");
  const [filter, setFilter] = useState(false);
  const [busy, setBusy] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const [tileKey, setTileKey] = useState("");
  const [tileNotice, setTileNotice] = useState("");
  const mapHost = useRef<HTMLDivElement>(null);
  const map = useRef<L.Map | null>(null);
  const lighted = resource.data?.lighted || [];
  const isLighted = lighted.includes(selected);
  useEffect(() => {
    let alive = true;
    json<{ key: string }>("/user/map/key")
      .then((data) => {
        if (alive && data.key) setTileKey(data.key);
        else if (alive)
          setTileNotice(
            "当前显示城市边界地图；配置天地图 Key 后可显示道路底图。",
          );
      })
      .catch(() => {
        if (alive)
          setTileNotice("底图服务暂不可用，城市边界与足迹功能仍可使用。");
      });
    return () => {
      alive = false;
    };
  }, []);
  useEffect(() => {
    if (!mapHost.current) return;
    const instance = L.map(mapHost.current, {
      center: [34, 106],
      zoom: 4,
      minZoom: 3,
      maxZoom: 13,
      zoomControl: false,
      preferCanvas: true,
    });
    L.control.zoom({ position: "bottomright" }).addTo(instance);
    instance.attributionControl.addAttribution("城市边界：原项目 GeoJSON");
    map.current = instance;
    const observer = new ResizeObserver(() => instance.invalidateSize());
    observer.observe(mapHost.current);
    return () => {
      observer.disconnect();
      instance.remove();
      map.current = null;
    };
  }, []);
  useEffect(() => {
    if (!map.current || !tileKey) return;
    const layers = ["vec_w", "cva_w"].map((type) =>
      L.tileLayer(
        `https://t{s}.tianditu.gov.cn/DataServer?T=${type}&x={x}&y={y}&l={z}&tk=${encodeURIComponent(tileKey)}`,
        {
          subdomains: ["0", "1", "2", "3"],
          attribution: "© 天地图",
          maxZoom: 18,
        },
      ),
    );
    layers.forEach((layer) => {
      layer.on("tileerror", () =>
        setTileNotice("部分底图未加载，请检查地图 Key、域名权限或网络。"),
      );
      layer.addTo(map.current!);
    });
    return () => {
      layers.forEach((layer) => layer.remove());
    };
  }, [tileKey]);
  const codes = lighted.join(",");
  useEffect(() => {
    if (!map.current || !geo) return;
    const layer = L.geoJSON(geo as CityGeo, {
      style: (feature) => {
        const code = String(feature?.properties?.gb || "").slice(-6);
        return {
          color: code === selected ? "#d78b4a" : "#7c9d8b",
          weight: code === selected ? 2 : 0.6,
          fillColor:
            code === selected
              ? "#e8ba79"
              : lighted.includes(code)
                ? "#3f8061"
                : "#e4ebe0",
          fillOpacity:
            code === selected
              ? 0.8
              : lighted.includes(code)
                ? 0.8
                : tileKey
                  ? 0.2
                  : 0.9,
        };
      },
      onEachFeature: (feature, shape) => {
        const code = String(feature.properties?.gb || "").slice(-6);
        const label = document.createElement("span");
        label.textContent = String(feature.properties?.name || code);
        const major = [
          "110000",
          "310000",
          "440100",
          "510100",
          "420100",
          "610100",
          "530100",
          "650100",
          "230100",
        ];
        shape.bindTooltip(
          label,
          major.includes(code) && !tileKey
            ? {
                permanent: true,
                direction: "center",
                className: "city-map-label",
              }
            : { sticky: true },
        );
        shape.on("click", () => setSelected(code));
        shape.on("contextmenu", (e) => {
          L.DomEvent.preventDefault(e.originalEvent);
          setSelected(code);
        });
      },
    }).addTo(map.current);
    return () => {
      layer.remove();
    };
  }, [geo, codes, selected, tileKey]);
  function focus(code: string) {
    setSelected(code);
    const feature = geo?.features.find(
      (f) => String(f.properties?.gb || "").slice(-6) === code,
    );
    if (feature && map.current)
      map.current.fitBounds(L.geoJSON(feature).getBounds(), {
        maxZoom: 7,
        padding: [35, 35],
        animate: false,
      });
  }
  const matched = cities.filter(
    (c) =>
      c.name.includes(search.trim()) && (!filter || lighted.includes(c.code)),
  );
  async function light() {
    if (busy || !selected) return;
    setBusy(true);
    try {
      await api.light(selected);
      invalidate();
      notify(`${cityName(selected)}已点亮，旅行记录已创建`);
    } catch (e) {
      notify(e instanceof Error ? e.message : "点亮失败", true);
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      <PageHeader
        eyebrow="YOUR WORLD, ONE CITY AT A TIME"
        title="走过的地方，都是故事"
        description="点亮一座城市，收藏一段属于你的回忆。"
        action={
          <Link className="btn" to="/assistant">
            <Sparkles size={17} />
            规划下一程
          </Link>
        }
      />
      <Status
        loading={resource.loading}
        error={resource.error}
        retry={resource.reload}
      />
      <section className="stats-row">
        <div className="stat">
          <span>已点亮城市</span>
          <strong>
            {resource.data ? String(lighted.length).padStart(2, "0") : "—"}
            <small>座</small>
          </strong>
          <MapPin />
        </div>
        <div className="stat">
          <span>旅行记录</span>
          <strong>
            {resource.data
              ? String(resource.data.trips.length).padStart(2, "0")
              : "—"}
            <small>段</small>
          </strong>
          <Flag />
        </div>
        <div className="stat stat-note">
          <span>下一站，值得期待</span>
          <p>把向往的地方，变成走过的路。</p>
          <Link to="/plans">
            写下旅行计划 <ArrowUpRight size={15} />
          </Link>
        </div>
      </section>
      <section className="map-layout">
        <div className="map-card panel">
          <div className="section-heading">
            <h2>我的足迹地图</h2>
            <span className="legend">
              <i />
              已点亮 <i className="unvisited" />
              待探索
            </span>
          </div>
          <div className="map-wrapper">
            <div
              ref={mapHost}
              className="map-host"
              aria-label="中国城市足迹交互地图"
            />
            <button
              className="map-reset"
              aria-label="重置地图视角"
              title="全国视角"
                onClick={() => map.current?.stop().setView([34, 106], 4, { animate: false })}
            >
              <Maximize2 size={17} />
            </button>
            <div className="map-caption">点击城市，发现你的下一段旅程</div>
            {!geo && (
              <div className="map-loading">
                {geoError || "正在加载城市边界…"}
              </div>
            )}
          </div>
          {tileNotice && <p className="map-notice">{tileNotice}</p>}
        </div>
        <aside className="city-panel panel">
          <span className="eyebrow">DESTINATION / 目的地</span>
          <div className="city-title">
            <h2>{cityName(selected)}</h2>
            <span className={`chip ${isLighted ? "green" : ""}`}>
              {isLighted ? "已点亮" : "待探索"}
            </span>
          </div>
          <p className="muted">
            {isLighted
              ? "有些城市，去过一次就会一直记得。"
              : "下一段故事，也许就从这里开始。"}
          </p>
          <div className="city-actions">
            <button
              className={`btn ${isLighted ? "secondary" : ""}`}
              disabled={busy || resource.loading || !!resource.error || !geo}
              onClick={() => (isLighted ? setConfirm(true) : light())}
            >
              <MapPin size={16} />
              {busy ? "点亮中…" : isLighted ? "取消点亮" : "点亮这座城市"}
            </button>
            <Link className="btn secondary" to={`/trips?city=${selected}`}>
              查看旅行记录 <ArrowUpRight size={16} />
            </Link>
            <Link className="text-link" to={`/plans?city=${selected}`}>
              为这里写一份计划 <ArrowUpRight size={15} />
            </Link>
          </div>
          <hr />
          <div className="section-heading">
            <h3>寻找城市</h3>
            <button
              className={`chip ${filter ? "green" : ""}`}
              onClick={() => setFilter((v) => !v)}
            >
              {filter ? "已点亮" : "全部城市"}
            </button>
          </div>
          <label className="search-box">
            <Search size={16} />
            <input
              aria-label="搜索城市"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="输入城市名称…"
            />
          </label>
          <div className="city-list">
            {matched.slice(0, search ? 100 : 30).map((city) => (
              <button
                key={city.code}
                className={city.code === selected ? "selected" : ""}
                onClick={() => focus(city.code)}
              >
                <span>
                  <MapPin size={14} />
                  {city.name}
                </span>
                <span>{lighted.includes(city.code) ? "●" : "↗"}</span>
              </button>
            ))}
            {!matched.length && (
              <Empty
                title="没有找到城市"
                description={
                  filter
                    ? "还没有点亮的城市，切换为全部城市看看。"
                    : "试试其他城市名称。"
                }
              />
            )}
          </div>
        </aside>
      </section>
      {confirm && (
        <Confirm
          title={`取消点亮${cityName(selected)}？`}
          description="原后端会同时移除该城市的旅行记录；如有账单或笔记，需先处理这些记录。"
          close={() => setConfirm(false)}
          onConfirm={async () => {
            await api.unlight(selected);
            invalidate();
            notify("已取消点亮");
          }}
        />
      )}
    </>
  );
}
