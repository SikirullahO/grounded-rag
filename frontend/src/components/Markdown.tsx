import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";

const MARKER = /\[(S\d+)\]/g;
const CITATION_HREF = "#cite-";

/** Turn [S1] markers into links that the renderer below swaps for citation buttons. */
export function linkCitations(text: string): string {
  return text.replace(MARKER, (_, id: string) => `[${id}](${CITATION_HREF}${id})`);
}

interface Props {
  text: string;
  citationIds: Set<string>;
  onCitation: (id: string) => void;
  /** While streaming, sources aren't known yet: show markers as neutral placeholders. */
  pending?: boolean;
}

export function Markdown({ text, citationIds, onCitation, pending = false }: Props) {
  const components: Components = {
    a({ href, children }) {
      if (href?.startsWith(CITATION_HREF)) {
        const id = href.slice(CITATION_HREF.length);
        if (!citationIds.has(id) && pending) {
          return (
            <span className="cite cite--pending" title="Sources are shown when the answer is complete">
              {id}
            </span>
          );
        }
        if (!citationIds.has(id)) {
          return (
            <span className="cite cite--missing" title="Source details unavailable">
              {id}
            </span>
          );
        }
        return (
          <button type="button" className="cite" onClick={() => onCitation(id)} aria-label={`Show source ${id}`}>
            {id}
          </button>
        );
      }
      return (
        <a href={href} target="_blank" rel="noopener noreferrer nofollow">
          {children}
        </a>
      );
    },
  };

  // react-markdown never renders raw HTML and sanitises link URLs by default.
  return (
    <div className="markdown">
      <ReactMarkdown remarkPlugins={[remarkGfm]} components={components}>
        {linkCitations(text)}
      </ReactMarkdown>
    </div>
  );
}
