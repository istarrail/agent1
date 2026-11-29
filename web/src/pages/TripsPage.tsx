import { useState } from "react";
import {
  Link,
  useNavigate,
  useParams,
  useSearchParams,
} from "react-router-dom";
import {
  ArrowLeft,
  ArrowUpRight,
  CalendarDays,
  Pencil,
  Trash2,
  BookOpen,
  Wallet,
  Search,
} from "lucide-react";
import { api } from "../api";
import { useApp, useResource } from "../context";
import {
  ActionForm,
  CategoryFields,
  CityBadge,
  CitySelect,
  Confirm,
  date,
  Empty,
  Modal,
  money,
  NewButton,
  PageHeader,
  Status,
} from "../components";
import type { Bill, Note, Trip } from "../types";

function TripForm({ close }: { close: () => void }) {
  const [code, setCode] = useState("");
  const { invalidate, notify } = useApp();
  return (
    <Modal title="记录一段新旅程" close={close}>
      <ActionForm
        submit="创建旅行记录"
        action={async () => {
          if (!code) throw new Error("请选择有效城市");
          await api.addTrip(code);
          invalidate();
          notify("旅行记录已创建");
          close();
        }}
      >
        <CitySelect value={code} onChange={setCode} />
        <p className="hint">
          同一座城市可以记录多次旅行。点亮地图则会自动创建一条旅行记录。
        </p>
      </ActionForm>
    </Modal>
  );
}
export function TripsPage() {
  const { version, cityName } = useApp();
  const [params, setParams] = useSearchParams();
  const city = params.get("city") || "";
  const [search, setSearch] = useState("");
  const [sort, setSort] = useState("time");
  const [create, setCreate] = useState(false);
  const resource = useResource(async () => {
    const { trips } = await api.trips();
    // 限制并发，避免用户有较多旅行时瞬间向原后端发送大量请求。
    const rows: {
      trip: Trip;
      total: number;
      notes: Note[];
      failed: boolean;
    }[] = [];
    for (let i = 0; i < trips.length; i += 4) {
      rows.push(
        ...(await Promise.all(
          trips.slice(i, i + 4).map(async (trip) => {
            const [bills, notes] = await Promise.allSettled([
              api.bills(trip.id),
              api.notes(trip.id),
            ]);
            return {
              trip,
              total:
                bills.status === "fulfilled"
                  ? bills.value.bills.reduce((s, b) => s + Number(b.amount), 0)
                  : 0,
              notes: notes.status === "fulfilled" ? notes.value.notes : [],
              failed:
                bills.status === "rejected" || notes.status === "rejected",
            };
          }),
        )),
      );
    }
    return rows;
  }, [version]);
  const rows = (resource.data || [])
    .filter(
      (r) =>
        (!city || r.trip.adcode === city) &&
        cityName(r.trip.adcode).includes(search.trim()),
    )
    .sort((a, b) =>
      sort === "cost"
        ? b.total - a.total
        : new Date(b.trip.create_time).getTime() -
          new Date(a.trip.create_time).getTime(),
    );
  return (
    <>
      <PageHeader
        eyebrow="A JOURNAL OF YOUR JOURNEYS"
        title="旅行，值得好好记录"
        description="把沿途的风景、花费与小确幸，都放进这本手账。"
        action={<NewButton onClick={() => setCreate(true)}>新建旅行</NewButton>}
      />
      <div className="toolbar">
        <label className="search-box">
          <Search size={17} />
          <input
            aria-label="搜索旅行城市"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="搜索旅行城市…"
          />
        </label>
        <div className="toolbar-right">
          {city && (
            <button className="chip green" onClick={() => setParams({})}>
              {cityName(city)} ×
            </button>
          )}
          <select
            aria-label="旅行排序"
            value={sort}
            onChange={(e) => setSort(e.target.value)}
          >
            <option value="time">最近旅行优先</option>
            <option value="cost">花费从高到低</option>
          </select>
          <span className="muted">{rows.length} 段旅程</span>
        </div>
      </div>
      <Status
        loading={resource.loading}
        error={resource.error}
        retry={resource.reload}
      />
      {!resource.loading &&
        !resource.error &&
        (!rows.length ? (
          <div className="panel">
            <Empty
              title={
                search || city ? "没有符合条件的旅程" : "第一段故事，等你写下"
              }
              action={
                <NewButton onClick={() => setCreate(true)}>
                  记录一次旅行
                </NewButton>
              }
            />
          </div>
        ) : (
          <div className="trip-grid">
            {rows.map(({ trip, total, notes, failed }, index) => (
              <Link
                to={`/trips/${trip.id}`}
                key={trip.id}
                className="trip-card panel"
              >
                <div className={`trip-cover cover-${index % 4}`}>
                  <span className="cover-coordinate">
                    {trip.adcode} / CHINA
                  </span>
                  <span className="cover-city">{cityName(trip.adcode)}</span>
                  <span className="cover-arrow">
                    <ArrowUpRight size={24} />
                  </span>
                </div>
                <div className="trip-card-body">
                  <CityBadge>{cityName(trip.adcode)}</CityBadge>
                  <h2>
                    {cityName(trip.adcode)} · 第 {trip.id} 次旅程
                  </h2>
                  <span className="muted small">
                    <CalendarDays size={14} />
                    {date(trip.create_time)}
                  </span>
                  <p className="note-excerpt">
                    {failed
                      ? "部分摘要未加载，进入详情查看或重试。"
                      : notes[0]?.content ||
                        "还没有写下笔记，留住这趟旅程的第一段回忆吧。"}
                  </p>
                  <div className="card-bottom">
                    <span>
                      <Wallet size={15} />
                      旅行花费
                    </span>
                    <strong>{failed ? "待确认" : money(total)}</strong>
                    <span className="muted">{notes.length} 篇笔记</span>
                  </div>
                </div>
              </Link>
            ))}
          </div>
        ))}
      {create && <TripForm close={() => setCreate(false)} />}
    </>
  );
}

function BillForm({
  tripId,
  bill,
  close,
}: {
  tripId: number;
  bill?: Bill;
  close: () => void;
}) {
  const { invalidate, notify } = useApp();
  const [amount, setAmount] = useState(String(bill?.amount || ""));
  const [category, setCategory] = useState(bill?.category || 1);
  const [custom, setCustom] = useState(bill?.custom_category || "");
  return (
    <Modal title={bill ? "修改这笔花费" : "记一笔旅行花费"} close={close}>
      <ActionForm
        action={async () => {
          if (Number(amount) <= 0) throw new Error("金额必须大于零");
          await api.saveBill(
            {
              trip_id: tripId,
              amount,
              category,
              custom_category: category === 6 ? custom || null : null,
            },
            bill?.id,
          );
          invalidate();
          notify(bill ? "账单已更新" : "账单已添加");
          close();
        }}
      >
        <label className="field">
          金额（元）
          <input
            type="number"
            inputMode="decimal"
            min="0.01"
            step="0.01"
            required
            value={amount}
            onChange={(e) => setAmount(e.target.value)}
            placeholder="0.00"
          />
        </label>
        <CategoryFields
          category={category}
          setCategory={setCategory}
          custom={custom}
          setCustom={setCustom}
        />
      </ActionForm>
    </Modal>
  );
}
export function TripDetailPage() {
  const { id } = useParams();
  const navigate = useNavigate();
  const { version, invalidate, notify, cityName, categories } = useApp();
  const [billForm, setBillForm] = useState<Bill | "new" | null>(null);
  const [noteForm, setNoteForm] = useState(false);
  const [noteText, setNoteText] = useState("");
  const [confirm, setConfirm] = useState<{
    title: string;
    description: string;
    action: () => Promise<unknown>;
  } | null>(null);
  const resource = useResource(async () => {
    if (!id || !/^\d+$/.test(id)) throw new Error("旅行编号无效");
    const trip = await api.trip(Number(id));
    const [bills, notes, budgets] = await Promise.all([
      api.bills(trip.id),
      api.notes(trip.id),
      api.budgets(),
    ]);
    return {
      trip,
      bills: bills.bills,
      notes: notes.notes,
      budgets: budgets.budgets.filter((b) => b.adcode === trip.adcode),
    };
  }, [id, version]);
  const data = resource.data;
  const total = data?.bills.reduce((s, b) => s + Number(b.amount), 0) || 0;
  const budget = data?.budgets.reduce((s, b) => s + Number(b.amount), 0) || 0;
  const remove = (
    title: string,
    description: string,
    action: () => Promise<unknown>,
  ) => setConfirm({ title, description, action });
  return (
    <>
      <Link to="/trips" className="back-link">
        <ArrowLeft size={16} />
        返回旅行手账
      </Link>
      <PageHeader
        eyebrow="TRAVEL JOURNAL"
        title={data ? `${cityName(data.trip.adcode)}旅行手账` : "旅行详情"}
        description={
          data
            ? `出发于 ${date(data.trip.create_time)} · 记录编号 #${data.trip.id}`
            : "正在翻开你的旅行记录。"
        }
        action={
          data && (
            <button
              className="btn secondary danger"
              onClick={() =>
                remove(
                  "删除这段旅行？",
                  "请先删除旅行下的账单和笔记，原后端会阻止删除含有关联记录的旅行。",
                  async () => {
                    await api.deleteTrip(data.trip.id);
                    navigate("/trips");
                    // 列表挂载时会重新加载；此处刷新会让旧详情页重取已删除资源。
                  },
                )
              }
            >
              <Trash2 size={16} />
              删除旅行
            </button>
          )
        }
      />
      <Status
        loading={resource.loading}
        error={resource.error}
        retry={resource.reload}
      />
      {data && (
        <>
          <div className="stats-row">
            <div className="stat">
              <span>本次旅行花费</span>
              <strong>{money(total)}</strong>
              <Wallet />
            </div>
            <div className="stat">
              <span>城市总预算</span>
              <strong>{budget ? money(budget) : "未设置"}</strong>
              <Link to={`/plans?city=${data.trip.adcode}`}>管理预算 ↗</Link>
            </div>
            <div className="stat">
              <span>收集的回忆</span>
              <strong>
                {data.notes.length}
                <small>篇笔记</small>
              </strong>
              <BookOpen />
            </div>
          </div>
          <div className="detail-grid">
            <section className="panel">
              <div className="section-heading">
                <div>
                  <span className="eyebrow">EXPENSES</span>
                  <h2>旅行账本</h2>
                </div>
                <NewButton onClick={() => setBillForm("new")}>记一笔</NewButton>
              </div>
              {data.bills.length ? (
                <>
                  <div className="category-bars">
                    {Object.entries(categories).map(([key, label]) => {
                      const sum = data.bills
                        .filter((b) => b.category === Number(key))
                        .reduce((s, b) => s + Number(b.amount), 0);
                      return (
                        sum > 0 && (
                          <div key={key}>
                            <span>{label}</span>
                            <div className="progress">
                              <i
                                style={{
                                  width: `${total ? (sum / total) * 100 : 0}%`,
                                }}
                              />
                            </div>
                            <strong>{money(sum)}</strong>
                          </div>
                        )
                      );
                    })}
                  </div>
                  <div className="table-scroll">
                    <table>
                      <thead>
                        <tr>
                          <th>分类</th>
                          <th>金额</th>
                          <th>操作</th>
                        </tr>
                      </thead>
                      <tbody>
                        {data.bills.map((bill) => (
                          <tr key={bill.id}>
                            <td>
                              <span className="chip">
                                {(bill.category === 6 &&
                                  bill.custom_category) ||
                                  categories[bill.category]}
                              </span>
                            </td>
                            <td className="amount">{money(bill.amount)}</td>
                            <td>
                              <div className="row-actions">
                                <button
                                  className="icon-btn"
                                  aria-label={`修改账单 ${bill.id}`}
                                  onClick={() => setBillForm(bill)}
                                >
                                  <Pencil size={16} />
                                </button>
                                <button
                                  className="icon-btn danger"
                                  aria-label={`删除账单 ${bill.id}`}
                                  onClick={() =>
                                    remove(
                                      "删除这笔账单？",
                                      `${money(bill.amount)} · ${categories[bill.category]}`,
                                      async () => {
                                        await api.deleteBill(bill.id);
                                        invalidate();
                                      },
                                    )
                                  }
                                >
                                  <Trash2 size={16} />
                                </button>
                              </div>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                  <div className="section-foot">
                    <span className="muted">
                      共 {data.bills.length} 笔 · {money(total)}
                    </span>
                    <button
                      className="link danger"
                      onClick={() =>
                        remove(
                          "清空本次旅行账单？",
                          `将删除本次旅行的全部 ${data.bills.length} 笔账单，总计 ${money(total)}。`,
                          async () => {
                            await api.clearBills(data.trip.id);
                            invalidate();
                          },
                        )
                      }
                    >
                      清空账单
                    </button>
                  </div>
                </>
              ) : (
                <Empty
                  title="还没有花费记录"
                  description="一杯咖啡、一张车票，都可以记在这里。"
                />
              )}
              <p className="hint">
                预算按城市设置，可能覆盖该城市的多次旅行；此处花费仅统计当前旅行。
              </p>
            </section>
            <section className="panel">
              <div className="section-heading">
                <div>
                  <span className="eyebrow">LITTLE MOMENTS</span>
                  <h2>沿途笔记</h2>
                </div>
                <NewButton
                  onClick={() => {
                    setNoteText("");
                    setNoteForm(true);
                  }}
                >
                  写笔记
                </NewButton>
              </div>
              {data.notes.length ? (
                <div className="notes-list">
                  {data.notes.map((note) => (
                    <article className="note-card" key={note.id}>
                      <div className="section-heading">
                        <span className="eyebrow">
                          NOTE / {String(note.id).padStart(3, "0")}
                        </span>
                        <button
                          className="icon-btn danger"
                          aria-label={`删除笔记 ${note.id}`}
                          onClick={() =>
                            remove(
                              "删除这篇笔记？",
                              note.content.slice(0, 80),
                              async () => {
                                await api.deleteNote(note.id);
                                invalidate();
                              },
                            )
                          }
                        >
                          <Trash2 size={15} />
                        </button>
                      </div>
                      <p>{note.content || "（空白笔记）"}</p>
                    </article>
                  ))}
                </div>
              ) : (
                <Empty
                  title="把这一刻写下来"
                  description="遇见的人、看过的风景，还有旅行时的心情。"
                />
              )}
            </section>
          </div>
        </>
      )}
      {data && billForm && (
        <BillForm
          tripId={data.trip.id}
          bill={billForm === "new" ? undefined : billForm}
          close={() => setBillForm(null)}
        />
      )}
      {data && noteForm && (
        <Modal title="写下旅途中的一刻" close={() => setNoteForm(false)}>
          <ActionForm
            action={async () => {
              if (!noteText.trim()) throw new Error("请写一点内容");
              await api.addNote(data.trip.id, noteText);
              invalidate();
              notify("笔记已保存");
              setNoteForm(false);
            }}
          >
            <label className="field">
              旅行笔记
              <textarea
                autoFocus
                rows={9}
                required
                maxLength={5000}
                value={noteText}
                onChange={(e) => setNoteText(e.target.value)}
                placeholder="今天，在这座城市…"
              />
            </label>
            <small className="muted">{noteText.length} / 5000</small>
          </ActionForm>
        </Modal>
      )}
      {confirm && (
        <Confirm
          title={confirm.title}
          description={confirm.description}
          onConfirm={confirm.action}
          close={() => setConfirm(null)}
        />
      )}
    </>
  );
}
