import { useState } from "react";
import { api } from "../api.js";

export default function Login({ onLogin }) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const submit = async (e) => {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      onLogin(await api("/api/auth/login", { method: "POST", body: { username, password } }));
    } catch (err) {
      setError(err.message === "Failed to fetch" ? "Cannot reach the server. It may be waking up — try again in 30 seconds." : err.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="login-page">
      <div className="login-hero">
        <div className="logo big">N</div>
        <h1>NexaOps Loan Policy Copilot</h1>
        <p>Ask lending-policy questions in plain English. Every answer is grounded in RBI and bank policy documents, with page-level citations — and it says “I don't know” instead of guessing.</p>
        <ul>
          <li>Hybrid search (keyword + vector) with cross-encoder reranking</li>
          <li>LangGraph agent with Jira ticketing and an MCP server</li>
          <li>Measured with a 50-question evaluation set</li>
        </ul>
      </div>
      <form className="card login-card" onSubmit={submit}>
        <h2>Sign in</h2>
        <label>Username<input value={username} onChange={(e) => setUsername(e.target.value)} autoFocus /></label>
        <label>Password<input type="password" value={password} onChange={(e) => setPassword(e.target.value)} /></label>
        {error && <div className="error">{error}</div>}
        <button className="primary" disabled={busy || !username || !password}>{busy ? "Signing in…" : "Sign in"}</button>
      </form>
    </div>
  );
}
