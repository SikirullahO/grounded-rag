import { afterEach, expect, test, vi } from "vitest";
import { api, ApiError, parseSse, type StreamEvent } from "./api";

afterEach(() => vi.restoreAllMocks());

function mockFetch(response: Response | Error) {
  return vi
    .spyOn(globalThis, "fetch")
    .mockImplementation(() => (response instanceof Error ? Promise.reject(response) : Promise.resolve(response)));
}

test("server error messages are surfaced", async () => {
  mockFetch(
    new Response(JSON.stringify({ error: { code: "quota_exceeded", message: "Daily limit reached." } }), {
      status: 429,
    }),
  );
  await expect(api.ask("q", null)).rejects.toMatchObject({
    message: "Daily limit reached.",
    status: 429,
    code: "quota_exceeded",
  });
});

test("network failures become a friendly ApiError", async () => {
  mockFetch(new TypeError("Failed to fetch"));
  const error = await api.documents().catch((e) => e);
  expect(error).toBeInstanceOf(ApiError);
  expect(error.code).toBe("network");
});

test("non-JSON error bodies fall back to the status code", async () => {
  mockFetch(new Response("<html>Bad gateway</html>", { status: 502 }));
  await expect(api.session()).rejects.toMatchObject({ message: "Request failed (502).", status: 502 });
});

test("questions are posted as JSON with the conversation id", async () => {
  const fetchMock = mockFetch(new Response(JSON.stringify({ status: "answered" }), { status: 200 }));
  await api.ask("What is a Job?", "conv-1");
  const [url, init] = fetchMock.mock.calls[0];
  expect(url).toBe("/api/chat");
  expect(init?.method).toBe("POST");
  expect(JSON.parse(init?.body as string)).toEqual({ question: "What is a Job?", conversation_id: "conv-1" });
});

test("conversation and reprocess endpoints use the expected routes", async () => {
  const fetchMock = mockFetch(new Response("[]", { status: 200 }));
  await api.conversations();
  expect(fetchMock.mock.calls[0][0]).toBe("/api/conversations");
  fetchMock.mockResolvedValue(new Response("{}", { status: 200 }));
  await api.reprocessDocument("d1");
  expect(fetchMock.mock.calls[1][0]).toBe("/api/documents/d1/reprocess");
  expect(fetchMock.mock.calls[1][1]?.method).toBe("POST");
});

const NL = "\n";
const event = (name: string, data: unknown) => `event: ${name}${NL}data: ${JSON.stringify(data)}${NL}${NL}`;

test("parseSse returns complete events and keeps the partial remainder", () => {
  const { events, rest } = parseSse(
    event("status", { stage: "writing" }) + event("delta", { text: "Hi" }) + "event: fin",
  );
  expect(events).toEqual([
    { event: "status", data: { stage: "writing" } },
    { event: "delta", data: { text: "Hi" } },
  ]);
  expect(rest).toBe("event: fin");
});

function sseResponse(chunks: string[]): Response {
  const encoder = new TextEncoder();
  const body = new ReadableStream({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(encoder.encode(chunk));
      controller.close();
    },
  });
  return new Response(body, { status: 200, headers: { "Content-Type": "text/event-stream" } });
}

test("askStream reports events in order and resolves with the final answer", async () => {
  const full =
    event("status", { stage: "searching" }) +
    event("delta", { text: "Part one. " }) +
    event("delta", { text: "Part two." }) +
    event("final", { status: "answered", answer: "Part one. Part two.", citations: [] });
  // Split mid-event to exercise buffering across network chunks.
  mockFetch(sseResponse([full.slice(0, 37), full.slice(37, 90), full.slice(90)]));
  const seen: StreamEvent[] = [];
  const final = await api.askStream("q", null, (e) => seen.push(e));
  expect(seen).toEqual([
    { type: "status", stage: "searching", sources: undefined },
    { type: "delta", text: "Part one. " },
    { type: "delta", text: "Part two." },
  ]);
  expect(final.answer).toBe("Part one. Part two.");
});

test("askStream turns an error event into an ApiError", async () => {
  mockFetch(sseResponse([event("error", { code: "service_unavailable", message: "Model down." })]));
  await expect(api.askStream("q", null, () => {})).rejects.toMatchObject({
    message: "Model down.",
    code: "service_unavailable",
  });
});

test("askStream reports a stream that ends without a final event", async () => {
  mockFetch(sseResponse([event("delta", { text: "Half" })]));
  await expect(api.askStream("q", null, () => {})).rejects.toMatchObject({ code: "network" });
});

test("askStream surfaces limit errors returned before streaming", async () => {
  mockFetch(new Response(JSON.stringify({ error: { code: "quota_exceeded", message: "Limit." } }), { status: 429 }));
  await expect(api.askStream("q", null, () => {})).rejects.toMatchObject({ status: 429, code: "quota_exceeded" });
});
