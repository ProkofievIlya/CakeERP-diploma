import { useEffect, useMemo, useRef, useState } from 'react';
import { compact, niceTicks, shortDate } from './scale';

export interface Series {
  key: string;
  label: string;
  color: string;
  values: Array<number | null>;
}

const H = 220;
const PAD = { top: 12, right: 16, bottom: 26, left: 52 };

/** Lines over days: 2px lines, hairline grid, legend, crosshair tooltip listing every series. */
export function LineChart({
  x,
  series,
  format,
  label,
}: {
  x: string[];
  series: Series[];
  format: (v: number) => string;
  label: string;
}) {
  const wrap = useRef<HTMLDivElement>(null);
  const [w, setW] = useState(640);
  const [hover, setHover] = useState<number | null>(null);
  useEffect(() => {
    const el = wrap.current;
    if (!el || typeof ResizeObserver === 'undefined') return;
    const ro = new ResizeObserver(([e]) => e.contentRect.width && setW(Math.round(e.contentRect.width)));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  const all = series.flatMap((s) => s.values.map((v) => v ?? 0));
  const max = Math.max(0, ...all);
  const min = Math.min(0, ...all); // returns can make a day negative: the axis then goes below zero
  const ticks = useMemo(() => niceTicks(max, 4, min), [max, min]);
  const bottom = ticks[0];
  const top = ticks[ticks.length - 1];
  const iw = w - PAD.left - PAD.right;
  const ih = H - PAD.top - PAD.bottom;
  const px = (i: number) => PAD.left + (x.length <= 1 ? iw / 2 : (i * iw) / (x.length - 1));
  const py = (v: number) => PAD.top + ih - ((v - bottom) / (top - bottom)) * ih;
  const every = Math.max(1, Math.ceil(x.length / Math.max(2, Math.floor(iw / 64))));

  const onMove = (e: React.PointerEvent<SVGSVGElement>) => {
    const r = e.currentTarget.getBoundingClientRect();
    const rel = e.clientX - r.left - PAD.left;
    const i = x.length <= 1 ? 0 : Math.round((rel / iw) * (x.length - 1));
    setHover(Math.min(x.length - 1, Math.max(0, i)));
  };

  const path = (vals: Array<number | null>) => {
    let d = '';
    let pen = false;
    vals.forEach((v, i) => {
      if (v == null) {
        pen = false;
        return;
      }
      d += `${pen ? 'L' : 'M'}${px(i).toFixed(1)},${py(v).toFixed(1)}`;
      pen = true;
    });
    return d;
  };

  return (
    <div className="chart" ref={wrap}>
      <div className="legend">
        {series.map((s) => (
          <span key={s.key}>
            <i className="key-line" style={{ background: s.color }} />
            {s.label}
          </span>
        ))}
      </div>
      <svg
        role="img"
        aria-label={label}
        viewBox={`0 0 ${w} ${H}`}
        width="100%"
        height={H}
        preserveAspectRatio="none"
        onPointerMove={onMove}
        onPointerLeave={() => setHover(null)}
      >
        {ticks.map((t) => (
          <g key={t}>
            <line className={t === 0 ? 'baseline' : 'grid'} x1={PAD.left} x2={w - PAD.right} y1={py(t)} y2={py(t)} />
            <text className="tick" x={PAD.left - 8} y={py(t) + 4} textAnchor="end">
              {compact(t)}
            </text>
          </g>
        ))}
        {x.map(
          (d, i) =>
            i % every === 0 && (
              <text key={d} className="tick" x={px(i)} y={H - 8} textAnchor="middle">
                {shortDate(d)}
              </text>
            ),
        )}
        {hover !== null && <line className="crosshair" x1={px(hover)} x2={px(hover)} y1={PAD.top} y2={PAD.top + ih} />}
        {series.map((s) => (
          <path key={s.key} d={path(s.values)} fill="none" stroke={s.color} strokeWidth={2} strokeLinejoin="round" />
        ))}
        {hover !== null &&
          series.map(
            (s) =>
              s.values[hover] != null && (
                <circle
                  key={s.key}
                  cx={px(hover)}
                  cy={py(s.values[hover] as number)}
                  r={4}
                  fill={s.color}
                  stroke="var(--surface)"
                  strokeWidth={2}
                />
              ),
          )}
      </svg>
      {hover !== null && (
        <div className="tooltip" style={{ left: Math.min(px(hover) + 12, w - 180) }} role="status">
          <div className="muted">{shortDate(x[hover])}</div>
          {series.map((s) => (
            <div key={s.key} className="tt-row">
              <i className="key-line" style={{ background: s.color }} />
              <b>{s.values[hover] != null ? format(s.values[hover] as number) : '—'}</b>
              <span className="muted">{s.label}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
