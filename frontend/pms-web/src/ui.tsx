// Small building blocks every page shares, so the pages look and behave the same.
import type { ReactNode } from "react";
import { CircleAlert, CircleCheck, type LucideIcon } from "lucide-react";

export function PageHead({ title, description, children }: { title: string; description?: ReactNode; children?: ReactNode }) {
  return (
    <header className="page-head">
      <div className="page-title">
        <h1>{title}</h1>
        {description && <p className="muted">{description}</p>}
      </div>
      {children && <div className="row-actions">{children}</div>}
    </header>
  );
}

export function Alert({ tone = "error", children }: { tone?: "error" | "ok"; children: ReactNode }) {
  const Icon = tone === "error" ? CircleAlert : CircleCheck;
  return (
    <p className={tone} role={tone === "error" ? "alert" : "status"}>
      <Icon className="alert-icon" aria-hidden="true" /><span>{children}</span>
    </p>
  );
}

export function Empty({ icon: Icon, title, children }: { icon: LucideIcon; title: string; children?: ReactNode }) {
  return (
    <div className="empty">
      <Icon aria-hidden="true" />
      <strong>{title}</strong>
      {children && <span>{children}</span>}
    </div>
  );
}

export type Stat = { label: string; value: ReactNode; tone?: "warn" | "ok" | "info" | "danger" | "muted"; note?: string };

export function Stats({ label, items }: { label: string; items: Stat[] }) {
  return (
    <div className="stats" role="list" aria-label={label}>
      {items.map((s) => (
        <div key={s.label} className={`stat${s.tone ? ` tone-${s.tone}` : ""}`} role="listitem">
          <span className="stat-label">{s.label}</span>
          <span className="stat-value">{s.value}</span>
          {s.note && <span className="stat-note">{s.note}</span>}
        </div>
      ))}
    </div>
  );
}

// A row of mutually exclusive filter buttons; replaces a <select> when there are only a few choices.
export function Segmented<T extends string>({ label, value, options, onChange }: {
  label: string; value: T; options: { value: T; label: string }[]; onChange: (value: T) => void;
}) {
  return (
    <div className="segmented" role="group" aria-label={label}>
      {options.map((o) => (
        <button key={o.value} type="button" aria-pressed={o.value === value} className={o.value === value ? "on" : undefined}
          onClick={() => onChange(o.value)}>{o.label}</button>
      ))}
    </div>
  );
}

export function SectionHead({ title, count, children }: { title: string; count?: number; children?: ReactNode }) {
  return (
    <div className="section-head">
      <h2>{title}{count != null && <span className="count-badge">{count}</span>}</h2>
      {children}
    </div>
  );
}
