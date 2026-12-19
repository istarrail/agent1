import type { Bill, Budget, Note, Plan, Session, Trip } from "./types";
import { readChatEvents } from "./chatEvents";
import type { ChatStage, PlanningDraftRef } from "./types";

export const SESSION_KEY = "tracord.web.session.v1";
const BASE = (import.meta.env.VITE_API_BASE_URL || "/api").replace(/\/$/, "");
export function getSession(): Session | null {
  try {
    const value = JSON.parse(localStorage.getItem(SESSION_KEY) || "null");
    return value?.user?.id && value?.access_token && value?.refresh_token
      ? value
      : null;
  } catch {
    return null;
  }
}
export function setSession(session: Session | null) {
  if (session) localStorage.setItem(SESSION_KEY, JSON.stringify(session));
  else localStorage.removeItem(SESSION_KEY);
  window.dispatchEvent(new Event("session-change"));
}
export class ApiError extends Error {
  constructor(
    message: string,
    public status = 0,
    public retryAfter = 0,
  ) {
    super(message);
  }
}
async function responseError(response: Response) {
  const data = await response.json().catch(() => null);
  let detail = data?.detail;
  if (Array.isArray(detail))
    detail = detail.map((item: { msg: string }) => item.msg).join("；");
  return new ApiError(
    typeof detail === "string"
      ? detail
      : `请求失败（${response.status}），请稍后重试`,
    response.status,
    Number(response.headers.get("Retry-After") || 0),
  );
}
let refreshPromise: Promise<string> | null = null;
function refreshAccess(session: Session) {
  if (!refreshPromise) {
    refreshPromise = (async () => {
      let response: Response;
      try {
        response = await fetch(BASE + "/user/refresh-token", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ refresh_token: session.refresh_token }),
          signal: AbortSignal.timeout(15000),
        });
      } catch {
        throw new ApiError("网络连接失败，暂时无法刷新登录状态");
      }
      if (!response.ok) {
        if (
          [401, 403].includes(response.status) &&
          getSession()?.refresh_token === session.refresh_token
        )
          setSession(null);
        throw await responseError(response);
      }
      const data = await response.json();
      if (typeof data.access_token !== "string")
        throw new ApiError("登录刷新响应格式异常");
      if (getSession()?.refresh_token !== session.refresh_token)
        throw new ApiError("登录状态已改变，请重新操作");
      setSession({ ...session, access_token: data.access_token });
      return data.access_token as string;
    })().finally(() => {
      refreshPromise = null;
    });
  }
  return refreshPromise;
}
export async function request(
  path: string,
  init: RequestInit = {},
  authenticated = true,
): Promise<Response> {
  const session = getSession();
  async function send(token?: string) {
    const headers = new Headers(init.headers);
    if (init.body) headers.set("Content-Type", "application/json");
    if (authenticated && token) headers.set("Authorization", `Bearer ${token}`);
    try {
      return await fetch(BASE + path, {
        ...init,
        headers,
        signal: init.signal || AbortSignal.timeout(30000),
      });
    } catch (error) {
      if (init.signal?.aborted) throw error;
      throw new ApiError("无法连接后端，请确认后端服务已启动并检查网络");
    }
  }
  let response = await send(session?.access_token);
  if (authenticated && session && [401, 403].includes(response.status)) {
    // 原后端用 403 表示 Token 过期；只有 Token 相关错误才刷新，业务权限错误保留原样。
    const detail = await response
      .clone()
      .json()
      .catch(() => ({}));
    if (response.status === 401 || /token/i.test(String(detail.detail))) {
      const current = getSession();
      if (!current || current.refresh_token !== session.refresh_token)
        throw new ApiError("登录状态已改变，请重新操作");
      // 并发请求可能在另一请求已完成刷新后才返回过期错误，直接复用新 Token。
      response = await send(
        current.access_token !== session.access_token
          ? current.access_token
          : await refreshAccess(session),
      );
      if ([401, 403].includes(response.status)) {
        const retryDetail = await response
          .clone()
          .json()
          .catch(() => ({}));
        if (
          (response.status === 401 ||
            /token/i.test(String(retryDetail.detail))) &&
          getSession()?.refresh_token === session.refresh_token
        )
          setSession(null);
      }
    }
  }
  if (!response.ok) throw await responseError(response);
  return response;
}
export async function json<T>(
  path: string,
  method = "GET",
  body?: unknown,
  authenticated = true,
): Promise<T> {
  const response = await request(
    path,
    { method, ...(body === undefined ? {} : { body: JSON.stringify(body) }) },
    authenticated,
  );
  const data = await response.json();
  if (data?.result === "failure") throw new ApiError("操作未完成，请重试");
  return data;
}
export const api = {
  login: (email: string, password: string) =>
    json<Session>("/user/login", "POST", { email, password }, false),
  register: (body: unknown) =>
    json<Session>("/user/register", "POST", body, false),
  sendCode: (email: string) =>
    json("/user/verify-code", "POST", { email }, false),
  cities: () => json<{ adcode: string[] }>("/cities/lighted"),
  light: (adcode: string) => json("/cities/light", "POST", { adcode }),
  unlight: (adcode: string) => json("/cities/" + adcode, "DELETE"),
  trips: () => json<{ trips: Trip[] }>("/trips"),
  trip: (id: number) => json<Trip>("/trips/" + id),
  addTrip: (adcode: string) => json("/trips/add", "POST", { adcode }),
  deleteTrip: (id: number) => json("/trips/" + id, "DELETE"),
  categories: () => json<Record<string, string>>("/bills/categories"),
  bills: (id: number) => json<{ bills: Bill[] }>("/bills/trip/" + id),
  saveBill: (body: unknown, id?: number) =>
    json(id ? "/bills/" + id : "/bills/add", id ? "PUT" : "POST", body),
  deleteBill: (id: number) => json("/bills/" + id, "DELETE"),
  clearBills: (tripId: number) => json("/bills/trip/" + tripId, "DELETE"),
  notes: (id: number) => json<{ notes: Note[] }>("/notes/trip/" + id),
  addNote: (trip_id: number, content: string) =>
    json("/notes/add", "POST", { trip_id, content }),
  deleteNote: (id: number) => json("/notes/" + id, "DELETE"),
  plans: () => json<Plan[]>("/plans"),
  planningDraft: async (adcode: string, signal: AbortSignal) => {
    const response = await request(`/plans/${encodeURIComponent(adcode)}/ai-draft`, {
      signal: AbortSignal.any([signal, AbortSignal.timeout(30000)]),
    });
    return (await response.json()) as { query: string; truncated: boolean };
  },
  savePlan: (adcode: string, content: string) =>
    json("/plans/set", "POST", { adcode, content }),
  deletePlan: (id: number) => json("/plans/" + id, "DELETE"),
  budgets: () => json<{ budgets: Budget[] }>("/budget"),
  saveBudget: (body: unknown) => json("/budget/set", "POST", body),
  deleteBudget: (id: number) => json("/budget/" + id, "DELETE"),
};
export async function streamChat(
  query: string,
  signal: AbortSignal,
  onText: (text: string) => void,
  mode?: "travel_plan",
  requestId?: string,
  options?: { onStage: (stage: ChatStage) => void; draft: PlanningDraftRef | null; billingRef?: string },
) {
  const response = await request("/agent/chat", {
    method: "POST",
    headers: { Accept: "text/event-stream" },
    body: JSON.stringify({
      query, mode, request_id: requestId,
      ...(options && {
        remember_plan: true, ...options.draft, billing_ref: options.billingRef,
      }),
    }),
    signal,
  });
  if (!response.body) throw new ApiError("浏览器不支持流式响应");
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let text = "";
  try {
    if (response.headers.get("content-type")?.startsWith("text/event-stream"))
      return await readChatEvents(reader, options?.onStage);
    while (true) {
      const chunk = await reader.read();
      text += decoder.decode(chunk.value, { stream: !chunk.done });
      onText(text);
      if (chunk.done) break;
    }
  } finally {
    reader.releaseLock();
  }
  if (!text.trim()) throw new ApiError("助手没有返回内容，请重试");
}
