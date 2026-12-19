import type { ChatResult, Itinerary } from "./types";

const START = "⟦PLAN⟧";
const END = "⟦/PLAN⟧";
const isRecord = (value: unknown): value is Record<string, unknown> =>
  value !== null && typeof value === "object" && !Array.isArray(value);
const optionalText = (value: unknown) => value === undefined || typeof value === "string";
const positiveInteger = (value: unknown) => typeof value === "number" && Number.isSafeInteger(value) && value > 0;
const cost = (value: unknown) => typeof value === "number" && Number.isFinite(value) && value >= 0;
const optionalStrings = (value: unknown) => value === undefined ||
  (Array.isArray(value) && value.every((item) => typeof item === "string"));
const optionalSourceIssues = (value: unknown) => value === undefined ||
  (Array.isArray(value) && value.every((item) => isRecord(item) &&
    typeof item.source === "string" && typeof item.reason === "string"));

function validRide(value: unknown): boolean {
  return isRecord(value) && typeof value.mode === "string" &&
    typeof value.start_time === "string" && cost(value.cost);
}

function validActivity(value: unknown): boolean {
  return isRecord(value) && typeof value.type === "string" &&
    typeof value.position === "string" && typeof value.start_time === "string" &&
    optionalText(value.start) && optionalText(value.end) &&
    optionalText(value.vehicle) && optionalText(value.end_time) && cost(value.cost) &&
    optionalText(value.service_date) && optionalText(value.queried_at) &&
    optionalText(value.source) && optionalText(value.source_reason) &&
    (value.source_status === undefined || value.source_status === "reference") &&
    (value.transport_status === undefined || value.transport_status === "reference" || value.transport_status === "date_matched") &&
    (value.transports === undefined ||
      (Array.isArray(value.transports) && value.transports.every(validRide)));
}

export function isItinerary(value: unknown): value is Itinerary {
  return (
    isRecord(value) && positiveInteger(value.days) && positiveInteger(value.people) &&
    cost(value.total_cost) && (value.warning === null || optionalText(value.warning)) &&
    optionalStrings(value.unmet_attractions) &&
    optionalSourceIssues(value.source_issues) &&
    Array.isArray(value.itinerary) && value.itinerary.length === value.days &&
    value.itinerary.every(
      (day) =>
        isRecord(day) && positiveInteger(day.day) && optionalText(day.date) &&
        Array.isArray(day.activities) &&
        day.activities.every(validActivity),
    )
  );
}

export function isChatResult(value: unknown): value is ChatResult {
  return isRecord(value) && typeof value.message === "string" &&
    (value.retryable === undefined || typeof value.retryable === "boolean") &&
    typeof value.status === "string" &&
    (value.citations === undefined || (Array.isArray(value.citations) &&
      value.citations.every((item) => isRecord(item) &&
        ["doc_id", "chunk_id", "source", "title", "quote"].every((key) => typeof item[key] === "string")))) &&
    ["success", "partial", "clarification", "no_solution", "tool_error", "model_error", "authorization_error"].includes(value.status) &&
    (value.data === null || (isRecord(value.data) &&
      optionalText(value.data.billing_ref) &&
      (value.data.draft === undefined || (isRecord(value.data.draft) &&
        typeof value.data.draft.thread_id === "string" && positiveInteger(value.data.draft.revision))) &&
      ("itinerary" in value.data ? isItinerary(value.data) :
        optionalStrings(value.data.missing_fields) && optionalText(value.data.warning) &&
          optionalSourceIssues(value.data.source_issues))));
}
export function parseReply(raw: string, finished = true) {
  const plans: Itinerary[] = [];
  let text = "",
    rest = raw,
    broken = false;
  while (rest.includes(START)) {
    const start = rest.indexOf(START);
    text += rest.slice(0, start);
    const end = rest.indexOf(END, start + START.length);
    if (end === -1) {
      broken = finished;
      rest = "";
      break;
    }
    try {
      const value = JSON.parse(rest.slice(start + START.length, end));
      if (!isItinerary(value)) throw new Error("invalid itinerary");
      plans.push(value);
    } catch {
      broken = true;
    }
    rest = rest.slice(end + END.length);
  }
  // 哨兵可能在任意 UTF-8 数据块边界被拆开，避免把半截标记显示给用户。
  if (!finished) {
    for (let i = START.length - 1; i > 0; i--) {
      if (rest.endsWith(START.slice(0, i))) {
        rest = rest.slice(0, -i);
        break;
      }
    }
  }
  return { text: text + rest, plans, broken };
}
