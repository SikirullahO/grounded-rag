import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ChatResponse } from "../api";
import { AnswerView } from "./AnswerView";
import { linkCitations } from "./Markdown";

const base: ChatResponse = {
  status: "answered",
  answer: "Jobs retry **six** times [S1]. CronJobs keep one failure [S2][S9].",
  citations: [
    {
      id: "S1",
      document_id: "d1",
      filename: "jobs.md",
      title: "Jobs",
      page: null,
      heading: "Pod backoff failure policy",
      quote: "set by default to 6",
      passage: "The .spec.backoffLimit is set by default to 6.",
    },
    {
      id: "S2",
      document_id: "d2",
      filename: "cron.pdf",
      title: null,
      page: 4,
      heading: null,
      quote: null,
      passage: "failedJobsHistoryLimit defaults to 1.",
    },
  ],
  search_query: "default job retries",
  warnings: [],
  retrieved_count: 5,
  latency_ms: 1200,
  cost_usd: 0.001,
};

beforeAll(() => {
  Element.prototype.scrollIntoView = () => {};
});

test("linkCitations turns markers into citation links", () => {
  expect(linkCitations("A [S1] b[S12].")).toBe("A [S1](#cite-S1) b[S12](#cite-S12).");
});

test("renders markdown and citation chips, marking unknown sources honestly", () => {
  render(<AnswerView response={base} question="How many retries?" />);
  expect(screen.getByText("six").tagName).toBe("STRONG");
  expect(screen.getByRole("button", { name: "Show source S1" })).toBeTruthy();
  expect(screen.getByRole("button", { name: "Show source S2" })).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Show source S9" })).toBeNull();
  expect(screen.getByTitle("Source details unavailable").textContent).toBe("S9");
});

test("clicking a citation chip expands the matching source with quote and passage", async () => {
  render(<AnswerView response={base} />);
  expect(screen.queryByText("“set by default to 6”")).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "Show source S1" }));
  expect(screen.getByText("“set by default to 6”")).toBeTruthy();
  expect(screen.getByText("The .spec.backoffLimit is set by default to 6.")).toBeTruthy();
});

test("sources without a verified quote say so and show page metadata", async () => {
  render(<AnswerView response={base} />);
  expect(screen.getByText("p. 4")).toBeTruthy();
  await userEvent.click(screen.getByRole("button", { name: /S2\s*cron\.pdf/ }));
  expect(screen.getByText(/No verified quote/)).toBeTruthy();
});

test("raw HTML and javascript links in answers are not rendered", () => {
  const { container } = render(
    <AnswerView
      response={{ ...base, answer: 'Hi <img src=x onerror="alert(1)"> [click](javascript:alert(1)) [S1]' }}
    />,
  );
  expect(container.querySelector("img")).toBeNull();
  const link = screen.getByText("click").closest("a");
  expect(link?.getAttribute("href") ?? "").not.toContain("javascript");
});

test("shows the rewritten search query when it differs from the question", () => {
  render(<AnswerView response={base} question="How many retries?" />);
  expect(screen.getByText(/Searched for “default job retries”/)).toBeTruthy();
});

test("an answer without citation data says so instead of inventing sources", () => {
  render(<AnswerView response={{ ...base, answer: "Six.", citations: [] }} />);
  expect(screen.getByText("No source details were returned for this answer.")).toBeTruthy();
});

test("insufficient evidence is shown as a notice without sources", () => {
  render(
    <AnswerView response={{ ...base, status: "insufficient_evidence", answer: "Not enough information.", citations: [] }} />,
  );
  expect(screen.getByText("Not in your documents")).toBeTruthy();
  expect(screen.queryByRole("list", { name: "Sources" })).toBeNull();
});

test("refusals are labelled as declined", () => {
  render(<AnswerView response={{ ...base, status: "refused", answer: "I can't share that.", citations: [] }} />);
  expect(screen.getByText("Request declined")).toBeTruthy();
});

test("warnings are displayed", () => {
  render(<AnswerView response={{ ...base, warnings: ["Some passages contain instruction-like text."] }} />);
  expect(screen.getByRole("note").textContent).toContain("instruction-like");
});
