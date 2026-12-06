import { useEffect, useRef, useState } from "react";
import { api } from "../api.js";

const EXAMPLES = [
  "Can a lender add penal charges to the interest rate?",
  "What must a Key Fact Statement include?",
  "Within how many days must a lender return original property documents after full repayment?",
  "What is our branch manager's approval limit?",
];

function Answer({ text, sources, onCite }) {
  const parts = text.split(/(\[\d+\])/g);
  return (
    <div className="answer-text">
      {parts.map((p, i) => {
        const m = p.match(/^\[(\d+)\]$/);
        if (!m) return <span key={i}>{p}</span>;
        const n = Number(m[1]);
        return sources[n - 1] ? (
          <button key={i} className="cite" onClick={() => onCite(n)} title={`${sources[n - 1].title}, page ${sources[n - 1].page}`}>
            {n}
          </button>
        ) : (
          <span key={i}>{p}</span>
        );
      })}
    </div>
  );
}

function Message({ m, isAdmin }) {
  const [open, setOpen] = useState(null);
  const [ticket, setTicket] = useState(m.ticket || null);
  const [ticketErr, setTicketErr] = useState("");

  if (m.role === "user") return <div className="msg user"><div className="bubble">{m.text}</div></div>;
  if (m.error) return <div className="msg bot"><div className="bubble error">{m.error}</div></div>;

  const raise = async () => {
    setTicketErr("");
    try {
      setTicket(await api("/api/tickets", { method: "POST", body: { question: m.question, answer: m.answer } }));
    } catch (e) {
      setTicketErr(e.message);
    }
  };

  const cited = m.sources.filter((s) => s.cited);
  return (
    <div className="msg bot">
      <div className={m.refused ? "bubble refused" : "bubble"}>
        {m.refused && <div className="badge warn">Not in the documents — no guess made</div>}
        <Answer text={m.answer} sources={m.sources} onCite={(n) => setOpen(open === n ? null : n)} />
        {open && m.sources[open - 1] && (
          <div className="source-card">
            <div className="source-title">
              [{open}] {m.sources[open - 1].title} — page {m.sources[open - 1].page}
              {m.sources[open - 1].source_url && (
                <a href={m.sources[open - 1].source_url} target="_blank" rel="noreferrer"> open ↗</a>
              )}
            </div>
            <p>{m.sources[open - 1].content}</p>
          </div>
        )}
        {cited.length > 0 && (
          <div className="sources">
            {cited.map((s) => (
              <button key={s.n} className="source-chip" onClick={() => setOpen(open === s.n ? null : s.n)}>
                [{s.n}] {s.title}, p.{s.page}
              </button>
            ))}
          </div>
        )}
        <div className="meta">
          {m.latency_ms} ms · {m.input_tokens + m.output_tokens} tokens · ${m.cost_usd.toFixed(5)}
          {isAdmin && !ticket && !m.ticket && (
            <button className="link" onClick={raise}>Raise Jira ticket</button>
          )}
          {ticket && (
            <a href={ticket.url} target="_blank" rel="noreferrer"> · Ticket {ticket.key} ↗</a>
          )}
        </div>
        {ticketErr && <div className="error small">{ticketErr}</div>}
      </div>
    </div>
  );
}

export default function Chat({ isAdmin }) {
  const [messages, setMessages] = useState([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const end = useRef(null);

  useEffect(() => {
    end.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, busy]);

  const send = async (q) => {
    const question = (q ?? input).trim();
    if (!question || busy) return;
    setInput("");
    setMessages((ms) => [...ms, { role: "user", text: question }]);
    setBusy(true);
    try {
      const r = await api("/api/chat", { method: "POST", body: { question } });
      setMessages((ms) => [...ms, { role: "bot", question, ...r }]);
    } catch (e) {
      setMessages((ms) => [...ms, { role: "bot", error: e.message }]);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="chat">
      <header className="page-head">
        <h1>Ask the copilot</h1>
        <p>Answers come only from the uploaded policy documents. Click a number to see the exact passage.</p>
      </header>
      <div className="messages">
        {messages.length === 0 && (
          <div className="empty">
            <p>Try one of these:</p>
            <div className="examples">
              {EXAMPLES.map((e) => (
                <button key={e} onClick={() => send(e)}>{e}</button>
              ))}
            </div>
            {isAdmin && <p className="hint">Tip: type “raise a ticket for …” and the agent creates a Jira issue.</p>}
          </div>
        )}
        {messages.map((m, i) => <Message key={i} m={m} isAdmin={isAdmin} />)}
        {busy && <div className="msg bot"><div className="bubble typing">Searching policies<span>.</span><span>.</span><span>.</span></div></div>}
        <div ref={end} />
      </div>
      <form className="composer" onSubmit={(e) => (e.preventDefault(), send())}>
        <input value={input} onChange={(e) => setInput(e.target.value)} placeholder="Ask about a lending policy…" />
        <button className="primary" disabled={busy || input.trim().length < 3}>Ask</button>
      </form>
    </div>
  );
}
