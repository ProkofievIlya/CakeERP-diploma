/** Геометрія перегляду макета: масштаб біля курсора й наближення до знахідки. */

export interface Frame {
  key: number;
  box: [number, number, number, number];
  className: string;
  title: string;
}

export type View = { x: number; y: number; w: number; h: number };

const MIN_ZOOM_PX = 40; // the closest view still shows this many layout pixels across

/** Zoom by `factor` keeping the point (px, py) of the layout where it is on the screen. */
export function zoomView(view: View, factor: number, px: number, py: number, full: View): View {
  const w = Math.min(full.w * 1.5, Math.max(MIN_ZOOM_PX, view.w / factor));
  const h = (w / view.w) * view.h;
  return { x: px - ((px - view.x) * w) / view.w, y: py - ((py - view.y) * h) / view.h, w, h };
}

/** A view around a finding: the frame plus a margin, never closer than a few lines of text. */
export function focusView(box: [number, number, number, number], full: View): View {
  const [x, y, w, h] = box;
  const side = Math.max(w * 3, h * 12, Math.min(full.w, full.h) / 6);
  const cx = x + w / 2;
  const cy = y + h / 2;
  return { x: cx - side / 2, y: cy - side / 2.6, w: side, h: side / 1.3 };
}
