import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import {
  CalendarCheck, CircleAlert, CircleCheck, Hourglass, PhoneIncoming, PhoneMissed, PhoneOutgoing, Timer, type LucideIcon,
} from "lucide-react";
import { api, errorText, Report } from "../api";
import { Alert, Empty, PageHead, SectionHead } from "../ui";

const SOURCE_NAMES: Record<string, string> = { web: "Website", agent: "Call centre", desk: "Front desk" };
const CHANNEL_NAMES: Record<string, string> = { whatsapp: "WhatsApp", sms: "SMS" };

function localDay(offsetDays = 0): string {
  return new Date(Date.now() + offsetDays * 86400000).toLocaleDateString("en-CA", { timeZone: "Asia/Kolkata" });
}
const pct = (v: number | null) => (v == null ? "—" : `${Math.round(v * 100)}%`);
const count = (v: number) => new Intl.NumberFormat("en-IN", { notation: v >= 100000 ? "compact" : "standard" }).format(v);
const shortDay = (iso: string) =>
  new Date(`${iso}T00:00:00+05:30`).toLocaleDateString("en-IN", { day: "numeric", month: "short", timeZone: "Asia/Kolkata" });
const calls = (n: number) => `${n} call${n === 1 ? "" : "s"}`;
const dayLabel = (iso: string) =>
  new Date(`${iso}T00:00:00+05:30`).toLocaleDateString("en-IN", { weekday: "short", day: "numeric", month: "short", timeZone: "Asia/Kolkata" });

export default function Reports() {
  const [from, setFrom] = useState(localDay(-6));
  const [to, setTo] = useState(localDay());
  const [report, setReport] = useState<Report>();
  const [error, setError] = useState<string>();

  const load = useCallback(() => {
    setError(undefined);
    api.reports(from, to).then(setReport).catch((e) => setError(errorText(e)));
  }, [from, to]);
  useEffect(load, [load]);

  const preset = (days: number) => { setFrom(localDay(-(days - 1))); setTo(localDay()); };
  const current = to === localDay() ? [7, 30, 90].find((d) => from === localDay(-(d - 1))) : undefined;

  return (
    <section>
      <PageHead title="Reports"
        description="Counts and rates only; no patient is shown. Calls are inbound calls to the call centre, by the day they came in (IST).">
        <div className="range">
          <div className="segmented" role="group" aria-label="Period">
            {[7, 30, 90].map((d) => (
              <button key={d} type="button" aria-pressed={current === d} className={current === d ? "on" : undefined}
                onClick={() => preset(d)}>{d} days</button>
            ))}
          </div>
          <div className="dates">
            <input type="date" aria-label="From" value={from} max={to} onChange={(e) => setFrom(e.target.value)} />
            <span aria-hidden="true">to</span>
            <input type="date" aria-label="To" value={to} min={from} onChange={(e) => setTo(e.target.value)} />
          </div>
        </div>
      </PageHead>
      {error && <Alert>{error}</Alert>}
      {report && <ReportBody report={report} />}
    </section>
  );
}

function ReportBody({ report }: { report: Report }) {
  const { calls, callbacks, messages, appointments } = report;
  const onTarget = calls.service_level != null && calls.service_level >= calls.target_rate;
  return (
    <>
      <div className="kpis">
        <Tile icon={PhoneIncoming} label="Inbound calls" value={count(calls.offered)}
          note={`${count(calls.answered)} answered · ${count(calls.abandoned)} abandoned`} />
        <Tile icon={Timer} label={`Answered within ${calls.target_seconds} s`} value={pct(calls.service_level)}
          note={calls.service_level == null ? "No finished calls" : `Target ${pct(calls.target_rate)}`}>
          {calls.service_level != null && (
            <>
              <Meter value={calls.service_level} target={calls.target_rate} />
              <span className={`badge ${onTarget ? "ok" : "warn"}`}>
                {onTarget ? <CircleCheck aria-hidden="true" /> : <CircleAlert aria-hidden="true" />}{onTarget ? "On target" : "Below target"}
              </span>
            </>
          )}
        </Tile>
        <Tile icon={PhoneMissed} label="Abandoned" value={pct(calls.abandon_rate)} note="Callers who hung up before an answer" />
        <Tile icon={Hourglass} label="Average wait" value={calls.average_wait_seconds == null ? "—" : `${Math.round(calls.average_wait_seconds)} s`}
          note="From reaching the queue to an answer" />
        <Tile icon={PhoneOutgoing} label={`Callbacks closed within ${callbacks.target_hours} h`} value={pct(callbacks.within_target_rate)}
          note={`${count(callbacks.created)} added · ${callbacks.median_hours_to_close == null ? "none closed" : `median ${callbacks.median_hours_to_close} h`} · ${count(callbacks.open_now)} open now`} />
      </div>

      <SectionHead title="Inbound calls per day" />
      <DailyCalls daily={report.daily} />

      <SectionHead title="Message delivery" />
      {messages.length === 0 ? <Empty icon={CalendarCheck} title="No messages sent in this period" /> : (
        <table className="table numbers">
          <thead><tr><th>Message</th><th>Channel</th><th className="num">Sent</th><th className="num">Delivered</th><th className="num">Read</th><th className="num">Failed</th></tr></thead>
          <tbody>
            {messages.map((m) => (
              <tr key={`${m.template}-${m.channel}`}>
                <td>{m.template.replace(/_/g, " ")}</td>
                <td>{CHANNEL_NAMES[m.channel] ?? m.channel}</td>
                <td className="num">{count(m.sent)}</td>
                <td className="num"><Rate value={m.delivery_rate} /></td>
                <td className="num">{m.read_rate == null ? <span className="muted" title="SMS has no read receipts">n/a</span> : pct(m.read_rate)}</td>
                <td className="num">{pct(m.failure_rate)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      <SectionHead title="Appointments in this period" count={appointments.total} />
      {appointments.total === 0 ? <Empty icon={CalendarCheck} title="No appointments in this period" /> : (
        <table className="table numbers">
          <thead><tr><th>Booked through</th><th className="num">Appointments</th><th className="num">Share</th></tr></thead>
          <tbody>
            {Object.entries(appointments.by_source).sort((a, b) => b[1] - a[1]).map(([source, n]) => (
              <tr key={source}>
                <td>{SOURCE_NAMES[source] ?? source}</td>
                <td className="num">{count(n)}</td>
                <td className="num"><Rate value={n / appointments.total} /></td>
              </tr>
            ))}
          </tbody>
          <tfoot>
            <tr><td>No-show rate</td><td className="num" colSpan={2}>{appointments.no_show_rate == null
              ? "No visits marked attended or no-show yet"
              : `${pct(appointments.no_show_rate)} of visits marked attended or no-show`}</td></tr>
          </tfoot>
        </table>
      )}
    </>
  );
}

function Rate({ value }: { value: number | null }) {
  return (
    <span className="rate">
      {pct(value)}
      {value != null && <span className="rate-bar" aria-hidden="true"><span style={{ width: `${Math.min(100, value * 100)}%` }} /></span>}
    </span>
  );
}

function Tile({ icon: Icon, label, value, note, children }: { icon: LucideIcon; label: string; value: string; note?: string; children?: ReactNode }) {
  return (
    <div className="tile">
      <div className="tile-top">
        <span className="tile-label">{label}</span>
        <span className="tile-icon" aria-hidden="true"><Icon /></span>
      </div>
      <span className="tile-value">{value}</span>
      {children}
      {note && <span className="tile-note">{note}</span>}
    </div>
  );
}

function Meter({ value, target }: { value: number; target: number }) {
  return (
    <div className="meter" role="meter" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(value * 100)}
      aria-label={`${Math.round(value * 100)}% answered on time, target ${Math.round(target * 100)}%`}>
      <span className="meter-fill" style={{ width: `${Math.min(100, value * 100)}%` }} />
      <span className="meter-target" style={{ left: `${target * 100}%` }} aria-hidden="true" />
    </div>
  );
}

// ------------------------------------------------------------------ daily column chart
const HEIGHT = 200;
const PAD = { top: 12, right: 8, bottom: 26, left: 36 };

function niceMax(value: number): number {
  if (value <= 4) return 4;
  const step = 10 ** Math.floor(Math.log10(value));
  for (const m of [1, 2, 2.5, 5, 10]) if (m * step >= value) return m * step;
  return 10 * step;
}

function DailyCalls({ daily }: { daily: Report["daily"] }) {
  const box = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(640);
  const [hover, setHover] = useState<number>();

  useLayoutEffect(() => {
    const el = box.current;
    if (!el) return;
    const observer = new ResizeObserver(([entry]) => setWidth(Math.max(280, entry.contentRect.width)));
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  const max = niceMax(Math.max(0, ...daily.map((d) => d.inbound)));
  const plotW = width - PAD.left - PAD.right;
  const plotH = HEIGHT - PAD.top - PAD.bottom;
  const band = plotW / Math.max(1, daily.length);
  const barW = Math.max(2, Math.min(24, band - 2)); // capped at 24px; the rest of the band is air
  const y = (v: number) => PAD.top + plotH - (v / max) * plotH;
  const ticks = [0, max / 4, max / 2, (3 * max) / 4, max].filter((t) => Number.isInteger(t));
  const labelEvery = Math.ceil(daily.length / Math.max(1, Math.floor(plotW / 64)));
  const shown = hover == null ? undefined : daily[hover];

  return (
    <div className="chart" ref={box}>
      <svg width={width} height={HEIGHT} role="img" aria-label="Inbound calls per day; the same numbers are in the table below.">
        {ticks.map((t) => (
          <g key={t}>
            <line x1={PAD.left} x2={width - PAD.right} y1={y(t)} y2={y(t)} className="grid" />
            <text x={PAD.left - 6} y={y(t)} className="tick" textAnchor="end" dominantBaseline="middle">{t}</text>
          </g>
        ))}
        {daily.map((d, i) => {
          const cx = PAD.left + band * i + band / 2;
          const h = (d.inbound / max) * plotH;
          const r = Math.min(4, barW / 2, h);
          const x0 = cx - barW / 2, x1 = cx + barW / 2, base = PAD.top + plotH, top = base - h;
          // Rounded at the data end only, square on the baseline.
          const path = h > 0
            ? `M${x0},${base} V${top + r} Q${x0},${top} ${x0 + r},${top} H${x1 - r} Q${x1},${top} ${x1},${top + r} V${base} Z`
            : "";
          return (
            <g key={d.day} className={hover === i ? "bar on" : "bar"}>
              {path && <path d={path} />}
              {(i % labelEvery === 0) && (
                <text x={cx} y={HEIGHT - 8} className="tick" textAnchor="middle">{shortDay(d.day)}</text>
              )}
              {/* The whole band is the hover and focus target, not just the painted bar. */}
              <rect x={PAD.left + band * i} y={PAD.top} width={band} height={plotH} className="hit" tabIndex={0}
                aria-label={`${dayLabel(d.day)}: ${calls(d.inbound)}, ${d.answered} answered, ${d.abandoned} abandoned`}
                onPointerEnter={() => setHover(i)} onPointerLeave={() => setHover(undefined)}
                onFocus={() => setHover(i)} onBlur={() => setHover(undefined)} />
            </g>
          );
        })}
        <line x1={PAD.left} x2={width - PAD.right} y1={PAD.top + plotH} y2={PAD.top + plotH} className="axis" />
      </svg>
      {shown && hover != null && (
        <div className="tooltip" style={{
          left: Math.min(width - 170, Math.max(0, PAD.left + band * hover + band / 2 - 85)),
          top: Math.max(0, y(shown.inbound) - 78),
        }}>
          <strong>{calls(shown.inbound)}</strong>
          <span>{dayLabel(shown.day)}</span>
          <span>{shown.answered} answered · {shown.abandoned} abandoned</span>
        </div>
      )}
      <details className="table-view">
        <summary>Show as a table</summary>
        <table className="table numbers">
          <thead><tr><th>Day</th><th className="num">Calls</th><th className="num">Answered</th><th className="num">Abandoned</th></tr></thead>
          <tbody>
            {daily.map((d) => (
              <tr key={d.day}><td>{dayLabel(d.day)}</td><td className="num">{d.inbound}</td><td className="num">{d.answered}</td><td className="num">{d.abandoned}</td></tr>
            ))}
          </tbody>
        </table>
      </details>
    </div>
  );
}
