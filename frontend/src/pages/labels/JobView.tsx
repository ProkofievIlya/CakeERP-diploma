import { useMutation, useQueryClient } from '@tanstack/react-query';
import { ApiError } from '../../api/client';
import {
  type JobDetail,
  type LayoutResult,
  type RerunChanges,
  type Similarity,
  labels,
  useLabelJob,
} from '../../api/labels';
import { useToast } from '../../components/toast';
import { t } from '../../lib/i18n';
import { AuditView } from './AuditView';
import { BatchView, LayoutView, ReferenceView, TranslateView } from './ResultViews';
import { FilesList, JobProgress, VerdictBadge } from './shared';
import { KIND_TITLE } from './helpers';

/** One check: progress while it runs, then its result, files and actions. */
export function JobView({
  id,
  canAudit,
  onOpen,
  onClose,
  closeTitle,
}: {
  id: number;
  canAudit: boolean;
  onOpen: (id: number) => void;
  onClose?: () => void;
  /** Text of the close button: «Нова перевірка» on a form tab, «До історії» in the history. */
  closeTitle?: string;
}) {
  const { data: job, error } = useLabelJob(id);
  const toast = useToast();
  const qc = useQueryClient();
  const onError = (e: unknown) => toast(e instanceof ApiError ? e.message : String(e), 'error');
  const rerun = useMutation({
    mutationFn: (changes?: RerunChanges) =>
      labels.json<JobDetail>(`/jobs/${id}/rerun`, {
        method: 'POST',
        ...(changes ? { body: JSON.stringify(changes) } : {}),
      }),
    onSuccess: (data) => {
      qc.invalidateQueries({ queryKey: ['labels', 'jobs'] });
      onOpen(data.id);
    },
    onError,
  });
  const hide = useMutation({
    mutationFn: () => labels.json<null>(`/jobs/${id}`, { method: 'DELETE' }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['labels', 'jobs'] });
      toast(t('Перевірку сховано'));
      onClose?.();
    },
    onError,
  });
  if (error) return <div className="error">{error.message}</div>;
  if (!job) return <div className="muted">{t('Завантаження…')}</div>;
  const running = job.status === 'queued' || job.status === 'running';
  return (
    <div className="card labels-job">
      <div className="page-title-row">
        <h2>
          {t(KIND_TITLE[job.kind] ?? 'Перевірка')}: {job.title}
        </h2>
        <div className="labels-actions">
          {onClose && (
            <button type="button" className="secondary" onClick={onClose}>
              {closeTitle ?? t('Закрити')}
            </button>
          )}
          {job.parent_id !== null && (
            <button type="button" className="secondary" onClick={() => onOpen(job.parent_id as number)}>
              {t('До пакета')}
            </button>
          )}
          {canAudit && !running && job.parent_id === null && (
            <button
              type="button"
              className="secondary"
              disabled={rerun.isPending}
              onClick={() => rerun.mutate(undefined)}
            >
              {t('Перевірити ще раз')}
            </button>
          )}
          {canAudit && !running && job.parent_id === null && (
            <button type="button" className="ghost" disabled={hide.isPending} onClick={() => hide.mutate()}>
              {t('Сховати')}
            </button>
          )}
        </div>
      </div>
      <p className="muted small">
        {job.created_by_name} · {new Date(job.created_at).toLocaleString()}{' '}
        <VerdictBadge verdict={job.verdict} kind={job.kind} similarity={layoutSimilarity(job)} />
      </p>
      {running && <JobProgress job={job} />}
      {job.status === 'failed' && <div className="box danger">{job.error || t('Перевірка не вдалася')}</div>}
      {job.status === 'done' && job.result && (
        <>
          {job.kind === 'audit' && (
            <AuditView
              job={job}
              canDecide={canAudit}
              onRerun={job.parent_id === null ? (changes) => rerun.mutate(changes) : undefined}
              rerunBusy={rerun.isPending}
            />
          )}
          {job.kind === 'batch' && <BatchView job={job} onOpen={onOpen} />}
          {job.kind === 'layout' && <LayoutView job={job} canDecide={canAudit} />}
          {job.kind === 'reference' && <ReferenceView job={job} />}
          {job.kind === 'translate' && <TranslateView job={job} />}
        </>
      )}
      <h3>{t('Файли')}</h3>
      <FilesList job={job} />
    </div>
  );
}

/** The lowest text and image similarity over the pairs of a layout-to-layout check (older results have none). */
function layoutSimilarity(job: JobDetail): Similarity | undefined {
  if (job.kind !== 'layout' || !job.result) return undefined;
  const pairs = (job.result as unknown as LayoutResult).pairs ?? [];
  const values = pairs.map((p) => p.similarity).filter((v): v is Similarity => v?.text !== undefined);
  if (!values.length) return undefined;
  return { text: Math.min(...values.map((v) => v.text)), images: Math.min(...values.map((v) => v.images)) };
}
