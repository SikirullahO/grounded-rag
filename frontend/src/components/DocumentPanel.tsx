import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError, type DocumentInfo } from "../api";

const ACCEPT = ".pdf,.docx,.html,.htm,.md,.markdown,.txt";
const POLL_MS = 2500;

const STATUS_LABEL: Record<DocumentInfo["status"], string> = {
  pending: "Queued",
  processing: "Processing…",
  ready: "Ready",
  failed: "Failed",
};

function describe(doc: DocumentInfo): string {
  const parts = [doc.file_type.toUpperCase(), `${Math.max(1, Math.round(doc.size_bytes / 1024))} KB`];
  if (doc.page_count) parts.push(`${doc.page_count} pages`);
  if (doc.chunk_count) parts.push(`${doc.chunk_count} passages`);
  return parts.join(" · ");
}

interface Props {
  maxUploadMb: number;
  onChange?: () => void;
}

export function DocumentPanel({ maxUploadMb, onChange }: Props) {
  const [documents, setDocuments] = useState<DocumentInfo[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [uploading, setUploading] = useState(false);
  const [dragging, setDragging] = useState(false);
  const input = useRef<HTMLInputElement>(null);

  const refresh = useCallback(async () => {
    try {
      setDocuments(await api.documents());
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not load documents.");
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const busy = documents.some((d) => d.status === "pending" || d.status === "processing");
  useEffect(() => {
    if (!busy) return;
    const timer = window.setInterval(() => void refresh(), POLL_MS);
    return () => window.clearInterval(timer);
  }, [busy, refresh]);

  const upload = async (files: FileList | null) => {
    if (!files?.length) return;
    setError(null);
    setUploading(true);
    try {
      for (const file of Array.from(files)) {
        if (file.size > maxUploadMb * 1024 * 1024) {
          throw new ApiError(`${file.name} is larger than ${maxUploadMb} MB.`, 413, "payload_too_large");
        }
        await api.upload(file);
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Upload failed.");
    } finally {
      setUploading(false);
      if (input.current) input.current.value = "";
      await refresh();
      onChange?.();
    }
  };

  const remove = async (doc: DocumentInfo) => {
    if (!window.confirm(`Delete ${doc.filename}?`)) return;
    try {
      await api.deleteDocument(doc.id);
      await refresh();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Delete failed.");
    }
  };

  return (
    <section className="panel documents" aria-labelledby="documents-heading">
      <h2 id="documents-heading">Documents</h2>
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
          void upload(e.dataTransfer.files);
        }}
      >
        <p>Drop files here or</p>
        <label className="button button--secondary">
          {uploading ? "Uploading…" : "Choose files"}
          <input
            ref={input}
            type="file"
            accept={ACCEPT}
            multiple
            hidden
            disabled={uploading}
            onChange={(e) => void upload(e.target.files)}
          />
        </label>
        <p className="hint">PDF, DOCX, HTML, Markdown or text · up to {maxUploadMb} MB</p>
      </div>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      <ul className="document-list">
        {documents.map((doc) => (
          <li key={doc.id} className="document">
            <div className="document__main">
              <span className="document__name" title={doc.filename}>
                {doc.title || doc.filename}
              </span>
              <span className="document__meta">{describe(doc)}</span>
              {doc.status === "failed" && doc.error && <span className="document__error">{doc.error}</span>}
            </div>
            <div className="document__side">
              {doc.shared ? (
                <span className="tag">Demo</span>
              ) : (
                <span className={`status status--${doc.status}`}>{STATUS_LABEL[doc.status]}</span>
              )}
              {!doc.shared && (
                <button
                  type="button"
                  className="icon-button"
                  onClick={() => void remove(doc)}
                  aria-label={`Delete ${doc.filename}`}
                >
                  ×
                </button>
              )}
            </div>
          </li>
        ))}
        {documents.length === 0 && <li className="hint">No documents yet. Upload one to get started.</li>}
      </ul>
    </section>
  );
}
