import {
  useEffect,
  useId,
  useRef,
  useState,
  type FormEvent,
  type ReactNode,
} from "react";
import {
  MapPin,
  Plus,
  X,
  Compass,
  LoaderCircle,
  ArrowUpRight,
} from "lucide-react";
import { useApp } from "./context";

export const money = (value: string | number) =>
  new Intl.NumberFormat("zh-CN", {
    style: "currency",
    currency: "CNY",
    maximumFractionDigits: 2,
  }).format(Number(value));
export const date = (value: string) =>
  new Date(value).toLocaleDateString("zh-CN", {
    year: "numeric",
    month: "short",
    day: "numeric",
  });
export function PageHeader({
  eyebrow,
  title,
  description,
  action,
}: {
  eyebrow: string;
  title: string;
  description: string;
  action?: ReactNode;
}) {
  return (
    <header className="page-header">
      <div>
        <span className="eyebrow">{eyebrow}</span>
        <h1>
          {title}
          <span className="title-dot">.</span>
        </h1>
        <p>{description}</p>
      </div>
      {action}
    </header>
  );
}
export function Empty({
  title = "还没有记录",
  description = "从一次新的旅程开始，慢慢收集属于你的故事。",
  action,
}: {
  title?: string;
  description?: string;
  action?: ReactNode;
}) {
  return (
    <div className="empty">
      <Compass size={38} strokeWidth={1.2} />
      <h3>{title}</h3>
      <p>{description}</p>
      {action}
    </div>
  );
}
export function Status({
  loading,
  error,
  retry,
}: {
  loading: boolean;
  error: string;
  retry: () => void;
}) {
  return loading ? (
    <div className="loading" role="status">
      <LoaderCircle className="spin" size={22} /> 正在整理旅程…
    </div>
  ) : error ? (
    <div className="error-panel" role="alert">
      <p>{error}</p>
      <button className="btn secondary" onClick={retry}>
        重新加载
      </button>
    </div>
  ) : null;
}
export function CitySelect({
  value,
  onChange,
  required = true,
  label = "选择城市",
}: {
  value: string;
  onChange: (code: string) => void;
  required?: boolean;
  label?: string;
}) {
  const { cities, geoError, reloadGeo } = useApp();
  const listId = useId();
  const name = cities.find((c) => c.code === value)?.name || "";
  const [search, setSearch] = useState(name);
  const lastValue = useRef(value);
  useEffect(() => {
    if (lastValue.current !== value || (!search && name)) setSearch(name);
    lastValue.current = value;
  }, [value, name]);
  return (
    <label className="field">
      {label}
      <input
        aria-label={label}
        list={listId}
        value={search}
        placeholder="输入城市名选择，例如 杭州"
        required={required}
        onChange={(e) => {
          setSearch(e.target.value);
          const code =
            cities.find(
              (c) => c.name === e.target.value || c.code === e.target.value,
            )?.code || "";
          lastValue.current = code;
          onChange(code);
        }}
      />
      <datalist id={listId}>
        {cities.map((c) => (
          <option key={c.code} value={c.name}>
            {c.code}
          </option>
        ))}
      </datalist>
      {search && !value && <small>请从城市列表中选择一个城市</small>}
      {geoError && (
        <button type="button" className="link danger" onClick={reloadGeo}>
          城市列表加载失败，点击重试
        </button>
      )}
    </label>
  );
}
export function Modal({
  title,
  children,
  close,
}: {
  title: string;
  children: ReactNode;
  close: () => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  useEffect(() => {
    const dialog = ref.current!;
    dialog.showModal();
    const cancel = (e: Event) => {
      e.preventDefault();
      close();
    };
    dialog.addEventListener("cancel", cancel);
    return () => {
      dialog.removeEventListener("cancel", cancel);
      dialog.close();
    };
  }, []);
  return (
    <dialog
      ref={ref}
      className="modal"
      aria-labelledby={titleId}
      onClick={(e) => {
        if (e.target === ref.current) close();
      }}
    >
      <header>
        <h2 id={titleId}>{title}</h2>
        <button className="icon-btn" aria-label="关闭弹窗" onClick={close}>
          <X size={20} />
        </button>
      </header>
      {children}
    </dialog>
  );
}
export function Confirm({
  title,
  description,
  onConfirm,
  close,
}: {
  title: string;
  description: string;
  onConfirm: () => Promise<unknown>;
  close: () => void;
}) {
  return (
    <Modal title={title} close={close}>
      <ActionForm
        action={async () => {
          await onConfirm();
          close();
        }}
        submit="确认删除"
        danger
      >
        <p className="muted">{description}</p>
        <p className="hint">删除后无法通过页面恢复，请确认操作对象。</p>
      </ActionForm>
    </Modal>
  );
}
export function ActionForm({
  action,
  children,
  submit = "保存",
  danger = false,
}: {
  action: () => Promise<unknown>;
  children: ReactNode;
  submit?: string;
  danger?: boolean;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const lock = useRef(false);
  async function send(e: FormEvent) {
    e.preventDefault();
    if (lock.current) return;
    lock.current = true;
    setBusy(true);
    setError("");
    try {
      await action();
    } catch (e) {
      setError(e instanceof Error ? e.message : "操作失败");
    } finally {
      lock.current = false;
      setBusy(false);
    }
  }
  return (
    <form onSubmit={send} className="action-form">
      <fieldset disabled={busy}>
        {children}
        {error && (
          <p role="alert" className="form-error">
            {error}
          </p>
        )}
        <div className="form-footer">
          <button
            type="submit"
            className={`btn ${danger ? "danger-fill" : ""}`}
            disabled={busy}
          >
            {busy ? (
              <LoaderCircle className="spin" size={17} />
            ) : (
              <ArrowUpRight size={17} />
            )}{" "}
            {busy ? "处理中…" : submit}
          </button>
        </div>
      </fieldset>
    </form>
  );
}
export function CategoryFields({
  category,
  setCategory,
  custom,
  setCustom,
}: {
  category: number;
  setCategory: (n: number) => void;
  custom: string;
  setCustom: (s: string) => void;
}) {
  const { categories } = useApp();
  return (
    <>
      <label className="field">
        分类
        <select
          aria-label="分类"
          value={category}
          onChange={(e) => setCategory(Number(e.target.value))}
        >
          {Object.entries(categories).map(([k, v]) => (
            <option value={k} key={k}>
              {v}
            </option>
          ))}
        </select>
      </label>
      {category === 6 && (
        <label className="field">
          自定义分类
          <input
            value={custom}
            maxLength={50}
            onChange={(e) => setCustom(e.target.value)}
            placeholder="可选，例如 旅行保险"
          />
        </label>
      )}
    </>
  );
}
export function NewButton({
  children,
  onClick,
}: {
  children: ReactNode;
  onClick: () => void;
}) {
  return (
    <button className="btn" onClick={onClick}>
      <Plus size={17} />
      {children}
    </button>
  );
}
export function CityBadge({ children }: { children: ReactNode }) {
  return (
    <span className="city-badge">
      <MapPin size={13} />
      {children}
    </span>
  );
}
