import type { FeatureCollection } from "geojson";

export interface User {
  id: number;
  username: string;
  email: string;
}
export interface Session {
  user: User;
  access_token: string;
  refresh_token: string;
}
export interface Trip {
  id: number;
  adcode: string;
  create_time: string;
}
export interface Bill {
  id: number;
  amount: string | number;
  category: number;
  custom_category?: string | null;
}
export interface Note {
  id: number;
  trip_id: number;
  content: string;
}
export interface Plan {
  id: number;
  adcode: string;
  content: string;
  update_time: string;
}
export interface Budget extends Bill {
  adcode: string;
  update_time: string;
}
export interface City {
  code: string;
  name: string;
}
export type CityGeo = FeatureCollection;
export interface Ride {
  mode: string;
  start_time: string;
  end_time?: string;
  cost: number;
}
export interface Activity {
  type: string;
  position: string;
  start?: string;
  end?: string;
  vehicle?: string;
  transport_status?: "date_matched" | "reference";
  service_date?: string;
  queried_at?: string;
  source?: string;
  source_status?: "reference";
  source_reason?: string;
  start_time: string;
  end_time?: string;
  cost: number;
  transports?: Ride[];
}
export interface PlanningSourceIssue {
  source: string;
  reason: string;
}
export interface Itinerary {
  days: number;
  people: number;
  total_cost: number;
  warning?: string | null;
  unmet_attractions?: string[];
  source_issues?: PlanningSourceIssue[];
  itinerary: { day: number; date?: string; activities: Activity[] }[];
}
export type ChatStatus = "success" | "partial" | "clarification" | "no_solution" |
  "tool_error" | "model_error" | "authorization_error";
export interface ChatResult {
  status: ChatStatus;
  message: string;
  code?: string | null;
  retryable?: boolean;
  citations?: { doc_id: string; chunk_id: string; source: string; title: string; quote: string }[];
  data: ((Itinerary | { missing_fields?: string[]; warning?: string; source_issues?: PlanningSourceIssue[] }) & {
    draft?: PlanningDraftRef;
    billing_ref?: string;
  }) | null;
}
export interface PlanningDraftRef {
  thread_id: string;
  revision: number;
}

export type ChatStage = "routing" | "slots" | "data" | "search";
export interface Message {
  id: string;
  role: "user" | "assistant";
  raw: string;
  interrupted?: boolean;
  result?: ChatResult;
  planningQuery?: string;
}
