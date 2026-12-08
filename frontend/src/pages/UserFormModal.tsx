import { zodResolver } from '@hookform/resolvers/zod';
import { useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { useForm, useWatch } from 'react-hook-form';
import { ApiError, patch, post } from '../api/client';
import { useDictionaries } from '../api/hooks';
import type { User } from '../api/types';
import { useAuth } from '../auth/useAuth';
import { AvatarEditor } from '../components/AvatarEditor';
import { Field } from '../components/Field';
import { Modal } from '../components/Modal';
import { PasswordStrength } from '../components/PasswordStrength';
import { useToast } from '../components/toast';
import { t } from '../lib/i18n';
import { newPassword, userSchema, type UserForm } from '../lib/schemas';

/** Administrator's form: a new user (with a starting password) or an existing one (data, role, access). */
export function UserFormModal({ user, onClose }: { user: User | null; onClose: () => void }) {
  const qc = useQueryClient();
  const toast = useToast();
  const { me } = useAuth();
  const roles = useDictionaries().data?.roles ?? {};
  const self = !!user && user.id === me?.id;
  const [resetPwd, setResetPwd] = useState('');
  const [resetErr, setResetErr] = useState('');
  const {
    register,
    handleSubmit,
    setError,
    control,
    formState: { errors, isSubmitting },
  } = useForm<UserForm>({
    resolver: zodResolver(user ? userSchema : userSchema.extend({ password: newPassword })),
    defaultValues: {
      username: user?.username ?? '',
      last_name: user?.last_name ?? '',
      first_name: user?.first_name ?? '',
      patronymic: user?.patronymic ?? '',
      email: user?.email ?? '',
      phone: user?.phone ?? '',
      position: user?.position ?? '',
      role: user?.role ?? 'VIEWER',
      is_active: user?.is_active ?? true,
      email_notifications: user?.email_notifications ?? true,
      password: '',
    },
  });
  const pwd = useWatch({ control, name: 'password' });

  const onSubmit = handleSubmit(async ({ password, ...v }) => {
    try {
      if (user) await patch<User>(`/users/${user.id}/`, v);
      else await post<User>('/users/', { ...v, password });
      await qc.invalidateQueries({ queryKey: ['users'] });
      if (self) await qc.invalidateQueries({ queryKey: ['me'] });
      toast(user ? t('Зміни збережено') : t('Користувача створено'), 'ok');
      onClose();
    } catch (e) {
      if (!(e instanceof ApiError)) throw e;
      const fe = e.fieldErrors();
      Object.entries(fe).forEach(([k, m]) => setError(k as keyof UserForm, { message: m }));
      if (!Object.keys(fe).length) setError('root', { message: e.message });
    }
  });

  // a worker who lost the phone: sign-in with the password only until they turn it on again
  const [totpOn, setTotpOn] = useState(!!user?.totp_enabled);
  const resetTotp = async () => {
    try {
      await post(`/users/${user!.id}/totp-reset/`);
      setTotpOn(false);
      await qc.invalidateQueries({ queryKey: ['users'] });
      toast(t('Двофакторний вхід скинуто: працівник входить лише паролем, доки не ввімкне його знову.'), 'ok');
    } catch (e) {
      setResetErr(e instanceof Error ? e.message : String(e));
    }
  };

  const setPassword = async () => {
    const check = newPassword.safeParse(resetPwd);
    if (!check.success) return setResetErr(t(check.error.issues[0].message));
    try {
      await post(`/users/${user!.id}/password/`, { password: resetPwd });
      setResetPwd('');
      setResetErr('');
      toast(t('Новий пароль задано. Передайте його працівнику особисто.'), 'ok');
    } catch (e) {
      setResetErr(e instanceof Error ? e.message : String(e));
    }
  };

  return (
    <Modal title={user ? t('Користувач: {{name}}', { name: user.full_name }) : t('Новий користувач')} onClose={onClose}>
      {user && (
        <div className="avatar-row">
          <AvatarEditor name={user.full_name} url={user.avatar_url} userId={user.id} size={72} />
        </div>
      )}
      <form onSubmit={onSubmit} className="form" noValidate>
        <div className="row">
          <Field label={t('Прізвище')} error={errors.last_name?.message}>
            <input {...register('last_name')} />
          </Field>
          <Field label={t("Ім'я")} error={errors.first_name?.message}>
            <input {...register('first_name')} />
          </Field>
          <Field label={t('По батькові')} error={errors.patronymic?.message}>
            <input {...register('patronymic')} />
          </Field>
        </div>
        <div className="row">
          <Field label={t('Email')} error={errors.email?.message}>
            <input type="email" {...register('email')} />
          </Field>
          <Field label={t('Телефон')} error={errors.phone?.message}>
            <input type="tel" {...register('phone')} />
          </Field>
          <Field label={t('Посада')} error={errors.position?.message}>
            <input {...register('position')} />
          </Field>
        </div>
        <div className="row">
          <Field label={t('Логін')} error={errors.username?.message}>
            <input {...register('username')} autoComplete="off" />
          </Field>
          <Field label={t('Роль')} error={errors.role?.message}>
            <select {...register('role')} disabled={self}>
              {Object.entries(roles).map(([k, name]) => (
                <option key={k} value={k}>
                  {name}
                </option>
              ))}
            </select>
          </Field>
          {!user && (
            <Field label={t('Початковий пароль')} error={errors.password?.message}>
              <input type="password" {...register('password')} autoComplete="new-password" />
            </Field>
          )}
        </div>
        {!user && <PasswordStrength value={pwd} />}
        <label className="switch-row">
          <input type="checkbox" {...register('is_active')} disabled={self} />
          <span>
            {t('Активний')}
            <small className="muted" style={{ display: 'block' }}>
              {self
                ? t('Себе деактивувати чи змінити собі роль не можна')
                : t('Деактивований працівник не може увійти, але лишається в журналі дій і документах')}
            </small>
          </span>
        </label>
        <label className="switch-row">
          <input type="checkbox" {...register('email_notifications')} />
          <span>{t('Важливі сповіщення на email')}</span>
        </label>
        {errors.root && <div className="error">{errors.root.message}</div>}
        <footer>
          <button type="button" className="secondary" onClick={onClose}>
            {t('Скасувати')}
          </button>
          <button type="submit" disabled={isSubmitting}>
            {isSubmitting ? t('Збереження…') : user ? t('Зберегти') : t('Створити')}
          </button>
        </footer>
      </form>
      {user && (
        <div className="form reset-pwd">
          <hr />
          <Field label={t('Задати новий пароль')} error={resetErr || undefined}>
            <input
              type="password"
              value={resetPwd}
              autoComplete="new-password"
              onChange={(e) => setResetPwd(e.target.value)}
            />
          </Field>
          <PasswordStrength value={resetPwd} />
          <footer>
            <button type="button" className="secondary" disabled={!resetPwd} onClick={() => void setPassword()}>
              {t('Задати пароль')}
            </button>
          </footer>
          {totpOn && (
            <footer>
              <span className="muted small">{t('Двофакторний вхід увімкнено.')}</span>
              <button type="button" className="secondary" onClick={() => void resetTotp()}>
                {t('Скинути двофакторний вхід')}
              </button>
            </footer>
          )}
        </div>
      )}
    </Modal>
  );
}
