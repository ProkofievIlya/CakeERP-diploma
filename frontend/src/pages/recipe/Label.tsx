import { useQuery } from '@tanstack/react-query';
import { api } from '../../api/client';
import type { Schema } from '../../api/types';
import { useToast } from '../../components/toast';
import { Badge } from '../../components/ui';
import { num } from '../../lib/format';
import { t } from '../../lib/i18n';

type Label = Schema<'Label'>;

/** Tab "Етикетка" of a product's card: the label text from the recipe, barcode, net mass, composition by
 * descending mass with allergens. */
export default function LabelTab({ id }: { id: string }) {
  const toast = useToast();
  const { data: l, error } = useQuery({
    queryKey: ['recipes', id, 'label'],
    queryFn: () => api<Label>(`/recipes/${id}/label/`),
  });
  if (error) return <div className="error">{error.message}</div>;
  if (!l) return <div className="muted">{t('Завантаження…')}</div>;
  const copy = async () => {
    await navigator.clipboard.writeText(l.text);
    toast(t('Текст етикетки скопійовано'));
  };
  return (
    <div className="card">
      <div className="page-title-row">
        <h2>{t('Етикетка')}</h2>
        <button type="button" onClick={copy}>
          {t('Копіювати текст')}
        </button>
      </div>
      <dl className="kv">
        <dt>{t('Штрихкод')}</dt>
        <dd>
          {l.ean ? (
            <>
              <code>{l.ean}</code>{' '}
              <Badge kind={l.ean_valid ? 'ok' : 'danger'}>
                {l.ean_valid ? t('контрольна цифра вірна') : t('контрольна цифра невірна')}
              </Badge>
            </>
          ) : (
            <span className="muted">{t('немає (приходить з 1С)')}</span>
          )}
        </dd>
        <dt>{t('Маса нетто')}</dt>
        <dd>{l.mass_g ? `${l.mass_g} ${t('г')}` : '—'}</dd>
      </dl>
      {l.issues.length > 0 && (
        <div className="box warn">
          <ul>
            {l.issues.map((i) => (
              <li key={i}>{i}</li>
            ))}
          </ul>
        </div>
      )}
      <h3>{t('Склад за спаданням маси')}</h3>
      <table>
        <thead>
          <tr>
            <th>{t('Складник')}</th>
            <th className="r">{t('Частка, %')}</th>
          </tr>
        </thead>
        <tbody>
          {l.composition.map((p) => (
            <tr key={p.ingredient}>
              <td>
                {p.allergen ? <b>{p.name}</b> : p.name}
                {p.components && <span className="muted"> ({p.components})</span>}
                {p.name_suggested && (
                  <span className="muted small" title={t('Назву для етикетки не задано: взято назву з 1С без тари')}>
                    {' '}
                    · {t('назва з 1С')}
                  </span>
                )}
                {p.allergen && <Badge kind="warn">{t('алерген')}</Badge>}
              </td>
              <td className="r">{num(p.share_pct, 1)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <h3>{t('Текст для етикетки')}</h3>
      <pre className="label-text">{l.text}</pre>
      {!l.nutrition_complete && <p className="muted small">{t('Харчова цінність неповна.')}</p>}
    </div>
  );
}
