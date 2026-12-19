import { useEffect, useRef, useState } from "react";
import {
  Sparkles,
  Send,
  Square,
  Trash2,
  MapPin,
  Wallet,
  BookOpen,
  Copy,
  Check,
  ArrowDown,
} from "lucide-react";
import ReactMarkdown from "react-markdown";
import { useLocation, useNavigate } from "react-router-dom";
import { ApiError, streamChat } from "../api";
import { useApp } from "../context";
import { Confirm, money, PageHeader } from "../components";
import { isChatResult, isItinerary, parseReply } from "../itinerary";
import type { ChatStage, ChatStatus, Itinerary, Message, PlanningDraftRef } from "../types";

const STATUS: Record<ChatStatus, string> = {
  success: "规划成功",
  partial: "部分满足",
  clarification: "需要补充",
  no_solution: "暂无可行方案",
  tool_error: "执行失败",
  model_error: "执行失败",
  authorization_error: "权限不足",
};
const PROGRESS: Record<ChatStage, string> = {
  routing: "已识别请求，正在选择处理方式…",
  slots: "正在整理出行条件…",
  data: "正在查询交通、景点和住宿…",
  search: "正在安排时间并核对预算…",
};

const queryTime = new Intl.DateTimeFormat("zh-CN", {
  dateStyle: "short", timeStyle: "short", timeZone: "Asia/Shanghai",
});

const TYPE: Record<string, string> = {
  train: "火车",
  airplane: "飞机",
  intercity: "跨城",
  breakfast: "早餐",
  lunch: "午餐",
  dinner: "晚餐",
  attraction: "游览",
  accommodation: "入住",
  free: "自由活动",
};
const MODE: Record<string, string> = {
  metro: "地铁",
  taxi: "打车",
  walk: "步行",
};
function label(labels: Record<string, string>, key: string) {
  return Object.hasOwn(labels, key) ? labels[key] : key;
}

type PendingChat = {
  id: string;
  text: string;
  draft: PlanningDraftRef | null;
  mode?: "travel_plan";
  billingRef?: string;
};

function latestBillingRef(messages: Message[]) {
  for (let i = messages.length - 1; i >= 0; i--) {
    const { role, result } = messages[i];
    if (role === "assistant" && isChatResult(result) && result.data?.billing_ref &&
        (result.status === "success" || result.status === "partial")) return result.data.billing_ref;
  }
}

function isDraftRef(value: unknown): value is PlanningDraftRef {
  if (!value || typeof value !== "object" || !("thread_id" in value) || !("revision" in value)) return false;
  return typeof value.thread_id === "string" && typeof value.revision === "number" &&
    Number.isSafeInteger(value.revision) && value.revision > 0;
}

function readPendingChat(key: string): PendingChat | null {
  try {
    const value = JSON.parse(sessionStorage.getItem(key) || "null");
    if (typeof value?.id === "string" && typeof value?.text === "string")
      return {
        id: value.id, text: value.text, draft: isDraftRef(value.draft) ? value.draft : null,
        mode: value.mode === "travel_plan" ? "travel_plan" : undefined,
        billingRef: typeof value.billingRef === "string" ? value.billingRef : undefined,
      };
  } catch {
    // The current page can still retry when browser storage is unavailable.
  }
  return null;
}

const SOURCE_REASON: Record<string, string> = {
  timeout: "查询超时", unavailable: "服务暂不可用", empty: "未取得可用数据", unconfigured: "服务未配置",
};
const PLAN_FAILURE: Record<string, string> = {
  planning_data_unavailable: "缺少规划数据", planning_search_limit: "达到搜索上限", planning_timeout: "规划处理超时",
};

export function ItineraryCard({ plan, revise }: { plan: Itinerary; revise?: () => void }) {
  return (
    <section className="itinerary-card">
      <div className="itinerary-summary">
        <span className="chip green">AI 行程单</span>
        <h3>{plan.days} 天的旅行提案</h3>
        <span className="itinerary-estimate">
          {plan.people} 人同行 · 预计 {money(plan.total_cost)}
        </span>
        {revise && <button type="button" className="link" onClick={revise}>
          <Wallet size={14} /> 修改预算
        </button>}
      </div>
      {plan.warning && <div className="itinerary-warning">{plan.warning}</div>}
      {plan.itinerary.map((day, i) => (
        <div className="itinerary-day" key={i}>
          <header>
            <strong>第 {day.day} 天{day.date && ` · ${day.date}`}</strong>
            <span>
              当日约{" "}
              {money(
                day.activities.reduce(
                  (s, a) =>
                    s +
                    a.cost +
                    (a.transports || []).reduce((v, t) => v + t.cost, 0),
                  0,
                ),
              )}
            </span>
          </header>
          <div className="timeline">
            {day.activities.map((a, index) => (
              <article className="timeline-item" key={index}>
                <time>{a.start_time || "待定"}</time>
                <div>
                  <span className="activity-type">
                    {label(TYPE, a.type)}
                  </span>
                  <h4>
                    {a.start && a.end
                      ? `${a.vehicle || ""} ${a.start} → ${a.end}`
                      : a.position || label(TYPE, a.type)}
                  </h4>
                  {a.start && a.end && (
                    <p>
                      {a.transport_status === "date_matched" && a.service_date === day.date && day.date
                        ? `${a.service_date} 班次 · 查询时票价`
                        : `参考班次与估价${a.service_date ? `（参考日期 ${a.service_date}）` : ""}`}
                      {a.queried_at && Number.isFinite(Date.parse(a.queried_at)) &&
                        ` · 查询于 ${queryTime.format(new Date(a.queried_at))}（北京时间）`}
                      {a.source && a.source !== "reference" && ` · ${a.source}`}
                    </p>
                  )}
                  {a.type === "accommodation" && (
                    <p>
                      {a.source_status === "reference" ? "住宿参考估价，房源待确认" : "住宿估价，房源待确认"}
                      {a.source_reason && ` · ${label(SOURCE_REASON, a.source_reason)}`}
                      {a.source && a.source !== "reference" && ` · ${a.source}`}
                      {a.queried_at && Number.isFinite(Date.parse(a.queried_at)) &&
                        ` · 查询于 ${queryTime.format(new Date(a.queried_at))}（北京时间）`}
                    </p>
                  )}
                  {a.type === "attraction" && a.source && (
                    <p>{a.source === "reference" ? "本地参考资料" : a.source} · 营业时间和门票待确认</p>
                  )}
                  {(a.transports || []).map((t, j) => (
                    <p key={j}>
                      {t.start_time} · {label(MODE, t.mode)}前往 ·{" "}
                      {money(t.cost)}
                    </p>
                  ))}
                </div>
                <strong>{a.cost ? money(a.cost) : "免费"}</strong>
              </article>
            ))}
          </div>
        </div>
      ))}
      <p className="hint">
        住宿、餐饮、门票和市内交通为估价。班次与票价以购票时为准。
      </p>
    </section>
  );
}
function readMessages(key: string): Message[] {
  try {
    const value = JSON.parse(localStorage.getItem(key) || "[]");
    return Array.isArray(value)
      ? value.filter(
          (m) =>
            m &&
            typeof m.id === "string" &&
            ["user", "assistant"].includes(m.role) &&
            typeof m.raw === "string",
        )
      : [];
  } catch {
    return [];
  }
}
export default function ChatPage() {
  const { session, notify, invalidate } = useApp();
  const location = useLocation();
  const navigate = useNavigate();
  const draftState = location.state as { userId?: number; planningDraft?: string } | null;
  const incomingDraft = draftState?.userId === session?.user.id && typeof draftState?.planningDraft === "string"
    ? draftState?.planningDraft
    : undefined;
  const storageKey = `tracord.web.chat.${session!.user.id}`;
  const pendingKey = storageKey + ".pending";
  const activeDraftKey = storageKey + ".activeDraft";
  const [pendingChat, setPendingChat] = useState(() => readPendingChat(pendingKey));
  const [messages, setMessages] = useState<Message[]>(() =>
    readMessages(storageKey),
  );
  const [query, setQuery] = useState(() => incomingDraft ?? "");
  const [fromPlanningDraft, setFromPlanningDraft] = useState(Boolean(incomingDraft));
  const [planningToRevise, setPlanningToRevise] = useState("");
  const [activeDraft, setActiveDraft] = useState<PlanningDraftRef | null>(() => {
    if (incomingDraft) return null;
    try {
      const draft = JSON.parse(sessionStorage.getItem(activeDraftKey) || "null");
      return isDraftRef(draft) ? draft : null;
    } catch {
      return null;
    }
  });
  const [progress, setProgress] = useState<ChatStage | null>(null);
  const [running, setRunning] = useState(false);
  const [clear, setClear] = useState(false);
  const [copied, setCopied] = useState("");
  const controller = useRef<AbortController | null>(null);
  const alive = useRef(true);
  const bottom = useRef<HTMLDivElement>(null);
  const history = useRef<HTMLDivElement>(null);
  const follow = useRef(true);
  const composer = useRef<HTMLTextAreaElement>(null);
  useEffect(() => {
    try {
      if (activeDraft) sessionStorage.setItem(activeDraftKey, JSON.stringify(activeDraft));
      else sessionStorage.removeItem(activeDraftKey);
    } catch {
      // The open chat still retains its active draft.
    }
  }, [activeDraft, activeDraftKey]);
  useEffect(() => {
    if (incomingDraft) navigate(location.pathname, { replace: true, state: null });
  }, [incomingDraft, location.pathname, navigate]);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
      controller.current?.abort();
    };
  }, []);
  useEffect(() => {
    try {
      localStorage.setItem(storageKey, JSON.stringify(messages));
    } catch {
      notify("聊天记录无法保存到浏览器，可能存储空间已满", true);
    }
    if (follow.current) bottom.current?.scrollIntoView({ block: "end" });
  }, [messages, storageKey, notify]);
  function rememberPending(pending: PendingChat | null) {
    setPendingChat(pending);
    try {
      if (pending) sessionStorage.setItem(pendingKey, JSON.stringify(pending));
      else sessionStorage.removeItem(pendingKey);
    } catch {
      // In-memory retry remains available.
    }
  }
  function reviseBudget(text: string) {
    setActiveDraft(null);
    const budget = /(?:^|[\n；;])\s*总预算\s*[：:]\s*([^\n；;]*)/.exec(text);
    const draft = budget ? text : text + "\n总预算：";
    const end = budget ? budget.index + budget[0].length : draft.length;
    setQuery(draft);
    setFromPlanningDraft(true);
    follow.current = true;
    requestAnimationFrame(() => {
      composer.current?.focus();
      composer.current?.setSelectionRange(end - (budget?.[1].length ?? 0), end);
    });
  }
  function continueDraft(draft: PlanningDraftRef, text = "") {
    const newest = messages.reduce((latest, message) => {
      const saved = isChatResult(message.result) ? message.result.data?.draft : undefined;
      return saved?.thread_id === latest.thread_id && saved.revision > latest.revision ? saved : latest;
    }, draft);
    setActiveDraft(newest);
    setFromPlanningDraft(false);
    setQuery(text);
    requestAnimationFrame(() => composer.current?.focus());
  }
  async function send(text: string, retry?: PendingChat) {
    if (controller.current || !text.trim()) return;
    if (text.length > 1000) {
      notify("消息最多支持 1000 字", true);
      return;
    }
    const abort = new AbortController();
    controller.current = abort;
    const submission: PendingChat = retry ?? {
      id: crypto.randomUUID(), text: text.trim(), draft: fromPlanningDraft ? null : activeDraft,
      mode: fromPlanningDraft ? "travel_plan" : undefined,
      billingRef: fromPlanningDraft ? undefined : latestBillingRef(messages),
    };
    rememberPending(submission);
    setRunning(true);
    setProgress(null);
    setQuery("");
    setFromPlanningDraft(false);
    setPlanningToRevise("");
    follow.current = true;
    const id = crypto.randomUUID();
    setMessages((m) => [
      ...m,
      { id: crypto.randomUUID(), role: "user", raw: text.trim() },
      { id, role: "assistant", raw: "" },
    ]);
    const timer = setTimeout(() => abort.abort("timeout"), 180000);
    try {
      let finalText = "";
      const result = await streamChat(text.trim(), abort.signal, (raw) => {
        finalText = raw;
        if (alive.current)
          setMessages((m) =>
            m.map((message) =>
              message.id === id ? { ...message, raw } : message,
            ),
          );
      }, submission.mode, submission.id, {
        onStage: (stage) => { if (alive.current) setProgress(stage); },
        draft: submission.draft,
        billingRef: submission.billingRef,
      });
      if (alive.current && result) {
        const draft = result.data?.draft;
        if (draft) setActiveDraft((current) =>
          current?.thread_id === draft.thread_id && current.revision > draft.revision ? current : draft,
        );
        setMessages((messages) => messages.map((message) =>
          message.id === id ? { ...message, raw: result.message, result, planningQuery: text.trim() } : message,
        ));
      }
      const failed = result?.status === "model_error" || result?.status === "tool_error";
      if (alive.current && (!failed ||
        result?.code === "operation_outcome_unknown" || result?.code === "draft_conflict" ||
        result?.code === "planning_search_limit"))
        rememberPending(null);
      if (alive.current && !result?.data?.draft && (result?.status === "clarification" ||
        (submission.mode && (result ? !isItinerary(result.data) : !parseReply(finalText).plans.length))))
        setPlanningToRevise(text);
      if (alive.current) invalidate();
    } catch (e) {
      if (alive.current) {
        const reason = abort.signal.aborted
          ? abort.signal.reason === "timeout"
            ? "等待超时，请稍后重试。"
            : "已停止接收。"
          : e instanceof Error
            ? e.message
            : "连接失败，请重试";
        setMessages((m) =>
          m.map((message) =>
            message.id === id
              ? { ...message, raw: message.raw || reason, interrupted: true }
              : message,
          ),
        );
        const rejected = e instanceof ApiError && [404, 409, 422].includes(e.status);
        if (rejected) rememberPending(null);
        notify(rejected ? reason : reason + " 可用「重试上次发送」继续同一次提交。", !abort.signal.aborted);
      }
    } finally {
      clearTimeout(timer);
      controller.current = null;
      if (alive.current) {
        setRunning(false);
        invalidate();
      }
    }
  }
  const prompts = [
    {
      icon: MapPin,
      label: "安排一段旅行",
      text: "上海去杭州玩4天，预算3000，2个人",
      planMode: true,
    },
    { icon: Wallet, label: "一句话记账", text: "杭州今天午餐花了80元" },
    { icon: BookOpen, label: "问问当地攻略", text: "杭州有哪些值得去的景点？" },
  ];
  return (
    <>
      <PageHeader
        eyebrow="YOUR PERSONAL TRAVEL COMPANION"
        title="有灵感，也有好帮手"
        description="聊聊目的地、安排一段旅程，或者随手记下一笔花费。"
        action={
          <button
            className="btn secondary"
            disabled={running || !messages.length}
            onClick={() => setClear(true)}
          >
            <Trash2 size={16} />
            清空对话
          </button>
        }
      />
      <section className="chat-panel panel">
        <div className="chat-top">
          <span className="assistant-symbol">
            <Sparkles size={20} />
          </span>
          <div>
            <strong>迹录旅行助手</strong>
            <small>行程规划 · 攻略问答 · 智能记账 · 足迹管理</small>
          </div>
          <span className="chip green">
            {running ? "正在处理" : "准备出发"}
          </span>
        </div>
        <div
          className="chat-history"
          ref={history}
          onScroll={() => {
            const el = history.current!;
            follow.current =
              el.scrollHeight - el.scrollTop - el.clientHeight < 100;
          }}
        >
          {!messages.length && (
            <div className="chat-welcome">
              <span className="welcome-orbit">
                <Sparkles size={34} strokeWidth={1.4} />
              </span>
              <span className="eyebrow">
                A GOOD JOURNEY STARTS WITH A CONVERSATION
              </span>
              <h2>下一站，想去哪里？</h2>
              <p>
                告诉我出发地、目的地、天数和预算，
                <br />
                一起把想法变成一份旅行计划。
              </p>
              <div className="prompt-grid">
                {prompts.map((p) => (
                  <button key={p.label} onClick={() => {
                    setQuery(p.text);
                    setActiveDraft(null);
                    setFromPlanningDraft(Boolean(p.planMode));
                  }}>
                    <p.icon size={19} />
                    <strong>{p.label}</strong>
                    <span>{p.text}</span>
                  </button>
                ))}
              </div>
            </div>
          )}
          {messages.map((message, index) => {
            const finished = !(running && index === messages.length - 1);
            const result = isChatResult(message.result) ? message.result : undefined;
            const plan = isItinerary(result?.data) ? result.data : undefined;
            const missing = result?.data && "missing_fields" in result.data ? result.data.missing_fields : undefined;
            const reply =
              message.role === "assistant"
                ? result ? { text: result.message, plans: plan ? [plan] : [], broken: false }
                  : parseReply(message.raw, finished)
                : null;
            return (
              <article className={`message ${message.role}`} key={message.id}>
                <div className="message-avatar">
                  {message.role === "assistant" ? (
                    <Sparkles size={16} />
                  ) : (
                    session!.user.username.slice(0, 1)
                  )}
                </div>
                <div className="message-content">
                  <span className="message-author">
                    {message.role === "assistant" ? "迹录助手" : "你"}
                  </span>
                  <div className="message-bubble">
                    {message.role === "user" ? (
                      <p>{message.raw}</p>
                    ) : (
                      <>
                        {result && (result.status !== "success" || plan) &&
                          <strong>{(result.code && Object.hasOwn(PLAN_FAILURE, result.code) && PLAN_FAILURE[result.code]) || STATUS[result.status]}</strong>}
                        {reply!.text && (
                          <ReactMarkdown>{reply!.text}</ReactMarkdown>
                        )}
                        {result?.citations?.length ? (
                          <details className="guide-citations">
                            <summary>资料引用（{result.citations.length}）</summary>
                            <ul>
                              {result.citations.map(({ chunk_id, quote, source, title }) => (
                                <li key={chunk_id + quote}>
                                  <span>{title ? title + " · " : ""}{source}</span>
                                  <blockquote>{quote}</blockquote>
                                </li>
                              ))}
                            </ul>
                          </details>
                        ) : null}
                        {reply!.plans.map((p, i) => (
                          <ItineraryCard key={i} plan={p} revise={!running && message.planningQuery
                            ? () => result?.data?.draft
                              ? continueDraft(result.data.draft, "总预算：")
                              : reviseBudget(message.planningQuery!)
                            : undefined} />
                        ))}
                        {!running && result?.data?.draft && (
                          <button type="button" className="link" onClick={() => continueDraft(result.data!.draft!)}>
                            继续修改这份行程
                          </button>
                        )}
                        {missing?.length ? <ul>{missing.map((field) => <li key={field}>{field}</li>)}</ul> : null}
                        {result?.data?.source_issues?.length ? (
                          <ul>{result.data.source_issues.map(({ source, reason }) =>
                            <li key={source}>{source} · {label(SOURCE_REASON, reason)}</li>,
                          )}</ul>
                        ) : null}
                        {reply!.broken && (
                          <p className="form-error">
                            行程数据未完整返回或格式异常，请重试。
                          </p>
                        )}
                        {!message.raw && !result && (
                          <span className="thinking">
                            {finished ? "未收到回复" : progress ? PROGRESS[progress] : "正在理解你的旅行想法…"}
                          </span>
                        )}
                      </>
                    )}
                  </div>
                  {message.interrupted && (
                    <small className="muted">
                      执行中断，未收到完整响应。
                    </small>
                  )}
                  {message.role === "assistant" && finished && (message.raw || result) && (
                    <button
                      className="copy-btn"
                      onClick={async () => {
                        try {
                          await navigator.clipboard.writeText(
                            reply!.text +
                              (reply!.plans.length
                                ? "\n" + JSON.stringify(reply!.plans, null, 2)
                                : ""),
                          );
                          setCopied(message.id);
                        } catch {
                          notify("复制失败，请手动选择内容复制", true);
                        }
                      }}
                    >
                      {copied === message.id ? (
                        <Check size={13} />
                      ) : (
                        <Copy size={13} />
                      )}
                      复制回复
                    </button>
                  )}
                </div>
              </article>
            );
          })}
          <div ref={bottom} />
        </div>
        <form
          className="chat-composer"
          onSubmit={(e) => {
            e.preventDefault();
            send(query);
          }}
        >
          {activeDraft && (
            <p className="hint">
              正在续改行程，可直接补充或修改条件。
              <button type="button" className="link" disabled={running} onClick={() => {
                setActiveDraft(null);
                setQuery("");
              }}>退出规划</button>
            </p>
          )}
          {fromPlanningDraft && (
            <p className="hint">可分行填写「出发日期：YYYY-MM-DD」「出发地」「天数」「人数」和「必去景点」。</p>
          )}
          {!query && !running && planningToRevise && (
            <button type="button" className="link" onClick={() => {
              setQuery(planningToRevise);
              setFromPlanningDraft(true);
              setPlanningToRevise("");
            }}>编辑上一份规划草稿</button>
          )}
          {!running && !fromPlanningDraft && pendingChat && (
            <button type="button" className="link" onClick={() => send(pendingChat.text, pendingChat)}>
              重试上次发送
            </button>
          )}
          <div className="composer-input">
            <textarea
              ref={composer}
              aria-label="发送给旅行助手的消息"
              rows={fromPlanningDraft ? 5 : 2}
              maxLength={1000}
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="例如：上海去杭州玩4天，预算3000…"
              onKeyDown={(e) => {
                if (
                  e.key === "Enter" &&
                  !e.shiftKey &&
                  !e.nativeEvent.isComposing
                ) {
                  e.preventDefault();
                  send(query);
                }
              }}
            />
            {running ? (
              <button
                type="button"
                className="btn"
                onClick={() => controller.current?.abort()}
              >
                <Square size={15} />
                停止
              </button>
            ) : (
              <button className="btn" type="submit" disabled={!query.trim()}>
                <Send size={16} />
                发送
              </button>
            )}
          </div>
          <div className="composer-footer">
            <small>Enter 发送 · Shift + Enter 换行 · {query.length}/1000</small>
            <button
              type="button"
              className="link"
              onClick={() => {
                follow.current = true;
                bottom.current?.scrollIntoView({ behavior: "smooth" });
              }}
            >
              <ArrowDown size={13} />
              最新消息
            </button>
          </div>
          <p className="hint">
            聊天记录保存在当前浏览器，规划草稿保存在你的账号下。记账和点亮城市会修改旅行记录，停止接收不会撤销已完成的操作。
          </p>
        </form>
      </section>
      {clear && (
        <Confirm
          title="清空当前账号的聊天记录？"
          description="仅清除当前浏览器里的对话。旅行记录和服务器上的规划草稿会继续保留。"
          close={() => setClear(false)}
          onConfirm={async () => {
            setMessages([]);
            setActiveDraft(null);
            setPlanningToRevise("");
            rememberPending(null);
            localStorage.removeItem(storageKey);
          }}
        />
      )}
    </>
  );
}
