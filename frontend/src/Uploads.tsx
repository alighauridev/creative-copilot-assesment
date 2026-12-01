import { useCallback, useEffect, useRef, useState } from "react";
import { Activity, AlertTriangle, ArrowLeft, FileText, FileType2, Film, Loader2, PanelRightClose, Trash2, UploadCloud } from "lucide-react";
import { api, usd, type Source, type Upload } from "./api";

const STATUS_LABEL: Record<Upload["status"], string> = {
  queued: "Queued", processing: "Processing", ready: "Ready", failed: "Failed", rejected: "Rejected",
};
const KIND_ICON = { pdf: FileType2, text: FileText, video: Film };

interface Props { source: Source | null; onCloseSource: () => void; onClose: () => void }

/** Right-hand panel: the uploaded files, or the passage behind a clicked citation. */
export function Library({ source, onCloseSource, onClose }: Props) {
  const [items, setItems] = useState<Upload[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [drag, setDrag] = useState(false);
  const input = useRef<HTMLInputElement>(null);

  const load = useCallback(() => api<Upload[]>("/api/uploads").then(setItems).catch((e) => setError(e.message)), []);
  useEffect(() => { load(); }, [load]);
  const busy = items.some((u) => u.status === "queued" || u.status === "processing");
  useEffect(() => {
    if (!busy) return;
    const t = setInterval(load, 1500);
    return () => clearInterval(t);
  }, [busy, load]);

  async function send(files: FileList | null) {
    if (!files?.length) return;
    setError(null);
    const form = new FormData();
    Array.from(files).forEach((f) => form.append("files", f));
    try {
      const res = await api<Array<{ filename: string; status: string; error?: string; duplicate?: boolean }>>("/api/uploads", { method: "POST", body: form });
      const problems = res.filter((r) => r.status === "rejected").map((r) => `${r.filename}: ${r.error}`);
      const dups = res.filter((r) => r.duplicate).map((r) => `${r.filename} was already uploaded.`);
      if (problems.length || dups.length) setError([...problems, ...dups].join(" "));
    } catch (e) {
      setError((e as Error).message);
    }
    load();
  }

  async function remove(id: string) {
    await api(`/api/uploads/${id}`, { method: "DELETE" });
    load();
  }

  if (source) return <SourceView s={source} onBack={onCloseSource} />;

  const ready = items.filter((u) => u.status === "ready");
  const passages = ready.reduce((n, u) => n + (u.n_chunks ?? 0), 0);

  return (
    <aside className="lib">
      <header className="lib-head">
        <div>
          <b>Library</b>
          <small>{ready.length} file{ready.length === 1 ? "" : "s"} ready · {passages} passages</small>
        </div>
        <button className="icon-btn" title="Hide library" onClick={onClose}><PanelRightClose size={17} /></button>
      </header>
      <div className="lib-body">
        <div
          className={`drop${drag ? " on" : ""}`}
          onDragOver={(e) => { e.preventDefault(); setDrag(true); }}
          onDragLeave={() => setDrag(false)}
          onDrop={(e) => { e.preventDefault(); setDrag(false); send(e.dataTransfer.files); }}
          onClick={() => input.current?.click()}
          role="button" tabIndex={0} onKeyDown={(e) => e.key === "Enter" && input.current?.click()}
        >
          <span className="ic"><UploadCloud size={18} /></span>
          <b>Drop files or click to upload</b>
          <span>PDF, .txt, .md or a video ad (.mp4, .mov, .webm)</span>
          <input ref={input} type="file" multiple hidden accept=".pdf,.txt,.md,.mp4,.mov,.webm,.m4v"
            onChange={(e) => { send(e.target.files); e.target.value = ""; }} />
        </div>
        {error && <div className="callout bad"><AlertTriangle size={15} /><span>{error}</span></div>}
        <ul className="files">
          {items.map((u) => {
            const Icon = KIND_ICON[u.kind] ?? FileText;
            const working = u.status === "queued" || u.status === "processing";
            const meta = [
              u.kind === "text" ? "TEXT" : u.kind.toUpperCase(),
              u.pages ? `${u.pages} pages` : null,
              u.duration_s ? `${Math.round(Number(u.duration_s))} s` : null,
              u.n_chunks ? `${u.n_chunks} passages` : null,
              u.status === "ready" && Number(u.cost_usd) > 0 ? usd(u.cost_usd) : null,
            ].filter(Boolean).join(" · ");
            return (
              <li key={u.id} className="file" title={u.summary ?? undefined}>
                <span className={`ficon ${u.kind}`}><Icon size={17} /></span>
                <div className="finfo">
                  <div className="fname">{u.filename}</div>
                  <div className="fmeta">{meta}</div>
                </div>
                <div className="fside">
                  <span className={`badge ${u.status}`}>
                    {working && <Loader2 size={11} className="spin" />}
                    {u.status === "processing" && u.stage ? u.stage : STATUS_LABEL[u.status]}
                  </span>
                  <div className="factions">
                    {u.trace_url && <a href={u.trace_url} target="_blank" rel="noreferrer" title="Open trace"><Activity size={14} /></a>}
                    <button title="Remove" onClick={() => remove(u.id)}><Trash2 size={14} /></button>
                  </div>
                </div>
                {working && <div className="bar"><i /></div>}
                {u.error && <div className="ferr">{u.error}</div>}
              </li>
            );
          })}
        </ul>
        {!items.length && <p className="empty-lib">Nothing uploaded yet. Try <code>samples/kadam-brand-guide.pdf</code>.</p>}
      </div>
    </aside>
  );
}

function SourceView({ s, onBack }: { s: Source; onBack: () => void }) {
  const rest = s.location.startsWith(s.filename) ? s.location.slice(s.filename.length).replace(/^\s*·\s*/, "") : s.location;
  const Icon = KIND_ICON[s.kind as keyof typeof KIND_ICON] ?? FileText;
  return (
    <aside className="lib">
      <header className="lib-head">
        <button className="back" onClick={onBack}><ArrowLeft size={15} /> Library</button>
      </header>
      <div className="lib-body">
        <div className="srchead">
          <span className={`ficon ${s.kind}`}><Icon size={17} /></span>
          <div>
            <b>{s.filename}</b>
            <small>{rest}</small>
          </div>
          <span className="n big">{s.n}</span>
        </div>
        <div className="sources-label">Cited passage</div>
        <blockquote className="quote">{s.text}</blockquote>
      </div>
    </aside>
  );
}
