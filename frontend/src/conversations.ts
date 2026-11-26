import type { ChatResponse, HistoryTurn } from "./api";

export type Message =
  | { role: "user"; text: string }
  | { role: "assistant"; response: ChatResponse }
  | { role: "error"; text: string; question: string };

export interface Conversation {
  id: string;
  title: string;
  createdAt: number;
  updatedAt: number;
  messages: Message[];
}

const MAX_CONVERSATIONS = 30;
const HISTORY_TURNS = 6;
const TITLE_CHARS = 60;

// Conversations live only in this browser, scoped to the guest workspace they belong to.
export const storageKey = (guestId: string) => `grounded-rag:conversations:${guestId}`;

export function loadConversations(guestId: string, storage: Storage = localStorage): Conversation[] {
  try {
    const raw = storage.getItem(storageKey(guestId));
    const parsed: unknown = raw ? JSON.parse(raw) : [];
    if (!Array.isArray(parsed)) return [];
    return parsed.filter(
      (c): c is Conversation =>
        typeof c?.id === "string" && typeof c?.title === "string" && Array.isArray(c?.messages),
    );
  } catch {
    return [];
  }
}

export function saveConversations(guestId: string, conversations: Conversation[], storage: Storage = localStorage) {
  const kept = conversations
    .filter((c) => c.messages.length > 0)
    .sort((a, b) => b.updatedAt - a.updatedAt)
    .slice(0, MAX_CONVERSATIONS);
  try {
    storage.setItem(storageKey(guestId), JSON.stringify(kept));
  } catch {
    // Storage full or unavailable: history simply isn't persisted.
  }
}

export function newConversation(now = Date.now()): Conversation {
  return { id: crypto.randomUUID(), title: "New chat", createdAt: now, updatedAt: now, messages: [] };
}

export function titleFrom(question: string): string {
  const text = question.replace(/\s+/g, " ").trim();
  return text.length > TITLE_CHARS ? `${text.slice(0, TITLE_CHARS - 1)}…` : text;
}

export function toHistory(messages: Message[]): HistoryTurn[] {
  const turns: HistoryTurn[] = [];
  for (const message of messages) {
    if (message.role === "user") turns.push({ role: "user", content: message.text });
    if (message.role === "assistant" && message.response.status === "answered") {
      turns.push({ role: "assistant", content: message.response.answer.slice(0, 2000) });
    }
  }
  return turns.slice(-HISTORY_TURNS);
}
