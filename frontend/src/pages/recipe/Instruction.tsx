import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { api, ApiError } from '../../api/client';
import type { Schema } from '../../api/types';
import { useAuth } from '../../auth/useAuth';
import { useToast } from '../../components/toast';
import { Badge } from '../../components/ui';
import { t } from '../../lib/i18n';
import { DownloadMenu } from '../../components/DownloadMenu';

type Instruction = Schema<'Instruction'>;

/** Tab "Інструкція (ТІ)" of a product's card: the technologist writes own text, the rest comes from the
 * recipe, composition and quality figures. */
export default function InstructionTab({ id }: { id: string }) {
  const { data, error } = useQuery({
    queryKey: ['recipes', id, 'instruction'],
    queryFn: () => api<Instruction>(`/recipes/${id}/instruction/`),
  });
  if (error) return <div className="error">{error.message}</div>;
  if (!data) return <div className="muted">{t('Завантаження…')}</div>;
  return <InstructionForm key={JSON.stringify(data)} id={id} data={data} />;
}

function InstructionForm({ id, data }: { id: string; data: Instruction }) {
  const toast = useToast();
  const qc = useQueryClient();
  const canEdit = useAuth().can('recipe.edit');
  const [number, setNumber] = useState(data.number);
  // only the technologist's own text is edited; an auto-filled section stays empty until changed
  const [texts, setTexts] = useState<Record<string, string>>(() =>
    Object.fromEntries(data.sections.map((s) => [s.key, s.auto ? '' : s.text])),
  );
  const save = useMutation({
    mutationFn: () =>
      api<Instruction>(`/recipes/${id}/instruction/`, {
        method: 'PUT',
        body: JSON.stringify({ number, sections: texts }),
      }),
    onSuccess: (d) => {
      qc.setQueryData(['recipes', id, 'instruction'], d);
      toast(t('Інструкцію збережено'));
    },
    onError: (e: unknown) => toast(e instanceof ApiError ? e.message : String(e), 'error'),
  });
  return (
    <div className="card">
      <div className="page-title-row">
        <h2>{t('Технологічна інструкція')}</h2>
        <DownloadMenu doc={`/recipes/${id}/instruction-pdf/`} name="ti" />
      </div>
      <label className="field">
        <span>{t('Номер ТІ')}</span>
        <input value={number} disabled={!canEdit} onChange={(e) => setNumber(e.target.value)} />
      </label>
      {data.sections.map((s, i) => (
        <label className="field" key={s.key}>
          <span>
            {i + 1}. {s.title} {s.auto && <Badge kind="info">{t('з рецептури')}</Badge>}
          </span>
          <textarea
            rows={4}
            disabled={!canEdit}
            placeholder={s.auto ? s.text : ''}
            value={texts[s.key] ?? ''}
            onChange={(e) => setTexts({ ...texts, [s.key]: e.target.value })}
          />
        </label>
      ))}
      <p className="muted small">
        {t('Порожній розділ програма заповнює з рецептури (сірий текст) — у PDF він теж потрапить.')}
      </p>
      {canEdit && (
        <button type="button" disabled={save.isPending} onClick={() => save.mutate()}>
          {t('Зберегти')}
        </button>
      )}
    </div>
  );
}
