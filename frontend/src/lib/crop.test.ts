import { describe, expect, it } from 'vitest';
import { centred, clampCrop, sourceRect, zoomTo } from './crop';

describe('avatar crop geometry', () => {
  it('centres a landscape picture and crops its sides', () => {
    const s = centred(400, 200, 200);
    expect(s).toEqual({ zoom: 1, x: -100, y: 0 });
    expect(sourceRect(400, 200, 200, s)).toEqual({ sx: 100, sy: 0, size: 200 });
  });

  it('never leaves an empty edge and keeps the zoom in range', () => {
    expect(clampCrop(400, 200, 200, { zoom: 9, x: 50, y: 50 })).toEqual({ zoom: 4, x: 0, y: 0 });
    expect(clampCrop(400, 200, 200, { zoom: 0.2, x: -999, y: -999 })).toEqual({ zoom: 1, x: -200, y: 0 });
  });

  it('zooms around the centre', () => {
    const s = zoomTo(200, 200, 200, centred(200, 200, 200), 2);
    expect(s).toEqual({ zoom: 2, x: -100, y: -100 });
    expect(sourceRect(200, 200, 200, s)).toEqual({ sx: 50, sy: 50, size: 100 });
  });
});
