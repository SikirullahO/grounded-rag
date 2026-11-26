import { useState } from "react";
import type { ChatResponse, Citation } from "../api";

const MARKER = /\[(S\d+)\]/g;

export function splitAnswer(answer: string): Array<string | { citation: string }> {
  const parts: Array<string | { citation: string }> = [];
  let last = 0;
  for (const match of answer.matchAll(MARKER)) {
    if (match.index > last) parts.push(answer.slice(last, match.index));
    parts.push({ citation: match[1] });
    last = match.index + match[0].length;
  }
  if (last < answer.length) parts.push(answer.slice(last));
  return parts;
}

function sourceLabel(citation: Citation): string {
  const name = citation.title || citation.filename;
  return citation.page ? `${name}, p. ${citation.page}` : name;
}

function CitationCard({ citation, open, onToggle }: { citation: Citation; open: boolean; onToggle: () => void }) {
  return (
    <li className={`citation${open ? " citation--open" : ""}`} id={`citation-${citation.id}`}>
      <button type="button" className="citation__header" onClick={onToggle} aria-expanded={open}>
        <span className="citation__id">{citation.id}</span>
        <span className="citation__source">{sourceLabel(citation)}</span>
        {citation.heading && <span className="citation__section">{citation.heading}</span>}
      </button>
      {citation.quote && <blockquote className="citation__quote">“{citation.quote}”</blockquote>}
      {open && (
        <pre className="citation__passage" aria-label={`Passage from ${citation.filename}`}>
          {citation.passage}
        </pre>
      )}
    </li>
  );
}

export function AnswerView({ response }: { response: ChatResponse }) {
  const [openId, setOpenId] = useState<string | null>(null);
  const cited = new Set(response.citations.map((c) => c.id));

  const focusCitation = (id: string) => {
    setOpenId(id);
    document.getElementById(`citation-${id}`)?.scrollIntoView({ behavior: "smooth", block: "nearest" });
  };

  if (response.status !== "answered") {
    const label = response.status === "refused" ? "Declined" : "Not enough evidence";
    return (
      <div className={`answer answer--${response.status}`}>
        <span className="answer__badge">{label}</span>
        <p>{response.answer}</p>
      </div>
    );
  }

  return (
    <div className="answer">
      <p className="answer__text">
        {splitAnswer(response.answer).map((part, index) =>
          typeof part === "string" ? (
            <span key={index}>{part}</span>
          ) : cited.has(part.citation) ? (
            <button
              key={index}
              type="button"
              className="marker"
              onClick={() => focusCitation(part.citation)}
              aria-label={`Show source ${part.citation}`}
            >
              {part.citation}
            </button>
          ) : null,
        )}
      </p>
      {response.warnings.map((warning) => (
        <p key={warning} className="answer__warning" role="note">
          {warning}
        </p>
      ))}
      {response.citations.length > 0 && (
        <ol className="citations" aria-label="Sources">
          {response.citations.map((citation) => (
            <CitationCard
              key={citation.id}
              citation={citation}
              open={openId === citation.id}
              onToggle={() => setOpenId(openId === citation.id ? null : citation.id)}
            />
          ))}
        </ol>
      )}
    </div>
  );
}
