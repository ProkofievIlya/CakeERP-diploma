import { zodResolver } from '@hookform/resolvers/zod';
import { useForm } from 'react-hook-form';
import { ApiError } from '../api/client';
import { useDictionaries, useSave } from '../api/hooks';
import type { Ingredient } from '../api/types';
import { Field } from '../components/Field';
import { Modal } from '../components/Modal';
import { ingredientSchema, type IngredientForm } from '../lib/schemas';
import { editDecimal } from '../lib/format';
import { t } from '../lib/i18n';
import { IngredientOnec } from './IngredientOnec';

export function IngredientFormModal({ item, onClose }: { item: Ingredient | null; onClose: () => void }) {
  const dict = useDictionaries();
  const save = useSave<Ingredient>('ingredients');
  const {
    register,
    handleSubmit,
    setError,
    formState: { errors, isSubmitting },
  } = useForm<IngredientForm>({
    resolver: zodResolver(ingredientSchema),
    defaultValues: {
      name: item?.name ?? '',
      kind: item?.kind ?? 'RAW',
      unit: (item?.unit as IngredientForm['unit']) ?? 'kg',
      unit_mass_g: editDecimal(item?.unit_mass_g),
      waste_pct: editDecimal(item?.waste_pct) || '0',
      allergens: item?.allergens ?? [],
      allergens_verified: item?.allergens_verified ?? false,
      storage: item?.storage ?? '',
      protein: editDecimal(item?.protein),
      fat: editDecimal(item?.fat),
      carbs: editDecimal(item?.carbs),
      fiber: editDecimal(item?.fiber),
      dry_matter_pct: editDecimal(item?.dry_matter_pct),
      sugar_pct: editDecimal(item?.sugar_pct),
      sat_fat: editDecimal(item?.sat_fat),
      salt: editDecimal(item?.salt),
      composition: item?.composition ?? '',
      label_name: item?.label_name ?? '',
    },
  });

  const onSubmit = handleSubmit(async (v) => {
    const empty = (x: string) => x || null;
    const data = {
      ...v,
      unit_mass_g: empty(v.unit_mass_g),
      waste_pct: v.waste_pct || '0',
      protein: empty(v.protein),
      fat: empty(v.fat),
      carbs: empty(v.carbs),
      fiber: empty(v.fiber),
      dry_matter_pct: empty(v.dry_matter_pct),
      sugar_pct: empty(v.sugar_pct),
      sat_fat: empty(v.sat_fat),
      salt: empty(v.salt),
    };
    try {
      await save.mutateAsync({ id: item?.id ?? null, data: data as Partial<Ingredient> });
      onClose();
    } catch (e) {
      if (e instanceof ApiError) {
        const fe = e.fieldErrors();
        Object.entries(fe).forEach(([k, m]) => setError(k as keyof IngredientForm, { message: m }));
        if (!Object.keys(fe).length) setError('root', { message: e.message });
      }
    }
  });

  return (
    <Modal title={item ? t('Редагування: {{name}}', { name: item.name }) : t('Нова позиція')} onClose={onClose}>
      <form onSubmit={onSubmit} className="form" noValidate>
        <Field label={t('Найменування')} error={errors.name?.message}>
          <input {...register('name')} />
        </Field>
        <div className="row">
          <Field label={t('Вид')}>
            <select {...register('kind')}>
              <option value="RAW">{t('Сировина')}</option>
              <option value="PACK">{t('Пакування')}</option>
            </select>
          </Field>
          <Field label={t('Одиниця')}>
            <select {...register('unit')}>
              {Object.entries(dict.data?.units ?? { kg: 'кг' }).map(([k, v]) => (
                <option key={k} value={k}>
                  {v}
                </option>
              ))}
            </select>
          </Field>
          <Field label={t('Маса одиниці, г')} error={errors.unit_mass_g?.message}>
            <input inputMode="decimal" {...register('unit_mass_g')} />
          </Field>
          <Field label={t('Відходи, %')} error={errors.waste_pct?.message}>
            <input inputMode="decimal" {...register('waste_pct')} />
          </Field>
        </div>
        <fieldset>
          <legend>{t('Показники на 100 г')}</legend>
          <div className="row">
            {(
              [
                ['protein', 'Білки, г'],
                ['fat', 'Жири, г'],
                ['sat_fat', 'у т. ч. насичені, г'],
                ['carbs', 'Вуглеводи, г'],
                ['fiber', 'Клітковина, г'],
                ['dry_matter_pct', 'Сухі речовини, %'],
                ['sugar_pct', 'Цукор, %'],
                ['salt', 'Сіль, г'],
              ] as const
            ).map(([name, label]) => (
              <Field key={name} label={t(label)} error={errors[name]?.message}>
                <input inputMode="decimal" {...register(name)} />
              </Field>
            ))}
          </div>
          <p className="muted small">
            {t('Сухі речовини потрібні для вологості й часток жиру та цукру на СР у техкарті. Вода — 0 %.')}
          </p>
        </fieldset>
        <Field label={t('Назва для етикетки')} error={errors.label_name?.message}>
          <input
            placeholder={item?.label_name_suggestion || t('Порожньо — найменування без тари й фасування')}
            {...register('label_name')}
          />
        </Field>
        <Field label={t('Склад (компоненти)')} error={errors.composition?.message}>
          <textarea rows={2} placeholder={t('Як на етикетці постачальника, через кому')} {...register('composition')} />
        </Field>
        <fieldset>
          <legend>{t('Алергени')}</legend>
          <div className="checks">
            {Object.entries(dict.data?.allergens ?? {}).map(([k, v]) => (
              <label key={k}>
                <input type="checkbox" value={k} {...register('allergens')} /> {v}
              </label>
            ))}
          </div>
          <label className="inline">
            <input type="checkbox" {...register('allergens_verified')} />{' '}
            {t('Алергени перевірено технологом (зокрема, що їх немає)')}
          </label>
        </fieldset>
        <Field label={t('Умови зберігання')} error={errors.storage?.message}>
          <input {...register('storage')} />
        </Field>
        {item && <IngredientOnec item={item} />}
        {errors.root && <div className="error">{errors.root.message}</div>}
        <footer>
          <button type="button" className="secondary" onClick={onClose}>
            {t('Скасувати')}
          </button>
          <button type="submit" disabled={isSubmitting}>
            {t('Зберегти')}
          </button>
        </footer>
      </form>
    </Modal>
  );
}
