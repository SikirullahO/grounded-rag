import type { ChatResponse } from "./api";
import {
  loadConversations,
  newConversation,
  saveConversations,
  storageKey,
  titleFrom,
  toHistory,
  type Conversation,
} from "./conversations";

const answered = (answer: string): ChatResponse => ({
  status: "answered",
  answer,
  citations: [],
  search_query: "",
  warnings: [],
  retrieved_count: 1,
  latency_ms: 1,
  cost_usd: 0,
});

function conversation(id: string, updatedAt: number, messages = 1): Conversation {
  return {
    id,
    title: id,
    createdAt: 0,
    updatedAt,
    messages: Array.from({ length: messages }, () => ({ role: "user" as const, text: "q" })),
  };
}

beforeEach(() => localStorage.clear());

test("conversations round-trip per guest and empty ones are not stored", () => {
  saveConversations("guest-a", [conversation("one", 1), conversation("empty", 2, 0)]);
  expect(loadConversations("guest-a").map((c) => c.id)).toEqual(["one"]);
  expect(loadConversations("guest-b")).toEqual([]);
});

test("most recent conversations are kept first and capped", () => {
  const many = Array.from({ length: 35 }, (_, i) => conversation(`c${i}`, i));
  saveConversations("g", many);
  const loaded = loadConversations("g");
  expect(loaded).toHaveLength(30);
  expect(loaded[0].id).toBe("c34");
});

test("corrupt storage is ignored", () => {
  localStorage.setItem(storageKey("g"), "{not json");
  expect(loadConversations("g")).toEqual([]);
  localStorage.setItem(storageKey("g"), JSON.stringify([{ nope: true }, conversation("ok", 1)]));
  expect(loadConversations("g").map((c) => c.id)).toEqual(["ok"]);
});

test("titles are trimmed to a readable length", () => {
  expect(titleFrom("  What   is a Pod? ")).toBe("What is a Pod?");
  expect(titleFrom("x".repeat(80))).toHaveLength(60);
});

test("history includes user turns and answered assistant turns only, last six", () => {
  const messages: Conversation["messages"] = [
    { role: "user", text: "q1" },
    { role: "assistant", response: answered("a1") },
    { role: "user", text: "q2" },
    { role: "assistant", response: { ...answered("none"), status: "insufficient_evidence" } },
    { role: "error", text: "boom", question: "q2" },
  ];
  expect(toHistory(messages)).toEqual([
    { role: "user", content: "q1" },
    { role: "assistant", content: "a1" },
    { role: "user", content: "q2" },
  ]);
  const long = Array.from({ length: 10 }, (_, i) => ({ role: "user" as const, text: `q${i}` }));
  expect(toHistory(long)).toHaveLength(6);
});

test("new conversations start empty with a unique id", () => {
  const a = newConversation();
  const b = newConversation();
  expect(a.messages).toEqual([]);
  expect(a.id).not.toBe(b.id);
});
