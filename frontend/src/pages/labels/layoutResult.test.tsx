import { fireEvent, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { labels } from '../../api/labels';
import { withDpi } from '../../lib/pdfRaster';
import { renderPage } from '../../test/render';
import { LayoutView } from './ResultViews';

afterEach(() => vi.restoreAllMocks());

describe('layout to layout: result', () => {
  it('shows the similarity and what changed in words on top', () => {
    vi.spyOn(labels, 'objectUrl').mockResolvedValue('blob:x');
    const pair = {
      original: 'a.pdf',
      layout: 'b.pdf',
      verdict: 'РОЗБІЖНОСТІ',
      text_ok: false,
      barcodes_ok: true,
      images_changed: false,
      size_match: true,
      original_size_mm: [130, 335],
      layout_size_mm: [130, 335],
      summary: [{ state: 'bad', title: 'Текст: змінено 2 місця', detail: 'Місця…' }],
      regions: [],
      barcodes_before: [],
      barcodes_after: [],
      notes: [],
      preview_scale: 1,
      similarity: { text: 97.4, images: 100 },
      level: 'review',
      level_title: 'Є зміни — перевірте',
      level_reason: 'Штрихкод той самий. Змінилося: текст. Це не брак: перегляньте позначені місця й вирішіть.',
      headline: { main: ['текст (2 місця)'], minor: ['лінії (1 місце)'] },
    };
    const job = { id: 9, kind: 'layout', files: [], result: { pairs: [pair], notes: [] } };
    renderPage(<LayoutView job={job as never} />);
    // two numbers only: text and images; colour is a note in words
    expect(screen.getByText('97,4 %')).toBeInTheDocument();
    expect(screen.getByText('100 %')).toBeInTheDocument();
    expect(screen.queryByText(/Колір/)).not.toBeInTheDocument();
    // no «Брак»: what changed and what to do
    expect(screen.getByText('Є зміни — перевірте')).toBeInTheDocument();
    expect(screen.getByText(/Це не брак/)).toBeInTheDocument();
    expect(screen.queryByText('Брак')).not.toBeInTheDocument();
    expect(screen.getByText('текст (2 місця)', { exact: false })).toHaveTextContent('Головне: текст (2 місця)');
    expect(screen.getByText('лінії (1 місце)', { exact: false })).toHaveTextContent('Дрібніше: лінії (1 місце)');
  });
});

describe('browser raster', () => {
  it('writes the real resolution into the JPEG header', async () => {
    // a JFIF header as canvas.toBlob gives it: units 0, density 1×1
    const head = [
      0xff, 0xd8, 0xff, 0xe0, 0x00, 0x10, 0x4a, 0x46, 0x49, 0x46, 0x00, 0x01, 0x01, 0x00, 0x00, 0x01, 0x00, 0x01,
    ];
    const jpeg = new Blob([new Uint8Array([...head, 0xff, 0xd9])], { type: 'image/jpeg' });
    const out = new Uint8Array(await (await withDpi(jpeg, 487.4)).arrayBuffer());
    expect(out.length).toBe(head.length + 2);
    expect([...out.slice(13, 18)]).toEqual([1, 487 >> 8, 487 & 0xff, 487 >> 8, 487 & 0xff]);
    const png = new Blob([new Uint8Array([0x89, 0x50, 0x4e, 0x47])]);
    expect(await withDpi(png, 300)).toBe(png);
  });
});

describe('layout verdict badge', () => {
  it('speaks of the match, not of rejects', async () => {
    const { VerdictBadge } = await import('./shared');
    renderPage(
      <>
        <VerdictBadge verdict="review" kind="layout" similarity={{ text: 96.2, images: 88 }} />
        <VerdictBadge verdict="fail" kind="layout" />
        <VerdictBadge verdict="fail" />
      </>,
    );
    expect(screen.getByText('Текст 96,2 % · Зображення 88 %')).toBeInTheDocument();
    expect(screen.getByText('Суттєва розбіжність')).toBeInTheDocument();
    expect(screen.getByText('Брак')).toBeInTheDocument(); // the label check keeps its verdict
  });
});

describe('layout to layout: places to decide', () => {
  it('lists the text first with before / after and sends the decision', async () => {
    vi.spyOn(labels, 'objectUrl').mockResolvedValue('blob:x');
    const sent = vi.spyOn(labels, 'json').mockResolvedValue({} as never);
    const { LayoutPlaces } = await import('./LayoutPlaces');
    const pair = {
      original: 'a.jpg',
      layout: 'b.jpg',
      preview_scale: 0.5,
      page_px: [1000, 2000],
      regions: [
        { kind: 'color', box: [10, 10, 20, 20], box_mm: [1, 1, 2, 2] },
        { kind: 'text', box: [100, 500, 80, 20], box_mm: [8, 42, 7, 2] },
        { kind: 'image', box: [100, 100, 300, 300], box_mm: [8, 8, 25, 25] },
      ],
      decisions: { '2': { decision: 'ok', reason: 'нове фото', by: 'Іра', at: '' } },
    };
    const job = { id: 7, kind: 'layout', files: [], result: { pairs: [pair], notes: [] } };
    renderPage(<LayoutPlaces job={job as never} pair={pair as never} index={0} canDecide />);
    const rows = screen.getAllByRole('option');
    expect(rows).toHaveLength(2); // colour is folded among the minor
    expect(rows[0]).toHaveTextContent('Текст');
    expect(rows[1]).toHaveTextContent('Зображення');
    expect(rows[1]).toHaveTextContent('нове фото');
    expect(screen.getByText('Вирішено 1 з 2 головних')).toBeInTheDocument();
    expect(screen.getAllByText('Було')).toHaveLength(2);
    fireEvent.click(screen.getByRole('button', { name: 'Помилка' }));
    await waitFor(() =>
      expect(sent).toHaveBeenCalledWith('/jobs/7/layout/0/regions/1', expect.objectContaining({ method: 'PUT' })),
    );
    fireEvent.click(screen.getByRole('button', { name: /Показати дрібніші/ }));
    await waitFor(() => expect(screen.getAllByRole('option')).toHaveLength(3));
  });
});
