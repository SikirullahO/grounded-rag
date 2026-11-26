import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { api, ApiError, type ChatResponse, type HistoryTurn } from "../api";
import { AnswerView } from "./AnswerView";

const MAX_CHARS = 1000;
const HISTORY_TURNS = 6;

type Message =
  | { role: "user"; text: string }
  | { role: "assistant"; response: ChatResponse }
  | { role: "error"; text: string; question: string };

const EXAMPLES = [
  "What happens if a CronJob misses more than 100 schedules?",
  "How are CPU and memory limits enforced differently?",
  "What is the difference between a Role and a ClusterRole?",
];

function toHistory(messages: Message[]): HistoryTurn[] {
  const turns: HistoryTurn[] = [];
  for (const message of messages) {
    if (message.role === "user") turns.push({ role: "user", content: message.text });
    if (message.role === "assistant" && message.response.status === "answered") {
      turns.push({ role: "assistant", content: message.response.answer.slice(0, 2000) });
    }
  }
  return turns.slice(-HISTORY_TURNS);
}

export function ChatPanel({ onAnswered }: { onAnswered?: () => void }) {
  const [messages, setMessages] = useState<Message[]>([]);
  const [draft, setDraft] = useState("");
  const [pending, setPending] = useState(false);
  const end = useRef<HTMLDivElement>(null);

  useEffect(() => {
    end.current?.scrollIntoView?.({ behavior: "smooth" });
  }, [messages, pending]);

  const ask = async (question: string) => {
    const text = question.trim();
    if (!text || pending) return;
    const history = toHistory(messages);
    setMessages((current) => [...current, { role: "user", text }]);
    setDraft("");
    setPending(true);
    try {
      const response = await api.ask(text, history);
      setMessages((current) => [...current, { role: "assistant", response }]);
    } catch (err) {
      const message = err instanceof ApiError ? err.message : "Something went wrong.";
      setMessages((current) => [...current, { role: "error", text: message, question: text }]);
    } finally {
      setPending(false);
      onAnswered?.();
    }
  };

  const submit = (event: FormEvent) => {
    event.preventDefault();
    void ask(draft);
  };

  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      void ask(draft);
    }
  };

  return (
    <section className="panel chat" aria-label="Chat">
      <div className="messages" aria-live="polite">
        {messages.length === 0 && (
          <div className="empty">
            <h2>Ask about your documents</h2>
            <p>
              Answers are generated only from the uploaded and demo documents, with numbered citations you can
              open to check the source passage. If the documents don't support an answer, you'll be told so.
            </p>
            <div className="examples">
              {EXAMPLES.map((example) => (
                <button key={example} type="button" className="example" onClick={() => void ask(example)}>
                  {example}
                </button>
              ))}
            </div>
          </div>
        )}
        {messages.map((message, index) => (
          <div key={index} className={`message message--${message.role}`}>
            {message.role === "user" && <p>{message.text}</p>}
            {message.role === "assistant" && <AnswerView response={message.response} />}
            {message.role === "error" && (
              <div className="error" role="alert">
                <p>{message.text}</p>
                <button type="button" className="button button--secondary" onClick={() => void ask(message.question)}>
                  Try again
                </button>
              </div>
            )}
          </div>
        ))}
        {pending && (
          <div className="message message--assistant">
            <p className="thinking">Searching documents and checking sources…</p>
          </div>
        )}
        <div ref={end} />
      </div>
      <form className="composer" onSubmit={submit}>
        <label htmlFor="question" className="visually-hidden">
          Question
        </label>
        <textarea
          id="question"
          value={draft}
          maxLength={MAX_CHARS}
          rows={2}
          placeholder="Ask a question about the documents…"
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={onKeyDown}
          disabled={pending}
        />
        <div className="composer__actions">
          <span className="hint">
            {draft.length}/{MAX_CHARS}
          </span>
          <button type="submit" className="button" disabled={pending || draft.trim().length < 3}>
            Ask
          </button>
        </div>
      </form>
    </section>
  );
}
