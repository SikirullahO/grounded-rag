import { useEffect, useRef, useState } from "react";
import { api, ApiError } from "../api";
import { titleFrom, toHistory, type Conversation, type Message } from "../conversations";
import { isProcessing, type DocumentsState } from "../useDocuments";
import { AnswerView } from "./AnswerView";
import { Composer } from "./Composer";
import { AlertIcon, BrandMark, RetryIcon } from "./Icons";

const EXAMPLES = [
  "What happens if a CronJob misses more than 100 schedules?",
  "How are CPU and memory limits enforced differently?",
  "What is the difference between a Role and a ClusterRole?",
  "When should I use a StatefulSet instead of a Deployment?",
];

interface Props {
  conversation: Conversation;
  onChange: (id: string, update: (conversation: Conversation) => Conversation) => void;
  docs: DocumentsState;
  onAsked: () => void;
  onShowDocuments: () => void;
}

function questionBefore(messages: Message[], index: number): string | undefined {
  for (let i = index - 1; i >= 0; i--) {
    const message = messages[i];
    if (message.role === "user") return message.text;
  }
  return undefined;
}

export function ChatView({ conversation, onChange, docs, onAsked, onShowDocuments }: Props) {
  const [draft, setDraft] = useState("");
  const [pending, setPending] = useState(false);
  const [attachmentIds, setAttachmentIds] = useState<string[]>([]);
  const [uploadErrors, setUploadErrors] = useState<string[]>([]);
  const end = useRef<HTMLDivElement>(null);
  const { messages } = conversation;

  useEffect(() => {
    end.current?.scrollIntoView?.({ behavior: "smooth", block: "end" });
  }, [messages.length, pending]);

  const ask = async (question: string) => {
    const text = question.trim();
    if (!text || pending) return;
    const history = toHistory(messages);
    const id = conversation.id;
    const append = (message: Message) =>
      onChange(id, (c) => ({
        ...c,
        title: c.messages.length === 0 ? titleFrom(text) : c.title,
        updatedAt: Date.now(),
        messages: [...c.messages, message],
      }));

    append({ role: "user", text });
    setDraft("");
    setPending(true);
    try {
      const response = await api.ask(text, history);
      append({ role: "assistant", response });
    } catch (err) {
      const message = err instanceof ApiError ? err.message : "Something went wrong. Please try again.";
      append({ role: "error", text: message, question: text });
      setDraft((current) => current || text);
    } finally {
      setPending(false);
      onAsked();
    }
  };

  const attach = async (files: File[]) => {
    setUploadErrors([]);
    const result = await docs.upload(files);
    setAttachmentIds((ids) => [...ids, ...result.uploaded.map((d) => d.id)]);
    setUploadErrors(result.errors);
  };

  const attachments = attachmentIds
    .map((id) => docs.documents.find((d) => d.id === id))
    .filter((d): d is NonNullable<typeof d> => Boolean(d));
  const readyCount = docs.documents.filter((d) => d.status === "ready").length;
  const processingCount = docs.documents.filter(isProcessing).length;
  const ownProcessing = docs.documents.filter((d) => !d.shared && isProcessing(d)).length;

  return (
    <div className="chat">
      <div className="thread" aria-live="polite">
        {messages.length === 0 ? (
          <div className="empty">
            <BrandMark size={40} />
            <h1>What would you like to know?</h1>
            <p>
              Answers come only from your documents and the shared Kubernetes demo library, with numbered
              citations you can open to check the source. If the documents don't cover a question, you'll be
              told instead of getting a guess.
            </p>
            <p className="empty__status">
              {readyCount} document{readyCount === 1 ? "" : "s"} ready
              {processingCount > 0 && ` · ${processingCount} processing`} ·{" "}
              <button type="button" className="link-button" onClick={onShowDocuments}>
                Manage documents
              </button>
            </p>
            <div className="examples">
              {EXAMPLES.map((example) => (
                <button key={example} type="button" className="example" onClick={() => void ask(example)}>
                  {example}
                </button>
              ))}
            </div>
          </div>
        ) : (
          messages.map((message, index) => (
            <div key={index} className={`message message--${message.role}`}>
              {message.role === "user" && <div className="bubble">{message.text}</div>}
              {message.role === "assistant" && (
                <AnswerView response={message.response} question={questionBefore(messages, index)} />
              )}
              {message.role === "error" && (
                <div className="notice notice--error" role="alert">
                  <AlertIcon size={18} />
                  <div>
                    <p className="notice__title">The question couldn't be answered</p>
                    <p>{message.text}</p>
                    <button
                      type="button"
                      className="button button--ghost button--small"
                      onClick={() => void ask(message.question)}
                      disabled={pending}
                    >
                      <RetryIcon size={15} /> Try again
                    </button>
                  </div>
                </div>
              )}
            </div>
          ))
        )}
        {pending && (
          <div className="message message--assistant">
            <p className="thinking">
              <span className="dots" aria-hidden="true">
                <span />
                <span />
                <span />
              </span>
              Searching your documents and checking sources…
            </p>
          </div>
        )}
        <div ref={end} />
      </div>
      <div className="composer-wrap">
        {ownProcessing > 0 && (
          <p className="processing-note" role="status">
            <span className="spinner" aria-hidden="true" />
            {ownProcessing === 1 ? "1 document is" : `${ownProcessing} documents are`} still processing and won't be
            searched until ready.
          </p>
        )}
        <Composer
          value={draft}
          onChange={setDraft}
          onSubmit={() => void ask(draft)}
          pending={pending}
          uploading={docs.uploading}
          attachments={attachments}
          uploadErrors={uploadErrors}
          onAttach={(files) => void attach(files)}
        />
      </div>
    </div>
  );
}
