import { useMutation, useQueryClient } from '@tanstack/react-query';
import { type KeyboardEvent, useEffect, useMemo, useRef, useState } from 'react';
import { ApiError } from '../../api/client';
import { type JobDetail, type LayoutPair, type LayoutRegion, fileUrl, labels } from '../../api/labels';
import { Badge } from '../../components/ui';
import { useToast } from '../../components/toast';
import { t } from '../../lib/i18n';
import { useServiceImage } from './helpers';

/** What a person decides first: text, pictures, other graphics; colours and lines are the minor. */
const MAIN = ['text', 'image', 'other'];
const ORDER: Record<string, number> = { text: 0, image: 1, other: 2, color: 3, line: 4, line_color: 5 };
const TITLES: Record<string, string> = {
  text: 'Текст',
  image: 'Зображення',
  other: 'Графіка',
  color: 'Колір елемента',
  line: 'Лінія висічки чи рамки',
  line_color: 'Колір лінії',
};

type Place = LayoutRegion & { index: number };
type Choice = 'error' | 'ok' | 'clear';

const KEYS: Record<string, 'next' | 'previous' | Choice> = {
  ArrowDown: 'next',
  ArrowUp: 'previous',
  KeyE: 'error',
  KeyN: 'ok',
  Backspace: 'clear',
};

/**
 * «Макет у макет» as a list to decide, like the label check: every changed place cut out of the original and the
 * new layout side by side (the place framed), with «Помилка» / «Не помилка». The text first, then pictures,
 * then — folded — colours and lines. Percentages and the verdict are recounted on the server after each decision.
 */
export function LayoutPlaces({
  job,
  pair,
  index,
  canDecide,
}: {
  job: JobDetail;
  pair: LayoutPair;
  index: number;
  canDecide: boolean;
}) {
  const qc = useQueryClient();
  const toast = useToast();
  const before = job.files.find((f) => f.role === `before_${index}`);
  const after = job.files.find((f) => f.role === `after_${index}`);
  const beforeUrl = useServiceImage(before ? fileUrl(job.id, before.id) : null);
  const afterUrl = useServiceImage(after ? fileUrl(job.id, after.id) : null);
  const [minor, setMinor] = useState(false);
  const [selected, setSelected] = useState(0);
  const [reason, setReason] = useState('');
  const list = useRef<HTMLDivElement | null>(null);
  const decisions = useMemo(() => pair.decisions ?? {}, [pair.decisions]);

  const places = useMemo(() => {
    const all: Place[] = pair.regions
      .map((r, i) => ({ ...r, index: i }))
      .filter((r) => r.kind !== 'hidden')
      .sort((a, b) => (ORDER[a.kind] ?? 9) - (ORDER[b.kind] ?? 9) || a.box[1] - b.box[1] || a.box[0] - b.box[0]);
    return { main: all.filter((p) => MAIN.includes(p.kind)), minor: all.filter((p) => !MAIN.includes(p.kind)) };
  }, [pair.regions]);
  const shown = minor ? [...places.main, ...places.minor] : places.main;
  const decided = places.main.filter((p) => decisions[String(p.index)]).length;

  const decide = useMutation({
    mutationFn: ({ place, decision }: { place: number; decision: Choice; next?: number }) =>
      labels.json<JobDetail>(`/jobs/${job.id}/layout/${index}/regions/${place}`, {
        method: 'PUT',
        body: JSON.stringify(
          decision === 'error' || decision === 'ok' ? { decision, reason: reason.trim() } : { decision },
        ),
      }),
    onSuccess: (data, { next }) => {
      qc.setQueryData(['labels', 'job', job.id], data);
      qc.invalidateQueries({ queryKey: ['labels', 'jobs'] });
      setReason('');
      if (next !== undefined) setSelected(next);
    },
    onError: (e: unknown) => toast(e instanceof ApiError ? e.message : String(e), 'error'),
  });

  /** After a decision: the next place nobody has decided yet (or stay on the last one). */
  const nextOpen = (from: number) => {
    for (let i = from + 1; i < shown.length; i += 1) if (!decisions[String(shown[i].index)]) return i;
    return Math.min(from + 1, shown.length - 1);
  };
  const choose = (decision: Choice, at = selected) => {
    const place = shown[at];
    if (!canDecide || !place || decide.isPending) return;
    decide.mutate({ place: place.index, decision, next: decision === 'clear' ? at : nextOpen(at) });
  };

  useEffect(() => {
    const row = list.current?.querySelector('[data-selected="true"]');
    if (row instanceof HTMLElement) row.scrollIntoView?.({ block: 'nearest' });
  }, [selected]);

  const onKey = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.target instanceof HTMLInputElement) return;
    const action = KEYS[e.code];
    if (!action) return;
    e.preventDefault();
    if (action === 'next' || action === 'previous') {
      setSelected((s) => Math.max(0, Math.min(shown.length - 1, s + (action === 'next' ? 1 : -1))));
      return;
    }
    choose(action);
  };

  if (!pair.page_px?.length || (!places.main.length && !places.minor.length)) return null;
  const scale = pair.preview_scale || 1;
  const size: [number, number] = [pair.page_px[0] * scale, pair.page_px[1] * scale];

  return (
    <div className="layout-places">
      <div className="layout-places-head">
        <b>{t('Місця змін')}</b>
        <span className="muted small">
          {places.main.length
            ? t('Вирішено {{done}} з {{total}} головних', { done: decided, total: places.main.length })
            : t('Змін тексту й зображень немає')}
        </span>
        <span className="muted small">{t('↑↓ — місце, E — помилка, N — не помилка, ⌫ — скасувати')}</span>
        <button
          type="button"
          className="secondary small"
          onClick={() =>
            labels
              .download(`/jobs/${job.id}/layout-sheet`, `${t('Макет у макет — рішення')}.docx`)
              .catch((e: unknown) => toast(e instanceof ApiError ? e.message : String(e), 'error'))
          }
        >
          {t('Протокол рішень (Word)')}
        </button>
      </div>
      <div
        className="layout-places-list"
        ref={list}
        tabIndex={0}
        role="listbox"
        aria-label={t('Місця змін')}
        onKeyDown={onKey}
      >
        {shown.map((place, i) => {
          const decision = decisions[String(place.index)];
          return (
            <div
              key={place.index}
              role="option"
              aria-selected={i === selected}
              data-selected={i === selected}
              className={`layout-place${i === selected ? ' selected' : ''}${decision ? ` ${decision.decision}` : ''}`}
              onClick={() => setSelected(i)}
            >
              <div className="layout-place-title">
                <span className="muted small">{i + 1}.</span> <b>{t(TITLES[place.kind] ?? place.kind)}</b>{' '}
                <span className="muted small">
                  {t('{{x}}×{{y}} мм від лівого верхнього кута', {
                    x: Math.round(place.box_mm[0]),
                    y: Math.round(place.box_mm[1]),
                  })}
                </span>
                {decision && (
                  <Badge kind={decision.decision === 'error' ? 'danger' : 'ok'}>
                    {decision.decision === 'error' ? t('Помилка') : t('Не помилка')}
                  </Badge>
                )}
                {decision?.reason && <span className="muted small"> {decision.reason}</span>}
              </div>
              <div className="layout-place-crops">
                <PlaceCrop url={beforeUrl} size={size} box={place.box} scale={scale} label={t('Було')} />
                <PlaceCrop url={afterUrl} size={size} box={place.box} scale={scale} label={t('Стало')} />
              </div>
              {canDecide && i === selected && (
                <div className="layout-place-actions">
                  <button
                    type="button"
                    className="danger small"
                    disabled={decide.isPending}
                    onClick={(e) => {
                      e.stopPropagation();
                      choose('error', i);
                    }}
                  >
                    {t('Помилка')}
                  </button>
                  <button
                    type="button"
                    className="secondary small"
                    disabled={decide.isPending}
                    onClick={(e) => {
                      e.stopPropagation();
                      choose('ok', i);
                    }}
                  >
                    {t('Не помилка')}
                  </button>
                  <input
                    className="small"
                    value={reason}
                    maxLength={255}
                    placeholder={t('Коментар (необов’язково)')}
                    onClick={(e) => e.stopPropagation()}
                    onChange={(e) => setReason(e.target.value)}
                  />
                  {decision && (
                    <button
                      type="button"
                      className="link"
                      disabled={decide.isPending}
                      onClick={(e) => {
                        e.stopPropagation();
                        choose('clear', i);
                      }}
                    >
                      {t('Скасувати рішення')}
                    </button>
                  )}
                </div>
              )}
            </div>
          );
        })}
      </div>
      {places.minor.length > 0 && (
        <button type="button" className="link" onClick={() => setMinor((m) => !m)}>
          {minor
            ? t('Сховати дрібніші зміни (колір, лінії)')
            : t('Показати дрібніші зміни: колір і лінії ({{n}})', { n: places.minor.length })}
        </button>
      )}
    </div>
  );
}

/** One place cut out of a preview (CSS background), the changed area framed in red. */
function PlaceCrop({
  url,
  size,
  box,
  scale,
  label,
}: {
  url: string | null;
  size: [number, number];
  box: [number, number, number, number];
  scale: number;
  label: string;
}) {
  const width = 300;
  const height = 120;
  const [x, y, w, h] = box.map((v) => v * scale);
  const pad = Math.max(30, Math.max(w, h) * 0.8); // enough of the layout around to recognise the place
  const k = Math.min(width / (w + 2 * pad), height / (h + 2 * pad), 2);
  const left = x + w / 2 - width / k / 2;
  const top = y + h / 2 - height / k / 2;
  return (
    <figure className="layout-place-crop">
      <span
        className="labels-crop"
        aria-hidden="true"
        style={{
          width,
          height,
          position: 'relative',
          backgroundImage: url ? `url(${url})` : undefined,
          backgroundSize: `${size[0] * k}px ${size[1] * k}px`,
          backgroundPosition: `${-left * k}px ${-top * k}px`,
        }}
      >
        <span
          className="layout-place-frame"
          style={{ left: (x - left) * k - 3, top: (y - top) * k - 3, width: w * k + 6, height: h * k + 6 }}
        />
      </span>
      <figcaption className="muted small">{label}</figcaption>
    </figure>
  );
}
