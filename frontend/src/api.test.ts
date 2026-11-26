import { afterEach, expect, test, vi } from "vitest";
import { api, ApiError } from "./api";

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
