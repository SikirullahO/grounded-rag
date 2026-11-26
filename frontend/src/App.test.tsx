import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { api, ApiError, type ChatResponse, type DocumentInfo, type SessionInfo } from "./api";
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
  ...overrides,
});

const answer: ChatResponse = {
  status: "answered",
  answer: "CronJobs default to Allow [S1].",
  citations: [
    {
      id: "S1",
      document_id: "d1",
      filename: "cron-jobs.md",
      title: "CronJob",
      page: null,
      heading: "Concurrency policy",
      quote: "Allow (default)",
      passage: "Allow (default): The CronJob allows concurrently running Jobs",
    },
  ],
  search_query: "default concurrency policy",
  warnings: [],
  retrieved_count: 5,
  latency_ms: 2100,
  cost_usd: 0.001,
};

beforeEach(() => {
  localStorage.clear();
  Element.prototype.scrollIntoView = () => {};
  window.matchMedia = ((query: string) => ({ matches: false, media: query })) as typeof window.matchMedia;
  vi.spyOn(api, "startSession").mockResolvedValue(session);
  vi.spyOn(api, "session").mockResolvedValue(session);
  vi.spyOn(api, "documents").mockResolvedValue([doc({ shared: true, id: "shared", filename: "cron-jobs.md" })]);
});

afterEach(() => vi.restoreAllMocks());

async function renderApp() {
  render(<App />);
  return await screen.findByRole("heading", { name: "What would you like to know?" });
}

test("asking a question shows the cited answer and saves the chat to recent chats", async () => {
  const ask = vi.spyOn(api, "ask").mockResolvedValue(answer);
  await renderApp();

  const input = screen.getByLabelText("Ask a question about your documents");
  await userEvent.type(input, "What is the default concurrency policy?{Enter}");

  expect(await screen.findByRole("button", { name: "Show source S1" })).toBeTruthy();
  expect(ask).toHaveBeenCalledWith("What is the default concurrency policy?", []);
  const sidebar = screen.getByRole("complementary", { name: "Navigation" });
  expect(within(sidebar).getByRole("button", { name: "What is the default concurrency policy?" })).toBeTruthy();
  expect(localStorage.getItem("grounded-rag:conversations:guest-1")).toContain("concurrency");
});

test("Shift+Enter inserts a new line instead of sending", async () => {
  const ask = vi.spyOn(api, "ask").mockResolvedValue(answer);
  await renderApp();
  const input = screen.getByLabelText("Ask a question about your documents") as HTMLTextAreaElement;
  await userEvent.type(input, "line one{Shift>}{Enter}{/Shift}line two");
  expect(input.value).toBe("line one\nline two");
  expect(ask).not.toHaveBeenCalled();
});

test("the send button is disabled while a request is in progress", async () => {
  let resolve!: (value: ChatResponse) => void;
  vi.spyOn(api, "ask").mockReturnValue(new Promise((r) => (resolve = r)));
  await renderApp();
  const send = screen.getByRole("button", { name: "Send" }) as HTMLButtonElement;
  expect(send.disabled).toBe(true);

  await userEvent.type(screen.getByLabelText("Ask a question about your documents"), "First question?{Enter}");
  expect(screen.getByText(/Searching your documents/)).toBeTruthy();
  await userEvent.type(screen.getByLabelText("Ask a question about your documents"), "Second one");
  expect((screen.getByRole("button", { name: "Waiting for answer" }) as HTMLButtonElement).disabled).toBe(true);

  resolve(answer);
  expect(await screen.findByRole("button", { name: "Show source S1" })).toBeTruthy();
});

test("a failed request shows the error and restores the typed question", async () => {
  vi.spyOn(api, "ask").mockRejectedValue(new ApiError("Daily limit reached.", 429, "quota_exceeded"));
  await renderApp();
  const input = screen.getByLabelText("Ask a question about your documents") as HTMLTextAreaElement;
  await userEvent.type(input, "Will this fail?{Enter}");

  expect(await screen.findByText("Daily limit reached.")).toBeTruthy();
  expect(input.value).toBe("Will this fail?");
  expect(screen.getByRole("button", { name: /Try again/ })).toBeTruthy();
});

test("follow-up questions send prior turns as history; New chat starts fresh", async () => {
  const ask = vi.spyOn(api, "ask").mockResolvedValue(answer);
  await renderApp();
  const input = () => screen.getByLabelText("Ask a question about your documents");

  await userEvent.type(input(), "First question?{Enter}");
  await screen.findByRole("button", { name: "Show source S1" });
  await userEvent.type(input(), "And the second?{Enter}");
  await waitFor(() => expect(ask).toHaveBeenCalledTimes(2));
  expect(ask.mock.calls[1][1]).toEqual([
    { role: "user", content: "First question?" },
    { role: "assistant", content: answer.answer },
  ]);

  await userEvent.click(screen.getByRole("button", { name: "New chat" }));
  expect(await screen.findByRole("heading", { name: "What would you like to know?" })).toBeTruthy();
  await userEvent.click(screen.getByRole("button", { name: "First question?" }));
  expect(screen.getByText("And the second?")).toBeTruthy();
});

test("documents view lists real statuses and does not call processing documents ready", async () => {
  vi.spyOn(api, "documents").mockResolvedValue([
    doc({ id: "a", filename: "draft.pdf", title: null, status: "processing" }),
    doc({ id: "b", filename: "bad.pdf", title: null, status: "failed", error: "Scanned PDFs are not supported." }),
    doc({ id: "c", filename: "shared.md", title: "Shared guide", shared: true }),
  ]);
  await renderApp();
  await userEvent.click(screen.getByRole("button", { name: /Documents/ }));

  const own = screen.getByRole("heading", { name: "Your documents" }).nextElementSibling as HTMLElement;
  expect(within(own).getByText("Processing")).toBeTruthy();
  expect(within(own).queryByText("Ready for questions")).toBeNull();
  expect(within(own).getByText("Scanned PDFs are not supported.")).toBeTruthy();
  expect(screen.getByText(/up to 5 MB each/)).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Delete shared.md" })).toBeNull();
});

test("uploading from the composer shows the document's processing status", async () => {
  const documents = vi
    .spyOn(api, "documents")
    .mockResolvedValueOnce([])
    .mockResolvedValue([doc({ id: "new", filename: "guide.md", title: null, status: "pending" })]);
  vi.spyOn(api, "upload").mockResolvedValue(doc({ id: "new", filename: "guide.md", title: null, status: "pending" }));
  await renderApp();

  const fileInput = document.querySelector('input[type="file"]') as HTMLInputElement;
  await userEvent.upload(fileInput, new File(["# Guide"], "guide.md", { type: "text/markdown" }));

  const chips = await screen.findByRole("list", { name: "Uploaded in this chat" });
  expect(within(chips).getByText("guide.md")).toBeTruthy();
  expect(within(chips).getByText("Queued")).toBeTruthy();
  expect(documents).toHaveBeenCalled();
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

test("the chat warns that documents still processing are not searched yet", async () => {
  vi.spyOn(api, "documents").mockResolvedValue([doc({ status: "processing" })]);
  await renderApp();
  expect(await screen.findByText(/1 document is still processing and won't be searched until ready/)).toBeTruthy();
});
