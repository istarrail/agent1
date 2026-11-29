import { useEffect, useRef, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { ArrowUpRight, Pencil, Sparkles, Trash2, Wallet } from "lucide-react";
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
import type { Budget, Plan } from "../types";

function PlanForm({
  initial,
  code: initialCode,
  close,
}: {
  initial?: Plan;
  code: string;
  close: () => void;
}) {
  const { invalidate, notify } = useApp();
  const [code, setCode] = useState(initial?.adcode || initialCode);
  const [content, setContent] = useState(initial?.content || "");
  return (
    <Modal title={initial ? "编辑城市计划" : "写一份新的期待"} close={close}>
      <ActionForm
        action={async () => {
          if (!code) throw new Error("请选择有效城市");
          if (!content.trim()) throw new Error("请填写计划内容");
          await api.savePlan(code, content);
          invalidate();
          notify("计划已保存");
          close();
        }}
      >
        {!initial && <CitySelect value={code} onChange={setCode} />}
        <label className="field">
          旅行计划
          <textarea
            aria-label="旅行计划"
            required
            rows={9}
            maxLength={10000}
            value={content}
            onChange={(e) => setContent(e.target.value)}
            placeholder={"想去哪里，想做什么，慢慢写在这里…\n必去景点：西湖、灵隐寺"}
          />
        </label>
        <small className="muted">
          {content.length} / 10000 ·
          每座城市保存一份计划，保存会更新该城市原计划。
        </small>
      </ActionForm>
    </Modal>
  );
}
function BudgetForm({
  initial,
  code: initialCode,
  close,
}: {
  initial?: Budget;
  code: string;
  close: () => void;
}) {
  const { invalidate, notify } = useApp();
  const [code, setCode] = useState(initial?.adcode || initialCode);
  const [category, setCategory] = useState(initial?.category || 1);
  const [custom, setCustom] = useState(initial?.custom_category || "");
  const [amount, setAmount] = useState(String(initial?.amount || ""));
  return (
    <Modal
      title={initial ? "调整城市预算" : "为下一程留一份预算"}
      close={close}
    >
      <ActionForm
        action={async () => {
          if (!code) throw new Error("请选择有效城市");
          await api.saveBudget({
            adcode: code,
            amount,
            category,
            custom_category: category === 6 ? custom || null : null,
          });
          invalidate();
          notify("预算已保存");
          close();
        }}
      >
        {!initial && (
          <>
            <CitySelect value={code} onChange={setCode} />
            <CategoryFields
              category={category}
              setCategory={setCategory}
              custom={custom}
              setCustom={setCustom}
            />
          </>
        )}
        {initial?.category === 6 && (
          <label className="field">
            自定义分类
            <input
              value={custom}
              maxLength={50}
              onChange={(e) => setCustom(e.target.value)}
            />
          </label>
        )}
        <label className="field">
          预算金额（元）
          <input
            required
            type="number"
            min="0.01"
            step="0.01"
            value={amount}
            onChange={(e) => setAmount(e.target.value)}
          />
        </label>
        <p className="hint">同一城市、同一分类的预算会更新已有金额。</p>
      </ActionForm>
    </Modal>
  );
}
export default function PlansPage() {
  const { version, cityName, categories, invalidate, notify, session } = useApp();
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const [code, setCode] = useState(params.get("city") || "");
  useEffect(() => setCode(params.get("city") || ""), [params]);
  const [draftCity, setDraftCity] = useState<string | null>(null);
  const [draftLoading, setDraftLoading] = useState(false);
  const draftRequest = useRef<AbortController | null>(null);
  useEffect(() => () => draftRequest.current?.abort(), []);

  async function openPlanningDraft(city: string) {
    if (!city) throw new Error("请选择目的地城市");
    if (draftRequest.current) return;
    const controller = new AbortController();
    draftRequest.current = controller;
    setDraftLoading(true);
    try {
      const { query, truncated } = await api.planningDraft(city, controller.signal);
      if (controller.signal.aborted) return;
      if (truncated) notify("计划内容较长，草稿已截取开头。发送前可补充关键要求。");
      navigate("/assistant", { state: { planningDraft: query, userId: session!.user.id } });
    } catch (error) {
      if (!controller.signal.aborted) throw error;
    } finally {
      if (draftRequest.current === controller) draftRequest.current = null;
      if (!controller.signal.aborted) setDraftLoading(false);
    }
  }
  const [planForm, setPlanForm] = useState<Plan | "new" | null>(null);
  const [budgetForm, setBudgetForm] = useState<Budget | "new" | null>(null);
  const [confirm, setConfirm] = useState<{
    title: string;
    description: string;
    action: () => Promise<unknown>;
  } | null>(null);
  const resource = useResource(async () => {
    const [plans, budgets, tripData] = await Promise.all([
      api.plans(),
      api.budgets(),
      api.trips(),
    ]);
    const spent: Record<string, number> = {};
    const categorySpent: Record<string, number> = {};
    let incomplete = false;
    for (let i = 0; i < tripData.trips.length; i += 4) {
      await Promise.all(
        tripData.trips.slice(i, i + 4).map(async (trip) => {
          try {
            const { bills } = await api.bills(trip.id);
            for (const bill of bills) {
              spent[trip.adcode] =
                (spent[trip.adcode] || 0) + Number(bill.amount);
              const key = `${trip.adcode}:${bill.category}`;
              categorySpent[key] =
                (categorySpent[key] || 0) + Number(bill.amount);
            }
          } catch {
            incomplete = true;
          }
        }),
      );
    }
    return {
      plans,
      budgets: budgets.budgets,
      spent,
      categorySpent,
      incomplete,
    };
  }, [version]);
  const plans = (resource.data?.plans || []).filter(
    (p) => !code || p.adcode === code,
  );
  const budgets = (resource.data?.budgets || []).filter(
    (b) => !code || b.adcode === code,
  );
  const total = budgets.reduce((s, b) => s + Number(b.amount), 0);
  const plannedCodes = new Set(budgets.map((b) => b.adcode));
  const spent = [...plannedCodes].reduce(
    (s, c) => s + (resource.data?.spent[c] || 0),
    0,
  );
  return (
    <>
      <PageHeader
        eyebrow="MAKE ROOM FOR YOUR NEXT ADVENTURE"
        title="下一站，慢慢计划"
        description="让向往有一个方向，也让旅行花费心中有数。"
        action={
          <button
            type="button"
            className="btn"
            disabled={draftLoading}
            onClick={() => {
              if (!code) {
                setDraftCity("");
                return;
              }
              void openPlanningDraft(code).catch((error) =>
                notify(error instanceof Error ? error.message : "无法生成规划草稿", true),
              );
            }}
          >
            <Sparkles size={17} />
            {draftLoading ? "正在生成草稿…" : "让 AI 帮我规划"}
          </button>
        }
      />
      <div className="toolbar plan-toolbar">
        <CitySelect
          value={code}
          onChange={setCode}
          required={false}
          label="按城市筛选"
        />
        <button className="link" onClick={() => setCode("")}>
          查看全部城市
        </button>
      </div>
      <Status
        loading={resource.loading}
        error={resource.error}
        retry={resource.reload}
      />
      {resource.data && (
        <>
          <div className="stats-row">
            <div className="stat">
              <span>计划预算合计</span>
              <strong>{money(total)}</strong>
              <Wallet />
            </div>
            <div className="stat">
              <span>预算城市实际花费</span>
              <strong>
                {resource.data.incomplete ? "暂不可用" : money(spent)}
              </strong>
              <small>统计对应城市的所有旅行</small>
            </div>
            <div className="stat">
              <span>待出发的期待</span>
              <strong>
                {plans.length}
                <small>份城市计划</small>
              </strong>
            </div>
          </div>
          {resource.data.incomplete && (
            <div className="error-panel">
              部分账单未能加载，实际花费暂不展示，避免不完整的统计。
              <button className="link" onClick={resource.reload}>
                重试
              </button>
            </div>
          )}
          <div className="detail-grid">
            <section className="panel">
              <div className="section-heading">
                <div>
                  <span className="eyebrow">WISH LIST</span>
                  <h2>我的城市计划</h2>
                </div>
                <NewButton onClick={() => setPlanForm("new")}>写计划</NewButton>
              </div>
              {plans.length ? (
                <div className="plans-list">
                  {plans.map((plan) => (
                    <article key={plan.id} className="plan-card">
                      <div className="section-heading">
                        <CityBadge>{cityName(plan.adcode)}</CityBadge>
                        <div className="row-actions">
                          <button
                            className="icon-btn"
                            aria-label={`编辑${cityName(plan.adcode)}计划`}
                            onClick={() => setPlanForm(plan)}
                          >
                            <Pencil size={16} />
                          </button>
                          <button
                            className="icon-btn danger"
                            aria-label={`删除${cityName(plan.adcode)}计划`}
                            onClick={() =>
                              setConfirm({
                                title: "删除这份计划？",
                                description: cityName(plan.adcode),
                                action: async () => {
                                  await api.deletePlan(plan.id);
                                  invalidate();
                                },
                              })
                            }
                          >
                            <Trash2 size={16} />
                          </button>
                        </div>
                      </div>
                      <p className="plan-content">{plan.content}</p>
                      <div className="card-bottom">
                        <span className="muted small">
                          更新于 {date(plan.update_time)}
                        </span>
                        <Link
                          to={`/trips?city=${plan.adcode}`}
                          className="text-link"
                        >
                          城市手账 <ArrowUpRight size={14} />
                        </Link>
                      </div>
                    </article>
                  ))}
                </div>
              ) : (
                <Empty
                  title="把向往，变成一份计划"
                  description="想去的城市、想吃的美食，都可以先记下来。"
                />
              )}
            </section>
            <section className="panel">
              <div className="section-heading">
                <div>
                  <span className="eyebrow">TRAVEL BUDGET</span>
                  <h2>预算与花费</h2>
                </div>
                <NewButton onClick={() => setBudgetForm("new")}>
                  设预算
                </NewButton>
              </div>
              {budgets.length ? (
                <div className="budgets-list">
                  {budgets.map((budget) => {
                    const actual =
                      resource.data?.categorySpent[
                        `${budget.adcode}:${budget.category}`
                      ] || 0;
                    const over = actual > Number(budget.amount);
                    return (
                      <article className="budget-card" key={budget.id}>
                        <div className="section-heading">
                          <div>
                            <CityBadge>{cityName(budget.adcode)}</CityBadge>
                            <h3>
                              {(budget.category === 6 &&
                                budget.custom_category) ||
                                categories[budget.category]}
                            </h3>
                          </div>
                          <div className="row-actions">
                            <button
                              className="icon-btn"
                              aria-label={`编辑预算 ${budget.id}`}
                              onClick={() => setBudgetForm(budget)}
                            >
                              <Pencil size={16} />
                            </button>
                            <button
                              className="icon-btn danger"
                              aria-label={`删除预算 ${budget.id}`}
                              onClick={() =>
                                setConfirm({
                                  title: "删除这项预算？",
                                  description: `${cityName(budget.adcode)} · ${money(budget.amount)}`,
                                  action: async () => {
                                    await api.deleteBudget(budget.id);
                                    invalidate();
                                  },
                                })
                              }
                            >
                              <Trash2 size={16} />
                            </button>
                          </div>
                        </div>
                        <div className="budget-amount">
                          <strong>
                            {resource.data?.incomplete
                              ? "待加载"
                              : money(actual)}
                          </strong>
                          <span>/ {money(budget.amount)}</span>
                        </div>
                        <div className={`progress ${over ? "over" : ""}`}>
                          <i
                            style={{
                              width: `${resource.data?.incomplete ? 0 : Math.min(100, (actual / Number(budget.amount)) * 100)}%`,
                            }}
                          />
                        </div>
                        <p className={over ? "danger small" : "muted small"}>
                          {resource.data?.incomplete
                            ? "账单数据未加载完整"
                            : over
                              ? `已超出 ${money(actual - Number(budget.amount))}`
                              : `剩余预算 ${money(Number(budget.amount) - actual)}`}
                        </p>
                      </article>
                    );
                  })}
                </div>
              ) : (
                <Empty
                  title="给旅途留一点余量"
                  description="设置分类预算，安心探索每一座城市。"
                />
              )}
              <p className="hint">
                原后端按城市与分类管理预算。实际花费累计该城市所有旅行的同类账单。
              </p>
            </section>
          </div>
        </>
      )}
      {draftCity !== null && (
        <Modal
          title="选择要规划的城市"
          close={() => {
            draftRequest.current?.abort();
            setDraftLoading(false);
            setDraftCity(null);
          }}
        >
          <ActionForm submit="生成规划草稿" action={() => openPlanningDraft(draftCity)}>
            <CitySelect label="目的地城市" value={draftCity} onChange={setDraftCity} />
            <p className="hint">使用这个城市已保存的计划和预算。</p>
          </ActionForm>
        </Modal>
      )}
      {planForm && (
        <PlanForm
          initial={planForm === "new" ? undefined : planForm}
          code={code}
          close={() => setPlanForm(null)}
        />
      )}
      {budgetForm && (
        <BudgetForm
          initial={budgetForm === "new" ? undefined : budgetForm}
          code={code}
          close={() => setBudgetForm(null)}
        />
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
