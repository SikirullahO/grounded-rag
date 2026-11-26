import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import {
  api,
  ApiError,
  type ChatResponse,
  type ConversationDetail,
  type ConversationSummary,
  type DocumentInfo,
  type SessionInfo,
} from "./api";
import App from "./App";

const session: SessionInfo = {
  guest_id: "guest-1",
  expires_at: "2030-01-01T00:00:00Z",
  limits: {
    questions_per_day: 40,
    questions_used_today: 0,
    uploads_per_day: 20,
    uploads_used_today: 0,
    max_documents: 10,
    max_upload_mb: 5,
  },
};

const doc = (overrides: Partial<DocumentInfo>): DocumentInfo => ({
  id: "d1",
  filename: "notes.md",
  title: "Notes",
  file_type: "md",
  size_bytes: 2048,
  status: "ready",
  error: null,
  page_count: null,
  chunk_count: 3,
  shared: false,
  created_at: "2030-01-01T00:00:00Z",
  pii_redactions: {},
  withheld_chunks: 0,
  ...overrides,
});

const citation = {
  id: "S1",
  document_id: "d1",
  filename: "cron-jobs.md",
  title: "CronJob",
  page: null,
  heading: "Concurrency policy",
  quote: "Allow (default)",
  passage: "Allow (default): The CronJob allows concurrently running Jobs",
};

const answer = (overrides: Partial<ChatResponse> = {}): ChatResponse => ({
  status: "answered",
  answer: "CronJobs default to Allow [S1].",
  citations: [citation],
  search_query: "default concurrency policy",
  warnings: [],
  retrieved_count: 5,
  latency_ms: 2100,
  cost_usd: 0.001,
  conversation_id: "conv-1",
  message_id: 2,
  ...overrides,
});

const summary = (id: string, title: string): ConversationSummary => ({
  id,
  title,
  created_at: "2030-01-01T00:00:00Z",
  updated_at: "2030-01-01T00:00:00Z",
  message_count: 2,
});

const detail: ConversationDetail = {
  id: "conv-1",
  title: "Default policy?",
  created_at: "2030-01-01T00:00:00Z",
  updated_at: "2030-01-01T00:00:00Z",
  messages: [
    { id: 1, role: "user", content: "Default policy?", status: null, citations: [], details: {}, created_at: "" },
    {
      id: 2,
      role: "assistant",
      content: "CronJobs default to Allow [S1].",
      status: "answered",
      citations: [citation],
      details: { search_query: "default policy", warnings: [], retrieved_count: 5, latency_ms: 1000 },
      created_at: "",
    },
    { id: 3, role: "user", content: "And photosynthesis?", status: null, citations: [], details: {}, created_at: "" },
    {
      id: 4,
      role: "assistant",
      content: "Plants turn light into sugar.",
      status: "general_knowledge",
      citations: [],
      details: {},
      created_at: "",
    },
  ],
};

beforeEach(() => {
  localStorage.clear();
  Element.prototype.scrollIntoView = () => {};
  window.matchMedia = ((query: string) => ({ matches: false, media: query })) as typeof window.matchMedia;
  vi.spyOn(api, "startSession").mockResolvedValue(session);
  vi.spyOn(api, "session").mockResolvedValue(session);
  vi.spyOn(api, "documents").mockResolvedValue([doc({ shared: true, id: "shared", filename: "cron-jobs.md" })]);
  vi.spyOn(api, "conversations").mockResolvedValue([]);
});

afterEach(() => vi.restoreAllMocks());

const composer = () => screen.getByLabelText("Ask a question about your documents") as HTMLTextAreaElement;

async function renderApp() {
  render(<App />);
  return await screen.findByRole("heading", { name: "What would you like to know?" });
}

test("a first question creates a conversation and follow-ups reuse its id", async () => {
  const ask = vi.spyOn(api, "ask").mockResolvedValue(answer());
  const list = vi.spyOn(api, "conversations").mockResolvedValue([]);
  await renderApp();
  list.mockResolvedValue([summary("conv-1", "What is the default policy?")]);

  await userEvent.type(composer(), "What is the default policy?{Enter}");
  expect(await screen.findByRole("button", { name: "Show source S1" })).toBeTruthy();
  expect(screen.getByText("From your documents")).toBeTruthy();
  expect(ask).toHaveBeenLastCalledWith("What is the default policy?", null);

  const sidebar = screen.getByRole("complementary", { name: "Navigation" });
  expect(await within(sidebar).findByRole("button", { name: "What is the default policy?" })).toBeTruthy();
  expect(localStorage.getItem("grounded-rag:active-conversation:guest-1")).toBe("conv-1");

  await userEvent.type(composer(), "And the second?{Enter}");
  await waitFor(() => expect(ask).toHaveBeenCalledTimes(2));
  expect(ask).toHaveBeenLastCalledWith("And the second?", "conv-1");
});

test("after a refresh the open conversation is reloaded from the server in order", async () => {
  localStorage.setItem("grounded-rag:active-conversation:guest-1", "conv-1");
  vi.spyOn(api, "conversations").mockResolvedValue([summary("conv-1", "Default policy?")]);
  const load = vi.spyOn(api, "conversation").mockResolvedValue(detail);
  render(<App />);

  expect(await screen.findByText("Plants turn light into sugar.")).toBeTruthy();
  expect(load).toHaveBeenCalledWith("conv-1");
  const order = Array.from(document.querySelectorAll(".message")).map((el) => el.textContent ?? "");
  expect(order[0]).toContain("Default policy?");
  expect(order[1]).toContain("CronJobs default to Allow");
  expect(order[2]).toContain("And photosynthesis?");
  expect(order[3]).toContain("Plants turn light into sugar.");
  expect(screen.getByRole("button", { name: "Show source S1" })).toBeTruthy();
  expect(screen.getByText("General knowledge · not from your documents")).toBeTruthy();
});

test("selecting a conversation opens it and New chat starts fresh", async () => {
  vi.spyOn(api, "conversations").mockResolvedValue([summary("conv-1", "Default policy?")]);
  vi.spyOn(api, "conversation").mockResolvedValue(detail);
  await renderApp();

  const sidebar = screen.getByRole("complementary", { name: "Navigation" });
  await userEvent.click(await within(sidebar).findByRole("button", { name: "Default policy?" }));
  expect(await screen.findByText("Plants turn light into sugar.")).toBeTruthy();

  await userEvent.click(screen.getAllByRole("button", { name: "New chat" })[0]);
  expect(await screen.findByRole("heading", { name: "What would you like to know?" })).toBeTruthy();
  expect(localStorage.getItem("grounded-rag:active-conversation:guest-1")).toBeNull();
});

test("a conversation that no longer exists falls back to a new chat", async () => {
  localStorage.setItem("grounded-rag:active-conversation:guest-1", "gone");
  vi.spyOn(api, "conversation").mockRejectedValue(new ApiError("Conversation not found.", 404, "not_found"));
  render(<App />);
  expect(await screen.findByRole("heading", { name: "What would you like to know?" })).toBeTruthy();
});

test("a failed request leaves no message behind and restores the question", async () => {
  vi.spyOn(api, "ask").mockRejectedValue(new ApiError("The safety check is temporarily unavailable.", 503, "x"));
  await renderApp();
  await userEvent.type(composer(), "Will this fail?{Enter}");

  expect(await screen.findByText("The safety check is temporarily unavailable.")).toBeTruthy();
  expect(screen.getByText(/Nothing was saved/)).toBeTruthy();
  expect(composer().value).toBe("Will this fail?");
  expect(document.querySelectorAll(".message--user")).toHaveLength(0);
});

test("general knowledge, clarification and support replies are labelled distinctly", async () => {
  const ask = vi.spyOn(api, "ask");
  await renderApp();

  ask.mockResolvedValueOnce(answer({ status: "general_knowledge", answer: "Plants make sugar.", citations: [] }));
  await userEvent.type(composer(), "What is photosynthesis?{Enter}");
  expect(await screen.findByText("General knowledge · not from your documents")).toBeTruthy();
  expect(screen.queryByRole("list", { name: "Sources" })).toBeNull();

  ask.mockResolvedValueOnce(answer({ status: "needs_clarification", answer: "Which tool?", citations: [] }));
  await userEvent.type(composer(), "How do I configure it?{Enter}");
  expect(await screen.findByText("Clarifying question")).toBeTruthy();

  ask.mockResolvedValueOnce(answer({ status: "support", answer: "Please reach out to 988.", citations: [] }));
  await userEvent.type(composer(), "I feel awful{Enter}");
  expect(await screen.findByText("You're not alone")).toBeTruthy();
});

test("Shift+Enter inserts a new line instead of sending", async () => {
  const ask = vi.spyOn(api, "ask").mockResolvedValue(answer());
  await renderApp();
  await userEvent.type(composer(), "line one{Shift>}{Enter}{/Shift}line two");
  expect(composer().value).toBe("line one\nline two");
  expect(ask).not.toHaveBeenCalled();
});

test("the send button is disabled while a request is in progress", async () => {
  let resolve!: (value: ChatResponse) => void;
  vi.spyOn(api, "ask").mockReturnValue(new Promise((r) => (resolve = r)));
  await renderApp();
  expect((screen.getByRole("button", { name: "Send" }) as HTMLButtonElement).disabled).toBe(true);

  await userEvent.type(composer(), "First question?{Enter}");
  expect(screen.getByText(/Thinking and checking sources/)).toBeTruthy();
  await userEvent.type(composer(), "Second one");
  expect((screen.getByRole("button", { name: "Waiting for answer" }) as HTMLButtonElement).disabled).toBe(true);

  resolve(answer());
  expect(await screen.findByRole("button", { name: "Show source S1" })).toBeTruthy();
});

test("documents show real statuses, redactions, and failed ones can be reprocessed", async () => {
  vi.spyOn(api, "documents").mockResolvedValue([
    doc({ id: "a", filename: "draft.pdf", title: null, status: "processing" }),
    doc({ id: "b", filename: "bad.pdf", title: null, status: "failed", error: "Safety check unavailable." }),
    doc({ id: "c", filename: "billing.md", title: null, pii_redactions: { payment_card: 2 }, withheld_chunks: 1 }),
    doc({ id: "s", filename: "shared.md", title: "Shared guide", shared: true }),
  ]);
  const reprocess = vi.spyOn(api, "reprocessDocument").mockResolvedValue(doc({ id: "b", status: "pending" }));
  await renderApp();
  await userEvent.click(screen.getByRole("button", { name: /Documents/ }));

  const own = screen.getByRole("heading", { name: "Your documents" }).nextElementSibling as HTMLElement;
  expect(within(own).getByText("Processing")).toBeTruthy();
  expect(within(own).getAllByText("Ready for questions")).toHaveLength(1);
  expect(within(own).getByText("Redacted before indexing: 2 card numbers.")).toBeTruthy();
  expect(within(own).getByText(/1 passage was withheld by the safety policy/)).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Delete shared.md" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Reprocess draft.pdf" })).toBeNull();

  await userEvent.click(screen.getByRole("button", { name: "Reprocess bad.pdf" }));
  expect(reprocess).toHaveBeenCalledWith("b");
});

test("re-uploading the same file reports the existing document", async () => {
  vi.spyOn(api, "upload").mockResolvedValue(doc({ id: "d1", filename: "notes.md", already_uploaded: true }));
  await renderApp();
  await userEvent.click(screen.getByRole("button", { name: /Documents/ }));
  const input = document.querySelector('input[type="file"]') as HTMLInputElement;
  await userEvent.upload(input, new File(["# Notes"], "notes.md", { type: "text/markdown" }));
  expect(await screen.findByText('notes.md is already uploaded as "Notes".')).toBeTruthy();
});

test("uploading from the composer shows the document's processing status", async () => {
  vi.spyOn(api, "documents")
    .mockResolvedValueOnce([])
    .mockResolvedValue([doc({ id: "new", filename: "guide.md", title: null, status: "pending" })]);
  vi.spyOn(api, "upload").mockResolvedValue(doc({ id: "new", filename: "guide.md", title: null, status: "pending" }));
  await renderApp();

  const fileInput = document.querySelector('input[type="file"]') as HTMLInputElement;
  await userEvent.upload(fileInput, new File(["# Guide"], "guide.md", { type: "text/markdown" }));
  const chips = await screen.findByRole("list", { name: "Uploaded in this chat" });
  expect(within(chips).getByText("guide.md")).toBeTruthy();
  expect(within(chips).getByText("Queued")).toBeTruthy();
  expect(await screen.findByText(/1 document is still processing/)).toBeTruthy();
});

test("files over the size limit are rejected before upload", async () => {
  const upload = vi.spyOn(api, "upload");
  await renderApp();
  const fileInput = document.querySelector('input[type="file"]') as HTMLInputElement;
  const big = new File([new Uint8Array(6 * 1024 * 1024)], "big.pdf", { type: "application/pdf" });
  await userEvent.upload(fileInput, big);
  expect(await screen.findByText("big.pdf is larger than 5 MB.")).toBeTruthy();
  expect(upload).not.toHaveBeenCalled();
});
