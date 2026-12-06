import { useEffect, useState } from "react";
import { api } from "../api.js";

export default function Documents({ isAdmin }) {
  const [docs, setDocs] = useState([]);
  const [file, setFile] = useState(null);
  const [title, setTitle] = useState("");
  const [url, setUrl] = useState("");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");

  const load = () => api("/api/documents").then(setDocs).catch((e) => setErr(e.message));
  useEffect(() => { load(); }, []);

  const upload = async (e) => {
    e.preventDefault();
    if (!file) return;
    setBusy(true);
    setErr("");
    setMsg("");
    const form = new FormData();
    form.append("file", file);
    form.append("title", title);
    form.append("source_url", url);
    try {
      const r = await api("/api/documents", { method: "POST", form });
      setMsg(`Added: ${r.pages} pages split into ${r.chunks} passages (cost $${r.cost_usd.toFixed(4)}).`);
      setFile(null);
      setTitle("");
      setUrl("");
      e.target.reset();
      load();
    } catch (e2) {
      setErr(e2.message);
    } finally {
      setBusy(false);
    }
  };

  const remove = async (d) => {
    if (!window.confirm(`Delete "${d.title}"? Its passages will be removed from search.`)) return;
    await api(`/api/documents/${d.id}`, { method: "DELETE" });
    load();
  };

  return (
    <div className="page">
      <header className="page-head">
        <h1>Policy documents</h1>
        <p>Public RBI directions, circulars and lending policies the copilot searches.</p>
      </header>

      {isAdmin && (
        <form className="card upload" onSubmit={upload}>
          <h3>Add a PDF</h3>
          <div className="row">
            <label className="grow">PDF file<input type="file" accept="application/pdf" onChange={(e) => setFile(e.target.files[0])} /></label>
          </div>
          <div className="row">
            <label className="grow">Title (optional)<input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="e.g. RBI Fair Practices Code" /></label>
            <label className="grow">Source link (optional)<input value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://rbi.org.in/…" /></label>
          </div>
          <button className="primary" disabled={!file || busy}>{busy ? "Reading and indexing… (up to a minute)" : "Upload and index"}</button>
          {msg && <div className="ok">{msg}</div>}
          {err && <div className="error">{err}</div>}
        </form>
      )}

      <div className="card">
        <table>
          <thead><tr><th>Title</th><th>Pages</th><th>Passages</th><th>Added</th>{isAdmin && <th></th>}</tr></thead>
          <tbody>
            {docs.length === 0 && <tr><td colSpan={5} className="muted">No documents yet.{isAdmin && " Upload your first PDF above."}</td></tr>}
            {docs.map((d) => (
              <tr key={d.id}>
                <td>{d.source_url ? <a href={d.source_url} target="_blank" rel="noreferrer">{d.title} ↗</a> : d.title}</td>
                <td>{d.pages}</td>
                <td>{d.chunks}</td>
                <td>{new Date(d.created_at).toLocaleDateString()}</td>
                {isAdmin && <td><button className="link danger" onClick={() => remove(d)}>Delete</button></td>}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
