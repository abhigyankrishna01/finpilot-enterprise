export type Method = "keyword" | "vector" | "hybrid";
export interface User { username: string; name: string; role: string }
export interface DemoUser { username: string; name: string; role: string; password: string }
export interface Clause { id: string; documentId: string; documentTitle: string; number: string; heading: string; text: string }
export interface DocumentInfo { id: string; title: string; vendor: string | null }
export interface LibraryDocument extends DocumentInfo { clauses: Clause[] }
export interface Reply {
  found: boolean;
  statements: { text: string; clauseId: string }[];
  writtenBy: "clause" | "ai";
  method: Method;
  sources: Clause[];
}
export interface Scores { questions: number; first: number; top3: number; top5: number; mrr: number }
export interface Evaluation {
  model: string;
  clauses: number;
  methods: Record<Method, Scores & { medianMs: number; byKind: Record<string, Scores> }>;
  notFound: { unanswerable: number; correctlyRefused: number; answerable: number; wronglyRefused: number };
}

const KEY = "finpilot";
let token: string | null = null;
try { token = sessionStorage.getItem(KEY); } catch { /* storage can be blocked */ }

export function setToken(value: string | null): void {
  token = value;
  try {
    if (value) sessionStorage.setItem(KEY, value);
    else sessionStorage.removeItem(KEY);
  } catch { /* the token still lives in memory */ }
}
export const hasToken = (): boolean => token !== null;

export async function api<T>(path: string, body?: unknown): Promise<T> {
  const headers: Record<string, string> = {};
  if (token) headers.Authorization = `Bearer ${token}`;
  if (body !== undefined) headers["Content-Type"] = "application/json";
  const response = await fetch(`/api${path}`, {
    method: body === undefined ? "GET" : "POST",
    headers,
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  });
  const data = await response.json().catch(() => null);
  if (!response.ok) throw new Error(data?.message ?? "The contract service did not respond");
  return data as T;
}

export const messageOf = (error: unknown): string => (error instanceof Error ? error.message : String(error));
