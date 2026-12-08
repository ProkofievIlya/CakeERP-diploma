import { type JobDetail, type JobFile, type Meta, type Similarity, fileUrl, labels } from '../../api/labels';
import { Badge } from '../../components/ui';
import { locale, t } from '../../lib/i18n';
import { fileTitle, formatSize } from './helpers';

/** Verdict of a job as a badge: the code is translated here, the engine's own title is Ukrainian data. */
const pct = (v: number) => `${v.toLocaleString(locale(), { maximumFractionDigits: 1 })} %`;

/**
 * The verdict of a check. «Макет у макет» speaks of a match, not of rejects: with the similarity —
 * «Текст 97 % · Зображення 100 %», without it — «Збігається / Є зміни / Суттєва розбіжність» (another barcode only).
 */
export function VerdictBadge({
  verdict,
  kind,
  similarity,
}: {
  verdict: string;
  kind?: string;
  similarity?: Similarity;
}) {
  if (kind === 'layout') {
    const tone = verdict === 'ok' ? 'ok' : verdict === 'fail' ? 'danger' : verdict === 'review' ? 'warn' : null;
    if (!tone) return null;
    if (similarity)
      return (
        <Badge kind={tone}>
          {t('Текст {{text}} · Зображення {{images}}', { text: pct(similarity.text), images: pct(similarity.images) })}
        </Badge>
      );
    const title = verdict === 'ok' ? 'Збігається' : verdict === 'fail' ? 'Суттєва розбіжність' : 'Є зміни';
    return <Badge kind={tone}>{t(title)}</Badge>;
  }
  if (verdict === 'ok') return <Badge kind="ok">{t('Можна в друк')}</Badge>;
  if (verdict === 'review') return <Badge kind="warn">{t('Є зауваження')}</Badge>;
  if (verdict === 'fail') return <Badge kind="danger">{t('Брак')}</Badge>;
  if (verdict === 'error') return <Badge kind="danger">{t('Помилка')}</Badge>;
  return null;
}

export function JobProgress({ job }: { job: Pick<JobDetail, 'status' | 'progress' | 'stage'> }) {
  return (
    <div className="labels-progress" aria-live="polite">
      <div className="progress" role="progressbar" aria-valuenow={Math.round(job.progress * 100)}>
        <span style={{ width: `${Math.max(4, Math.round(job.progress * 100))}%` }} />
      </div>
      <span className="muted small">
        {job.status === 'queued' ? t('У черзі: перевірка почнеться, щойно звільниться сервер') : job.stage}
      </span>
    </div>
  );
}

/** Downloads of a job: results first, then what was uploaded. */
export function FilesList({ job }: { job: Pick<JobDetail, 'id' | 'files'> }) {
  const inputs = new Set(['layout', 'reference', 'new_reference', 'before', 'after', 'input', 'text_layer']);
  const sorted = [...job.files].sort((a, b) => Number(inputs.has(a.role)) - Number(inputs.has(b.role)));
  if (!sorted.length) return null;
  return (
    <ul className="labels-files">
      {sorted.map((f: JobFile) => (
        <li key={f.id}>
          <button type="button" className="link" onClick={() => labels.download(fileUrl(job.id, f.id), f.name)}>
            {fileTitle(f.role)}
          </button>{' '}
          <span className="muted small">
            {f.name} · {formatSize(f.size)}
          </span>
        </li>
      ))}
    </ul>
  );
}

/** A notice that big PDFs are rasterized in the browser, shown next to layout inputs. */
export function RasterNote({ meta }: { meta: Meta | undefined }) {
  if (!meta) return null;
  return (
    <p className="muted small">
      {t(
        'PDF понад {{mb}} МБ браузер сам перетворить на зображення в роздільності рушія (до 9000 пікселів) і передасть текстовий шар PDF окремо, тож звірка тексту та сама, що з оригіналом.',
        { mb: meta.max_upload_mb },
      )}
    </p>
  );
}
