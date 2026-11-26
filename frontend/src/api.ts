export type DocumentStatus = "pending" | "processing" | "ready" | "failed";

export interface DocumentInfo {
  id: string;
  filename: string;
  title: string | null;
  file_type: string;
  size_bytes: number;
  status: DocumentStatus;
  error: string | null;
  page_count: number | null;
  chunk_count: number | null;
  shared: boolean;
  created_at: string;
  pii_redactions: Record<string, number>;
  withheld_chunks: number;
  already_uploaded?: boolean;
}

export interface Limits {
  questions_per_day: number;
  questions_used_today: number;
  uploads_per_day: number;
  uploads_used_today: number;
  max_documents: number;
  max_upload_mb: number;
}

export interface SessionInfo {
  guest_id: string;
  expires_at: string;
  limits: Limits;
}

export interface Citation {
  id: string;
  document_id: string;
  filename: string;
  title: string | null;
  page: number | null;
  heading: string | null;
  quote: string | null;
  passage: string;
}

export type AnswerStatus =
  | "answered"
  | "general_knowledge"
  | "needs_clarification"
  | "insufficient_evidence"
  | "refused"
  | "support";

export interface ChatResponse {
  status: AnswerStatus;
  answer: string;
  citations: Citation[];
  search_query: string;
  warnings: string[];
  retrieved_count: number;
  latency_ms: number;
  cost_usd: number;
  conversation_id?: string | null;
  message_id?: number | null;
  created_at?: string | null;
}

export interface ConversationSummary {
  id: string;
  title: string;
  created_at: string;
  updated_at: string;
  message_count: number;
}

export interface StoredMessage {
  id: number;
  role: "user" | "assistant";
  content: string;
  status: AnswerStatus | null;
  citations: Citation[];
  details: {
    search_query?: string;
    warnings?: string[];
    retrieved_count?: number;
    latency_ms?: number;
    cost_usd?: number;
  };
  created_at: string;
}

export interface ConversationDetail {
  id: string;
  title: string;
  created_at: string;
  updated_at: string;
  messages: StoredMessage[];
}

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly code: string,
  ) {
    super(message);
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/api${path}`, { credentials: "same-origin", ...init });
  } catch {
    throw new ApiError("Could not reach the server. Check your connection and try again.", 0, "network");
  }
  if (response.status === 204) {
    return undefined as T;
  }
  const body = await response.json().catch(() => null);
  if (!response.ok) {
    const error = body?.error;
    throw new ApiError(
      error?.message ?? `Request failed (${response.status}).`,
      response.status,
      error?.code ?? "unknown",
    );
  }
  return body as T;
}

const json = (data: unknown): RequestInit => ({
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(data),
});

export type StreamStage = "searching" | "writing" | "checking";

export type StreamEvent = { type: "status"; stage: StreamStage; sources?: number } | { type: "delta"; text: string };

/** Parse complete server-sent events from `buffer`; returns the events and the unparsed rest. */
export function parseSse(buffer: string): { events: Array<{ event: string; data: unknown }>; rest: string } {
  const events: Array<{ event: string; data: unknown }> = [];
  const blocks = buffer.replace(/\r\n/g, "\n").split("\n\n");
  const rest = blocks.pop() ?? "";
  for (const block of blocks) {
    let event = "message";
    const data: string[] = [];
    for (const line of block.split("\n")) {
      if (line.startsWith("event:")) event = line.slice(6).trim();
      else if (line.startsWith("data:")) data.push(line.slice(5).trimStart());
    }
    if (data.length) events.push({ event, data: JSON.parse(data.join("\n")) });
  }
  return { events, rest };
}

async function askStream(
  question: string,
  conversationId: string | null,
  onEvent: (event: StreamEvent) => void,
  signal?: AbortSignal,
): Promise<ChatResponse> {
  let response: Response;
  try {
    response = await fetch("/api/chat/stream", {
      credentials: "same-origin",
      signal,
      ...json({ question, conversation_id: conversationId }),
    });
  } catch (err) {
    if (signal?.aborted) throw new ApiError("Stopped.", 0, "aborted");
    throw new ApiError("Could not reach the server. Check your connection and try again.", 0, "network");
  }
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    throw new ApiError(
      body?.error?.message ?? `Request failed (${response.status}).`,
      response.status,
      body?.error?.code ?? "unknown",
    );
  }
  if (!response.body) return request<ChatResponse>("/chat", json({ question, conversation_id: conversationId }));

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const parsed = parseSse(buffer);
      buffer = parsed.rest;
      for (const { event, data } of parsed.events) {
        const payload = data as Record<string, unknown>;
        if (event === "final") return payload as unknown as ChatResponse;
        if (event === "error") {
          throw new ApiError(String(payload.message ?? "Request failed."), 503, String(payload.code ?? "unknown"));
        }
        if (event === "status") onEvent({ type: "status", stage: payload.stage as StreamStage, sources: payload.sources as number });
        if (event === "delta") onEvent({ type: "delta", text: String(payload.text ?? "") });
      }
    }
  } catch (err) {
    if (err instanceof ApiError) throw err;
    if (signal?.aborted) throw new ApiError("Stopped.", 0, "aborted");
    throw new ApiError("The connection was interrupted. Please try again.", 0, "network");
  }
  throw new ApiError("The connection was interrupted before the answer finished.", 0, "network");
}

export const api = {
  startSession: () => request<SessionInfo>("/session", { method: "POST" }),
  session: () => request<SessionInfo>("/session"),
  documents: () => request<DocumentInfo[]>("/documents"),
  upload: (file: File) => {
    const form = new FormData();
    form.append("file", file);
    return request<DocumentInfo>("/documents", { method: "POST", body: form });
  },
  deleteDocument: (id: string) => request<void>(`/documents/${id}`, { method: "DELETE" }),
  reprocessDocument: (id: string) => request<DocumentInfo>(`/documents/${id}/reprocess`, { method: "POST" }),
  askStream,
  ask: (question: string, conversationId: string | null) =>
    request<ChatResponse>("/chat", json({ question, conversation_id: conversationId })),
  conversations: () => request<ConversationSummary[]>("/conversations"),
  conversation: (id: string) => request<ConversationDetail>(`/conversations/${id}`),
  deleteConversation: (id: string) => request<void>(`/conversations/${id}`, { method: "DELETE" }),
};

export function toResponse(message: StoredMessage): ChatResponse {
  return {
    status: message.status ?? "answered",
    answer: message.content,
    citations: message.citations ?? [],
    search_query: message.details?.search_query ?? "",
    warnings: message.details?.warnings ?? [],
    retrieved_count: message.details?.retrieved_count ?? 0,
    latency_ms: message.details?.latency_ms ?? 0,
    cost_usd: message.details?.cost_usd ?? 0,
    message_id: message.id,
    created_at: message.created_at,
  };
}
