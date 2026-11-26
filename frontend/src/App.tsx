import { useCallback, useEffect, useMemo, useState } from "react";
import { api, ApiError, type SessionInfo } from "./api";
import { ChatView } from "./components/ChatView";
import { DocumentsView } from "./components/DocumentsView";
import { BrandMark, MenuIcon, PlusIcon, SidebarIcon } from "./components/Icons";
import { Sidebar, type View } from "./components/Sidebar";
import { loadConversations, newConversation, saveConversations, type Conversation } from "./conversations";
import { isProcessing, useDocuments } from "./useDocuments";

const SLOW_START_MS = 3000;
const MOBILE_QUERY = "(max-width: 900px)";
const SIDEBAR_KEY = "grounded-rag:sidebar-open";

const isMobile = () => window.matchMedia?.(MOBILE_QUERY).matches ?? false;

function Workspace({ session, onRefreshSession }: { session: SessionInfo; onRefreshSession: () => void }) {
  const guestId = session.guest_id;
  const [conversations, setConversations] = useState<Conversation[]>(() => loadConversations(guestId));
  const [active, setActive] = useState<Conversation>(() => newConversation());
  const [view, setView] = useState<View>("chat");
  const [sidebarOpen, setSidebarOpen] = useState(
    () => !isMobile() && localStorage.getItem(SIDEBAR_KEY) !== "false",
  );
  const docs = useDocuments(session.limits.max_upload_mb, onRefreshSession);

  useEffect(() => saveConversations(guestId, conversations), [guestId, conversations]);

  useEffect(() => {
    if (!isMobile()) localStorage.setItem(SIDEBAR_KEY, String(sidebarOpen));
  }, [sidebarOpen]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape" && isMobile()) setSidebarOpen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const closeOnMobile = () => {
    if (isMobile()) setSidebarOpen(false);
  };

  const updateConversation = useCallback((id: string, update: (c: Conversation) => Conversation) => {
    setActive((current) => (current.id === id ? update(current) : current));
    setConversations((list) => {
      const existing = list.find((c) => c.id === id);
      if (existing) return list.map((c) => (c.id === id ? update(c) : c));
      return [update(newConversationWithId(id)), ...list];
    });
  }, []);

  // Keep the active conversation in sync with the stored list once it has messages.
  const activeConversation = useMemo(
    () => conversations.find((c) => c.id === active.id) ?? active,
    [conversations, active],
  );

  const startNewChat = () => {
    setActive(newConversation());
    setView("chat");
    closeOnMobile();
  };

  const selectConversation = (id: string) => {
    const found = conversations.find((c) => c.id === id);
    if (found) setActive(found);
    setView("chat");
    closeOnMobile();
  };

  const deleteConversation = (id: string) => {
    setConversations((list) => list.filter((c) => c.id !== id));
    if (id === active.id) setActive(newConversation());
  };

  const showDocuments = () => {
    setView("documents");
    closeOnMobile();
  };

  const title = view === "documents" ? "Documents" : activeConversation.messages.length ? activeConversation.title : "New chat";

  return (
    <div className={`app${sidebarOpen ? " app--sidebar-open" : ""}`}>
      <Sidebar
        open={sidebarOpen}
        view={view}
        conversations={conversations}
        activeId={activeConversation.id}
        documentCount={docs.documents.length}
        processingCount={docs.documents.filter(isProcessing).length}
        limits={session.limits}
        expiresAt={session.expires_at}
        onNewChat={startNewChat}
        onSelect={selectConversation}
        onDelete={deleteConversation}
        onShowDocuments={showDocuments}
        onClose={() => setSidebarOpen(false)}
      />
      {sidebarOpen && <div className="backdrop" onClick={() => setSidebarOpen(false)} aria-hidden="true" />}

      <div className="main">
        <header className="topbar">
          <div className="topbar__left">
            {!sidebarOpen && (
              <>
                <button
                  type="button"
                  className="icon-button"
                  onClick={() => setSidebarOpen(true)}
                  aria-label="Open sidebar"
                >
                  <SidebarIcon className="only-desktop" />
                  <MenuIcon className="only-mobile" />
                </button>
                <span className="topbar__brand only-mobile">
                  <BrandMark size={20} />
                </span>
              </>
            )}
            <h2 className="topbar__title">{title}</h2>
          </div>
          <div className="topbar__right">
            {(!sidebarOpen || view === "documents") && (
              <button type="button" className="icon-button" onClick={startNewChat} aria-label="New chat">
                <PlusIcon />
              </button>
            )}
          </div>
        </header>

        {view === "documents" ? (
          <DocumentsView docs={docs} limits={session.limits} />
        ) : (
          <ChatView
            key={activeConversation.id}
            conversation={activeConversation}
            onChange={updateConversation}
            docs={docs}
            onAsked={onRefreshSession}
            onShowDocuments={showDocuments}
          />
        )}
      </div>
    </div>
  );
}

function newConversationWithId(id: string): Conversation {
  return { ...newConversation(), id };
}

export default function App() {
  const [session, setSession] = useState<SessionInfo | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [slow, setSlow] = useState(false);

  const start = useCallback(async () => {
    setError(null);
    const timer = window.setTimeout(() => setSlow(true), SLOW_START_MS);
    try {
      setSession(await api.startSession());
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not start a session.");
    } finally {
      window.clearTimeout(timer);
      setSlow(false);
    }
  }, []);

  useEffect(() => {
    void start();
  }, [start]);

  const refreshSession = useCallback(async () => {
    try {
      setSession(await api.session());
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) void start();
    }
  }, [start]);

  if (!session) {
    return (
      <main className="splash">
        <BrandMark size={36} />
        {error ? (
          <div className="splash__error" role="alert">
            <p>{error}</p>
            <button type="button" className="button" onClick={() => void start()}>
              Retry
            </button>
          </div>
        ) : (
          <p className="muted">
            {slow ? "Waking up the server — this can take up to a minute on the free tier…" : "Loading…"}
          </p>
        )}
      </main>
    );
  }

  return <Workspace key={session.guest_id} session={session} onRefreshSession={() => void refreshSession()} />;
}
