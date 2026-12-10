import { useEffect, useState } from "react";
import { api, clearSession, loadSession, saveSession, setUnauthorizedHandler } from "./api";
import InspectorDashboard from "./components/InspectorDashboard";
import Login from "./components/Login";
import SupervisorDashboard from "./components/SupervisorDashboard";

function Header({ user, onLogout, aiMode }) {
  return (
    <header className="topbar">
      <div className="brand">
        <div className="logo-mark small" aria-hidden="true" />
        <span>DustTrack</span>
        {aiMode === "unreachable" && <span className="tag tag-warn">AI service unreachable</span>}
      </div>
      <div className="user">
        <span className={`role role-${user.role}`}>{user.role}</span>
        <span className="user-name">{user.display_name}</span>
        <button className="btn btn-ghost" onClick={onLogout}>
          Sign out
        </button>
      </div>
    </header>
  );
}

export default function App() {
  const [session, setSession] = useState(() => loadSession());
  const [aiMode, setAiMode] = useState(null);

  useEffect(() => {
    setUnauthorizedHandler(() => {
      clearSession();
      setSession(null);
    });
  }, []);

  useEffect(() => {
    if (!session) return;
    api.health().then((h) => setAiMode(h.checks?.ai_service)).catch(() => setAiMode(null));
  }, [session]);

  function handleLogin(result) {
    saveSession(result);
    setSession(result);
  }

  function logout() {
    clearSession();
    setSession(null);
  }

  if (!session) return <Login onLogin={handleLogin} />;
  const { user } = session;
  return (
    <div className="app">
      <Header user={user} onLogout={logout} aiMode={aiMode} />
      <main>
        {user.role === "supervisor" ? <SupervisorDashboard user={user} /> : <InspectorDashboard user={user} />}
      </main>
      <footer className="footer muted small">
        DustTrack · AI output is a visual assessment requiring supervisor review, not a pollution measurement.
      </footer>
    </div>
  );
}
