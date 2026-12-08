import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { api, ApiError } from '../../api/client';
import type { Schema } from '../../api/types';
import { useAuth } from '../../auth/useAuth';
import { useToast } from '../../components/toast';
import { Badge } from '../../components/ui';
import { t } from '../../lib/i18n';
import { DownloadMenu } from '../../components/DownloadMenu';

type TechCard = Schema<'TechCardData'>;
type Toxic = Schema<'TechToxic'>;
type Extra = { title: string; tolerance: string; values: Record<string, string> };

/** Number from the API ("0.0270") for the table: comma, no trailing zeros, empty for zero. */
const kg = (v: string | null | undefined) => (v && Number(v) !== 0 ? String(Number(v)).replace('.', ',') : '');

function Matrix({ m }: { m: TechCard['matrix'] }) {
  return (
    <div className="table-wrap">
      <table className="small">
        <thead>
          <tr>
            <th>№</th>
            <th>{t('Сировина')}</th>
            <th className="r">{t('СР, %')}</th>
            {m.columns.map((c) => (
              <th key={c.title} className="r">
                {c.title}
              </th>
            ))}
            <th className="r">{t('У натурі')}</th>
            <th className="r">{t('У сухих')}</th>
            <th className="r">{t('Жир, факт')}</th>
            <th className="r">{t('Цукор, факт')}</th>
          </tr>
        </thead>
        <tbody>
          {m.rows.map((r, i) => (
            <tr key={r.ingredient}>
              <td>{i + 1}</td>
              <td>{r.name}</td>
              <td className={r.dry_pct == null ? 'r warn' : 'r'}>{r.dry_pct == null ? '—' : kg(r.dry_pct) || '0'}</td>
              {r.by_column_kg.map((v, j) => (
                <td key={j} className="r">
                  {kg(v)}
                </td>
              ))}
              <td className="r">{kg(r.total_kg)}</td>
              <td className="r">{r.dry_kg == null ? '—' : kg(r.dry_kg)}</td>
              <td className="r">{kg(r.fat_kg)}</td>
              <td className="r">{kg(r.sugar_kg)}</td>
            </tr>
          ))}
          <tr className="total">
            <td />
            <td>{t('Разом')}</td>
            <td />
            {m.column_totals_kg.map((v, j) => (
              <td key={j} className="r">
                {kg(v)}
              </td>
            ))}
            <td className="r">{kg(m.total_kg)}</td>
            <td className="r">{m.dry_kg == null ? '—' : kg(m.dry_kg)}</td>
            <td className="r">{kg(m.fat_kg)}</td>
            <td className="r">{kg(m.sugar_kg)}</td>
          </tr>
          <tr className="total">
            <td />
            <td>{t('Вихід готового виробу')}</td>
            <td />
            {m.columns.map((c) => (
              <td key={c.title} className="r">
                {kg(c.output_kg)}
              </td>
            ))}
            <td className="r">{kg(m.yield_kg)}</td>
            <td colSpan={3} />
          </tr>
        </tbody>
      </table>
      <p className="muted small">
        {t('Кг на партію, нетто в момент закладки. Жир на СР: {{fat}} %, цукор на СР: {{sugar}} %.', {
          fat: kg(m.fat_on_dry_pct) || '—',
          sugar: kg(m.sugar_on_dry_pct) || '—',
        })}
      </p>
    </div>
  );
}

function Form({ id, data }: { id: string; data: TechCard }) {
  const toast = useToast();
  const qc = useQueryClient();
  const canEdit = useAuth().can('recipe.edit');
  const [number, setNumber] = useState(data.number);
  // only the technologist's own values are kept; an empty field shows the computed or typical value
  const [org, setOrg] = useState<Record<string, string>>(() =>
    Object.fromEntries(data.organoleptic.map((x) => [x.key, x.auto ? '' : x.value])),
  );
  const [tolerance, setTolerance] = useState<Record<string, string>>(() =>
    Object.fromEntries(data.physchem.rows.map((r) => [r.key ?? '', r.tolerance])),
  );
  const [values, setValues] = useState<Record<string, Record<string, string>>>(() =>
    Object.fromEntries(
      data.physchem.rows.map((r) => [
        r.key ?? '',
        Object.fromEntries(Object.entries(r.values).map(([col, v]) => [col, v === (r.computed ?? {})[col] ? '' : v])),
      ]),
    ),
  );
  const [extra, setExtra] = useState<Extra[]>(() => data.physchem.extra.map((x) => ({ ...x, values: x.values })));
  const [micro, setMicro] = useState<Record<string, string>>(() =>
    Object.fromEntries(data.micro.map((x) => [x.key, x.value])),
  );
  const [toxic, setToxic] = useState<Toxic[]>(data.toxic);
  const [myco, setMyco] = useState(data.mycotoxins);
  const cols = data.physchem.columns;
  const save = useMutation({
    mutationFn: () =>
      api<TechCard>(`/recipes/${id}/tech-card-data/`, {
        method: 'PUT',
        body: JSON.stringify({
          number,
          organoleptic: org,
          physchem: { tolerance, values, extra },
          micro,
          toxic,
          mycotoxins: myco,
        }),
      }),
    onSuccess: (d) => {
      qc.setQueryData(['recipes', id, 'tech-card'], d);
      toast(t('Техкарту збережено'));
    },
    onError: (e: unknown) => toast(e instanceof ApiError ? e.message : String(e), 'error'),
  });
  return (
    <div className="card">
      <div className="page-title-row">
        <h2>{t('Технологічна карта')}</h2>
        <DownloadMenu doc={`/recipes/${id}/tech-card/`} name="tekhkarta" />
      </div>
      <label className="field">
        <span>{t('Рецептура №')}</span>
        <input value={number} disabled={!canEdit} onChange={(e) => setNumber(e.target.value)} />
      </label>
      <h3>{t('Рецептура: сировина × напівфабрикати')}</h3>
      <Matrix m={data.matrix} />

      <h3>{t('1. Характеристика виробу')}</h3>
      {data.organoleptic.map((x) => (
        <label className="field" key={x.key}>
          <span>
            {t(x.title)} {x.auto && x.value && <Badge kind="info">{t('типове')}</Badge>}
          </span>
          <input
            disabled={!canEdit}
            placeholder={x.auto ? x.value : ''}
            value={org[x.key] ?? ''}
            onChange={(e) => setOrg({ ...org, [x.key]: e.target.value })}
          />
        </label>
      ))}

      <h3>{t('2. Фізико-хімічні показники')}</h3>
      <p className="muted small">{t('Порожня клітинка — розраховане значення (сірим).')}</p>
      <div className="table-wrap">
        <table className="small">
          <thead>
            <tr>
              <th>{t('Показник')}</th>
              <th>{t('Допуск')}</th>
              {cols.map((c) => (
                <th key={c.key}>{c.title}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {data.physchem.rows.map((r) => {
              const key = r.key ?? '';
              return (
                <tr key={key}>
                  <td>{r.title}</td>
                  <td>
                    <input
                      aria-label={t('Допуск: {{name}}', { name: r.title })}
                      disabled={!canEdit}
                      size={5}
                      value={tolerance[key] ?? ''}
                      onChange={(e) => setTolerance({ ...tolerance, [key]: e.target.value })}
                    />
                  </td>
                  {cols.map((c) => (
                    <td key={c.key}>
                      <input
                        aria-label={`${r.title}: ${c.title}`}
                        disabled={!canEdit}
                        size={6}
                        placeholder={(r.computed ?? {})[c.key] || '—'}
                        value={values[key]?.[c.key] ?? ''}
                        onChange={(e) => setValues({ ...values, [key]: { ...values[key], [c.key]: e.target.value } })}
                      />
                    </td>
                  ))}
                </tr>
              );
            })}
            {extra.map((x, i) => (
              <tr key={i}>
                <td>
                  <input
                    aria-label={t('Показник')}
                    disabled={!canEdit}
                    value={x.title}
                    onChange={(e) => setExtra(extra.map((y, j) => (j === i ? { ...y, title: e.target.value } : y)))}
                  />
                </td>
                <td>
                  <input
                    aria-label={t('Допуск')}
                    disabled={!canEdit}
                    size={5}
                    value={x.tolerance}
                    onChange={(e) => setExtra(extra.map((y, j) => (j === i ? { ...y, tolerance: e.target.value } : y)))}
                  />
                </td>
                {cols.map((c) => (
                  <td key={c.key}>
                    <input
                      aria-label={`${x.title}: ${c.title}`}
                      disabled={!canEdit}
                      size={6}
                      value={x.values[c.key] ?? ''}
                      onChange={(e) =>
                        setExtra(
                          extra.map((y, j) =>
                            j === i ? { ...y, values: { ...y.values, [c.key]: e.target.value } } : y,
                          ),
                        )
                      }
                    />
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {canEdit && (
        <button
          type="button"
          className="link"
          onClick={() => setExtra([...extra, { title: '', tolerance: '', values: {} }])}
        >
          {t('+ Показник (наприклад, сорбінова кислота)')}
        </button>
      )}

      <h3>{t('3. Мікробіологічні показники')}</h3>
      {data.micro.map((x) => (
        <label className="field" key={x.key}>
          <span>{t(x.title)}</span>
          <input
            disabled={!canEdit}
            value={micro[x.key] ?? ''}
            onChange={(e) => setMicro({ ...micro, [x.key]: e.target.value })}
          />
        </label>
      ))}

      <h3>{t('4. Токсичні елементи')}</h3>
      <div className="table-wrap">
        <table className="small">
          <thead>
            <tr>
              <th>{t('Елемент')}</th>
              <th>{t('Допустимий рівень, мг/кг')}</th>
              <th>{t('Метод контролю')}</th>
            </tr>
          </thead>
          <tbody>
            {toxic.map((x, i) => (
              <tr key={i}>
                {(['name', 'level', 'method'] as const).map((k) => (
                  <td key={k}>
                    <input
                      aria-label={`${x.name}: ${k}`}
                      disabled={!canEdit}
                      value={x[k]}
                      onChange={(e) => setToxic(toxic.map((y, j) => (j === i ? { ...y, [k]: e.target.value } : y)))}
                    />
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <label className="field">
        <span>{t('5. Мікотоксини й пестициди')}</span>
        <textarea rows={3} disabled={!canEdit} value={myco} onChange={(e) => setMyco(e.target.value)} />
      </label>

      <h3>{t('6. Енергетична цінність у 100 г')}</h3>
      <p>
        {t('Білки {{p}} г, жири {{f}} г, вуглеводи {{c}} г; {{kcal}} ккал / {{kj}} кДж', {
          p: String(data.energy.protein),
          f: String(data.energy.fat),
          c: String(data.energy.carbs),
          kcal: String(data.energy.kcal),
          kj: String(data.energy.kj),
        })}
      </p>
      {canEdit && (
        <button type="button" disabled={save.isPending} onClick={() => save.mutate()}>
          {t('Зберегти')}
        </button>
      )}
    </div>
  );
}

/** Tab "Техкарта" of the recipe card: the technologist's form (organoleptic, physico-chemical norms with
 * tolerances, microbiology, toxic elements, energy value) and the PDF. */
export default function TechCardTab({ id }: { id: string }) {
  const { data, error } = useQuery({
    queryKey: ['recipes', id, 'tech-card'],
    queryFn: () => api<TechCard>(`/recipes/${id}/tech-card-data/`),
  });
  if (error) return <div className="error">{error.message}</div>;
  if (!data) return <div className="muted">{t('Завантаження…')}</div>;
  return <Form key={JSON.stringify(data)} id={id} data={data} />;
}
