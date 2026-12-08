import { fireEvent, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import * as client from '../api/client';
import * as labelsApi from '../api/labels';
import { labels } from '../api/labels';
import { renderPage } from '../test/render';
import Labels from './Labels';

vi.mock('../lib/pdfRaster', async (original) => ({
  ...(await original<typeof import('../lib/pdfRaster')>()),
  pdfThumbnail: vi.fn(async () => 'blob:thumb'),
  rasterizePdf: vi.fn(async (file: File) => ({
    image: new File(['jpeg'], file.name.replace(/\.pdf$/, '.jpg'), { type: 'image/jpeg' }),
    layer: null,
    pages: 1,
    width: 10,
    height: 10,
  })),
}));

afterEach(() => vi.restoreAllMocks());

describe('Labels', () => {
  it('checks a barcode file in its own tab', async () => {
    const up = vi.spyOn(client, 'upload').mockResolvedValue([
      {
        row: 2,
        ean: '4006381333931',
        name: 'Печиво',
        recipe: 5,
        recipe_name: 'Печиво пісочне',
        status: 'error',
        findings: ['маса 250 г, а в рецептурі 200 г'],
      },
    ] as never);
    renderPage(<Labels />);
    fireEvent.click(screen.getByRole('tab', { name: 'Штрихкоди' }));

    const file = new File(['x'], 'codes.xlsx');
    fireEvent.change(screen.getByLabelText('Файл зі штрихкодами'), { target: { files: [file] } });
    fireEvent.click(screen.getByRole('button', { name: 'Перевірити' }));
    expect(await screen.findByText('маса 250 г, а в рецептурі 200 г')).toBeInTheDocument();
    expect(up).toHaveBeenCalledWith('/recipes/label-check/', expect.any(FormData));
  });

  it('checks barcodes by the data of 1C without a file', async () => {
    const get = vi.spyOn(client, 'api').mockResolvedValue([
      {
        row: 1,
        ean: '',
        name: 'Торт кафе',
        recipe: 3,
        recipe_name: 'Торт кафе',
        status: 'warn',
        findings: ['у 1С не заповнено ЕАН'],
      },
      {
        row: 2,
        ean: '4820000365482',
        name: 'Торт Шоколадний',
        recipe: 4,
        recipe_name: 'Торт Шоколадний',
        status: 'ok',
        findings: [],
      },
    ] as never);
    renderPage(<Labels />);
    fireEvent.click(screen.getByRole('tab', { name: 'Штрихкоди' }));
    fireEvent.click(screen.getByRole('button', { name: 'Перевірити за даними 1С' }));
    expect(await screen.findByText('у 1С не заповнено ЕАН')).toBeInTheDocument();
    expect(get).toHaveBeenCalledWith('/recipes/label-check-1c/');
    expect(screen.queryByText('Торт Шоколадний')).not.toBeInTheDocument(); // only rows with remarks
    fireEvent.click(screen.getByLabelText('Лише з зауваженнями'));
    await waitFor(() => expect(screen.getByText('Торт Шоколадний')).toBeInTheDocument());
  });
});

const meta = {
  version: '2.0.0',
  engine_ok: true,
  problems: [],
  translation: false,
  translation_languages: [],
  translation_engine: '',
  max_upload_mb: 40,
  raster_megapixels: 16,
  can_audit: true,
};

const auditJob = {
  id: 7,
  kind: 'audit',
  status: 'done',
  title: 'торт.png ↔ Печиво пісочне',
  progress: 1,
  stage: 'Готово',
  verdict: 'fail',
  error: '',
  recipe_id: 5,
  parent_id: null,
  created_by_id: 1,
  created_by_name: 'Технолог',
  created_at: '2026-12-07T10:00:00Z',
  started_at: null,
  finished_at: null,
  options: {},
  children: [],
  files: [{ id: 3, role: 'error_sheet', name: 'лист.docx', content_type: 'application/octet-stream', size: 2048 }],
  result: {
    product: 'Печиво',
    verdict: 'fail',
    verdict_title: 'БРАК',
    verdict_sentence: 'Є що виправити: 1.',
    stats: {
      ref_tokens: 10,
      matched_tokens: 9,
      match_ratio: 0.9,
      critical: 1,
      warning: 0,
      info: 0,
      bold_ok: 2,
      bold_bad: 0,
      review: 0,
      number_bad: 1,
      unread: 0,
      mean_conf: 90,
      bold_reliable: true,
    },
    issues: [
      {
        index: 0,
        kind: 'number',
        kind_title: 'Число',
        severity: 'critical',
        severity_title: 'Виправити',
        expected: '500 г',
        actual: '600 г',
        message: '',
        bbox: null,
        paragraph: 1,
        token_keys: [[1, 0]],
        dismissed: false,
        dismiss_reason: '',
        dismissed_by: '',
        decidable: true,
        decided: false,
        expected_diff: [
          ['5', true],
          ['00 г', false],
        ],
        actual_diff: [
          ['6', true],
          ['00 г', false],
        ],
      },
    ],
    notes: [],
    image_size: [1000, 800],
    preview_scale: 1,
    reference_kind: 'html',
    reference_warnings: [],
    reference: [
      { index: 1, source: 'body', tokens: [{ index: 0, text: '500', bold: false, glued: false, doubtful: false }] },
    ],
    elapsed_s: 12,
    checked_by: 'Технолог',
  },
};

describe('Labels: layout check', () => {
  it('sends a layout against a recipe label and shows the differences with decisions', async () => {
    vi.spyOn(client, 'api').mockImplementation(
      async () => ({ count: 1, results: [{ id: 5, name: 'Печиво пісочне' }] }) as never,
    );
    const calls: Array<[string, RequestInit | undefined]> = [];
    vi.spyOn(labels, 'json').mockImplementation(async (path: string, init?: RequestInit) => {
      calls.push([path, init]);
      if (path === '/meta') return meta as never;
      return auditJob as never;
    });
    renderPage(<Labels />);
    fireEvent.click(screen.getByRole('tab', { name: 'Перевірка макета' }));
    const layout = new File(['png'], 'торт.png', { type: 'image/png' });
    fireEvent.click(await screen.findByRole('radio', { name: 'Етикетка рецептури CakeERP' }));
    fireEvent.change(await screen.findByLabelText('Макет: PDF, AI, EPS, SVG, JPG, PNG, TIFF…'), {
      target: { files: [layout] },
    });
    fireEvent.click(await screen.findByRole('button', { name: 'Печиво пісочне' }));
    fireEvent.click(screen.getByRole('button', { name: 'Перевірити' }));

    expect(await screen.findByText('Є що виправити: 1.')).toBeInTheDocument();
    const sent = calls.find(([p]) => p === '/audits');
    const form = sent?.[1]?.body as FormData;
    expect(form.get('recipe_id')).toBe('5');
    expect((form.get('layout') as File).name).toBe('торт.png');
    expect(form.get('text_layer')).toBeNull();

    // the form gives way to the result; the first finding is open with the decisions
    expect(screen.queryByRole('button', { name: 'Перевірити' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'На макеті немає' }));
    await waitFor(() => expect(calls.some(([p]) => p === '/jobs/7/issues/0/decision')).toBe(true));
    const decision = calls.find(([p]) => p === '/jobs/7/issues/0/decision');
    expect(JSON.parse(String(decision?.[1]?.body))).toEqual({ action: 'absent' });
  });

  it('closes a row as «not an error» only with a reason and marks errors for Word', async () => {
    const calls: Array<[string, RequestInit | undefined]> = [];
    vi.spyOn(labels, 'json').mockImplementation(async (path: string, init?: RequestInit) => {
      calls.push([path, init]);
      if (path === '/meta') return meta as never;
      return auditJob as never;
    });
    const download = vi.spyOn(labels, 'download').mockResolvedValue();
    renderPage(<Labels />, { route: '/labels?job=7' });
    fireEvent.click(await screen.findByRole('button', { name: 'Не помилка…' }));
    const save = screen.getByRole('button', { name: 'Сховати рядок' });
    expect(save).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'Штамп типографії' }));
    fireEvent.click(save);
    await waitFor(() => expect(calls.some(([p]) => p === '/jobs/7/issues/0/decision')).toBe(true));
    const decision = calls.find(([p]) => p === '/jobs/7/issues/0/decision');
    expect(JSON.parse(String(decision?.[1]?.body))).toEqual({ action: 'not_error', reason: 'Штамп типографії' });

    fireEvent.click(screen.getByRole('checkbox', { name: 'Позначити як помилку' }));
    await waitFor(() => expect(calls.some(([p]) => p === '/jobs/7/marks')).toBe(true));
    const marks = calls.find(([p]) => p === '/jobs/7/marks');
    expect(marks?.[1]?.method).toBe('PUT');
    expect(JSON.parse(String(marks?.[1]?.body))).toEqual({ indices: [0] });

    fireEvent.click(screen.getByRole('button', { name: /Зберегти всі помилки/ }));
    expect(download).toHaveBeenCalledWith('/jobs/7/error-sheet', 'Печиво.docx');
  });

  it('decides with the keys of the desktop and ignores them while typing', async () => {
    const calls: Array<[string, RequestInit | undefined]> = [];
    vi.spyOn(labels, 'json').mockImplementation(async (path: string, init?: RequestInit) => {
      calls.push([path, init]);
      if (path === '/meta') return meta as never;
      return auditJob as never;
    });
    renderPage(<Labels />, { route: '/labels?job=7' });
    await screen.findByRole('button', { name: 'Не помилка…' });

    // E — «На макеті є» (by the key's place: the same in the Ukrainian layout, where it types «у»)
    fireEvent.keyDown(window, { key: 'у', code: 'KeyE' });
    await waitFor(() => expect(calls.some(([p]) => p === '/jobs/7/issues/0/decision')).toBe(true));
    const decision = calls.find(([p]) => p === '/jobs/7/issues/0/decision');
    expect(JSON.parse(String(decision?.[1]?.body))).toEqual({ action: 'present' });

    // Space — the green mark «це помилка»
    fireEvent.keyDown(window, { key: ' ', code: 'Space' });
    await waitFor(() => expect(calls.some(([p]) => p === '/jobs/7/marks')).toBe(true));

    // N — the reason form; letters typed in it are text, not decisions
    fireEvent.keyDown(window, { key: 'т', code: 'KeyN' });
    const reason = await screen.findByRole('textbox');
    const before = calls.length;
    fireEvent.keyDown(reason, { key: 'в', code: 'KeyD' });
    expect(calls.length).toBe(before);
    fireEvent.keyDown(window, { key: 'Escape', code: 'Escape' });
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument();
  });

  it('repeats the check rotated, for a drawn region or for the whole layout', async () => {
    const job = {
      ...auditJob,
      options: { region: [0.1, 0.1, 0.5, 0.5] },
      files: [{ id: 4, role: 'preview', name: 'preview.jpg', content_type: 'image/jpeg', size: 10 }],
      result: { ...auditJob.result, quarter_turns: 1 },
    };
    const calls: Array<[string, RequestInit | undefined]> = [];
    vi.spyOn(labels, 'json').mockImplementation(async (path: string, init?: RequestInit) => {
      calls.push([path, init]);
      if (path === '/meta') return meta as never;
      return job as never;
    });
    vi.spyOn(labels, 'objectUrl').mockResolvedValue('blob:preview');
    // the layout on the screen is 1000×800 px: one screen pixel = one layout pixel
    vi.spyOn(Element.prototype, 'getBoundingClientRect').mockReturnValue({
      left: 0,
      top: 0,
      width: 1000,
      height: 800,
    } as DOMRect);
    const reruns = () => calls.filter(([p]) => p === '/jobs/7/rerun').map(([, i]) => JSON.parse(String(i?.body)));
    renderPage(<Labels />, { route: '/labels?job=7' });

    fireEvent.click(await screen.findByTitle('Повернути макет за годинниковою стрілкою й перевірити ще раз'));
    await waitFor(() => expect(reruns()).toEqual([{ quarter_turns: 2 }]));

    fireEvent.click(await screen.findByRole('button', { name: 'Увесь макет' }));
    await waitFor(() => expect(reruns()).toHaveLength(2));
    expect(reruns()[1]).toEqual({ region: null });

    fireEvent.click(await screen.findByRole('button', { name: 'Область' }));
    const canvas = screen.getByRole('img', { name: 'Макет із позначеними розбіжностями' });
    fireEvent.pointerDown(canvas, { clientX: 100, clientY: 160, pointerId: 1 });
    fireEvent.pointerMove(canvas, { clientX: 400, clientY: 480, pointerId: 1 });
    fireEvent.pointerUp(canvas, { clientX: 400, clientY: 480, pointerId: 1 });
    fireEvent.click(await screen.findByRole('button', { name: 'Перевірити лише область' }));
    await waitFor(() => expect(reruns()).toHaveLength(3));
    expect(reruns()[2]).toEqual({ region: [0.1, 0.2, 0.3, 0.4] });
  });

  it('explains how to turn translation on', async () => {
    vi.spyOn(client, 'api').mockResolvedValue({ count: 0, results: [] } as never);
    vi.spyOn(labels, 'json').mockResolvedValue(meta as never);
    renderPage(<Labels />);
    fireEvent.click(screen.getByRole('tab', { name: 'Переклад' }));
    expect(await screen.findByText(/ключ DeepL API/)).toBeInTheDocument();
  });
});

describe('Labels: one drop zone for a layout and its reference', () => {
  it('tells the layout from the Word reference itself and lets swap them', async () => {
    vi.spyOn(labels, 'json').mockImplementation(async () => meta as never);
    const submit = vi
      .spyOn(labelsApi, 'submitJob')
      .mockResolvedValue({ ...auditJob, result: null, status: 'queued' } as never);
    renderPage(<Labels />);
    fireEvent.click(screen.getByRole('tab', { name: 'Перевірка макета' }));
    // the reference first, the layout second, plus a file of another type from the same folder
    const reference = new File(['d'], 'Наполеон.docx');
    const layout = new File(['p'], 'Наполеон.pdf', { type: 'application/pdf' });
    const extra = new File(['x'], 'Thumbs.db');
    fireEvent.change(await screen.findByLabelText('Вибрати макет і еталон'), {
      target: { files: [reference, layout, extra] },
    });
    expect((await screen.findByText('Макет', { selector: 'b' })).closest('figure')).toHaveTextContent('Наполеон.pdf');
    expect(screen.getByText('Еталон', { selector: 'b' }).closest('figure')).toHaveTextContent('Наполеон.docx');
    expect(screen.getByText('визначено за типом файлу')).toBeInTheDocument();
    expect(screen.getByText('Пропущено файлів, що не підходять за типом: 1.')).toBeInTheDocument();

    const swap = screen.getByRole('button', { name: 'Поміняти місцями: Макет і Еталон' });
    fireEvent.click(swap);
    expect(screen.getByText('Макет', { selector: 'b' }).closest('figure')).toHaveTextContent('Наполеон.docx');
    fireEvent.click(swap);

    fireEvent.click(screen.getByRole('button', { name: 'Перевірити' }));
    await waitFor(() => expect(submit).toHaveBeenCalled());
    const [path, form] = submit.mock.calls[0] as [string, FormData];
    expect(path).toBe('/audits');
    expect((form.get('layout') as File).name).toBe('Наполеон.pdf');
    expect((form.get('reference') as File).name).toBe('Наполеон.docx');
  });

  it('puts the older reference first and the new one second', async () => {
    vi.spyOn(labels, 'json').mockImplementation(async () => meta as never);
    const submit = vi
      .spyOn(labelsApi, 'submitJob')
      .mockResolvedValue({ ...auditJob, result: null, status: 'queued' } as never);
    renderPage(<Labels />);
    fireEvent.click(screen.getByRole('tab', { name: 'Перевірка еталона' }));
    const newer = new File(['b'], 'склад.docx', { lastModified: 2000 });
    const older = new File(['a'], 'склад 2.docx', { lastModified: 1000 });
    fireEvent.change(await screen.findByLabelText('Вибрати еталони'), { target: { files: [newer, older] } });
    expect(await screen.findByText('старіший — чинний')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Перевірити еталон' }));
    await waitFor(() => expect(submit).toHaveBeenCalled());
    const form = submit.mock.calls[0][1] as FormData;
    expect((form.get('reference') as File).name).toBe('склад 2.docx');
    expect((form.get('new_reference') as File).name).toBe('склад.docx');
  });
});

describe('Labels: layout to layout', () => {
  it('tells the original from the new one itself, lets swap and sends the pair', async () => {
    const calls: Array<[string, RequestInit | undefined]> = [];
    vi.spyOn(labels, 'json').mockImplementation(async (path: string) => {
      if (path === '/meta') return meta as never;
      return auditJob as never;
    });
    const submit = vi.spyOn(labelsApi, 'submitJob').mockImplementation(async (path: string, form: FormData) => {
      calls.push([path, { body: form }]);
      return { ...auditJob, kind: 'layout', result: null, status: 'queued' } as never;
    });
    renderPage(<Labels />);
    fireEvent.click(screen.getByRole('tab', { name: 'Макет у макет' }));
    // chosen in the wrong order: the new layout first
    const newer = new File(['b'], '91720160_ACME Praga_neue_Abbildung_vector.pdf', { type: 'application/pdf' });
    const older = new File(['a'], '91720160_ACME Praga_vector_view.pdf', { type: 'application/pdf' });
    fireEvent.change(await screen.findByLabelText('Вибрати макети'), { target: { files: [newer, older] } });

    const original = await screen.findByText('Оригінал (затверджений)');
    expect(original.closest('figure')).toHaveTextContent('vector_view.pdf');
    expect(screen.getByText('визначено за назвою файлу')).toBeInTheDocument();

    fireEvent.click(screen.getAllByRole('button', { name: 'Поміняти місцями оригінал і новий' })[0]);
    expect(screen.getByText('Оригінал (затверджений)').closest('figure')).toHaveTextContent('neue_Abbildung');
    expect(screen.getByText('поміняно вручну')).toBeInTheDocument();
    fireEvent.click(screen.getAllByRole('button', { name: 'Поміняти місцями оригінал і новий' })[0]);

    fireEvent.click(screen.getByRole('button', { name: 'Порівняти' }));
    await waitFor(() => expect(submit).toHaveBeenCalled());
    const [path, init] = calls[0];
    const form = init?.body as FormData;
    expect(path).toBe('/layouts');
    expect((form.get('before') as File).name).toContain('vector_view');
    expect((form.get('after') as File).name).toContain('neue_Abbildung');
  });

  it('turns both files of a pair into pictures when one is too big to send', async () => {
    vi.spyOn(labels, 'json').mockImplementation(async () => meta as never);
    const submit = vi
      .spyOn(labelsApi, 'submitJob')
      .mockResolvedValue({ ...auditJob, kind: 'layout', result: null, status: 'queued' } as never);
    renderPage(<Labels />);
    fireEvent.click(screen.getByRole('tab', { name: 'Макет у макет' }));
    const big = new File(['b'], 'Kirschgold_neue_Abbildung_vector.pdf', { type: 'application/pdf' });
    Object.defineProperty(big, 'size', { value: 127 * 1024 * 1024 }); // over the 40 MB of the site
    const small = new File(['a'], 'Kirschgold_vector_view.pdf', { type: 'application/pdf' });
    fireEvent.change(await screen.findByLabelText('Вибрати макети'), { target: { files: [big, small] } });
    expect(await screen.findByText(/Тоді й другий файл пари/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Порівняти' }));
    await waitFor(() => expect(submit).toHaveBeenCalled());
    const [, form] = submit.mock.calls[0] as [string, FormData];
    expect((form.get('before') as File).name).toBe('Kirschgold_vector_view.jpg');
    expect((form.get('after') as File).name).toBe('Kirschgold_neue_Abbildung_vector.jpg');
  });

  it('sends many files as the pairs shown on the screen', async () => {
    vi.spyOn(labels, 'json').mockImplementation(async () => meta as never);
    const submit = vi
      .spyOn(labelsApi, 'submitJob')
      .mockResolvedValue({ ...auditJob, kind: 'layout', result: null, status: 'queued' } as never);
    renderPage(<Labels />);
    fireEvent.click(screen.getByRole('tab', { name: 'Макет у макет' }));
    const files = ['104912_новий.pdf', '104912_оригінал.pdf', '205078_old.pdf', '205078_v2.pdf', 'readme.txt'].map(
      (name) => new File([name], name),
    );
    fireEvent.change(await screen.findByLabelText('Вибрати макети'), { target: { files } });
    expect(await screen.findByText('Пропущено файлів, що не є макетами: 1.')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Поміняти місцями: 205078_old.pdf' }));
    fireEvent.click(screen.getByRole('button', { name: 'Порівняти пари: 2' }));
    await waitFor(() => expect(submit).toHaveBeenCalled());
    const [path, form] = submit.mock.calls[0] as [string, FormData];
    expect(path).toBe('/layouts/batch');
    const names = form.getAll('files').map((f) => (f as File).name);
    expect(names).toEqual(['104912_оригінал.pdf', '104912_новий.pdf', '205078_v2.pdf', '205078_old.pdf']);
    expect(JSON.parse(String(form.get('pairs')))).toEqual([
      [0, 1],
      [2, 3],
    ]);
  });
});
