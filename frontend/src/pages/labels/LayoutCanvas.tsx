import {
  type PointerEvent as ReactPointerEvent,
  type ReactNode,
  useCallback,
  useEffect,
  useRef,
  useState,
} from 'react';
import { t } from '../../lib/i18n';
import { type Frame, type View, focusView, zoomView } from './canvasView';

/**
 * The layout as in the desktop Labels: wheel — zoom at the cursor, drag — move, frames around findings,
 * a click on a frame selects the finding; the selected one is brought into view.
 * With `drawing` a drag draws a rectangle («Область») instead of moving the layout.
 */
export function LayoutCanvas({
  url,
  size,
  frames,
  selected,
  onSelect,
  area = null,
  drawing = false,
  onDraw,
  tools,
}: {
  url: string | null;
  size: [number, number];
  frames: Frame[];
  selected: number | null;
  onSelect: (key: number) => void;
  /** The region already checked or just drawn, in layout pixels. */
  area?: Box | null;
  drawing?: boolean;
  onDraw?: (box: Box) => void;
  /** Extra buttons of the toolbar. */
  tools?: ReactNode;
}) {
  const full: View = { x: 0, y: 0, w: size[0], h: size[1] };
  const [view, setView] = useState<View>(full);
  const svg = useRef<SVGSVGElement | null>(null);
  const drag = useRef<{ x: number; y: number; view: View; moved: boolean } | null>(null);
  const dragged = useRef(false); // the last press moved the layout: its click is not a selection
  const [sketch, setSketch] = useState<{ x: number; y: number; box: Box } | null>(null);

  const fit = useCallback(() => setView({ x: 0, y: 0, w: size[0], h: size[1] }), [size]);

  // the selected finding comes into view (the frame list and the table select the same way)
  const [focused, setFocused] = useState(selected);
  if (focused !== selected) {
    setFocused(selected);
    const frame = frames.find((f) => f.key === selected);
    if (frame) setView(focusView(frame.box, full));
  }

  const toLayout = (clientX: number, clientY: number, current: View) => {
    const rect = svg.current?.getBoundingClientRect();
    if (!rect || !rect.width || !rect.height) return { x: current.x + current.w / 2, y: current.y + current.h / 2 };
    // preserveAspectRatio="xMidYMid meet": one scale for both axes, the rest is an even margin
    const scale = Math.max(current.w / rect.width, current.h / rect.height);
    const ox = (rect.width * scale - current.w) / 2;
    const oy = (rect.height * scale - current.h) / 2;
    return { x: current.x - ox + (clientX - rect.left) * scale, y: current.y - oy + (clientY - rect.top) * scale };
  };

  useEffect(() => {
    const node = svg.current;
    if (!node) return;
    const wheel = (e: WheelEvent) => {
      e.preventDefault();
      setView((v) => {
        const p = toLayout(e.clientX, e.clientY, v);
        return zoomView(v, e.deltaY < 0 ? 1.25 : 0.8, p.x, p.y, { x: 0, y: 0, w: size[0], h: size[1] });
      });
    };
    node.addEventListener('wheel', wheel, { passive: false });
    return () => node.removeEventListener('wheel', wheel);
  }, [size, url]);

  const down = (e: ReactPointerEvent<SVGSVGElement>) => {
    if (drawing) {
      const p = clamp(toLayout(e.clientX, e.clientY, view), size);
      svg.current?.setPointerCapture?.(e.pointerId);
      setSketch({ ...p, box: [p.x, p.y, 0, 0] });
      return;
    }
    drag.current = { x: e.clientX, y: e.clientY, view, moved: false };
  };
  const move = (e: ReactPointerEvent<SVGSVGElement>) => {
    if (sketch) {
      const p = clamp(toLayout(e.clientX, e.clientY, view), size);
      const box: Box = [
        Math.min(sketch.x, p.x),
        Math.min(sketch.y, p.y),
        Math.abs(p.x - sketch.x),
        Math.abs(p.y - sketch.y),
      ];
      setSketch({ ...sketch, box });
      return;
    }
    const start = drag.current;
    const rect = svg.current?.getBoundingClientRect();
    if (!start || !rect?.width) return;
    const dx = e.clientX - start.x;
    const dy = e.clientY - start.y;
    if (!start.moved && Math.hypot(dx, dy) < 4) return;
    start.moved = true;
    svg.current?.setPointerCapture?.(e.pointerId);
    const scale = Math.max(start.view.w / rect.width, start.view.h / rect.height);
    setView({ ...start.view, x: start.view.x - dx * scale, y: start.view.y - dy * scale });
  };
  const up = () => {
    if (sketch) {
      const [, , w, h] = sketch.box;
      setSketch(null);
      // a click without a drag is not a region
      if (w >= size[0] * 0.01 && h >= size[1] * 0.01) onDraw?.(sketch.box.map(Math.round) as Box);
      return;
    }
    dragged.current = !!drag.current?.moved;
    drag.current = null;
  };
  const zoomBy = (factor: number) =>
    setView((v) => zoomView(v, factor, v.x + v.w / 2, v.y + v.h / 2, { x: 0, y: 0, w: size[0], h: size[1] }));
  const actual = () => {
    const rect = svg.current?.getBoundingClientRect();
    if (!rect?.width) return;
    setView((v) => {
      const cx = v.x + v.w / 2;
      const cy = v.y + v.h / 2;
      return { x: cx - rect.width / 2, y: cy - rect.height / 2, w: rect.width, h: rect.height };
    });
  };

  return (
    <div className="labels-canvas">
      <div className="labels-canvas-tools" role="toolbar" aria-label={t('Масштаб макета')}>
        <button type="button" className="secondary small" onClick={() => zoomBy(0.8)} title={t('Зменшити')}>
          −
        </button>
        <button type="button" className="secondary small" onClick={() => zoomBy(1.25)} title={t('Збільшити')}>
          +
        </button>
        <button type="button" className="secondary small" onClick={fit}>
          {t('Вмістити')}
        </button>
        <button type="button" className="secondary small" onClick={actual}>
          100%
        </button>
        {tools}
        <span className="muted small">
          {drawing ? t('Обведіть мишею частину макета') : t('Колесо — масштаб, перетягування — зсув')}
        </span>
      </div>
      {url ? (
        <svg
          ref={svg}
          viewBox={`${view.x} ${view.y} ${view.w} ${view.h}`}
          preserveAspectRatio="xMidYMid meet"
          role="img"
          aria-label={t('Макет із позначеними розбіжностями')}
          className={drawing ? 'drawing' : undefined}
          onPointerDown={down}
          onPointerMove={move}
          onPointerUp={up}
          onPointerLeave={drawing ? undefined : up}
          onDoubleClick={fit}
        >
          <image href={url} width={size[0]} height={size[1]} />
          {frames.map((f) => {
            const [x, y, w, h] = f.box;
            const pad = Math.max(3, Math.round(h * 0.25));
            return (
              <rect
                key={f.key}
                x={x - pad}
                y={y - pad}
                width={w + 2 * pad}
                height={h + 2 * pad}
                vectorEffect="non-scaling-stroke"
                className={`frame ${f.className}${selected === f.key ? ' active' : ''}`}
                onClick={() => {
                  if (!dragged.current) onSelect(f.key);
                }}
              >
                <title>{f.title}</title>
              </rect>
            );
          })}
          {(sketch?.box ?? area) && (
            <rect
              className="labels-area"
              x={(sketch?.box ?? (area as Box))[0]}
              y={(sketch?.box ?? (area as Box))[1]}
              width={(sketch?.box ?? (area as Box))[2]}
              height={(sketch?.box ?? (area as Box))[3]}
              vectorEffect="non-scaling-stroke"
            />
          )}
        </svg>
      ) : (
        <div className="muted labels-canvas-empty">{t('Завантаження…')}</div>
      )}
    </div>
  );
}

type Box = [number, number, number, number];

function clamp(p: { x: number; y: number }, size: [number, number]) {
  return { x: Math.min(Math.max(p.x, 0), size[0]), y: Math.min(Math.max(p.y, 0), size[1]) };
}
