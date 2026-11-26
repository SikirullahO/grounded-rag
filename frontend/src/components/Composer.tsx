import { useEffect, useRef, type FormEvent, type KeyboardEvent } from "react";
import type { DocumentInfo } from "../api";
import { ACCEPTED_TYPES } from "../useDocuments";
import { AlertIcon, ArrowUpIcon, CheckIcon, PaperclipIcon, StopIcon } from "./Icons";

export const MAX_QUESTION_CHARS = 1000;
const MIN_QUESTION_CHARS = 3;

export function attachmentLabel(doc: DocumentInfo): string {
  switch (doc.status) {
    case "pending":
      return "Queued";
    case "processing":
      return "Processing…";
    case "ready":
      return "Ready";
    case "failed":
      return "Failed";
  }
}

interface Props {
  value: string;
  onChange: (value: string) => void;
  onSubmit: () => void;
  pending: boolean;
  uploading: boolean;
  attachments: DocumentInfo[];
  uploadErrors: string[];
  onAttach: (files: File[]) => void;
  onStop?: () => void;
}

export function Composer({
  value,
  onChange,
  onSubmit,
  pending,
  uploading,
  attachments,
  uploadErrors,
  onAttach,
  onStop,
}: Props) {
  const textarea = useRef<HTMLTextAreaElement>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const canSend = !pending && value.trim().length >= MIN_QUESTION_CHARS;

  useEffect(() => {
    const element = textarea.current;
    if (!element) return;
    element.style.height = "auto";
    element.style.height = `${Math.min(element.scrollHeight, 220)}px`;
  }, [value]);

  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (canSend) onSubmit();
  };

  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      if (canSend) onSubmit();
    }
  };

  return (
    <form className="composer" onSubmit={submit}>
      {(attachments.length > 0 || uploadErrors.length > 0) && (
        <ul className="attachments" aria-label="Uploaded in this chat">
          {attachments.map((doc) => (
            <li key={doc.id} className={`attachment attachment--${doc.status}`} title={doc.error ?? undefined}>
              {doc.status === "ready" ? (
                <CheckIcon size={14} />
              ) : doc.status === "failed" ? (
                <AlertIcon size={14} />
              ) : (
                <span className="spinner" aria-hidden="true" />
              )}
              <span className="attachment__name">{doc.title || doc.filename}</span>
              <span className="attachment__status">{attachmentLabel(doc)}</span>
            </li>
          ))}
          {uploadErrors.map((error) => (
            <li key={error} className="attachment attachment--failed" role="alert">
              <AlertIcon size={14} />
              <span className="attachment__name">{error}</span>
            </li>
          ))}
        </ul>
      )}
      <div className="composer__box">
        <button
          type="button"
          className="icon-button"
          onClick={() => fileInput.current?.click()}
          disabled={uploading}
          aria-label={uploading ? "Uploading…" : "Upload documents"}
          title="Upload documents"
        >
          {uploading ? <span className="spinner" aria-hidden="true" /> : <PaperclipIcon />}
        </button>
        <input
          ref={fileInput}
          type="file"
          accept={ACCEPTED_TYPES}
          multiple
          hidden
          onChange={(e) => {
            onAttach(Array.from(e.target.files ?? []));
            e.target.value = "";
          }}
        />
        <label htmlFor="question" className="visually-hidden">
          Ask a question about your documents
        </label>
        <textarea
          id="question"
          ref={textarea}
          value={value}
          rows={1}
          maxLength={MAX_QUESTION_CHARS}
          placeholder="Ask about your documents…"
          onChange={(e) => onChange(e.target.value)}
          onKeyDown={onKeyDown}
          aria-describedby="composer-hint"
        />
        {pending && onStop ? (
          // Distinct keys stop React from reusing this element as the submit button; otherwise
          // the click that stops a request can be re-dispatched as a form submit.
          <button
            key="stop"
            type="button"
            className="send-button"
            onClick={(event) => {
              event.preventDefault();
              onStop();
            }}
            aria-label="Stop generating"
          >
            <StopIcon />
          </button>
        ) : (
          <button
            key="send"
            type="submit"
            className="send-button"
            disabled={!canSend}
            aria-label={pending ? "Waiting for answer" : "Send"}
          >
            {pending ? <span className="spinner spinner--light" aria-hidden="true" /> : <ArrowUpIcon />}
          </button>
        )}
      </div>
      <p className="composer__hint" id="composer-hint">
        <span>Enter to send · Shift+Enter for a new line</span>
        <span className={value.length > MAX_QUESTION_CHARS * 0.9 ? "warn" : undefined}>
          {value.length}/{MAX_QUESTION_CHARS}
        </span>
      </p>
    </form>
  );
}
