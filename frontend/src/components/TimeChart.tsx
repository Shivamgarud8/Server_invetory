/** Time-series line chart (recharts). Loaded lazily through components/monitoring.tsx. */
import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

export interface SeriesDef { key: string; label: string; slot: 1 | 2; dashed?: boolean; points: [number, number | null][] }

function timeTick(ms: number, spanMs: number) {
  const d = new Date(ms);
  return spanMs > 2 * 86400000
    ? d.toLocaleDateString("en-GB", { day: "2-digit", month: "short" })
    : d.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
}

/** One measure per chart (one y-axis). 1 series → no legend (the title names it); 2 series → key + latest values. */
export function TimeChart({ title, series, format, domain, height = 170 }: {
  title: string; series: SeriesDef[]; format: (v: number) => string; domain?: [number, number]; height?: number;
}) {
  const rows = new Map<number, Record<string, number | null>>();
  series.forEach((s) => s.points.forEach(([t, v]) => {
    const r = rows.get(t * 1000) || { t: t * 1000 };
    r[s.key] = v;
    rows.set(t * 1000, r);
  }));
  const data = [...rows.values()].sort((a, b) => (a.t as number) - (b.t as number));
  const span = data.length > 1 ? (data[data.length - 1].t as number) - (data[0].t as number) : 0;
  const latest = (s: SeriesDef) => [...s.points].reverse().find(([, v]) => v != null)?.[1] ?? null;
  return (
    <div className="card chart-card">
      <div className="chart-head">
        <h3>{title}</h3>
        {series.map((s) => (
          <span key={s.key} className="now chart-key">
            {series.length > 1 && <i className={s.dashed ? "dash" : ""} style={{ borderColor: `var(--series-${s.slot})` }} />}
            {series.length > 1 ? `${s.label} ` : "now "}<b>{latest(s) == null ? "—" : format(latest(s)!)}</b>
          </span>
        ))}
      </div>
      {data.length < 2 ? <div className="empty small">No data in this range.</div> : (
        <ResponsiveContainer width="100%" height={height}>
          <LineChart data={data} margin={{ top: 4, right: 8, bottom: 0, left: 0 }}>
            <CartesianGrid stroke="var(--grid)" vertical={false} />
            <XAxis dataKey="t" type="number" scale="time" domain={["dataMin", "dataMax"]} tickFormatter={(v) => timeTick(v, span)}
              tick={{ fontSize: 11, fill: "var(--muted)" }} stroke="var(--border)" minTickGap={40} />
            <YAxis domain={domain || [0, "auto"]} tickFormatter={format} tick={{ fontSize: 11, fill: "var(--muted)" }} width={62}
              stroke="var(--border)" allowDecimals />
            <Tooltip cursor={{ stroke: "var(--muted)", strokeDasharray: "3 3" }} isAnimationActive={false}
              content={({ active, payload, label }) => active && payload?.length ? (
                <div className="chart-tip">
                  <div className="t">{new Date(label as number).toLocaleString("en-GB")}</div>
                  {payload.map((p) => {
                    const s = series.find((x) => x.key === p.dataKey)!;
                    return <div key={s.key}>{series.length > 1 ? `${s.label}: ` : ""}<b>{p.value == null ? "—" : format(p.value as number)}</b></div>;
                  })}
                </div>
              ) : null} />
            {series.map((s) => (
              <Line key={s.key} dataKey={s.key} name={s.label} type="monotone" stroke={`var(--series-${s.slot})`} strokeWidth={2}
                strokeDasharray={s.dashed ? "5 3" : undefined} dot={false} activeDot={{ r: 4 }} connectNulls={false}
                isAnimationActive={false} />
            ))}
          </LineChart>
        </ResponsiveContainer>
      )}
    </div>
  );
}
