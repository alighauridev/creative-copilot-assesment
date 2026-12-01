import { useEffect, useLayoutEffect, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import {
  AlertTriangle, ArrowUp, ArrowUpRight, BookOpen, Check, Database, FileSearch, KeyRound, Loader2, PanelRight, Sigma, Sparkles, X,
  type LucideIcon,
} from "lucide-react";
import { api, secs, streamMessage, usd, type ConversationDetail, type Source, type Turn } from "./api";

interface LiveTurn extends Partial<Turn> { question: string; streaming?: string; tools?: { name: string; label: string; state: string }[] }

type Kind = "data" | "uploads" | "both";
const KIND: Record<Kind, { label: string; Icon: LucideIcon }> = {
  data: { label: "Ad data", Icon: Database },
  uploads: { label: "Uploads", Icon: FileSearch },
  both: { label: "Data + uploads", Icon: Sparkles },
};
const SUGGESTIONS: { kind: Kind; text: string }[] = [
  { kind: "uploads", text: "What are the main rules in the brand guide I uploaded?" },
  { kind: "data", text: "Which five ads had the best ROAS last month?" },
  { kind: "both", text: "Do the hooks of our five ads with the highest CTR follow the brand guide? Point to the rules they break." },
  { kind: "both", text: "Which Winter Walks ads are below the target ROAS in the campaign brief?" },
];
const TOOL_ICON: Record<string, LucideIcon> = {
  query_ads: Database, aggregate_ads: Sigma, search_uploads: FileSearch, read_document: BookOpen,
};

interface Props {
  conversationId: string; title: string | null; llmReady: boolean; activeSource: Source | null;
  onChanged: () => void; onCite: (s: Source) => void; panelOpen: boolean; onTogglePanel: () => void;
}

export function Chat({ conversationId, title, llmReady, activeSource, onChanged, onCite, panelOpen, onTogglePanel }: Props) {
  const [turns, setTurns] = useState<LiveTurn[]>([]);
  const [cost, setCost] = useState(0);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const scroller = useRef<HTMLDivElement>(null);
  const box = useRef<HTMLTextAreaElement>(null);

  // Follow new text only while the reader is at the bottom; once they scroll up to read, leave them there.
  const atBottom = useRef(true);
  const onScroll = () => {
    const el = scroller.current;
    if (el) atBottom.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
  };

  useEffect(() => {
    setTurns([]);
    atBottom.current = true;
    api<ConversationDetail>(`/api/conversations/${conversationId}`).then((c) => { setTurns(c.turns); setCost(c.cost_usd); });
    box.current?.focus({ preventScroll: true });
  }, [conversationId]);
  useLayoutEffect(() => {
    const el = scroller.current;
    if (el && atBottom.current) el.scrollTop = el.scrollHeight;  // instant, before paint: no visible scrolling
  }, [turns]);
  useEffect(() => {
    const el = box.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 200)}px`;
  }, [input]);

  async function send(text: string) {
    const question = text.trim();
    if (!question || busy) return;
    setInput(""); setBusy(true);
    atBottom.current = true;  // show the question just sent
    const idx = turns.length;
    setTurns((t) => [...t, { question, streaming: "", tools: [] }]);
    const patch = (f: (t: LiveTurn) => LiveTurn) => setTurns((ts) => ts.map((t, i) => (i === idx ? f(t) : t)));
    try {
      await streamMessage(conversationId, question, (e) => {
        if (e.event === "token") patch((t) => ({ ...t, streaming: (t.streaming ?? "") + e.data.text }));
        else if (e.event === "reset") patch((t) => ({ ...t, streaming: "" }));
        else if (e.event === "tool") patch((t) => {
          const tools = [...(t.tools ?? [])];
          if (e.data.state === "start") tools.push({ name: e.data.name, label: e.data.label ?? e.data.name, state: "start" });
          else { const x = tools.find((y) => y.name === e.data.name && y.state === "start"); if (x) x.state = e.data.state; }
          return { ...t, tools };
        });
        else if (e.event === "done") {
          const d = e.data;
          patch((t) => ({ ...t, streaming: undefined, answer: d.answer, sources: d.sources, checks: d.checks, tool_calls: d.checks.tool_calls,
            llm_calls: d.llm_calls, input_tokens: d.input_tokens, output_tokens: d.output_tokens, cost_usd: d.cost_usd, latency_ms: d.latency_ms, trace_url: d.trace_url }));
          setCost((c) => c + Number(d.cost_usd));
        } else if (e.event === "error") patch((t) => ({ ...t, streaming: undefined, error: e.data.message, trace_url: e.data.trace_url }));
      });
    } catch (err) {
      patch((t) => ({ ...t, streaming: undefined, error: (err as Error).message }));
    }
    setBusy(false);
    onChanged();
  }

  return (
    <div className="chat">
      <header className="chat-head">
        <div className="title">{title ?? "New conversation"}</div>
        <div className="chips">
          <span className="chip" title="Total LLM cost of this conversation">{usd(cost)}</span>
          <span className="chip">{turns.length} turn{turns.length === 1 ? "" : "s"}</span>
          <button className={`icon-btn${panelOpen ? " on" : ""}`} title="Library" onClick={onTogglePanel}><PanelRight size={17} /></button>
        </div>
      </header>

      <div className="msgs" ref={scroller} onScroll={onScroll}>
        {!turns.length ? (
          <div className="hero">
            <div className="hero-mark"><Sparkles size={22} /></div>
            <h1>Ask about your ads and your uploads</h1>
            <p>Numbers are computed from the ad table in SQL, never estimated. Answers from your files cite the page, section, lines or timestamp they came from.</p>
            <div className="suggest">
              {SUGGESTIONS.map((s) => {
                const { label, Icon } = KIND[s.kind];
                return (
                  <button key={s.text} onClick={() => send(s.text)} disabled={busy}>
                    <span className={`tag ${s.kind}`}><Icon size={12} strokeWidth={2.4} />{label}</span>
                    <span className="text">{s.text}</span>
                  </button>
                );
              })}
            </div>
          </div>
        ) : (
          <div className="thread">
            {turns.map((t, i) => <TurnView key={i} t={t} onCite={onCite} active={activeSource} />)}
          </div>
        )}
      </div>

      <form className="composer" onSubmit={(e) => { e.preventDefault(); send(input); }}>
        <div className="composer-inner">
          {!llmReady && (
            <div className="callout warn banner">
              <KeyRound size={15} />
              <span>No LLM key yet. Add <code>GOOGLE_API_KEY</code> to <code>.env</code> and run <code>docker compose up -d</code>.</span>
            </div>
          )}
          <div className="box">
            <textarea ref={box} value={input} rows={1} placeholder="Ask about ad performance, your brand guide, a brief…"
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(input); } }} />
            <button className="send" disabled={busy || !input.trim()} title="Send">
              {busy ? <Loader2 size={17} className="spin" /> : <ArrowUp size={18} strokeWidth={2.4} />}
            </button>
          </div>
          <div className="hint">Enter to send · Shift + Enter for a new line</div>
        </div>
      </form>
    </div>
  );
}

function withCitationLinks(text: string) {
  return text.replace(/\[(\d{1,2})\]/g, "[\\[$1\\]](#cite-$1)");
}

function splitLocation(s: Source) {
  const rest = s.location.startsWith(s.filename) ? s.location.slice(s.filename.length).replace(/^\s*·\s*/, "") : s.location;
  return { file: s.filename, rest };
}

function toolSummary(calls: Turn["tool_calls"]) {
  const counts = new Map<string, number>();
  calls.forEach((c) => counts.set(c.name, (counts.get(c.name) ?? 0) + 1));
  return [...counts].map(([n, k]) => (k > 1 ? `${n} ×${k}` : n)).join(", ");
}

function TurnView({ t, onCite, active }: { t: LiveTurn; onCite: (s: Source) => void; active: Source | null }) {
  const sources = t.sources ?? [];
  const text = t.answer ?? t.streaming ?? "";
  const unverified = t.checks?.unverified_numbers ?? [];
  const live = t.answer == null && !t.error;
  const tools = t.tools ?? [];
  return (
    <div className="turn">
      <div className="q"><div className="bubble">{t.question}</div></div>
      <div className="a">
        <div className="avatar"><Sparkles size={14} /></div>
        <div className="body">
          {live && tools.length > 0 && (
            <div className="steps">
              {tools.map((x, i) => {
                const Icon = TOOL_ICON[x.name] ?? Sparkles;
                return (
                  <span key={i} className={`step ${x.state}`}>
                    {x.state === "start" ? <Loader2 size={12} className="spin" /> : x.state === "error" ? <X size={12} /> : <Check size={12} />}
                    <Icon size={12} />{x.label}
                  </span>
                );
              })}
            </div>
          )}
          {live && !text && !tools.some((x) => x.state === "start") && <span className="thinking shimmer">Thinking…</span>}
          {text && (
            <div className="md">
              <ReactMarkdown remarkPlugins={[remarkGfm]} components={{
                a: ({ href, children }) => {
                  const m = href?.match(/^#cite-(\d+)$/);
                  if (m) {
                    const s = sources.find((x) => x.n === Number(m[1]));
                    return <button className="cite" title={s?.location} onClick={() => s && onCite(s)}>{m[1]}</button>;
                  }
                  return <a href={href} target="_blank" rel="noreferrer">{children}</a>;
                },
              }}>{t.answer != null ? withCitationLinks(text) : text.replace(/\s*\[#c[\d, #c]+\]/g, "")}</ReactMarkdown>
            </div>
          )}
          {t.error && <div className="callout bad"><AlertTriangle size={15} /><span>{t.error}</span></div>}
          {unverified.length > 0 && (
            <div className="callout warn">
              <AlertTriangle size={15} />
              <span><b>{unverified.join(", ")}</b> {unverified.length === 1 ? "does" : "do"} not appear in any tool result, so the model may have calculated or invented {unverified.length === 1 ? "it" : "them"}.</span>
            </div>
          )}
          {sources.length > 0 && (
            <div>
              <div className="sources-label">Sources</div>
              <div className="sources">
                {sources.map((s) => {
                  const { file, rest } = splitLocation(s);
                  return (
                    <button key={s.n} className={`src${active?.id === s.id ? " on" : ""}`} onClick={() => onCite(s)} title={s.location}>
                      <span className="n">{s.n}</span>
                      <span className="loc"><b>{file}</b>{rest && <> · {rest}</>}</span>
                    </button>
                  );
                })}
              </div>
            </div>
          )}
          {!live && t.latency_ms != null && (
            <div className="meta">
              <span>{toolSummary(t.tool_calls ?? []) || "no tools"}</span>
              <span>{t.llm_calls} LLM call{t.llm_calls === 1 ? "" : "s"}</span>
              <span>{((t.input_tokens ?? 0) + (t.output_tokens ?? 0)).toLocaleString()} tokens</span>
              <span>{usd(t.cost_usd)}</span>
              <span>{secs(t.latency_ms)}</span>
              {t.trace_url && <a href={t.trace_url} target="_blank" rel="noreferrer">trace <ArrowUpRight size={11} /></a>}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
