import { describe, expect, it } from 'vitest';
import { focusView, zoomView } from './canvasView';

const full = { x: 0, y: 0, w: 1000, h: 800 };

describe('canvasView', () => {
  it('zooms in keeping the point under the cursor in place', () => {
    const v = zoomView(full, 2, 250, 200, full);
    expect(v.w).toBe(500);
    expect(v.h).toBe(400);
    // the point stays at the same relative place of the view
    expect((250 - v.x) / v.w).toBeCloseTo(250 / 1000);
    expect((200 - v.y) / v.h).toBeCloseTo(200 / 800);
  });

  it('does not zoom closer than a few dozen pixels nor out far beyond the layout', () => {
    expect(zoomView(full, 1000, 0, 0, full).w).toBe(40);
    expect(zoomView(full, 0.001, 0, 0, full).w).toBe(1500);
  });

  it('frames a finding with a margin around it', () => {
    const v = focusView([400, 300, 60, 20], full);
    expect(v.x).toBeLessThan(400);
    expect(v.x + v.w).toBeGreaterThan(460);
    expect(v.y).toBeLessThan(300);
    expect(v.y + v.h).toBeGreaterThan(320);
  });
});
