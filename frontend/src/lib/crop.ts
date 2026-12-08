/**
 * Square crop of a picture for an avatar: the picture covers the square stage, can be zoomed (1 = fits) and moved,
 * but never leaves an empty edge. Pure geometry, so it is tested without a canvas.
 */
export interface CropState {
  zoom: number;
  x: number;
  y: number;
}

export const MIN_ZOOM = 1;
export const MAX_ZOOM = 4;

/** Scale at zoom 1: the shorter side of the picture fills the stage. */
export function coverScale(w: number, h: number, stage: number): number {
  return Math.max(stage / w, stage / h);
}

/** Keeps the zoom in range and the offset (top-left of the picture in stage pixels) within the picture. */
export function clampCrop(w: number, h: number, stage: number, s: CropState): CropState {
  const zoom = Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, s.zoom));
  const k = coverScale(w, h, stage) * zoom;
  const minX = stage - w * k;
  const minY = stage - h * k;
  return { zoom, x: Math.min(0, Math.max(minX, s.x)), y: Math.min(0, Math.max(minY, s.y)) };
}

/** The picture centred on the stage at the given zoom. */
export function centred(w: number, h: number, stage: number, zoom = 1): CropState {
  const k = coverScale(w, h, stage) * zoom;
  return clampCrop(w, h, stage, { zoom, x: (stage - w * k) / 2, y: (stage - h * k) / 2 });
}

/** Zooms around the stage centre, so the part the user looks at stays in place. */
export function zoomTo(w: number, h: number, stage: number, s: CropState, zoom: number): CropState {
  const k0 = coverScale(w, h, stage) * s.zoom;
  const z = Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, zoom));
  const k1 = coverScale(w, h, stage) * z;
  const c = stage / 2;
  return clampCrop(w, h, stage, { zoom: z, x: c - ((c - s.x) / k0) * k1, y: c - ((c - s.y) / k0) * k1 });
}

/** Source rectangle of the picture (in its own pixels) that the stage shows. */
export function sourceRect(w: number, h: number, stage: number, s: CropState) {
  const k = coverScale(w, h, stage) * s.zoom;
  return { sx: -s.x / k + 0, sy: -s.y / k + 0, size: stage / k }; // + 0: no -0
}
