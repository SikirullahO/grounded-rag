import { useCallback, useEffect, useState } from "react";
import { api, ApiError, type SessionInfo } from "./api";
import { ChatPanel } from "./components/ChatPanel";
import { DocumentPanel } from "./components/DocumentPanel";

const SLOW_START_MS = 3000;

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

  const refreshLimits = useCallback(async () => {
    try {
      setSession(await api.session());
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) void start();
    }
  }, [start]);

  if (!session) {
    return (
      <main className="splash">
        {error ? (
          <div className="error" role="alert">
            <p>{error}</p>
            <button type="button" className="button" onClick={() => void start()}>
              Retry
            </button>
          </div>
        ) : (
          <p>{slow ? "Waking up the server — this can take up to a minute on the free tier…" : "Loading…"}</p>
        )}
      </main>
    );
  }

  const { limits } = session;
  return (
    <div className="app">
      <header className="header">
        <div>
          <h1>Grounded RAG</h1>
          <p className="hint">Document Q&amp;A with verifiable citations</p>
        </div>
        <p className="usage" title="Daily limits reset at midnight UTC">
          {limits.questions_used_today}/{limits.questions_per_day} questions today
        </p>
      </header>
      <div className="layout">
        <DocumentPanel maxUploadMb={limits.max_upload_mb} onChange={refreshLimits} />
        <ChatPanel onAnswered={refreshLimits} />
      </div>
      <footer className="footer hint">
        Demo workspace expires {new Date(session.expires_at).toLocaleDateString()}. Uploaded files are private to
        this browser session and deleted when it expires. Don't upload sensitive documents.
      </footer>
    </div>
  );
}
