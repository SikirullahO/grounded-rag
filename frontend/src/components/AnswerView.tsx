import { useState } from "react";
import type { ChatResponse, Citation } from "../api";
import { AlertIcon, CheckIcon, ChevronIcon, CopyIcon } from "./Icons";
import { Markdown } from "./Markdown";

function sourceName(citation: Citation): string {
  return citation.title || citation.filename;
}

function SourceCard({ citation, open, onToggle }: { citation: Citation; open: boolean; onToggle: () => void }) {
  const panelId = `source-panel-${citation.id}`;
  return (
    <li className={`source${open ? " source--open" : ""}`} id={`source-${citation.id}`}>
      <button
        type="button"
        className="source__header"
        onClick={onToggle}
        aria-expanded={open}
        aria-controls={panelId}
      >
        <span className="source__id">{citation.id}</span>
        <span className="source__name">{sourceName(citation)}</span>
        <span className="source__meta">
          {[citation.page ? `p. ${citation.page}` : null, citation.heading !== sourceName(citation) ? citation.heading : null]
            .filter(Boolean)
            .join(" · ")}
        </span>
        <ChevronIcon size={16} className="source__chevron" />
      </button>
      {open && (
        <div className="source__body" id={panelId}>
          {citation.title && citation.title !== citation.filename && (
            <p className="source__file">{citation.filename}</p>
          )}
          {citation.quote ? (
            <blockquote className="source__quote">“{citation.quote}”</blockquote>
          ) : (
            <p className="source__note">No verified quote for this source; the full passage is shown below.</p>
          )}
          <p className="source__label">Retrieved passage</p>
          <pre className="source__passage">{citation.passage}</pre>
        </div>
      )}
    </li>
  );
}

function CopyButton({ text }: { text: string }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    } catch {
      setCopied(false);
    }
  };
  return (
    <button type="button" className="icon-button" onClick={() => void copy()} aria-label="Copy answer">
      {copied ? <CheckIcon size={16} /> : <CopyIcon size={16} />}
    </button>
  );
}

export function AnswerView({ response, question }: { response: ChatResponse; question?: string }) {
  const [openId, setOpenId] = useState<string | null>(null);
  const citationIds = new Set(response.citations.map((c) => c.id));

  const showSource = (id: string) => {
    setOpenId(id);
    window.requestAnimationFrame(() =>
      document.getElementById(`source-${id}`)?.scrollIntoView?.({ behavior: "smooth", block: "nearest" }),
    );
  };

  if (response.status !== "answered") {
    const refused = response.status === "refused";
    return (
      <div className={`notice notice--${refused ? "refused" : "insufficient"}`} role="status">
        <AlertIcon size={18} />
        <div>
          <p className="notice__title">{refused ? "Request declined" : "Not enough evidence"}</p>
          <p>{response.answer}</p>
          {!refused && (
            <p className="notice__hint">
              Searched {response.retrieved_count} passage{response.retrieved_count === 1 ? "" : "s"}. Try
              rephrasing, or upload a document that covers this topic.
            </p>
          )}
        </div>
      </div>
    );
  }

  const rewritten =
    question && response.search_query && response.search_query.trim() !== question.trim()
      ? response.search_query
      : null;

  return (
    <div className="answer">
      <Markdown text={response.answer} citationIds={citationIds} onCitation={showSource} />
      {response.warnings.map((warning) => (
        <p key={warning} className="answer__warning" role="note">
          <AlertIcon size={15} /> {warning}
        </p>
      ))}
      <div className="answer__sources">
        {response.citations.length > 0 ? (
          <>
            <p className="answer__sources-title">
              Sources <span className="muted">({response.citations.length})</span>
            </p>
            <ol className="sources" aria-label="Sources">
              {response.citations.map((citation) => (
                <SourceCard
                  key={citation.id}
                  citation={citation}
                  open={openId === citation.id}
                  onToggle={() => setOpenId(openId === citation.id ? null : citation.id)}
                />
              ))}
            </ol>
          </>
        ) : (
          <p className="muted small">No source details were returned for this answer.</p>
        )}
      </div>
      <div className="answer__footer">
        <CopyButton text={response.answer} />
        <span className="muted small">
          {rewritten ? <>Searched for “{rewritten}” · </> : null}
          {(response.latency_ms / 1000).toFixed(1)} s
        </span>
      </div>
    </div>
  );
}
