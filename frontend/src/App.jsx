import { useEffect, useState } from "react";
import { api, getSession, setSession } from "./api.js";
import Login from "./pages/Login.jsx";
import Chat from "./pages/Chat.jsx";
import Documents from "./pages/Documents.jsx";
import Evals from "./pages/Evals.jsx";

const TABS = [
  { id: "chat", label: "Ask the copilot", icon: "💬" },
  { id: "docs", label: "Policy documents", icon: "📄" },
  { id: "evals", label: "Evaluation", icon: "📊" },
];

export default function App() {
  const [session, setS] = useState(getSession());
  const [tab, setTab] = useState("chat");
  const [stats, setStats] = useState(null);

  useEffect(() => {
    if (!session) return;
    api("/api/stats").then(setStats).catch(() => {});
  }, [session, tab]);

  if (!session) return <Login onLogin={(s) => (setSession(s), setS(s))} />;

  const logout = () => (setSession(null), setS(null));
  const isAdmin = session.role === "admin";

  return (
    <div className="layout">
      <aside className="sidebar">
        <div className="brand">
          <div className="logo">N</div>
          <div>
            <div className="brand-name">NexaOps</div>
            <div className="brand-sub">Loan Policy Copilot</div>
          </div>
        </div>
        <nav>
          {TABS.map((t) => (
            <button key={t.id} className={tab === t.id ? "nav active" : "nav"} onClick={() => setTab(t.id)}>
              <span>{t.icon}</span> {t.label}
            </button>
          ))}
        </nav>
        {stats && (
          <div className="side-stats">
            <div><b>{stats.documents}</b> documents · <b>{stats.chunks}</b> passages</div>
            <div><b>{stats.questions}</b> questions answered</div>
            <div>avg cost <b>${Number(stats.avg_cost_usd).toFixed(5)}</b> · <b>{stats.avg_latency_ms} ms</b></div>
          </div>
        )}
        <div className="user">
          <div>
            {session.username} <span className={`role ${session.role}`}>{session.role}</span>
          </div>
          <button className="link" onClick={logout}>Log out</button>
        </div>
      </aside>
      <main className="main">
        {tab === "chat" && <Chat isAdmin={isAdmin} />}
        {tab === "docs" && <Documents isAdmin={isAdmin} />}
        {tab === "evals" && <Evals isAdmin={isAdmin} />}
      </main>
    </div>
  );
}
