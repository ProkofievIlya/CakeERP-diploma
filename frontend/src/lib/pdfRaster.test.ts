import { describe, expect, it } from 'vitest';
import { PAGE_LONG_SIDE_PX, fontIsBold, pageScales, runWords } from './pdfRaster';

describe('pdfRaster', () => {
  it('reads bold from the font flags or the same names as the engine', () => {
    expect(fontIsBold({ bold: true })).toBe(true);
    expect(fontIsBold({ name: 'FOUBDE+Arial-BoldMT' })).toBe(true);
    expect(fontIsBold({ name: 'Helvetica-Condensed-Bold' })).toBe(true);
    expect(fontIsBold({ name: 'SLNKIF+Calibri' })).toBe(false);
    expect(fontIsBold({ name: 'MyriadPro-Regular' })).toBe(false);
    expect(fontIsBold(null)).toBeNull();
  });

  it('renders a page at the engine resolution and shrinks many pages to the pixel limit', () => {
    // 130 × 335 mm label: long side 9000 px
    const [one] = pageScales([[368.5, 949.6]]);
    expect(Math.round(949.6 * one)).toBe(PAGE_LONG_SIDE_PX);
    const three = pageScales(
      [
        [842, 595],
        [842, 595],
        [842, 595],
      ],
      16,
    );
    const total = three.reduce((sum, s) => sum + 842 * 595 * s * s, 0);
    expect(total).toBeLessThanOrEqual(16e6 + 1);
  });

  it('splits a run into words placed on the page in pixels', () => {
    // viewport of scale 2 with the PDF y axis flipped (page height 100 pt)
    const viewport = { transform: [2, 0, 0, -2, 0, 200] };
    const words = runWords(
      { str: 'Склад: цукор', transform: [10, 0, 0, 10, 10, 50], width: 60, height: 10, fontName: 'f1', hasEOL: false },
      viewport,
      1000,
      true,
      0,
      3,
    );
    expect(words.map((w) => w.text)).toEqual(['Склад:', 'цукор']);
    const [first, second] = words;
    expect(first.x).toBe(20);
    expect(first.y).toBe(1000 + 100 - 16); // baseline at y 100 px, box one font height above
    expect(first.h).toBe(20);
    expect(second.x).toBeGreaterThan(first.x + first.w);
    expect(first.bold).toBe(true);
    expect(first.line).toBe(3);
  });
});
