import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useEffect, useEffectEvent, useMemo, useRef, useState } from 'react';
import { ApiError } from '../../api/client';
import {
  type AuditResult,
  type Decision,
  type Diff,
  type Issue,
  type JobDetail,
  type RerunChanges,
  fileUrl,
  labels,
} from '../../api/labels';
import { useToast } from '../../components/toast';
import { Badge } from '../../components/ui';
import { t } from '../../lib/i18n';
import { VerdictBadge } from './shared';
import { SEVERITY, useServiceImage } from './helpers';
import { type Frame } from './canvasView';
import { LayoutCanvas } from './LayoutCanvas';

function DiffText({ parts, kind, plain }: { parts: Diff; kind: 'expected' | 'actual'; plain?: boolean }) {
  if (!parts.length) return <span className="muted">—</span>;
  // bold and missing text are not about letters: a letter-by-letter diff of «жирний / звичайний» only confuses
  if (plain) return <span className="labels-diff">{parts.map(([text]) => text).join('')}</span>;
  return (
    <span className="labels-diff">
      {parts.map(([text, bad], i) =>
        bad ? (
          <mark key={i} className={kind === 'expected' ? 'want' : 'got'}>
            {text}
          </mark>
        ) : (
          <span key={i}>{text}</span>
        ),
      )}
    </span>
  );
}

/** Reference text with the words of the selected finding highlighted and bold where the reference is bold. */
function ReferenceText({ result, issue }: { result: AuditResult; issue: Issue | null }) {
  const marked = useMemo(() => new Set((issue?.token_keys ?? []).map(([p, i]) => `${p}:${i}`)), [issue]);
  const box = useRef<HTMLDivElement | null>(null);
  // the words of the selected finding scroll into the middle of the reference pane (as in the desktop Labels)
  useEffect(() => {
    const pane = box.current;
    const mark = pane?.querySelector('mark');
    if (!pane || !(mark instanceof HTMLElement)) return;
    pane.scrollTo?.({ top: Math.max(0, mark.offsetTop - pane.offsetTop - pane.clientHeight / 3), behavior: 'smooth' });
  }, [issue]);
  return (
    <div className="labels-reference" ref={box}>
      {result.reference_warnings.length > 0 && (
        <ul className="box warn">
          {result.reference_warnings.map((w) => (
            <li key={w}>{w}</li>
          ))}
        </ul>
      )}
      {result.reference.map((p) => (
        <p key={p.index}>
          {p.tokens.map((tok, k) => {
            const text = (k && !tok.glued ? ' ' : '') + tok.text;
            const on = marked.has(`${p.index}:${tok.index}`);
            const body = tok.bold ? <b>{text}</b> : text;
            return on ? (
              <mark key={tok.index}>{body}</mark>
            ) : (
              <span key={tok.index} className={tok.doubtful ? 'doubtful' : undefined}>
                {body}
              </span>
            );
          })}
        </p>
      ))}
    </div>
  );
}

/**
 * The place of a finding cut out of the layout preview (CSS background, no extra requests): the list shows what is
 * printed there, so most rows are decided without moving the layout.
 */
function Crop({ url, size, box }: { url: string | null; size: [number, number]; box: Issue['bbox'] }) {
  if (!url || !box) return null;
  const [x, y, w, h] = box;
  const pad = Math.max(4, Math.round(h * 0.35));
  const width = 260;
  const height = 46;
  const k = Math.min(width / (w + 2 * pad), height / (h + 2 * pad), 3);
  // the cut-out is centred on the finding: margins come from the layout around it
  const left = x + w / 2 - width / k / 2;
  const top = y + h / 2 - height / k / 2;
  return (
    <span
      className="labels-crop"
      aria-hidden="true"
      style={{
        width,
        height,
        backgroundImage: `url(${url})`,
        backgroundSize: `${size[0] * k}px ${size[1] * k}px`,
        backgroundPosition: `${-left * k}px ${-top * k}px`,
      }}
    />
  );
}

/** Ready reasons of the desktop Labels for «not a printing error». */
const REASONS = ['Штамп типографії', 'Службове поле', 'На етикетці те саме'];

/** «Not a printing error»: the reason is required, as in the desktop dialog. */
function ReasonForm({
  issue,
  busy,
  onSave,
  onCancel,
}: {
  issue: Issue;
  busy: boolean;
  onSave: (reason: string) => void;
  onCancel: () => void;
}) {
  const [reason, setReason] = useState('');
  const input = useRef<HTMLInputElement | null>(null);
  useEffect(() => {
    input.current?.focus();
  }, []);
  return (
    <form
      className="labels-reason"
      onSubmit={(e) => {
        e.preventDefault();
        if (reason.trim()) onSave(reason.trim());
        else input.current?.focus();
      }}
    >
      <p className="small">
        {issue.kind === 'number'
          ? t(
              'Цифри різні. Закривайте рядок лише якщо на етикетці насправді те саме число: інша цифра з’явиться знову.',
            )
          : t('Інше слово або інше число залишиться в списку. Напишіть, чому це місце не є помилкою друку.')}
      </p>
      <input
        ref={input}
        value={reason}
        maxLength={255}
        aria-label={t('Причина')}
        placeholder={t('Наприклад: штамп типографії')}
        onChange={(e) => setReason(e.target.value)}
      />
      <div className="labels-reason-presets">
        {REASONS.map((r) => (
          <button key={r} type="button" className="secondary small" onClick={() => setReason(r)}>
            {t(r)}
          </button>
        ))}
      </div>
      <div className="labels-actions">
        <button type="submit" disabled={busy || !reason.trim()}>
          {t('Сховати рядок')}
        </button>
        <button type="button" className="ghost" onClick={onCancel}>
          {t('Скасувати')}
        </button>
      </div>
    </form>
  );
}

type Severity = Issue['severity'];
const SEVERITIES: Severity[] = ['critical', 'warning', 'info'];
/** Category filter of the desktop Labels: one at a time. */
const KINDS: Array<[string, string]> = [
  ['', 'Усі'],
  ['number', 'Числа'],
  ['bold', 'Жирний'],
  ['missing', 'Немає тексту'],
  ['syntax', 'Знаки'],
];

/**
 * The result of a check for a person to decide row by row, as in the desktop Labels: the layout on the whole
 * screen on the left (zoom, frames, the selected place brought close), on the right the selected finding with
 * the decision buttons and the compact list of findings — no scrolling of the page between them.
 * Keys (as in the desktop): F3 / Shift+F3 or ↓ / ↑ — next / previous finding, Space — «✓ Помилка»,
 * N — «Не помилка…», E — «На макеті є», D — «На макеті немає», Esc — cancel. Letters go by the key's place
 * (KeyboardEvent.code), so they work in the Ukrainian layout too.
 * ↺ / ↻ and «Область» repeat the check with another rotation or only a part of the layout.
 */
export function AuditView({
  job,
  canDecide,
  onRerun,
  rerunBusy = false,
}: {
  job: JobDetail;
  canDecide: boolean;
  /** Repeat the check with changes (absent in a batch: its checks are repeated with the batch). */
  onRerun?: (changes: RerunChanges) => void;
  rerunBusy?: boolean;
}) {
  const result = job.result as unknown as AuditResult;
  const toast = useToast();
  const qc = useQueryClient();
  // the first open finding is ready for a decision at once (the layout still shows whole)
  const [selected, setSelected] = useState<number | null>(
    () => result.issues.find((i) => !i.dismissed && i.severity !== 'info')?.index ?? null,
  );
  const [showHidden, setShowHidden] = useState(false);
  const [shown, setShown] = useState<Set<Severity>>(() => new Set(SEVERITIES));
  const [kind, setKind] = useState('');
  const [pane, setPane] = useState<'list' | 'reference'>('list');
  const [asking, setAsking] = useState(false);
  const [drawing, setDrawing] = useState(false);
  const [draft, setDraft] = useState<Box | null>(null);
  const list = useRef<HTMLDivElement | null>(null);
  const root = useRef<HTMLDivElement | null>(null);
  const preview = job.files.find((f) => f.role === 'preview');
  const url = useServiceImage(preview ? fileUrl(job.id, preview.id) : null);
  const marked = useMemo(() => new Set(result.marked ?? []), [result.marked]);

  const saved = (data: JobDetail) => {
    qc.setQueryData(['labels', 'job', job.id], data);
    qc.invalidateQueries({ queryKey: ['labels', 'jobs'] });
  };
  const onError = (e: unknown) => toast(e instanceof ApiError ? e.message : String(e), 'error');
  const decide = useMutation({
    mutationFn: ({ index, action, reason }: { index: number; action: Decision; reason?: string; next?: number }) =>
      labels.json<JobDetail>(`/jobs/${job.id}/issues/${index}/decision`, {
        method: 'POST',
        body: JSON.stringify(reason ? { action, reason } : { action }),
      }),
    onSuccess: (data, { next }) => {
      saved(data);
      setAsking(false);
      if (next !== undefined) setSelected(next);
    },
    onError,
  });
  const mark = useMutation({
    mutationFn: ({ indices }: { indices: number[]; next?: number }) =>
      labels.json<JobDetail>(`/jobs/${job.id}/marks`, { method: 'PUT', body: JSON.stringify({ indices }) }),
    onSuccess: (data, { next }) => {
      saved(data);
      if (next !== undefined) setSelected(next);
    },
    onError,
  });
  const busy = decide.isPending || mark.isPending;

  const issues = result.issues.filter(
    (i) => (showHidden || !i.dismissed) && shown.has(i.severity) && (!kind || i.kind === kind),
  );
  const hidden = result.issues.filter((i) => i.dismissed).length;
  const open = result.issues.filter((i) => !i.dismissed);
  const counts = Object.fromEntries(
    SEVERITIES.map((sev) => [sev, open.filter((i) => i.severity === sev).length]),
  ) as Record<Severity, number>;
  const current = result.issues.find((i) => i.index === selected) ?? null;
  const position = issues.findIndex((i) => i.index === selected);
  // after a decision the next row of the list opens (as «відкрито наступне місце» in the desktop)
  const after = position >= 0 ? issues[position + 1]?.index : undefined;
  const frames: Frame[] = issues
    .filter((i) => i.bbox)
    .map((i) => ({
      key: i.index,
      box: i.bbox as Frame['box'],
      className: i.severity,
      title: `${i.kind_title}: ${i.expected || '—'} → ${i.actual || '—'}`,
    }));

  const step = (delta: number) => {
    if (!issues.length) return;
    const next =
      position < 0 ? (delta > 0 ? 0 : issues.length - 1) : (position + delta + issues.length) % issues.length;
    setAsking(false);
    setSelected(issues[next].index);
  };
  const pick = (index: number) => {
    setAsking(false);
    setSelected(index);
  };
  const setMark = (index: number, on: boolean, next?: number) => {
    const indices = new Set(marked);
    if (on) indices.add(index);
    else indices.delete(index);
    mark.mutate({ indices: [...indices].sort((a, b) => a - b), next });
  };
  const onKey = useEffectEvent((e: KeyboardEvent) => {
    if (e.key === 'F3') {
      e.preventDefault(); // not the browser's «find»
      step(e.shiftKey ? -1 : 1);
      return;
    }
    if (e.ctrlKey || e.altKey || e.metaKey || typing(e.target)) return;
    const action = KEYS[e.code];
    if (!action) return;
    if (action === 'cancel') {
      setAsking(false);
      setDrawing(false);
      setDraft(null);
      return;
    }
    e.preventDefault(); // Space would also scroll the page or press the focused button
    if (e.target instanceof HTMLButtonElement) e.target.blur();
    if (action === 'next' || action === 'previous') {
      step(action === 'next' ? 1 : -1);
      return;
    }
    if (!canDecide || !current || busy || asking || current.decided) return;
    if (action === 'mark') setMark(current.index, !marked.has(current.index), after);
    else if (action === 'not_error') setAsking(true);
    else if (current.decidable) decide.mutate({ index: current.index, action, next: after });
  });
  useEffect(() => {
    const key = (e: KeyboardEvent) => onKey(e);
    window.addEventListener('keydown', key);
    return () => window.removeEventListener('keydown', key);
  }, []);
  // the result takes the whole screen: the page scrolls to it once, then nothing scrolls but the panes
  useEffect(() => {
    root.current?.scrollIntoView?.({ block: 'start' });
  }, [job.id]);
  // the selected row stays visible in the list
  useEffect(() => {
    const row = list.current?.querySelector('.selected');
    if (row instanceof HTMLElement) row.scrollIntoView?.({ block: 'nearest' });
  }, [selected]);

  const toggle = (sev: Severity) =>
    setShown((old) => {
      const next = new Set(old);
      if (next.has(sev)) next.delete(sev);
      else next.add(sev);
      return next.size ? next : new Set(SEVERITIES);
    });
  const exportSheet = (onlyMarked: boolean) =>
    labels
      .download(`/jobs/${job.id}/error-sheet${onlyMarked ? '?marked=true' : ''}`, `${result.product}.docx`)
      .catch(onError);
  const s = result.stats;
  const [width, height] = result.image_size;
  const savedRegion = Array.isArray(job.options?.region) ? (job.options.region as number[]) : null;
  const area: Box | null =
    draft ??
    (savedRegion && savedRegion.length === 4
      ? [savedRegion[0] * width, savedRegion[1] * height, savedRegion[2] * width, savedRegion[3] * height]
      : null);
  const turns = result.quarter_turns ?? 0;
  const turn = (delta: number) => onRerun?.({ quarter_turns: (turns + delta + 4) % 4 });
  const checkRegion = () => {
    if (!draft) return;
    const [x, y, w, h] = draft;
    const part = (v: number) => Math.round(v * 10000) / 10000;
    onRerun?.({ region: [part(x / width), part(y / height), part(w / width), part(h / height)] });
  };
  const tools =
    canDecide && onRerun ? (
      <>
        <span className="sep" aria-hidden="true" />
        <button
          type="button"
          className="secondary small"
          title={t('Повернути макет проти годинникової стрілки й перевірити ще раз')}
          disabled={rerunBusy}
          onClick={() => turn(-1)}
        >
          ↺
        </button>
        <button
          type="button"
          className="secondary small"
          title={t('Повернути макет за годинниковою стрілкою й перевірити ще раз')}
          disabled={rerunBusy}
          onClick={() => turn(1)}
        >
          ↻
        </button>
        {draft ? (
          <>
            <button type="button" className="small" disabled={rerunBusy} onClick={checkRegion}>
              {t('Перевірити лише область')}
            </button>
            <button
              type="button"
              className="ghost small"
              onClick={() => {
                setDraft(null);
                setDrawing(false);
              }}
            >
              {t('Скасувати')}
            </button>
          </>
        ) : (
          <button
            type="button"
            className={drawing ? 'small' : 'secondary small'}
            aria-pressed={drawing}
            title={t('Обвести частину макета й перевірити лише її')}
            onClick={() => setDrawing((on) => !on)}
          >
            {t('Область')}
          </button>
        )}
        {savedRegion && !draft && (
          <button
            type="button"
            className="secondary small"
            title={t('Перевірити весь макет, без області')}
            disabled={rerunBusy}
            onClick={() => onRerun({ region: null })}
          >
            {t('Увесь макет')}
          </button>
        )}
      </>
    ) : null;
  const markedOpen = open.filter((i) => marked.has(i.index) && i.severity !== 'info').length;

  return (
    <div className="labels-audit" ref={root}>
      <div className="labels-summary">
        <VerdictBadge verdict={result.verdict} />
        <span>{result.verdict_sentence}</span>
        <span className="muted small">
          {t('збіглося {{n}} з {{total}} слів ({{pct}}%)', {
            n: s.matched_tokens,
            total: s.ref_tokens,
            pct: Math.round(s.match_ratio * 100),
          })}{' '}
          · {t('жирний: збігся {{ok}}, ні {{bad}}', { ok: s.bold_ok, bad: s.bold_bad })}
          {!s.bold_reliable && ` (${t('оцінка ненадійна')})`} · {result.elapsed_s} {t('с')}
        </span>
        <span className="labels-summary-actions">
          <button
            type="button"
            className="secondary small"
            title={t('Новий Word: увесь оригінал і всі помилки. Еталон не змінюється.')}
            onClick={() => exportSheet(false)}
          >
            {t('Зберегти всі помилки')}
          </button>
          <button
            type="button"
            className="secondary small"
            title={t('Новий Word лише з рядками, де стоїть зелена позначка.')}
            disabled={!markedOpen}
            onClick={() => exportSheet(true)}
          >
            {t('Зберегти позначені')} · {markedOpen}
          </button>
        </span>
      </div>
      {result.notes.length > 0 && (
        <details className="labels-notes">
          <summary className="muted small">{t('Примітки перевірки: {{n}}', { n: result.notes.length })}</summary>
          <ul className="muted small">
            {result.notes.map((n) => (
              <li key={n}>{n}</li>
            ))}
          </ul>
        </details>
      )}
      <div className="labels-review">
        {preview ? (
          <LayoutCanvas
            url={url}
            size={result.image_size}
            frames={frames}
            selected={selected}
            onSelect={pick}
            area={area}
            drawing={drawing && !draft}
            onDraw={(box) => {
              setDraft(box);
              setDrawing(false);
            }}
            tools={tools}
          />
        ) : (
          <div className="muted">{t('Прев’ю макета немає.')}</div>
        )}
        <aside className="labels-side">
          <div className="labels-nav" role="toolbar" aria-label={t('Розбіжності')}>
            <button type="button" className="secondary small" onClick={() => step(-1)} disabled={!issues.length}>
              ◀
            </button>
            <span className="small">
              {position >= 0
                ? t('{{n}} із {{total}}', { n: position + 1, total: issues.length })
                : t('Розбіжностей: {{total}}', { total: issues.length })}
            </span>
            <button type="button" className="secondary small" onClick={() => step(1)} disabled={!issues.length}>
              ▶
            </button>
            <span className="muted small">F3 / Shift+F3</span>
          </div>
          {canDecide && (
            <p className="labels-keys muted small">
              <kbd>{t('Пробіл')}</kbd> {t('помилка')} · <kbd>N</kbd> {t('не помилка')} · <kbd>E</kbd> {t('на макеті є')}{' '}
              · <kbd>D</kbd> {t('немає')} · <kbd>↑</kbd>
              <kbd>↓</kbd> {t('рядки')}
            </p>
          )}
          <div className="labels-current">
            {current ? (
              <>
                <div>
                  <Badge kind={SEVERITY[current.severity][0]}>{t(SEVERITY[current.severity][1])}</Badge>{' '}
                  <b>{current.kind_title}</b>
                  {marked.has(current.index) && <Badge kind="ok">✓ {t('помилка')}</Badge>}
                  {!current.bbox && <span className="muted small"> · {t('без місця на макеті')}</span>}
                </div>
                <div className="labels-current-text">
                  <span className="muted small">{t('В еталоні')}</span>
                  <DiffText parts={current.expected_diff} kind="expected" plain={current.kind === 'bold'} />
                  <span className="muted small">{t('На макеті')}</span>
                  <DiffText parts={current.actual_diff} kind="actual" plain={current.kind === 'bold'} />
                </div>
                {current.message && <div className="muted small">{current.message}</div>}
                {current.dismissed && (
                  <div className="small">
                    {t('Сховано')}: {current.dismiss_reason}
                    {current.dismissed_by && ` · ${current.dismissed_by}`}
                  </div>
                )}
                {canDecide && asking && (
                  <ReasonForm
                    issue={current}
                    busy={busy}
                    onCancel={() => setAsking(false)}
                    onSave={(reason) =>
                      decide.mutate({ index: current.index, action: 'not_error', reason, next: after })
                    }
                  />
                )}
                {canDecide && !asking && (
                  <div className="labels-decide">
                    {current.decided ? (
                      <button
                        type="button"
                        className="secondary"
                        disabled={busy}
                        onClick={() => decide.mutate({ index: current.index, action: 'revert' })}
                      >
                        {t('Повернути рядок')}
                      </button>
                    ) : (
                      <>
                        <button
                          type="button"
                          className={marked.has(current.index) ? 'ok-btn on' : 'ok-btn'}
                          title={t('Зелена позначка: рядок піде в Word «Зберегти позначені»')}
                          disabled={busy}
                          onClick={() => setMark(current.index, !marked.has(current.index), after)}
                        >
                          ✓ {t('Помилка')}
                        </button>
                        <button
                          type="button"
                          className="secondary"
                          title={t('Рядок сховається для цього еталона; потрібна причина')}
                          disabled={busy}
                          onClick={() => setAsking(true)}
                        >
                          {t('Не помилка…')}
                        </button>
                        {current.decidable && (
                          <>
                            <button
                              type="button"
                              className="secondary"
                              title={t('Текст на макеті є, програма його не прочитала: рядок сховається')}
                              disabled={busy}
                              onClick={() => decide.mutate({ index: current.index, action: 'present', next: after })}
                            >
                              {t('На макеті є')}
                            </button>
                            <button
                              type="button"
                              className="secondary danger"
                              title={t('Тексту справді немає: рядок стане браком')}
                              disabled={busy}
                              onClick={() => decide.mutate({ index: current.index, action: 'absent', next: after })}
                            >
                              {t('На макеті немає')}
                            </button>
                          </>
                        )}
                      </>
                    )}
                  </div>
                )}
              </>
            ) : (
              <p className="muted small">
                {issues.length
                  ? t('Виберіть рядок у списку або рамку на макеті (F3 — перший).')
                  : t('Розбіжностей немає.')}
              </p>
            )}
          </div>
          <div className="labels-filters">
            {SEVERITIES.map((sev) => {
              const [badge, title] = SEVERITY[sev];
              return (
                <label key={sev} className={`chip ${badge}${shown.has(sev) ? ' on' : ''}`}>
                  <input type="checkbox" checked={shown.has(sev)} onChange={() => toggle(sev)} />
                  {t(title)} · {counts[sev]}
                </label>
              );
            })}
            {hidden > 0 && (
              <label className="chip">
                <input type="checkbox" checked={showHidden} onChange={(e) => setShowHidden(e.target.checked)} />
                {t('сховані · {{n}}', { n: hidden })}
              </label>
            )}
          </div>
          <div className="labels-kinds" role="group" aria-label={t('Вид розбіжності')}>
            {KINDS.map(([key, title]) => (
              <button
                key={key}
                type="button"
                className={`secondary small${kind === key ? ' on' : ''}`}
                aria-pressed={kind === key}
                onClick={() => setKind(key)}
              >
                {t(title)}
              </button>
            ))}
          </div>
          <div className="labels-pane-tabs" role="tablist">
            <button
              type="button"
              role="tab"
              aria-selected={pane === 'list'}
              className={pane === 'list' ? 'on' : ''}
              onClick={() => setPane('list')}
            >
              {t('Розбіжності')} · {issues.length}
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={pane === 'reference'}
              className={pane === 'reference' ? 'on' : ''}
              onClick={() => setPane('reference')}
            >
              {t('Еталон')}
            </button>
          </div>
          {pane === 'reference' ? (
            <ReferenceText result={result} issue={current} />
          ) : (
            <div className="labels-list" ref={list}>
              {issues.length === 0 && <p className="muted small">{t('Розбіжностей немає.')}</p>}
              {issues.map((i) => {
                const [badge] = SEVERITY[i.severity] ?? SEVERITY.info;
                return (
                  <div
                    key={i.index}
                    role="button"
                    tabIndex={0}
                    className={`labels-row ${badge}${selected === i.index ? ' selected' : ''}${i.dismissed ? ' muted' : ''}`}
                    onClick={() => pick(i.index)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter') pick(i.index);
                    }}
                  >
                    {canDecide && !i.dismissed && (
                      <input
                        type="checkbox"
                        aria-label={t('Позначити як помилку')}
                        checked={marked.has(i.index)}
                        disabled={busy}
                        onClick={(e) => e.stopPropagation()}
                        onChange={(e) => setMark(i.index, e.target.checked)}
                      />
                    )}
                    <span className="labels-row-kind small">{i.kind_title}</span>
                    <span className="labels-row-text small">
                      <DiffText parts={i.expected_diff} kind="expected" plain={i.kind === 'bold'} /> →{' '}
                      <DiffText parts={i.actual_diff} kind="actual" plain={i.kind === 'bold'} />
                      {i.dismissed && <span className="muted"> · {i.dismiss_reason}</span>}
                      <Crop url={url} size={result.image_size} box={i.bbox} />
                    </span>
                  </div>
                );
              })}
            </div>
          )}
        </aside>
      </div>
      <p className="muted small">
        {t(
          'Рішення «Не помилка», «На макеті є» / «немає» запам’ятовується для цього еталона і діє на наступні перевірки. Зелена позначка «Помилка» — для Word «Зберегти позначені».',
        )}
      </p>
    </div>
  );
}

type Box = [number, number, number, number];
type KeyAction = 'next' | 'previous' | 'mark' | 'not_error' | 'present' | 'absent' | 'cancel';

/** Decision keys by the key's place on the keyboard (the same in the Ukrainian and English layouts). */
const KEYS: Record<string, KeyAction> = {
  ArrowDown: 'next',
  ArrowUp: 'previous',
  Space: 'mark',
  KeyN: 'not_error',
  KeyE: 'present',
  KeyD: 'absent',
  Escape: 'cancel',
};

/** The person types text: keys belong to the field, not to the decisions. */
function typing(target: EventTarget | null) {
  return (
    target instanceof HTMLInputElement ||
    target instanceof HTMLTextAreaElement ||
    target instanceof HTMLSelectElement ||
    (target instanceof HTMLElement && target.isContentEditable)
  );
}
