import { useState } from 'react';

export interface BarRow {
  key: string | number;
  label: string;
  value: number;
  /** optional second line for the tooltip, e.g. "margin 1 234 ₴" */
  note?: string;
}

/** Horizontal bars of one series: 16px thick, rounded data-end, value at the tip, hover per bar. */
export function BarList({
  rows,
  color,
  format,
  label,
}: {
  rows: BarRow[];
  color: string;
  format: (v: number) => string;
  label: string;
}) {
  const [hover, setHover] = useState<string | number | null>(null);
  const max = Math.max(0, ...rows.map((r) => r.value));
  return (
    <ul className="barlist" aria-label={label}>
      {rows.map((r) => (
        <li
          key={r.key}
          tabIndex={0}
          onPointerEnter={() => setHover(r.key)}
          onPointerLeave={() => setHover(null)}
          onFocus={() => setHover(r.key)}
          onBlur={() => setHover(null)}
          className={hover === r.key ? 'hover' : ''}
          title={r.note ? `${r.label}: ${format(r.value)} · ${r.note}` : undefined}
        >
          <span className="bl-label">{r.label}</span>
          <span className="bl-track">
            <span className="bl-rail">
              <span
                className="bl-bar"
                style={{ width: `${max > 0 ? Math.max(0, (r.value / max) * 100) : 0}%`, background: color }}
              />
            </span>
            <span className="bl-value">{format(r.value)}</span>
          </span>
          {hover === r.key && r.note && <span className="bl-note muted">{r.note}</span>}
        </li>
      ))}
    </ul>
  );
}
