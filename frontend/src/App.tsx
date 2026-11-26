import { useCallback, useEffect, useState } from "react";
import { api, ApiError, toResponse, type ConversationSummary, type SessionInfo } from "./api";
import { ChatView, type ChatMessage } from "./components/ChatView";
import { DocumentsView } from "./components/DocumentsView";
import { BrandMark, MenuIcon, PlusIcon, SidebarIcon } from "./components/Icons";
import { Sidebar, type View } from "./components/Sidebar";
import { isProcessing, useDocuments } from "./useDocuments";

const SLOW_START_MS = 3000;
const MOBILE_QUERY = "(max-width: 900px)";
const SIDEBAR_KEY = "grounded-rag:sidebar-open";
const activeKey = (guestId: string) => `grounded-rag:active-conversation:${guestId}`;

const isMobile = () => window.matchMedia?.(MOBILE_QUERY).matches ?? false;

interface ActiveChat {
  key: string;
  id: string | null;
  messages: ChatMessage[];
  loading: boolean;
  error: string | null;
}

const blankChat = (): ActiveChat => ({
  key: crypto.randomUUID(),
  id: null,
  messages: [],
  loading: false,
  error: null,
});

function Workspace({ session, onRefreshSession }: { session: SessionInfo; onRefreshSession: () => void }) {
  const guestId = session.guest_id;
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [active, setActive] = useState<ActiveChat>(blankChat);
  const [view, setView] = useState<View>("chat");
  const [sidebarOpen, setSidebarOpen] = useState(
    () => !isMobile() && localStorage.getItem(SIDEBAR_KEY) !== "false",
  );
  const docs = useDocuments(session.limits.max_upload_mb, onRefreshSession);

  const refreshConversations = useCallback(async () => {
    try {
      setConversations(await api.conversations());
    } catch {
      // The list is refreshed again after the next answer.
    }
  }, []);

  const openConversation = useCallback(
    async (id: string) => {
      setActive({ key: id, id, messages: [], loading: true, error: null });
      try {
        const detail = await api.conversation(id);
        const messages: ChatMessage[] = detail.messages.map((m) =>
          m.role === "user" ? { role: "user", text: m.content } : { role: "assistant", response: toResponse(m) },
        );
        setActive({ key: id, id, messages, loading: false, error: null });
        localStorage.setItem(activeKey(guestId), id);
      } catch (err) {
        if (err instanceof ApiError && err.status === 404) {
          localStorage.removeItem(activeKey(guestId));
          setActive(blankChat());
          return;
        }
        setActive({
          key: id,
          id,
          messages: [],
          loading: false,
          error: err instanceof ApiError ? err.message : "Could not load the conversation.",
        });
      }
    },
    [guestId],
  );

  useEffect(() => {
    void refreshConversations();
    const remembered = localStorage.getItem(activeKey(guestId));
    if (remembered) void openConversation(remembered);
  }, [guestId, openConversation, refreshConversations]);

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

  const startNewChat = () => {
    localStorage.removeItem(activeKey(guestId));
    setActive(blankChat());
    setView("chat");
    closeOnMobile();
  };

  const selectConversation = (id: string) => {
    setView("chat");
    closeOnMobile();
    if (id !== active.id) void openConversation(id);
  };

  const deleteConversation = async (id: string) => {
    try {
      await api.deleteConversation(id);
    } catch {
      // A failed delete leaves the conversation listed.
    }
    if (id === active.id) startNewChat();
    void refreshConversations();
  };

  const onSaved = (id: string) => {
    if (active.id !== id) {
      setActive((current) => ({ ...current, id }));
      localStorage.setItem(activeKey(guestId), id);
    }
    void refreshConversations();
    onRefreshSession();
  };

  const showDocuments = () => {
    setView("documents");
    closeOnMobile();
  };

  const activeTitle = conversations.find((c) => c.id === active.id)?.title;
  const title = view === "documents" ? "Documents" : (activeTitle ?? "New chat");

  return (
    <div className={`app${sidebarOpen ? " app--sidebar-open" : ""}`}>
      <Sidebar
        open={sidebarOpen}
        view={view}
        conversations={conversations}
        activeId={active.id}
        documentCount={docs.documents.length}
        processingCount={docs.documents.filter(isProcessing).length}
        limits={session.limits}
        expiresAt={session.expires_at}
        onNewChat={startNewChat}
        onSelect={selectConversation}
        onDelete={(id) => void deleteConversation(id)}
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
            key={active.key}
            conversationId={active.id}
            initialMessages={active.messages}
            loading={active.loading}
            loadError={active.error}
            onSaved={onSaved}
            docs={docs}
            onShowDocuments={showDocuments}
          />
        )}
      </div>
    </div>
  );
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
