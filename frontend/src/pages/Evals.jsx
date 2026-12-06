import { useEffect, useRef, useState } from "react";
import { api } from "../api.js";

// higher = better for these; lower = better for the rest
const METRICS = [
  { key: "retrieval_hit_rate", label: "Retrieval hit rate", pct: true, up: true },
  { key: "faithfulness", label: "Faithfulness", pct: true, up: true },
  { key: "answer_accuracy", label: "Answer accuracy", pct: true, up: true },
  { key: "hallucination_rate", label: "Hallucination rate", pct: true, up: false },
  { key: "correct_refusal_rate", label: "Refuses unanswerable", pct: true, up: true },
  { key: "false_refusal_rate", label: "Wrong refusals", pct: true, up: false },
  { key: "avg_cost_per_query_usd", label: "Cost / query", usd: true, up: false },
  { key: "p95_latency_ms", label: "p95 latency", ms: true, up: false },
];

const PRESET_TEXT = {
  "1-baseline-vector": "Vector search only. No reranker, no refusal rule.",
  "2-hybrid-search": "+ keyword search fused with vector search (RRF).",
  "3-hybrid-rerank": "+ cross-encoder reranker (FlashRank).",
  "4-rerank-refusal": "+ refuse when no source supports the answer.",
};

function fmt(m, v) {
  if (v === null || v === undefined) return "–";
  if (m.pct) return `${(v * 100).toFixed(1)}%`;
  if (m.usd) return `$${v.toFixed(5)}`;
  if (m.ms) return `${(v / 1000).toFixed(1)} s`;
  return v;
}

function delta(m, v, base) {
  if (v == null || base == null || v === base) return null;
  const better = m.up ? v > base : v < base;
  const diff = m.pct ? `${((v - base) * 100).toFixed(1)} pts` : m.usd ? `$${(v - base).toFixed(5)}` : `${((v - base) / 1000).toFixed(1)} s`;
  return <span className={better ? "delta good" : "delta bad"}>{v > base ? "▲" : "▼"} {diff.replace("-", "")}</span>;
}

function toMarkdown(runs) {
  const done = runs.filter((r) => r.status === "done");
  const head = `| Metric | ${done.map((r) => r.name).join(" | ")} |\n|---|${done.map(() => "---").join("|")}|\n`;
  const rows = METRICS.map((m) => `| ${m.label} | ${done.map((r) => fmt(m, r.metrics[m.key])).join(" | ")} |`).join("\n");
  return head + rows + `\n\n_${done[0]?.metrics.questions ?? 50} questions (40 answerable from the documents, 10 that should be refused)._`;
}

export default function Evals({ isAdmin }) {
  const [questions, setQuestions] = useState([]);
  const [runs, setRuns] = useState([]);
  const [presets, setPresets] = useState({});
  const [genStatus, setGenStatus] = useState(null);
  const [selected, setSelected] = useState(null);
  const [results, setResults] = useState([]);
  const [showQ, setShowQ] = useState(false);
  const [err, setErr] = useState("");
  const [copied, setCopied] = useState(false);
  const timer = useRef(null);

  const load = async () => {
    try {
      const [q, r] = await Promise.all([api("/api/evals/questions"), api("/api/evals/runs")]);
      setQuestions(q);
      setRuns(r);
      return r;
    } catch (e) {
      setErr(e.message);
      return [];
    }
  };

  useEffect(() => {
    load();
    api("/api/evals/presets").then(setPresets).catch(() => {});
    api("/api/evals/testset/status").then(setGenStatus).catch(() => {});
    return () => clearTimeout(timer.current);
  }, []);

  // keep refreshing while something is running
  useEffect(() => {
    const busy = runs.some((r) => r.status === "running") || genStatus?.status === "running";
    clearTimeout(timer.current);
    if (busy) {
      timer.current = setTimeout(async () => {
        await load();
        setGenStatus(await api("/api/evals/testset/status").catch(() => genStatus));
      }, 3000);
    }
  }, [runs, genStatus]);

  const generate = async () => {
    if (questions.length && !window.confirm("Replace the generated questions with a new set? (Uses about 40 small AI calls.)")) return;
    setErr("");
    try {
      setGenStatus(await api("/api/evals/testset", { method: "POST" }));
    } catch (e) {
      setErr(e.message);
    }
  };

  const run = async (preset) => {
    setErr("");
    try {
      await api("/api/evals/runs", { method: "POST", body: { preset } });
      load();
    } catch (e) {
      setErr(e.message);
    }
  };

  const open = async (r) => {
    setSelected(r);
    setResults(await api(`/api/evals/runs/${r.id}/results`));
  };

  const delQuestion = async (q) => {
    await api(`/api/evals/questions/${q.id}`, { method: "DELETE" });
    load();
  };

  const delRun = async (r) => {
    if (!window.confirm(`Delete run "${r.name}" #${r.id}?`)) return;
    await api(`/api/evals/runs/${r.id}`, { method: "DELETE" });
    if (selected?.id === r.id) setSelected(null);
    load();
  };

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(toMarkdown(runs));
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      setErr("Copy blocked by the browser.");
    }
  };

  const done = runs.filter((r) => r.status === "done");
  const base = [...done].reverse().find((r) => r.name.startsWith("1-")) || done[0];
  const answerable = questions.filter((q) => q.answerable).length;

  return (
    <div className="page">
      <header className="page-head">
        <h1>Evaluation</h1>
        <p>Every change is measured on the same test set. Run the four steps in order to see what each improvement adds.</p>
      </header>
      {err && <div className="error">{err}</div>}

      <div className="card">
        <div className="card-head">
          <h3>1 · Test set <span className="muted">({answerable} answerable + {questions.length - answerable} should-refuse)</span></h3>
          <div>
            <button className="link" onClick={() => setShowQ(!showQ)}>{showQ ? "Hide" : "Show"} questions</button>
            {isAdmin && (
              <button className="secondary" onClick={generate} disabled={genStatus?.status === "running"}>
                {genStatus?.status === "running" ? "Generating…" : questions.length ? "Regenerate" : "Generate 50 questions"}
              </button>
            )}
          </div>
        </div>
        {genStatus?.status === "failed" && <div className="error">{genStatus.error}</div>}
        <p className="muted small">Questions are written by the AI from random passages, then you review them: delete any that are unclear. Ten fixed questions check that the copilot refuses things the documents don't cover.</p>
        {showQ && (
          <table className="compact">
            <thead><tr><th>Question</th><th>Expected answer</th><th>Source</th>{isAdmin && <th></th>}</tr></thead>
            <tbody>
              {questions.map((q) => (
                <tr key={q.id}>
                  <td>{q.question}</td>
                  <td className="muted">{q.answerable ? q.reference_answer : <span className="badge warn">should refuse</span>}</td>
                  <td className="muted">{q.expected_document ? `${q.expected_document}, p.${q.expected_page}` : "–"}</td>
                  {isAdmin && <td><button className="link danger" onClick={() => delQuestion(q)}>Delete</button></td>}
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      {isAdmin && (
        <div className="card">
          <h3>2 · Run an experiment</h3>
          <div className="presets">
            {Object.keys(presets).map((p) => (
              <div key={p} className="preset">
                <div><b>{p}</b><div className="muted small">{PRESET_TEXT[p]}</div></div>
                <button className="secondary" onClick={() => run(p)} disabled={!questions.length || runs.some((r) => r.status === "running")}>Run</button>
              </div>
            ))}
          </div>
          <p className="muted small">Each run asks all questions and grades the answers with an AI judge. About 2–4 minutes and a few cents.</p>
        </div>
      )}

      <div className="card">
        <div className="card-head">
          <h3>3 · Results — before and after</h3>
          {done.length > 0 && <button className="secondary" onClick={copy}>{copied ? "Copied!" : "Copy as Markdown table"}</button>}
        </div>
        {runs.length === 0 ? (
          <p className="muted">No runs yet.</p>
        ) : (
          <div className="scroll-x">
            <table className="metrics">
              <thead>
                <tr>
                  <th>Metric</th>
                  {runs.map((r) => (
                    <th key={r.id}>
                      <button className="link" onClick={() => r.status === "done" && open(r)}>{r.name}</button>
                      <div className="muted small">#{r.id} · {r.status === "running" ? `${r.progress}/${r.total}` : r.status}
                        {isAdmin && <button className="link danger small" onClick={() => delRun(r)}> ✕</button>}
                      </div>
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {METRICS.map((m) => (
                  <tr key={m.key}>
                    <td>{m.label}</td>
                    {runs.map((r) => (
                      <td key={r.id}>
                        {r.status === "done" ? <>{fmt(m, r.metrics[m.key])} {r.id !== base?.id && delta(m, r.metrics[m.key], base?.metrics[m.key])}</> : r.status === "running" ? <div className="bar"><div style={{ width: `${(100 * r.progress) / Math.max(r.total, 1)}%` }} /></div> : "–"}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {runs.some((r) => r.note) && <p className="muted small">{runs.filter((r) => r.note).map((r) => `#${r.id}: ${r.note}`).join(" · ")}</p>}
      </div>

      {selected && (
        <div className="card">
          <div className="card-head">
            <h3>Answers in run “{selected.name}” #{selected.id}</h3>
            <button className="link" onClick={() => setSelected(null)}>Close</button>
          </div>
          <table className="compact">
            <thead><tr><th>Question</th><th>Answer</th><th>Hit</th><th>Faithful</th><th>Result</th></tr></thead>
            <tbody>
              {results.map((r) => (
                <tr key={r.id} className={r.hallucinated ? "row-bad" : ""}>
                  <td>{r.question}</td>
                  <td className="small">{r.answer}</td>
                  <td>{r.hit === null ? "–" : r.hit ? "✓" : "✗"}</td>
                  <td>{r.faithfulness == null ? "–" : `${Math.round(r.faithfulness * 100)}%`}</td>
                  <td>{r.hallucinated ? <span className="badge bad">hallucinated</span> : r.refused ? <span className="badge warn">refused</span> : r.correct ? <span className="badge good">correct</span> : <span className="badge">incorrect</span>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
