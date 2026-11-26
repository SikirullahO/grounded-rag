import type { Limits } from "../api";
import type { Conversation } from "../conversations";
import { BrandMark, ChatIcon, CloseIcon, FilesIcon, PlusIcon, SidebarIcon, TrashIcon } from "./Icons";

export type View = "chat" | "documents";

interface Props {
  open: boolean;
  view: View;
  conversations: Conversation[];
  activeId: string;
  documentCount: number;
  processingCount: number;
  limits: Limits;
  expiresAt: string;
  onNewChat: () => void;
  onSelect: (id: string) => void;
  onDelete: (id: string) => void;
  onShowDocuments: () => void;
  onClose: () => void;
}

export function Sidebar({
  open,
  view,
  conversations,
  activeId,
  documentCount,
  processingCount,
  limits,
  expiresAt,
  onNewChat,
  onSelect,
  onDelete,
  onShowDocuments,
  onClose,
}: Props) {
  const recent = conversations.filter((c) => c.messages.length > 0).sort((a, b) => b.updatedAt - a.updatedAt);

  return (
    <aside className={`sidebar${open ? " sidebar--open" : ""}`} aria-label="Navigation">
      <div className="sidebar__top">
        <div className="brand">
          <BrandMark />
          <span>Grounded</span>
        </div>
        <button type="button" className="icon-button" onClick={onClose} aria-label="Close sidebar">
          <SidebarIcon className="only-desktop" />
          <CloseIcon className="only-mobile" />
        </button>
      </div>

      <button type="button" className="button button--block" onClick={onNewChat}>
        <PlusIcon size={16} /> New chat
      </button>

      <nav className="sidebar__nav">
        <button
          type="button"
          className={`nav-item${view === "documents" ? " nav-item--active" : ""}`}
          onClick={onShowDocuments}
          aria-current={view === "documents" ? "page" : undefined}
        >
          <FilesIcon size={17} />
          <span>Documents</span>
          <span className="nav-item__count">
            {processingCount > 0 ? <span className="spinner" aria-label={`${processingCount} processing`} /> : null}
            {documentCount}
          </span>
        </button>
      </nav>

      <div className="sidebar__section">
        <p className="sidebar__label">Recent chats</p>
        {recent.length === 0 ? (
          <p className="sidebar__empty">Your chats will appear here.</p>
        ) : (
          <ul className="conversation-list">
            {recent.map((c) => {
              const active = view === "chat" && c.id === activeId;
              return (
                <li key={c.id} className={`conversation${active ? " conversation--active" : ""}`}>
                  <button
                    type="button"
                    className="conversation__open"
                    onClick={() => onSelect(c.id)}
                    aria-current={active ? "page" : undefined}
                  >
                    <ChatIcon size={15} />
                    <span>{c.title}</span>
                  </button>
                  <button
                    type="button"
                    className="icon-button conversation__delete"
                    onClick={() => onDelete(c.id)}
                    aria-label={`Delete chat: ${c.title}`}
                  >
                    <TrashIcon size={15} />
                  </button>
                </li>
              );
            })}
          </ul>
        )}
        <p className="sidebar__note">Chats are saved only in this browser.</p>
      </div>

      <div className="sidebar__footer">
        <p>
          {limits.questions_used_today}/{limits.questions_per_day} questions today
        </p>
        <p className="muted">Workspace expires {new Date(expiresAt).toLocaleDateString()}</p>
      </div>
    </aside>
  );
}
