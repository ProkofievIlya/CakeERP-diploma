/**
 * Large PDF layouts are turned into an image in the browser before upload.
 *
 * A print-ready label can weigh 150–250 MB: decoding its embedded pictures takes more memory than the
 * label service may have on a small server. The browser has the memory, so it renders the pages at the
 * same resolution the engine would use (long side 9000 px, ≈680 dpi for a 130×335 mm label), stacks them
 * into one JPEG (5–15 MB) and sends that. The PDF text layer (live, not outlined, text) is sent next to it
 * as JSON with word boxes and bold flags from the font names, so the comparison keeps exact letters.
 */
import type { PDFDocumentLoadingTask, PDFPageProxy, PageViewport } from 'pdfjs-dist';

/** Same target as label_audit.pdf_source: long side of a page in pixels and the total for all pages. */
export const PAGE_LONG_SIDE_PX = 9000;
export const TOTAL_MEGAPIXELS = 60;
const JPEG_QUALITY = 0.92;

/** A word of the PDF text layer in pixels of the uploaded image. */
export interface LayerWord {
  text: string;
  x: number;
  y: number;
  w: number;
  h: number;
  bold: boolean | null;
  page: number;
  line: number;
}

export interface TextLayer {
  version: 1;
  source: string;
  width: number;
  height: number;
  words: LayerWord[];
}

export interface Rasterized {
  image: File;
  layer: TextLayer | null;
  pages: number;
  width: number;
  height: number;
}

interface FontInfo {
  name?: string;
  bold?: boolean;
  black?: boolean;
}

interface TextRun {
  str: string;
  transform: number[];
  width: number;
  height: number;
  fontName: string;
  hasEOL: boolean;
}

/** Same rule as label_audit.pdf_source._BOLD_NAME. */
const BOLD_NAME = /bold|black|heavy|semibold|demibold|extrabold|ultrabold|\bsb\b|-sb|-b\b/i;

/** Bold by the font: the flag pdf.js reads from the font descriptor, else the name (Arial-BoldMT, …Heavy). */
export function fontIsBold(font: FontInfo | null | undefined): boolean | null {
  if (!font) return null;
  if (font.bold || font.black) return true;
  const name = (font.name ?? '').replace(/^[A-Z]{6}\+/, '');
  if (!name) return null;
  return BOLD_NAME.test(name);
}

/** Scale of one page so that its long side is PAGE_LONG_SIDE_PX, shrunk if all pages exceed the total. */
export function pageScales(sizes: Array<[number, number]>, megapixels = TOTAL_MEGAPIXELS): number[] {
  const scales = sizes.map(([w, h]) => PAGE_LONG_SIDE_PX / Math.max(w, h, 1));
  const total = sizes.reduce((sum, [w, h], i) => sum + w * h * scales[i] * scales[i], 0);
  const limit = Math.min(megapixels, TOTAL_MEGAPIXELS) * 1e6;
  const shrink = total > limit ? Math.sqrt(limit / total) : 1;
  return scales.map((s) => s * shrink);
}

/**
 * Words of one text run: the run is split at spaces and its width is shared by the number of characters
 * (pdf.js gives run boxes, not letter boxes; the engine needs words only roughly placed).
 */
export function runWords(
  run: TextRun,
  viewport: Pick<PageViewport, 'transform'>,
  yOffset: number,
  bold: boolean | null,
  page: number,
  line: number,
): LayerWord[] {
  const text = run.str;
  if (!text.trim()) return [];
  const [a, b, c, d, e, f] = run.transform;
  const [va, vb, vc, vd, ve, vf] = viewport.transform;
  // run origin and direction in viewport pixels
  const ox = va * e + vc * f + ve;
  const oy = vb * e + vd * f + vf;
  const fontSize = Math.hypot(c, d) || Math.hypot(a, b) || run.height || 1;
  const pxPerUnit = Math.hypot(va, vb);
  const dirLen = Math.hypot(a, b) || 1;
  const ux = (va * a + vc * b) / dirLen / pxPerUnit;
  const uy = (vb * a + vd * b) / dirLen / pxPerUnit;
  const widthPx = (run.width || fontSize * text.length * 0.5) * pxPerUnit;
  const heightPx = fontSize * pxPerUnit;
  const perChar = widthPx / Math.max(text.length, 1);
  const words: LayerWord[] = [];
  const re = /\S+/g;
  for (let m = re.exec(text); m; m = re.exec(text)) {
    const start = m.index * perChar;
    const len = m[0].length * perChar;
    // baseline segment of the word, then a box of one font height above it (descenders included)
    const x1 = ox + ux * start;
    const y1 = oy + uy * start;
    const x2 = ox + ux * (start + len);
    const y2 = oy + uy * (start + len);
    const left = Math.min(x1, x2);
    const right = Math.max(x1, x2);
    const horizontal = Math.abs(ux) >= Math.abs(uy);
    const box = horizontal
      ? { x: left, y: Math.min(y1, y2) - heightPx * 0.8, w: Math.max(1, right - left), h: heightPx }
      : { x: left - heightPx * 0.8, y: Math.min(y1, y2), w: heightPx, h: Math.max(1, Math.abs(y2 - y1)) };
    words.push({
      text: m[0],
      x: Math.round(box.x),
      y: Math.round(box.y + yOffset),
      w: Math.round(box.w),
      h: Math.round(box.h),
      bold,
      page,
      line,
    });
  }
  return words;
}

function pageFont(page: PDFPageProxy, name: string): FontInfo | null {
  try {
    return page.commonObjs.has(name) ? (page.commonObjs.get(name) as FontInfo) : null;
  } catch {
    return null;
  }
}

/** Text layer of one page; fonts are known only after the page has been rendered or its operators read. */
export async function pageLayerWords(
  page: PDFPageProxy,
  viewport: PageViewport,
  yOffset: number,
  pageIndex: number,
): Promise<LayerWord[]> {
  const content = await page.getTextContent();
  const words: LayerWord[] = [];
  let line = 0;
  const fonts = new Map<string, boolean | null>();
  for (const item of content.items) {
    if (!('str' in item)) continue;
    const run = item as unknown as TextRun;
    if (!fonts.has(run.fontName)) {
      fonts.set(run.fontName, fontIsBold(pageFont(page, run.fontName)));
    }
    words.push(...runWords(run, viewport, yOffset, fonts.get(run.fontName) ?? null, pageIndex, line));
    if (run.hasEOL) line += 1;
  }
  return words;
}

async function pdfjsLib() {
  const pdfjs = await import('pdfjs-dist');
  const worker = await import('pdfjs-dist/build/pdf.worker.min.mjs?url');
  // «?mjs=js»: a new address, so browsers drop the copy cached for a year with the wrong type
  // (application/octet-stream) before nginx learned .mjs
  pdfjs.GlobalWorkerOptions.workerSrc = `${worker.default}?mjs=js`;
  return pdfjs;
}

async function loadPdf(file: File): Promise<PDFDocumentLoadingTask> {
  const pdfjs = await pdfjsLib();
  // fontExtraProperties: font names (Arial-BoldMT) stay available for the bold check
  return pdfjs.getDocument({ data: new Uint8Array(await file.arrayBuffer()), fontExtraProperties: true });
}

/**
 * Renders every page of the PDF into one JPEG (pages one under another) and reads its text layer.
 * `onProgress` gets a share 0…1 for the progress bar; `megapixels` — the server's limit for all pages
 * (a server with little memory asks for fewer pixels, see LABELS_RASTER_MEGAPIXELS).
 */
export async function rasterizePdf(
  file: File,
  onProgress?: (share: number) => void,
  megapixels = TOTAL_MEGAPIXELS,
): Promise<Rasterized> {
  const task = await loadPdf(file);
  try {
    const pdf = await task.promise;
    const pages: PDFPageProxy[] = [];
    for (let i = 1; i <= pdf.numPages; i += 1) pages.push(await pdf.getPage(i));
    const base = pages.map((p) => p.getViewport({ scale: 1 }));
    const scales = pageScales(
      base.map((v) => [v.width, v.height]),
      megapixels,
    );
    const viewports = pages.map((p, i) => p.getViewport({ scale: scales[i] }));
    const width = Math.ceil(Math.max(...viewports.map((v) => v.width)));
    const height = Math.ceil(viewports.reduce((sum, v) => sum + v.height, 0));
    const canvas = document.createElement('canvas');
    canvas.width = width;
    canvas.height = height;
    const ctx = canvas.getContext('2d');
    if (!ctx) throw new Error('canvas');
    ctx.fillStyle = '#ffffff';
    ctx.fillRect(0, 0, width, height);
    const words: LayerWord[] = [];
    let y = 0;
    for (let i = 0; i < pages.length; i += 1) {
      const vp = viewports[i];
      const part = document.createElement('canvas');
      part.width = Math.ceil(vp.width);
      part.height = Math.ceil(vp.height);
      const partCtx = part.getContext('2d');
      if (!partCtx) throw new Error('canvas');
      await pages[i].render({ canvas: part, canvasContext: partCtx, viewport: vp, background: '#ffffff' }).promise;
      ctx.drawImage(part, 0, y);
      part.width = part.height = 0;
      words.push(...(await pageLayerWords(pages[i], vp, y, i)));
      y += Math.ceil(vp.height);
      onProgress?.((i + 1) / pages.length);
    }
    const jpeg = await new Promise<Blob>((resolve, reject) =>
      canvas.toBlob((b) => (b ? resolve(b) : reject(new Error('jpeg'))), 'image/jpeg', JPEG_QUALITY),
    );
    canvas.width = canvas.height = 0;
    // pdf.js scale 1 = 72 dpi: the real resolution goes into the JPEG, so the server knows the size in mm
    const blob = await withDpi(jpeg, scales[0] * 72);
    const stem = file.name.replace(/\.(pdf|ai)$/i, '');
    return {
      image: new File([blob], `${stem}.jpg`, { type: 'image/jpeg' }),
      layer: words.length ? { version: 1, source: file.name, width, height, words } : null,
      pages: pages.length,
      width,
      height,
    };
  } finally {
    await task.destroy();
  }
}

/** The text layer as a file for the multipart request. */
export function layerFile(layer: TextLayer, imageName: string): File {
  return new File([JSON.stringify(layer)], `${imageName}.layer.json`, { type: 'application/json' });
}

const CHUNK = 1024 * 1024;

/**
 * A small picture of the first page for the file card. The PDF is read by ranges (file.slice), not whole:
 * a 200 MB print file gives its first page after a few megabytes are read.
 */
export async function pdfThumbnail(file: File, side = 320): Promise<string> {
  const pdfjs = await pdfjsLib();
  const head = new Uint8Array(await file.slice(0, Math.min(file.size, CHUNK)).arrayBuffer());
  const range = new pdfjs.PDFDataRangeTransport(file.size, head);
  range.requestDataRange = (begin: number, end: number) => {
    void file
      .slice(begin, end)
      .arrayBuffer()
      .then((buf) => range.onDataRange(begin, new Uint8Array(buf)));
  };
  const task = pdfjs.getDocument({ range, rangeChunkSize: CHUNK, disableAutoFetch: true, disableStream: true });
  try {
    const pdf = await task.promise;
    const page = await pdf.getPage(1);
    const base = page.getViewport({ scale: 1 });
    const viewport = page.getViewport({ scale: side / Math.max(base.width, base.height) });
    const canvas = document.createElement('canvas');
    canvas.width = Math.ceil(viewport.width);
    canvas.height = Math.ceil(viewport.height);
    const ctx = canvas.getContext('2d');
    if (!ctx) throw new Error('canvas');
    await page.render({ canvas, canvasContext: ctx, viewport, background: '#ffffff' }).promise;
    const blob = await new Promise<Blob>((resolve, reject) =>
      canvas.toBlob((b) => (b ? resolve(b) : reject(new Error('png'))), 'image/jpeg', 0.85),
    );
    return URL.createObjectURL(blob);
  } finally {
    await task.destroy();
  }
}

/**
 * Writes the resolution into the JFIF header of a canvas JPEG (the browser leaves «no units»). Without it the
 * server took 300 dpi and saw a 130×335 mm label as 211×544 mm, so a layout-to-layout check found
 * hundreds of false changes.
 */
export async function withDpi(jpeg: Blob, dpi: number): Promise<Blob> {
  const head = new Uint8Array(await jpeg.slice(0, 20).arrayBuffer());
  const jfif = head[2] === 0xff && head[3] === 0xe0 && String.fromCharCode(...head.slice(6, 11)) === 'JFIF\0';
  if (!jfif) return jpeg;
  const value = Math.max(1, Math.min(65535, Math.round(dpi)));
  const patch = new Uint8Array([1, value >> 8, value & 0xff, value >> 8, value & 0xff]); // units = dpi, X, Y
  return new Blob([jpeg.slice(0, 13), patch, jpeg.slice(18)], { type: 'image/jpeg' });
}
