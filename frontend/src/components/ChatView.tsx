import { useEffect, useRef, useState } from "react";
import { api, ApiError, type ChatResponse } from "../api";
import { isProcessing, type DocumentsState } from "../useDocuments";
import { AnswerView } from "./AnswerView";
import { Composer } from "./Composer";
import { AlertIcon, BrandMark, RetryIcon } from "./Icons";

export type ChatMessage = { role: "user"; text: string } | { role: "assistant"; response: ChatResponse };

const EXAMPLES = [
  "What happens if a CronJob misses more than 100 schedules?",
  "How are CPU and memory limits enforced differently?",
  "What is the difference between a Role and a ClusterRole?",
  "Explain DNS to a beginner.",
];

interface Props {
  conversationId: string | null;
  initialMessages: ChatMessage[];
  loading: boolean;
  loadError: string | null;
  onSaved: (conversationId: string) => void;
  docs: DocumentsState;
  onShowDocuments: () => void;
}

function questionBefore(messages: ChatMessage[], index: number): string | undefined {
  for (let i = index - 1; i >= 0; i--) {
    const message = messages[i];
    if (message.role === "user") return message.text;
  }
  return undefined;
}

export function ChatView({
  conversationId,
  initialMessages,
  loading,
  loadError,
  onSaved,
  docs,
  onShowDocuments,
}: Props) {
  const [messages, setMessages] = useState<ChatMessage[]>(initialMessages);
  const [currentId, setCurrentId] = useState<string | null>(conversationId);
  const [draft, setDraft] = useState("");
  const [pending, setPending] = useState(false);
  const [failure, setFailure] = useState<{ text: string; question: string } | null>(null);
  const [attachmentIds, setAttachmentIds] = useState<string[]>([]);
  const [uploadErrors, setUploadErrors] = useState<string[]>([]);
  const end = useRef<HTMLDivElement>(null);

  useEffect(() => setMessages(initialMessages), [initialMessages]);
  useEffect(() => setCurrentId(conversationId), [conversationId]);

  useEffect(() => {
    end.current?.scrollIntoView?.({ behavior: "smooth", block: "end" });
  }, [messages.length, pending, failure]);

  const ask = async (question: string) => {
    const text = question.trim();
    if (!text || pending) return;
    setFailure(null);
    setMessages((current) => [...current, { role: "user", text }]);
    setDraft("");
    setPending(true);
    try {
      const response = await api.ask(text, currentId);
      setMessages((current) => [...current, { role: "assistant", response }]);
      if (response.conversation_id) {
        setCurrentId(response.conversation_id);
        onSaved(response.conversation_id);
      }
    } catch (err) {
      // Nothing was saved on the server, so the optimistic message is removed again.
      setMessages((current) => current.slice(0, -1));
      setFailure({
        text: err instanceof ApiError ? err.message : "Something went wrong. Please try again.",
        question: text,
      });
      setDraft((current) => current || text);
    } finally {
      setPending(false);
    }
  };

  const attach = async (files: File[]) => {
    setUploadErrors([]);
    const result = await docs.upload(files);
    setAttachmentIds((ids) => [...ids, ...result.uploaded.map((d) => d.id).filter((id) => !ids.includes(id))]);
    setUploadErrors([...result.errors, ...result.notes]);
  };

  const attachments = attachmentIds
    .map((id) => docs.documents.find((d) => d.id === id))
    .filter((d): d is NonNullable<typeof d> => Boolean(d));
  const readyCount = docs.documents.filter((d) => d.status === "ready").length;
  const processingCount = docs.documents.filter(isProcessing).length;
  const ownProcessing = docs.documents.filter((d) => !d.shared && isProcessing(d)).length;

  return (
    <div className="chat">
      <div className="thread" aria-live="polite" aria-busy={loading}>
        {loading ? (
          <p className="thinking">
            <span className="spinner" aria-hidden="true" /> Loading conversation…
          </p>
        ) : loadError ? (
          <div className="notice notice--error" role="alert">
            <AlertIcon size={18} />
            <div>
              <p className="notice__title">This conversation couldn't be loaded</p>
              <p>{loadError}</p>
            </div>
          </div>
        ) : messages.length === 0 && !failure ? (
          <div className="empty">
            <BrandMark size={40} />
            <h1>What would you like to know?</h1>
            <p>
              Ask about your documents or the shared Kubernetes demo library and get answers with citations you can
              check. General questions are answered too, and clearly marked as not coming from your documents.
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
              {message.role === "user" ? (
                <div className="bubble">{message.text}</div>
              ) : (
                <AnswerView response={message.response} question={questionBefore(messages, index)} />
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
              Thinking and checking sources…
            </p>
          </div>
        )}
        {failure && (
          <div className="message message--error">
            <div className="notice notice--error" role="alert">
              <AlertIcon size={18} />
              <div>
                <p className="notice__title">The question couldn't be answered</p>
                <p>{failure.text}</p>
                <p className="notice__hint">Nothing was saved. Your question is back in the message box.</p>
                <button
                  type="button"
                  className="button button--ghost button--small"
                  onClick={() => {
                    setDraft("");
                    void ask(failure.question);
                  }}
                  disabled={pending}
                >
                  <RetryIcon size={15} /> Try again
                </button>
              </div>
            </div>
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
          pending={pending || loading}
          uploading={docs.uploading}
          attachments={attachments}
          uploadErrors={uploadErrors}
          onAttach={(files) => void attach(files)}
        />
      </div>
    </div>
  );
}
