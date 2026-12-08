import { useMutation, useQueryClient } from '@tanstack/react-query';
import { type FormEvent, type ReactNode, useCallback, useState } from 'react';
import { ApiError } from '../../api/client';
import { type Meta, submitJob } from '../../api/labels';
import { RecipePicker } from '../../components/RecipePicker';
import { useToast } from '../../components/toast';
import { t } from '../../lib/i18n';
import { RasterNote } from './shared';
import { type PreparedLayout, appendLayout, needsRaster, prepareLayout } from './helpers';
import { FileInput } from '../../components/FileInput';
import { FilePair } from '../../components/FilePair';
import { assignLayoutReference, assignOldNew } from './fileRoles';
import { LayoutPicker, type PickedPairs } from './LayoutPicker';
import type { LayoutFile } from './layoutPairs';

const LAYOUT_ACCEPT = '.pdf,.ai,.eps,.svg,.jpg,.jpeg,.png,.tif,.tiff,.bmp,.webp';
const REFERENCE_ACCEPT = '.docx,.rtf,.odt,.html,.htm,.txt,' + LAYOUT_ACCEPT;

interface FormProps {
  meta: Meta | undefined;
  onStarted: (id: number) => void;
}

/** Submits a form: big PDFs are rasterized first (with progress), then the job is queued and opened. */
function useStart(onStarted: (id: number) => void) {
  const toast = useToast();
  const qc = useQueryClient();
  const [preparing, setPreparing] = useState<string | null>(null);
  const start = useMutation({
    mutationFn: async (build: (progress: (name: string, share: number) => void) => Promise<[string, FormData]>) => {
      try {
        const [path, form] = await build((name, share) =>
          setPreparing(t('Готую «{{name}}» у браузері: {{pct}}%', { name, pct: Math.round(share * 100) })),
        );
        setPreparing(t('Надсилаю на сервер…'));
        return await submitJob(path, form);
      } finally {
        setPreparing(null);
      }
    },
    onSuccess: (job) => {
      qc.invalidateQueries({ queryKey: ['labels', 'jobs'] });
      onStarted(job.id);
    },
    onError: (e: unknown) =>
      toast(e instanceof ApiError ? e.message : t('Не вдалося підготувати файл: {{e}}', { e: String(e) }), 'error'),
  });
  return { start, preparing };
}

function Submit({
  busy,
  preparing,
  disabled,
  children,
}: {
  busy: boolean;
  preparing: string | null;
  disabled: boolean;
  children: ReactNode;
}) {
  return (
    <div className="labels-submit">
      <button type="submit" disabled={disabled || busy}>
        {children}
      </button>
      {preparing && <span className="muted small">{preparing}</span>}
    </div>
  );
}

function RasterHint() {
  return (
    <span className="muted small">{t('Великий PDF: браузер перетворить його на зображення перед надсиланням.')}</span>
  );
}

function FileField({
  label,
  accept,
  file,
  onChange,
  meta,
}: {
  label: string;
  accept: string;
  file: File | null;
  onChange: (f: File | null) => void;
  meta?: Meta;
}) {
  return (
    <div className="field">
      <span>{label}</span>
      <FileInput label={label} accept={accept} onFiles={(f) => onChange(f[0] ?? null)} />
      {file && meta && needsRaster(file, meta) && <RasterHint />}
    </div>
  );
}

/** Where the reference comes from: a file or the label CakeERP builds for a recipe. */
function SourceSwitch({
  mode,
  setMode,
  label,
}: {
  mode: 'file' | 'recipe';
  setMode: (m: 'file' | 'recipe') => void;
  label: string;
}) {
  return (
    <div className="field">
      <span>{label}</span>
      <div className="segmented" role="radiogroup" aria-label={label}>
        <button
          type="button"
          role="radio"
          aria-checked={mode === 'file'}
          className={mode === 'file' ? 'active' : ''}
          onClick={() => setMode('file')}
        >
          {t('Файл')}
        </button>
        <button
          type="button"
          role="radio"
          aria-checked={mode === 'recipe'}
          className={mode === 'recipe' ? 'active' : ''}
          onClick={() => setMode('recipe')}
        >
          {t('Етикетка рецептури CakeERP')}
        </button>
      </div>
    </div>
  );
}

function RecipeChoice({
  recipe,
  setRecipe,
}: {
  recipe: { id: number; name: string } | null;
  setRecipe: (r: { id: number; name: string }) => void;
}) {
  return (
    <fieldset className="labels-source">
      <legend>{t('Рецептура')}</legend>
      {recipe && (
        <p className="small">
          {t('Обрано')}: <b>{recipe.name}</b>
        </p>
      )}
      <RecipePicker
        selected={recipe?.id ?? null}
        onSelect={(id, name) => setRecipe({ id, name })}
        kind="PRODUCT"
        placeholder={t('Пошук виробу')}
      />
    </fieldset>
  );
}

export function AuditForm({ meta, onStarted }: FormProps) {
  const [layout, setLayout] = useState<File | null>(null);
  const [mode, setMode] = useState<'file' | 'recipe'>('file');
  const [reference, setReference] = useState<File | null>(null);
  const [recipe, setRecipe] = useState<{ id: number; name: string } | null>(null);
  const [checkBold, setCheckBold] = useState(true);
  const [turns, setTurns] = useState('');
  const { start, preparing } = useStart(onStarted);
  const ready = !!layout && (mode === 'file' ? !!reference : !!recipe);
  const onPair = useCallback((l: File | null, r: File | null) => {
    setLayout(l);
    setReference(r);
  }, []);
  const switchMode = (m: 'file' | 'recipe') => {
    setMode(m);
    setLayout(null);
    setReference(null);
  };
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (!layout) return;
    start.mutate(async (progress) => {
      const form = new FormData();
      const prepared = await prepareLayout(layout, meta, (share) => progress(layout.name, share));
      appendLayout(form, 'layout', prepared);
      if (mode === 'file' && reference) form.append('reference', reference);
      if (mode === 'recipe' && recipe) form.append('recipe_id', String(recipe.id));
      form.append('check_bold', String(checkBold));
      if (turns) form.append('quarter_turns', turns);
      return ['/audits', form];
    });
  };
  return (
    <form className="card form" onSubmit={submit}>
      <h2>{t('Звірка макета з еталоном')}</h2>
      <p className="muted small">
        {t(
          'Програма читає текст макета (OCR), звіряє його слово в слово з еталоном, перевіряє жирні алергени, числа й штрихкод і готує протокол та лист помилок.',
        )}
      </p>
      <SourceSwitch mode={mode} setMode={switchMode} label={t('Еталон')} />
      {mode === 'file' ? (
        <FilePair
          label={t('Вибрати макет і еталон')}
          accept={REFERENCE_ACCEPT}
          roles={[{ label: t('Макет') }, { label: t('Еталон') }]}
          assign={assignLayoutReference}
          onChange={onPair}
          title={t('Перетягніть сюди макет і еталон або папку з ними')}
          hint={t(
            'Програма сама визначить, де макет, а де еталон: Word — еталон, PDF, AI чи зображення — макет, а якщо типи однакові — за назвою. Перевірте й за потреби поміняйте ⇄.',
          )}
          cardNote={(f) => (needsRaster(f, meta) ? <RasterHint /> : null)}
        />
      ) : (
        <>
          <FileField
            label={t('Макет: PDF, AI, EPS, SVG, JPG, PNG, TIFF…')}
            accept={LAYOUT_ACCEPT}
            file={layout}
            onChange={setLayout}
            meta={meta}
          />
          <RecipeChoice recipe={recipe} setRecipe={setRecipe} />
        </>
      )}
      <RasterNote meta={meta} />
      <div className="checks">
        <label className="inline">
          <input type="checkbox" checked={checkBold} onChange={(e) => setCheckBold(e.target.checked)} />{' '}
          {t('Перевіряти жирний шрифт')}
        </label>
        <label className="inline">
          {t('Поворот макета')}{' '}
          <select value={turns} onChange={(e) => setTurns(e.target.value)} aria-label={t('Поворот макета')}>
            <option value="">{t('визначити самому')}</option>
            <option value="0">0°</option>
            <option value="1">90°</option>
            <option value="2">180°</option>
            <option value="3">270°</option>
          </select>
        </label>
      </div>
      <Submit busy={start.isPending} preparing={preparing} disabled={!ready}>
        {t('Перевірити')}
      </Submit>
    </form>
  );
}

/** Many layouts and references at once; pairs by file names (or pairs.json). */
export function BatchForm({ meta, onStarted }: FormProps) {
  const [files, setFiles] = useState<File[]>([]);
  const { start, preparing } = useStart(onStarted);
  const submit = (e: FormEvent) => {
    e.preventDefault();
    start.mutate(async (progress) => {
      const form = new FormData();
      for (const file of files) {
        const prepared: PreparedLayout = await prepareLayout(file, meta, (share) => progress(file.name, share));
        appendLayout(form, 'files', prepared, 'layers');
      }
      return ['/batches', form];
    });
  };
  return (
    <form className="card form" onSubmit={submit}>
      <h2>{t('Пакет: багато макетів одразу')}</h2>
      <p className="muted small">
        {t(
          'Додайте макети й еталони разом. Пару програма знаходить за схожими назвами файлів (або за pairs.json); кожна пара — окрема звірка, найгірші результати вгорі.',
        )}
      </p>
      <div className="field">
        <span>{t('Файли пакета')}</span>
        <FileInput label={t('Файли пакета')} multiple accept={REFERENCE_ACCEPT + ',.json'} onFiles={setFiles} />
      </div>
      {files.length > 0 && <p className="small">{t('Файлів: {{n}}', { n: files.length })}</p>}
      <RasterNote meta={meta} />
      <Submit busy={start.isPending} preparing={preparing} disabled={files.length < 2}>
        {t('Перевірити пакет')}
      </Submit>
    </form>
  );
}

/** Approved layout against the new one: text, barcodes, pictures, colour. */
export function LayoutForm({ meta, onStarted }: FormProps) {
  const [picked, setPicked] = useState<PickedPairs>({ pairs: [], notes: [] });
  const { start, preparing } = useStart(onStarted);
  const ready = picked.pairs.length > 0;
  const submit = (e: FormEvent) => {
    e.preventDefault();
    const { pairs } = picked;
    start.mutate(async (progress) => {
      // a pair where one file must become a picture: both become pictures, made the same way, otherwise
      // a picture is compared with a vector PDF and almost everything looks changed
      const raster = new Set<LayoutFile>();
      for (const p of pairs)
        if (needsRaster(p.before.file, meta) || needsRaster(p.after.file, meta)) raster.add(p.before).add(p.after);
      const prepare = async (item: LayoutFile) =>
        (await prepareLayout(item.file, meta, (s) => progress(item.file.name, s), raster.has(item))).file;
      const form = new FormData();
      if (pairs.length === 1) {
        form.append('before', await prepare(pairs[0].before));
        form.append('after', await prepare(pairs[0].after));
        return ['/layouts', form];
      }
      // every file once; the pairs go by numbers, exactly as the person saw them
      const order: LayoutFile[] = [];
      const index = (item: LayoutFile) => {
        const at = order.indexOf(item);
        if (at >= 0) return at;
        order.push(item);
        return order.length - 1;
      };
      const numbers = pairs.map((p) => [index(p.before), index(p.after)]);
      const names = new Set<string>();
      for (const item of order) {
        const file = await prepare(item);
        // the same name from two folders would overwrite each other on the server
        const name = names.has(file.name) ? `${names.size + 1}_${file.name}` : file.name;
        names.add(name);
        form.append('files', name === file.name ? file : new File([file], name, { type: file.type }));
      }
      form.append('pairs', JSON.stringify(numbers));
      return ['/layouts/batch', form];
    });
  };
  return (
    <form className="card form" onSubmit={submit}>
      <h2>{t('Макет у макет')}</h2>
      <p className="muted small">
        {t(
          'Порівнює затверджений макет із новим: чи не змінився текст і символи, штрихкоди, зображення, колір і розмір. Векторні шари PDF зіставляються окремо від фото.',
        )}
      </p>
      <LayoutPicker meta={meta} onChange={setPicked} />
      {meta && (
        <p className="muted small">
          {t(
            'PDF понад {{mb}} МБ браузер перетворить на зображення: тоді текст і зображення порівнюються за растром, без розбору векторних шарів.',
            { mb: meta.max_upload_mb },
          )}
        </p>
      )}
      <Submit busy={start.isPending} preparing={preparing} disabled={!ready}>
        {picked.pairs.length > 1 ? t('Порівняти пари: {{n}}', { n: picked.pairs.length }) : t('Порівняти')}
      </Submit>
    </form>
  );
}

/** Reference check: allergens without highlighting, Latin letters, typos; with a second file — what changed. */
export function ReferenceForm({ onStarted }: FormProps) {
  const [mode, setMode] = useState<'file' | 'recipe'>('file');
  const [reference, setReference] = useState<File | null>(null);
  const [recipe, setRecipe] = useState<{ id: number; name: string } | null>(null);
  const [newer, setNewer] = useState<File | null>(null);
  const { start, preparing } = useStart(onStarted);
  const ready = mode === 'file' ? !!reference : !!recipe;
  const onPair = useCallback((old: File | null, next: File | null) => {
    setReference(old);
    setNewer(next);
  }, []);
  const switchMode = (m: 'file' | 'recipe') => {
    setMode(m);
    setReference(null);
    setNewer(null);
  };
  const submit = (e: FormEvent) => {
    e.preventDefault();
    start.mutate(async () => {
      const form = new FormData();
      if (mode === 'file' && reference) form.append('reference', reference);
      if (mode === 'recipe' && recipe) form.append('recipe_id', String(recipe.id));
      if (newer) form.append('new_reference', newer);
      return ['/references', form];
    });
  };
  return (
    <form className="card form" onSubmit={submit}>
      <h2>{t('Перевірка еталона')}</h2>
      <p className="muted small">
        {t(
          'Ще до макета: алергени без виділення, латинські літери в українських словах, російські літери, повтори слів, E-коди й можливі описки. З другим файлом — що змінилося в новій версії.',
        )}
      </p>
      <SourceSwitch mode={mode} setMode={switchMode} label={t('Еталон')} />
      {mode === 'file' ? (
        <FilePair
          label={t('Вибрати еталони')}
          accept={REFERENCE_ACCEPT}
          roles={[{ label: t('Еталон') }, { label: t('Новий еталон'), optional: true }]}
          assign={assignOldNew}
          onChange={onPair}
          title={t('Перетягніть сюди еталон — або два, щоб побачити, що змінилося')}
          hint={t(
            'З двома файлами програма сама визначить, який чинний, а який новий, — за назвою або датою. Перевірте й за потреби поміняйте ⇄.',
          )}
        />
      ) : (
        <>
          <RecipeChoice recipe={recipe} setRecipe={setRecipe} />
          <FileField
            label={t('Новий еталон (необов’язково)')}
            accept={REFERENCE_ACCEPT}
            file={newer}
            onChange={setNewer}
          />
        </>
      )}
      <Submit busy={start.isPending} preparing={preparing} disabled={!ready}>
        {t('Перевірити еталон')}
      </Submit>
    </form>
  );
}

export function TranslateForm({ meta, onStarted }: FormProps) {
  const [layout, setLayout] = useState<File | null>(null);
  const [language, setLanguage] = useState('auto');
  const { start, preparing } = useStart(onStarted);
  if (meta && !meta.translation) {
    return (
      <div className="card">
        <h2>{t('Переклад макета')}</h2>
        <div className="box info">
          {meta.translation_preparing
            ? t(
                'Сервер завантажує безкоштовні офлайн-моделі перекладу — це кілька хвилин після оновлення. Сторінка оновиться сама.',
              )
            : t(
                'На цьому сервері перекладу немає. Адміністратор може задати ключ DeepL API (DEEPL_API_KEY, безкоштовний план — 500 тис. символів на місяць) або запустити CakeERP локально з офлайн-моделями (docs/LABELS.md).',
              )}
        </div>
      </div>
    );
  }
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (!layout) return;
    start.mutate(async (progress) => {
      const form = new FormData();
      form.append('layout', (await prepareLayout(layout, meta, (s) => progress(layout.name, s))).file);
      form.append('language', language);
      return ['/translations', form];
    });
  };
  return (
    <form className="card form" onSubmit={submit}>
      <h2>{t('Переклад макета')}</h2>
      <p className="muted small">
        {meta?.translation_engine === 'deepl'
          ? t(
              'Текст іноземного макета — українською через DeepL, по розділах (склад, харчова цінність, умови зберігання). Терміни — за глосарієм, фрази, що вже перекладалися, беруться з пам’яті.',
            )
          : t(
              'Текст іноземного макета — українською, офлайн, по розділах (склад, харчова цінність, умови зберігання).',
            )}
      </p>
      <FileField
        label={t('Макет іноземною мовою')}
        accept={LAYOUT_ACCEPT}
        file={layout}
        onChange={setLayout}
        meta={meta}
      />
      <label className="field">
        <span>{t('Мова оригіналу')}</span>
        <select value={language} onChange={(e) => setLanguage(e.target.value)}>
          <option value="auto">{t('визначити самому')}</option>
          {meta?.translation_languages.map((l) => (
            <option key={l.code} value={l.code}>
              {l.name}
            </option>
          ))}
        </select>
      </label>
      <Submit busy={start.isPending} preparing={preparing} disabled={!layout}>
        {t('Перекласти')}
      </Submit>
    </form>
  );
}
