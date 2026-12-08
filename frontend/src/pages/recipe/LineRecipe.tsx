import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { Link } from 'react-router-dom';
import { api, qs } from '../../api/client';
import type { Schema } from '../../api/types';
import { num } from '../../lib/format';
import { t } from '../../lib/i18n';
import { DownloadMenu } from '../../components/DownloadMenu';

type LineRecipe = Schema<'LineRecipe'>;
type By = 'target_kg' | 'pcs';

function Sheet({ id, by, value }: { id: string; by: By; value: string }) {
  const params = qs({ [by]: value || undefined });
  const { data, error } = useQuery({
    queryKey: ['recipes', id, 'line-recipe', params],
    queryFn: () => api<LineRecipe>(`/recipes/${id}/line-recipe/${params}`),
  });
  if (error) return <div className="error">{error.message}</div>;
  if (!data) return <div className="muted">{t('Завантаження…')}</div>;
  return (
    <div className="card">
      <div className="page-title-row">
        <h2>{t('Заміс {{kg}} кг', { kg: num(data.target_kg, 3) })}</h2>
        <DownloadMenu doc={`/recipes/${id}/line-recipe-pdf/${params}`} label={t('Для лінії')} name="robocha" />
      </div>
      {data.sections.map((s, i) => (
        <section key={s.recipe}>
          <h3>
            {i + 1}. <Link to={`/recipes/${s.recipe}`}>{s.name}</Link>{' '}
            <span className="muted small">
              {t('потрібно {{kg}} кг · коефіцієнт {{k}}', { kg: num(s.need_kg, 3), k: num(s.k, 4) })}
            </span>
          </h3>
          <table>
            <thead>
              <tr>
                <th>{t('Сировина / НФ')}</th>
                <th className="r">{t('Кількість')}</th>
                <th>{t('Од.')}</th>
              </tr>
            </thead>
            <tbody>
              {s.lines.map((ln, j) => (
                <tr key={`${ln.type}-${ln.ref}-${j}`}>
                  <td>{ln.type === 'SEMI' ? <i>{ln.name}</i> : ln.name}</td>
                  <td className="r">{num(ln.qty, ln.unit === 'kg' ? 3 : 2)}</td>
                  <td>{ln.unit === 'kg' ? t('кг') : t('шт')}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      ))}
    </div>
  );
}

/** Tab "Робоча рецептура" of the recipe card: the batch for the line without prices, each semi-finished
 * product as its own section in the order of preparation. */
export default function LineRecipeTab({ id }: { id: string }) {
  const [by, setBy] = useState<By>('target_kg');
  const [value, setValue] = useState('');
  return (
    <>
      <div className="inline-form card">
        <select aria-label={t('Розрахунок на')} value={by} onChange={(e) => setBy(e.target.value as By)}>
          <option value="target_kg">{t('кг заміса')}</option>
          <option value="pcs">{t('штук виробу')}</option>
        </select>
        <input
          inputMode="decimal"
          aria-label={t('Обсяг заміса')}
          style={{ minWidth: '16rem' }}
          placeholder={t('за замовчуванням — вихід партії')}
          value={value}
          onChange={(e) => setValue(e.target.value.replace(',', '.'))}
        />
      </div>
      <Sheet id={id} by={by} value={value} />
    </>
  );
}
