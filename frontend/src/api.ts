export interface Upload {
  id: string; filename: string; kind: "pdf" | "text" | "video"; bytes: number;
  status: "queued" | "processing" | "ready" | "failed" | "rejected"; stage: string | null; error: string | null;
  pages: number | null; duration_s: string | null; n_chunks: number | null; summary: string | null;
  cost_usd: string | null; trace_url: string | null; created_at: string;
}

export interface Source {
  n: number; id: number; filename: string; kind: string; location: string; text: string;
  page: number | null; section: string | null; t_start: number | null; t_end: number | null;
}

export interface Checks { invalid_citations_removed?: number; unverified_numbers?: string[] }

export interface Turn {
  id: number; question: string; answer: string | null; sources: Source[]; tool_calls: { name: string; args: Record<string, unknown> }[];
  checks: Checks; llm_calls: number; input_tokens: number; output_tokens: number; cost_usd: string | number;
  latency_ms: number | null; trace_url: string | null; error: string | null;
}

export interface Conversation { id: string; title: string | null; turns: number; cost_usd: string; tokens: number; updated_at: string }
export interface ConversationDetail { id: string; title: string | null; turns: Turn[]; cost_usd: number }
export interface Health { ok: boolean; llm_provider: string; chat_model: string; llm_configured: boolean; phoenix_url: string }

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, init);
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(typeof body.detail === "string" ? body.detail : `Request failed (${res.status})`);
  }
  return res.json();
}

export type StreamEvent =
  | { event: "start"; data: { trace_id: string } }
  | { event: "token"; data: { text: string } }
  | { event: "reset"; data: Record<string, never> }
  | { event: "tool"; data: { name: string; label?: string; state: "start" | "done" | "error"; args?: Record<string, unknown> } }
  | { event: "done"; data: Omit<Turn, "id" | "question" | "tool_calls" | "error"> & { turn_id: number; checks: Checks & { tool_calls: Turn["tool_calls"] } } }
  | { event: "error"; data: { message: string; trace_url: string | null } };

/** POST a message and read the server-sent events it streams back. */
export async function streamMessage(conversationId: string, message: string, onEvent: (e: StreamEvent) => void) {
  const res = await fetch(`/api/conversations/${conversationId}/messages`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ message }),
  });
  if (!res.ok || !res.body) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.detail ?? `Request failed (${res.status})`);
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, "\n");
    let i;
    while ((i = buffer.indexOf("\n\n")) >= 0) {
      const raw = buffer.slice(0, i);
      buffer = buffer.slice(i + 2);
      let event = "message";
      const data: string[] = [];
      for (const line of raw.split("\n")) {
        if (line.startsWith("event:")) event = line.slice(6).trim();
        else if (line.startsWith("data:")) data.push(line.slice(5).trimStart());
      }
      if (data.length) onEvent({ event, data: JSON.parse(data.join("\n")) } as StreamEvent);
    }
  }
}

export const usd = (v: number | string | null | undefined) => {
  const n = Number(v ?? 0);
  return n === 0 ? "$0" : n < 0.01 ? `$${n.toFixed(5)}` : `$${n.toFixed(3)}`;
};
export const secs = (ms: number | null | undefined) => (ms == null ? "" : `${(ms / 1000).toFixed(1)} s`);
