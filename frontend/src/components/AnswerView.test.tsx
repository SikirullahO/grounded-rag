import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ChatResponse } from "../api";
import { AnswerView, splitAnswer } from "./AnswerView";

const base: ChatResponse = {
  status: "answered",
  answer: "Jobs retry six times [S1]. CronJobs keep one failure [S2][S9].",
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
  search_query: "q",
  warnings: [],
  retrieved_count: 5,
  latency_ms: 1200,
  cost_usd: 0.001,
};

test("splitAnswer separates citation markers", () => {
  expect(splitAnswer("A [S1] b[S2].")).toEqual(["A ", { citation: "S1" }, " b", { citation: "S2" }, "."]);
});

test("renders markers only for returned citations and source labels with pages", () => {
  render(<AnswerView response={base} />);
  expect(screen.getByRole("button", { name: "Show source S1" })).toBeTruthy();
  expect(screen.getByRole("button", { name: "Show source S2" })).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Show source S9" })).toBeNull();
  expect(screen.getByText("cron.pdf, p. 4")).toBeTruthy();
  expect(screen.getByText("“set by default to 6”")).toBeTruthy();
});

test("clicking a marker expands the cited passage", async () => {
  Element.prototype.scrollIntoView = () => {};
  render(<AnswerView response={base} />);
  expect(screen.queryByLabelText("Passage from jobs.md")).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "Show source S1" }));
  expect(screen.getByLabelText("Passage from jobs.md").textContent).toContain("backoffLimit");
});

test("insufficient evidence is shown as a notice without citations", () => {
  render(
    <AnswerView
      response={{ ...base, status: "insufficient_evidence", answer: "Not enough information.", citations: [] }}
    />,
  );
  expect(screen.getByText("Not enough evidence")).toBeTruthy();
  expect(screen.queryByRole("list", { name: "Sources" })).toBeNull();
});

test("warnings are displayed", () => {
  render(<AnswerView response={{ ...base, warnings: ["Some passages contain instruction-like text."] }} />);
  expect(screen.getByRole("note").textContent).toContain("instruction-like");
});
