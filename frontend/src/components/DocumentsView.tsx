import { useRef, useState } from "react";
import type { DocumentInfo, Limits } from "../api";
import { ACCEPTED_TYPES, TYPE_LABEL, type DocumentsState } from "../useDocuments";
import { AlertIcon, FilesIcon, RetryIcon, TrashIcon, UploadIcon } from "./Icons";

const STATUS: Record<DocumentInfo["status"], string> = {
  pending: "Queued",
  processing: "Processing",
  ready: "Ready for questions",
  failed: "Failed",
};

function describe(doc: DocumentInfo): string {
  const parts = [doc.file_type.toUpperCase(), `${Math.max(1, Math.round(doc.size_bytes / 1024))} KB`];
  if (doc.page_count) parts.push(`${doc.page_count} page${doc.page_count === 1 ? "" : "s"}`);
  if (doc.chunk_count) parts.push(`${doc.chunk_count} passage${doc.chunk_count === 1 ? "" : "s"}`);
  return parts.join(" · ");
}

const PII_LABELS: Record<string, string> = {
  payment_card: "card number",
  us_ssn: "SSN",
  iban: "IBAN",
  secret: "API key or token",
  private_key: "private key",
  email: "email address",
  phone: "phone number",
};

function redactionNote(doc: DocumentInfo): string | null {
  const entries = Object.entries(doc.pii_redactions ?? {}).filter(([, n]) => n > 0);
  if (!entries.length) return null;
  const parts = entries.map(([kind, n]) => `${n} ${PII_LABELS[kind] ?? kind}${n === 1 ? "" : "s"}`);
  return `Redacted before indexing: ${parts.join(", ")}.`;
}

interface RowProps {
  doc: DocumentInfo;
  onDelete?: () => void;
  onReprocess?: () => void;
}

function DocumentRow({ doc, onDelete, onReprocess }: RowProps) {
  const note = redactionNote(doc);
  return (
    <li className="doc">
      <FilesIcon size={20} className="doc__icon" />
      <div className="doc__main">
        <span className="doc__name" title={doc.filename}>
          {doc.title || doc.filename}
        </span>
        <span className="doc__meta">{describe(doc)}</span>
        {doc.status === "failed" && doc.error && <span className="doc__error">{doc.error}</span>}
        {note && <span className="doc__note">{note}</span>}
        {doc.withheld_chunks > 0 && (
          <span className="doc__note">
            {doc.withheld_chunks} passage{doc.withheld_chunks === 1 ? " was" : "s were"} withheld by the safety
            policy and won't be used in answers.
          </span>
        )}
      </div>
      <span className={`badge badge--${doc.status}`}>
        {(doc.status === "pending" || doc.status === "processing") && <span className="spinner" aria-hidden="true" />}
        {STATUS[doc.status]}
      </span>
      {onReprocess && doc.status === "failed" && (
        <button type="button" className="icon-button" onClick={onReprocess} aria-label={`Reprocess ${doc.filename}`}>
          <RetryIcon size={16} />
        </button>
      )}
      {onDelete && (
        <button type="button" className="icon-button" onClick={onDelete} aria-label={`Delete ${doc.filename}`}>
          <TrashIcon size={16} />
        </button>
      )}
    </li>
  );
}

export function DocumentsView({ docs, limits }: { docs: DocumentsState; limits: Limits }) {
  const [dragging, setDragging] = useState(false);
  const [messages, setMessages] = useState<string[]>([]);
  const input = useRef<HTMLInputElement>(null);
  const own = docs.documents.filter((d) => !d.shared);
  const shared = docs.documents.filter((d) => d.shared);

  const upload = async (files: File[]) => {
    setMessages([]);
    const result = await docs.upload(files);
    setMessages([...result.errors, ...result.notes]);
  };

  const reprocess = async (doc: DocumentInfo) => {
    setMessages([]);
    const error = await docs.reprocess(doc.id);
    if (error) setMessages([error]);
  };

  const remove = async (doc: DocumentInfo) => {
    if (!window.confirm(`Delete ${doc.filename}? Its passages will no longer be searchable.`)) return;
    const error = await docs.remove(doc.id);
    if (error) setMessages([error]);
  };

  return (
    <div className="documents">
      <div className="documents__inner">
        <header className="documents__header">
          <h1>Documents</h1>
          <p className="muted">
            Questions are answered from your documents and the shared demo library. Uploaded files are stored
            privately in your workspace (they stay after refreshes and restarts) and are deleted when it expires.
            Card numbers, ID numbers and secrets are redacted before indexing.
          </p>
        </header>

        <div
          className={`dropzone${dragging ? " dropzone--active" : ""}`}
          onDragOver={(e) => {
            e.preventDefault();
            setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={(e) => {
            e.preventDefault();
            setDragging(false);
            void upload(Array.from(e.dataTransfer.files));
          }}
        >
          <UploadIcon size={24} />
          <p>
            <strong>Drop files here</strong> or
          </p>
          <button
            type="button"
            className="button"
            onClick={() => input.current?.click()}
            disabled={docs.uploading}
          >
            {docs.uploading ? "Uploading…" : "Choose files"}
          </button>
          <input
            ref={input}
            type="file"
            accept={ACCEPTED_TYPES}
            multiple
            hidden
            onChange={(e) => {
              void upload(Array.from(e.target.files ?? []));
              e.target.value = "";
            }}
          />
          <p className="muted small">
            {TYPE_LABEL} · up to {limits.max_upload_mb} MB each · {own.length}/{limits.max_documents} documents ·{" "}
            {limits.uploads_used_today}/{limits.uploads_per_day} uploads today
          </p>
          <p className="muted small">Scanned (image-only) PDFs aren't supported. Avoid uploading sensitive files.</p>
        </div>

        {(messages.length > 0 || docs.loadError) && (
          <div className="notice notice--error" role="alert">
            <AlertIcon size={18} />
            <div>
              {[...messages, ...(docs.loadError ? [docs.loadError] : [])].map((m) => (
                <p key={m}>{m}</p>
              ))}
            </div>
          </div>
        )}

        <section aria-labelledby="own-docs">
          <h2 id="own-docs">Your documents</h2>
          {own.length === 0 ? (
            <p className="muted small">You haven't uploaded anything yet.</p>
          ) : (
            <ul className="doc-list">
              {own.map((doc) => (
                <DocumentRow
                  key={doc.id}
                  doc={doc}
                  onDelete={() => void remove(doc)}
                  onReprocess={() => void reprocess(doc)}
                />
              ))}
            </ul>
          )}
        </section>

        <section aria-labelledby="shared-docs">
          <h2 id="shared-docs">
            Demo library <span className="muted small">shared · read-only</span>
          </h2>
          {shared.length === 0 ? (
            <p className="muted small">No shared documents are loaded.</p>
          ) : (
            <ul className="doc-list">
              {shared.map((doc) => (
                <DocumentRow key={doc.id} doc={doc} />
              ))}
            </ul>
          )}
        </section>
      </div>
    </div>
  );
}
