import { useEffect, useMemo, useState } from "react";
import { Film, Image, Search } from "lucide-react";
import { api } from "./api";

type AdRow = Record<string, string | number | null>;

const num = (v: unknown) => Number(String(v ?? "").replace(/[^\d.-]/g, "")) || 0;
const pkr = (n: number) => `PKR ${new Intl.NumberFormat("en-US", { notation: n >= 1e6 ? "compact" : "standard", maximumFractionDigits: 2 }).format(n)}`;

/** The raw ad table, so a reviewer can check the agent's numbers by eye. */
export function Ads() {
  const [rows, setRows] = useState<AdRow[]>([]);
  const [campaign, setCampaign] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  useEffect(() => { api<{ rows: AdRow[] }>("/api/ads").then((d) => setRows(d.rows)); }, []);

  const campaigns = useMemo(() => [...new Set(rows.map((r) => String(r.campaign)))], [rows]);
  const shown = rows.filter((r) => (!campaign || r.campaign === campaign)
    && (!query || `${r.ad_id} ${r.ad_name} ${r.hook} ${r.cta}`.toLowerCase().includes(query.toLowerCase())));
  const spend = shown.reduce((s, r) => s + num(r.spend), 0);
  const revenue = shown.reduce((s, r) => s + num(r.revenue), 0);
  const purchases = shown.reduce((s, r) => s + num(r.purchases), 0);

  return (
    <div className="ads">
      <div className="ads-head">
        <div>
          <h1>Ad data</h1>
          <p>The stored table: {rows.length} synthetic ads in PKR. ROAS, CTR and cost per purchase are computed from the columns, not stored.</p>
        </div>
        <div className="kpis">
          <div className="kpi"><small>Ads</small><b>{shown.length}</b></div>
          <div className="kpi"><small>Spend</small><b>{pkr(spend)}</b></div>
          <div className="kpi"><small>Revenue</small><b>{pkr(revenue)}</b></div>
          <div className="kpi"><small>ROAS (revenue ÷ spend)</small><b>{spend ? (revenue / spend).toFixed(2) : "–"}</b></div>
          <div className="kpi"><small>Purchases</small><b>{purchases.toLocaleString()}</b></div>
        </div>
        <div className="filters">
          <div className="seg">
            <button className={!campaign ? "on" : ""} onClick={() => setCampaign(null)}>All campaigns</button>
            {campaigns.map((c) => <button key={c} className={campaign === c ? "on" : ""} onClick={() => setCampaign(c)}>{c}</button>)}
          </div>
          <label className="search"><Search size={14} /><input placeholder="Search ads, hooks, CTAs" value={query} onChange={(e) => setQuery(e.target.value)} /></label>
        </div>
      </div>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Ad</th><th>Format</th>
              <th className="num">ROAS</th><th className="num">CTR</th><th className="num">Spend</th><th className="num">Revenue</th>
              <th className="num">Purchases</th><th className="num">Cost / purchase</th>
              <th>Hook</th><th>CTA</th><th>Campaign</th><th>Launched</th>
            </tr>
          </thead>
          <tbody>
            {shown.map((r) => (
              <tr key={String(r.ad_id)}>
                <td><div className="ad-name">{r.ad_name}</div><div className="ad-id">{r.ad_id}</div></td>
                <td><span className={`fmt ${r.format}`}>{r.format === "video" ? <Film size={11} /> : <Image size={11} />}{r.format}{r.duration_s ? ` · ${r.duration_s}s` : ""}</span></td>
                <td className="num strong">{r.roas}</td>
                <td className="num">{r.ctr}</td>
                <td className="num">{r.spend}</td>
                <td className="num">{r.revenue}</td>
                <td className="num">{r.purchases}</td>
                <td className="num">{r.cost_per_purchase}</td>
                <td><div className="hook" title={String(r.hook)}>{r.hook}</div></td>
                <td>{r.cta}</td>
                <td>{r.campaign}</td>
                <td className="mono">{r.launched_on}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
