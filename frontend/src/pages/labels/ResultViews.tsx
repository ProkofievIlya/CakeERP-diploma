import {
  type BatchResult,
  type JobDetail,
  type LayoutPair,
  type LayoutResult,
  type ReferenceResult,
  type TranslateResult,
  fileUrl,
} from '../../api/labels';
import { Badge } from '../../components/ui';
import { locale, t } from '../../lib/i18n';
import { VerdictBadge } from './shared';
import { useServiceImage } from './helpers';
import { LayoutPlaces } from './LayoutPlaces';

/** Batch: one row per pair, the worst first; a click opens that pair's check. */
export function BatchView({ job, onOpen }: { job: JobDetail; onOpen: (id: number) => void }) {
  const result = job.result as unknown as BatchResult;
  return (
    <>
      {result.notes.length > 0 && (
        <ul className="muted small">
          {result.notes.map((n) => (
            <li key={n}>{n}</li>
          ))}
        </ul>
      )}
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>{t('Макет')}</th>
              <th>{t('Еталон')}</th>
              <th>{t('Результат')}</th>
              <th className="r">{t('Виправити')}</th>
              <th className="r">{t('Подивитись')}</th>
              <th className="r">{t('Збіг')}</th>
            </tr>
          </thead>
          <tbody>
            {result.lines.map((line) => (
              <tr key={line.job} className="clickable" onClick={() => onOpen(line.job)}>
                <td>
                  <button type="button" className="link">
                    {line.layout}
                  </button>
                </td>
                <td>{line.reference}</td>
                <td>
                  <VerdictBadge verdict={line.verdict} />
                  {line.verdict === 'error' && <div className="muted small">{line.verdict_title}</div>}
                </td>
                <td className="r">{line.critical ?? '—'}</td>
                <td className="r">{line.warning ?? '—'}</td>
                <td className="r">{line.match_ratio === null ? '—' : `${Math.round(line.match_ratio * 100)}%`}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}

function PairImage({ job, role, label }: { job: JobDetail; role: string; label: string }) {
  const file = job.files.find((f) => f.role === role);
  const url = useServiceImage(file ? fileUrl(job.id, file.id) : null);
  if (!file) return null;
  return (
    <figure className="labels-figure">
      {url ? <img src={url} alt={label} /> : <div className="muted">{t('Завантаження…')}</div>}
      <figcaption className="muted small">{label}</figcaption>
    </figure>
  );
}

const STATE_KIND: Record<string, 'ok' | 'warn' | 'danger' | 'info'> = {
  ok: 'ok',
  warn: 'warn',
  bad: 'danger',
  fail: 'danger',
  info: 'info',
};

const pct = (v: number) => `${v.toLocaleString(locale(), { maximumFractionDigits: 1 })} %`;

/** «Макет у макет»: summary lines, barcodes and both layouts side by side for every pair. */
export function LayoutView({ job, canDecide = false }: { job: JobDetail; canDecide?: boolean }) {
  const result = job.result as unknown as LayoutResult;
  return (
    <>
      {result.notes.length > 0 && (
        <ul className="muted small">
          {result.notes.map((n) => (
            <li key={n}>{n}</li>
          ))}
        </ul>
      )}
      {result.pairs.map((pair, index) => (
        <section key={`${pair.original}-${pair.layout}`} className="labels-pair">
          <h3>
            {pair.original} → {pair.layout}
          </h3>
          {pair.level ? (
            <p>
              <Badge kind={pair.level === 'ok' ? 'ok' : pair.level === 'fail' ? 'danger' : 'warn'}>
                {pair.level_title}
              </Badge>{' '}
              <span className="small">{pair.level_reason}</span>
            </p>
          ) : (
            <p>
              <Badge kind={pair.text_ok && pair.barcodes_ok ? (pair.images_changed ? 'warn' : 'ok') : 'danger'}>
                {pair.verdict}
              </Badge>
            </p>
          )}
          {pair.similarity && <Similarity pair={pair} />}
          <LayoutPlaces job={job} pair={pair} index={index} canDecide={canDecide} />
          <ul className="status-list">
            {pair.summary.map((line) => (
              <li key={line.title}>
                <Badge kind={STATE_KIND[line.state] ?? 'info'}>{line.title}</Badge>{' '}
                <span className="small">{line.detail}</span>
              </li>
            ))}
          </ul>
          <div className="grid2">
            <PairImage job={job} role={`before_${index}`} label={t('Оригінал')} />
            <PairImage job={job} role={`after_${index}`} label={t('Новий макет')} />
          </div>
        </section>
      ))}
    </>
  );
}

/**
 * The top of a layout-to-layout pair: how much of the page stayed the same and, in words, what changed —
 * the important first (text, barcode, size, pictures), then the minor (colours, lines).
 */
function Similarity({ pair }: { pair: LayoutPair }) {
  const sim = pair.similarity;
  if (!sim) return null;
  const main = pair.headline?.main ?? [];
  const minor = pair.headline?.minor ?? [];
  const tone = (value: number) => (value >= 99.5 ? 'ok' : value >= 90 ? 'warn' : 'danger');
  return (
    <div className="layout-similarity">
      <div className={`layout-similarity-big ${tone(sim.text)}`}>
        <b>{pct(sim.text)}</b>
        <span className="small">{t('Текст')}</span>
      </div>
      <div className={`layout-similarity-big ${tone(sim.images)}`}>
        <b>{pct(sim.images)}</b>
        <span className="small">{t('Зображення')}</span>
      </div>
      <div className="layout-similarity-text">
        <div>
          <b>{t('Головне')}:</b> {main.length ? main.join(', ') : t('змін немає')}
        </div>
        {minor.length > 0 && (
          <div className="muted">
            <b>{t('Дрібніше')}:</b> {minor.join(', ')}
          </div>
        )}
        <div className="muted small">
          {t(
            'Відсоток — частка сторінки, де текст чи зображення не змінилися; колір фону й елементів у відсоток не входить. Кількість «місць» — скільки ділянок обведено рамками на новому макеті.',
          )}
        </div>
      </div>
    </div>
  );
}

/** Reference check: findings (allergens, typos, Latin letters…) and what changed in a new version. */
export function ReferenceView({ job }: { job: JobDetail }) {
  const result = job.result as unknown as ReferenceResult;
  const findings = (list: ReferenceResult['findings']) =>
    list.length === 0 ? (
      <p className="muted">{t('Зауважень немає.')}</p>
    ) : (
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>{t('Що')}</th>
              <th>{t('Текст')}</th>
              <th>{t('Пояснення')}</th>
            </tr>
          </thead>
          <tbody>
            {list.map((f, i) => (
              <tr key={`${f.kind}-${f.text}-${i}`}>
                <td>
                  <Badge kind="warn">{f.kind_title}</Badge>
                </td>
                <td>
                  <code>{f.text}</code>
                </td>
                <td className="small">{f.message}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    );
  return (
    <>
      <p className="muted">{result.summary}</p>
      {result.warnings.length > 0 && (
        <div className="box warn">
          <ul>
            {result.warnings.map((w) => (
              <li key={w}>{w}</li>
            ))}
          </ul>
        </div>
      )}
      <h3>{result.name}</h3>
      {findings(result.findings)}
      {result.changes && (
        <>
          <h3>{t('Що змінилося в «{{name}}»', { name: result.new_name ?? '' })}</h3>
          {result.changes.length === 0 ? (
            <p className="muted">{t('Тексти однакові.')}</p>
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>{t('Зміна')}</th>
                    <th>{t('Було')}</th>
                    <th>{t('Стало')}</th>
                  </tr>
                </thead>
                <tbody>
                  {result.changes.map((c, i) => (
                    <tr key={`${c.kind}-${i}`}>
                      <td>
                        {c.title}
                        {c.flags.length > 0 && <div className="muted small">{c.flags.join(', ')}</div>}
                      </td>
                      <td>
                        <del>{c.before}</del>
                      </td>
                      <td>
                        <ins>{c.after}</ins>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {result.new_findings && (
            <>
              <h3>{t('Зауваження до нового еталона')}</h3>
              {findings(result.new_findings)}
            </>
          )}
        </>
      )}
    </>
  );
}

/** Translation: original and Ukrainian text block by block, with the model's own quality estimate. */
export function TranslateView({ job }: { job: JobDetail }) {
  const result = job.result as unknown as TranslateResult;
  return (
    <>
      <p>
        {t('Мова оригіналу')}: <b>{result.language_name}</b>
        {result.quality_title && <span className="muted"> · {result.quality_title}</span>}
      </p>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>{t('Розділ')}</th>
              <th>{t('Оригінал')}</th>
              <th>{t('Українською')}</th>
            </tr>
          </thead>
          <tbody>
            {result.blocks.map((b, i) => (
              <tr key={`${b.section}-${i}`}>
                <td className="small">{b.section_title}</td>
                <td className="pre-line">{b.original}</td>
                <td className="pre-line">
                  {b.translated}
                  {b.quality_title && <div className="muted small">{b.quality_title}</div>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}
