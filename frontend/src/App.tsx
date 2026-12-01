import { useCallback, useEffect, useState } from "react";
import { Activity, ArrowUpRight, BarChart3, MessageSquare, Plus, Sparkles } from "lucide-react";
import { api, usd, type Conversation, type Health, type Source } from "./api";
import { Ads } from "./Ads";
import { Chat } from "./Chat";
import { Library } from "./Uploads";

export function App() {
  const [convs, setConvs] = useState<Conversation[]>([]);
  const [current, setCurrent] = useState<string | null>(null);
  const [health, setHealth] = useState<Health | null>(null);
  const [view, setViewState] = useState<"chat" | "ads">(location.hash === "#ads" ? "ads" : "chat");
  const setView = (v: "chat" | "ads") => { setViewState(v); history.replaceState(null, "", v === "ads" ? "#ads" : location.pathname); };
  const [panel, setPanel] = useState(true);
  const [source, setSource] = useState<Source | null>(null);

  const load = useCallback(() => api<Conversation[]>("/api/conversations").then((c) => { setConvs(c); return c; }), []);
  useEffect(() => {
    api<Health>("/api/health").then(setHealth).catch(() => {});
    load().then((c) => { if (c.length) setCurrent(c[0].id); });
  }, [load]);

  function openConversation(id: string) {
    setCurrent(id); setView("chat"); setSource(null);
  }

  async function newConversation() {
    const empty = convs.find((c) => c.turns === 0);
    if (empty) return openConversation(empty.id);
    const c = await api<{ id: string }>("/api/conversations", { method: "POST" });
    await load();
    openConversation(c.id);
  }

  const showPanel = view === "chat" && panel;
  const title = convs.find((c) => c.id === current)?.title ?? null;

  return (
    <div className={`app${showPanel ? "" : " no-panel"}`}>
      <nav className="side">
        <div className="brand">
          <span className="logo"><Sparkles size={16} strokeWidth={2.2} /></span>
          <div><b>Creative Copilot</b><small>Ad data + uploads agent</small></div>
        </div>
        <button className="new" onClick={newConversation}><Plus size={16} strokeWidth={2.4} /> New chat</button>
        <div className="nav">
          <button className={view === "chat" ? "on" : ""} onClick={() => setView("chat")}><MessageSquare size={16} /> Chat</button>
          <button className={view === "ads" ? "on" : ""} onClick={() => setView("ads")}><BarChart3 size={16} /> Ad data</button>
          {health && (
            <a href={health.phoenix_url} target="_blank" rel="noreferrer"><Activity size={16} /> Traces <ArrowUpRight size={13} className="ext" /></a>
          )}
        </div>
        <div className="label">Recent</div>
        <ul className="convs">
          {convs.map((c) => (
            <li key={c.id}>
              <button className={c.id === current && view === "chat" ? "on" : ""} onClick={() => openConversation(c.id)}>
                <span className="name">{c.title ?? "New conversation"}</span>
                <span className="sub">{c.turns} turn{c.turns === 1 ? "" : "s"} · {usd(c.cost_usd)}</span>
              </button>
            </li>
          ))}
        </ul>
        {health && (
          <div className="status" title={`${health.llm_provider} · ${health.chat_model}`}>
            <span className={`dot ${health.llm_configured ? "ok" : "bad"}`} />
            <div>
              <b>{health.chat_model}</b>
              <small>{health.llm_configured ? "Connected" : "No API key in .env"}</small>
            </div>
          </div>
        )}
      </nav>

      <main className="main">
        {view === "ads" && <Ads />}
        {/* The chat stays mounted while Ad data is shown, so coming back keeps its scroll position. */}
        <div className="pane" hidden={view !== "chat"}>
          {current ? (
            <Chat key={current} conversationId={current} title={title} llmReady={health?.llm_configured ?? true}
              onChanged={load} activeSource={source} onCite={(s) => { setSource(s); setPanel(true); }}
              panelOpen={panel} onTogglePanel={() => setPanel((p) => !p)} />
          ) : (
            <div className="main-empty">
              <button className="new dark" onClick={newConversation}><Plus size={16} /> Start a conversation</button>
            </div>
          )}
        </div>
      </main>

      {showPanel && <Library source={source} onCloseSource={() => setSource(null)} onClose={() => setPanel(false)} />}
    </div>
  );
}
