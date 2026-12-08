import { zodResolver } from '@hookform/resolvers/zod';
import { useQueryClient } from '@tanstack/react-query';
import { KeyRound, Monitor, Moon, ShieldCheck, Sun } from 'lucide-react';
import { useState } from 'react';
import { useForm, useWatch } from 'react-hook-form';
import { ApiError, keepSession, post } from '../api/client';
import type { Me, Schema } from '../api/types';
import { useUpdateMe } from '../api/hooks';
import { chooseLang, chooseTheme } from '../auth/prefs';
import { useAuth } from '../auth/useAuth';
import { AvatarEditor } from '../components/AvatarEditor';
import { Field } from '../components/Field';
import { PasswordStrength } from '../components/PasswordStrength';
import { useToast } from '../components/toast';
import { Badge, PageHeader } from '../components/ui';
import { LANGS, t, useLang, type Lang } from '../lib/i18n';
import { passwordSchema, profileSchema, type PasswordForm, type ProfileForm } from '../lib/schemas';
import { useTheme, type Theme } from '../lib/theme';

/** Puts server field errors on the form; anything else becomes the form's own error. */
function applyErrors<T extends Record<string, unknown>>(
  e: unknown,
  setError: (name: keyof T | 'root', err: { message: string }) => void,
) {
  if (!(e instanceof ApiError)) throw e;
  const fe = e.fieldErrors();
  Object.entries(fe).forEach(([k, m]) => setError(k as keyof T, { message: m }));
  if (!Object.keys(fe).length) setError('root', { message: e.message });
}

function PersonalCard() {
  const { me } = useAuth();
  const save = useUpdateMe();
  const toast = useToast();
  const {
    register,
    handleSubmit,
    setError,
    reset,
    formState: { errors, isSubmitting, isDirty },
  } = useForm<ProfileForm>({
    resolver: zodResolver(profileSchema),
    values: {
      last_name: me?.last_name ?? '',
      first_name: me?.first_name ?? '',
      patronymic: me?.patronymic ?? '',
      email: me?.email ?? '',
      phone: me?.phone ?? '',
      position: me?.position ?? '',
    },
  });
  const onSubmit = handleSubmit(async (v) => {
    try {
      const fresh = await save.mutateAsync(v);
      reset({ ...v, email: fresh.email });
      toast(t('Профіль збережено'), 'ok');
    } catch (e) {
      applyErrors<ProfileForm>(e, setError);
    }
  });
  return (
    <section className="card">
      <div className="card-head">
        <h2>{t('Особисті дані')}</h2>
      </div>
      <form onSubmit={onSubmit} className="form" noValidate>
        <div className="row">
          <Field label={t('Прізвище')} error={errors.last_name?.message}>
            <input {...register('last_name')} autoComplete="family-name" />
          </Field>
          <Field label={t("Ім'я")} error={errors.first_name?.message}>
            <input {...register('first_name')} autoComplete="given-name" />
          </Field>
          <Field label={t('По батькові')} error={errors.patronymic?.message}>
            <input {...register('patronymic')} autoComplete="additional-name" />
          </Field>
        </div>
        <div className="row">
          <Field label={t('Email')} error={errors.email?.message}>
            <input type="email" {...register('email')} autoComplete="email" />
          </Field>
          <Field label={t('Телефон')} error={errors.phone?.message}>
            <input type="tel" {...register('phone')} autoComplete="tel" placeholder="+380 67 123 45 67" />
          </Field>
        </div>
        <Field label={t('Посада')} error={errors.position?.message}>
          <input {...register('position')} autoComplete="organization-title" />
        </Field>
        {errors.root && <div className="error">{errors.root.message}</div>}
        <footer>
          <button type="submit" disabled={isSubmitting || !isDirty}>
            {isSubmitting ? t('Збереження…') : t('Зберегти')}
          </button>
        </footer>
      </form>
    </section>
  );
}

const THEMES: Array<[Theme, string, typeof Sun]> = [
  ['light', 'Світла', Sun],
  ['dark', 'Темна', Moon],
  ['system', 'Як у системі', Monitor],
];

function PrefsCard() {
  const { me } = useAuth();
  const save = useUpdateMe();
  const toast = useToast();
  const theme = useTheme();
  const lang = useLang();
  return (
    <section className="card">
      <div className="card-head">
        <h2>{t('Налаштування')}</h2>
      </div>
      <div className="form">
        <div className="field">
          <span className="label">{t('Мова інтерфейсу')}</span>
          <div className="segmented" role="group" aria-label={t('Мова інтерфейсу')}>
            {(Object.keys(LANGS) as Lang[]).map((k) => (
              <button key={k} type="button" aria-pressed={lang === k} lang={k} onClick={() => chooseLang(k)}>
                {LANGS[k]}
              </button>
            ))}
          </div>
        </div>
        <div className="field">
          <span className="label">{t('Тема оформлення')}</span>
          <div className="segmented" role="group" aria-label={t('Тема оформлення')}>
            {THEMES.map(([k, label, Icon]) => (
              <button key={k} type="button" aria-pressed={theme === k} onClick={() => chooseTheme(k)}>
                <Icon size={15} /> {t(label)}
              </button>
            ))}
          </div>
        </div>
        <label className="switch-row">
          <input
            type="checkbox"
            checked={me?.email_notifications ?? false}
            disabled={save.isPending}
            onChange={(e) =>
              save.mutate({ email_notifications: e.target.checked }, { onError: (err) => toast(err.message, 'error') })
            }
          />
          <span>
            {t('Важливі сповіщення на email')}
            <small className="muted" style={{ display: 'block' }}>
              {me?.email
                ? t('Попередження і термінові сповіщення вашої ролі надходять на {{email}}', { email: me.email })
                : t('Вкажіть email в особистих даних, щоб отримувати листи')}
            </small>
          </span>
        </label>
      </div>
    </section>
  );
}

function PasswordCard() {
  const toast = useToast();
  const {
    register,
    handleSubmit,
    setError,
    reset,
    control,
    formState: { errors, isSubmitting },
  } = useForm<PasswordForm>({
    resolver: zodResolver(passwordSchema),
    defaultValues: { old_password: '', new_password: '', repeat: '' },
  });
  const pwd = useWatch({ control, name: 'new_password' });
  const onSubmit = handleSubmit(async (v) => {
    try {
      // other sessions end on the server; this one continues with the new pair of tokens
      keepSession(
        await post<{ access: string; refresh: string }>('/me/password/', {
          old_password: v.old_password,
          new_password: v.new_password,
        }),
      );
      reset();
      toast(t('Пароль змінено'), 'ok');
    } catch (e) {
      applyErrors<PasswordForm>(e, setError);
    }
  });
  return (
    <section className="card">
      <div className="card-head">
        <h2>
          <KeyRound size={16} /> {t('Зміна пароля')}
        </h2>
      </div>
      <form onSubmit={onSubmit} className="form" noValidate>
        <Field label={t('Поточний пароль')} error={errors.old_password?.message}>
          <input type="password" {...register('old_password')} autoComplete="current-password" />
        </Field>
        <Field label={t('Новий пароль')} error={errors.new_password?.message}>
          <input type="password" {...register('new_password')} autoComplete="new-password" />
        </Field>
        <PasswordStrength value={pwd} />
        <Field label={t('Повторіть новий пароль')} error={errors.repeat?.message}>
          <input type="password" {...register('repeat')} autoComplete="new-password" />
        </Field>
        {errors.root && <div className="error">{errors.root.message}</div>}
        <footer>
          <button type="submit" disabled={isSubmitting}>
            {t('Змінити пароль')}
          </button>
        </footer>
      </form>
    </section>
  );
}

/** Two-factor sign-in (TOTP): QR for an authenticator app, the first code confirms it; off with the password. */
function TwoFactorCard({ enabled }: { enabled: boolean }) {
  const toast = useToast();
  const qc = useQueryClient();
  const [setup, setSetup] = useState<Schema<'TotpSetup'> | null>(null);
  const [code, setCode] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const run = async (fn: () => Promise<void>) => {
    setBusy(true);
    setError('');
    try {
      await fn();
    } catch (e) {
      setError(e instanceof ApiError ? Object.values(e.fieldErrors())[0] || e.message : String(e));
    } finally {
      setBusy(false);
    }
  };
  const start = () => run(async () => setSetup(await post<Schema<'TotpSetup'>>('/me/totp/setup/')));
  const confirm = () =>
    run(async () => {
      qc.setQueryData(['me'], await post<Me>('/me/totp/enable/', { code }));
      setSetup(null);
      setCode('');
      toast(t('Двофакторний вхід увімкнено'), 'ok');
    });
  const disable = () =>
    run(async () => {
      qc.setQueryData(['me'], await post<Me>('/me/totp/disable/', { password }));
      setPassword('');
      toast(t('Двофакторний вхід вимкнено'), 'ok');
    });
  return (
    <section className="card">
      <div className="card-head">
        <h2>
          <ShieldCheck size={16} /> {t('Двофакторний вхід')}
        </h2>
        {enabled && <Badge kind="ok">{t('увімкнено')}</Badge>}
      </div>
      <div className="form">
        {enabled ? (
          <>
            <p className="muted small">
              {t('Вхід паролем потребує ще й коду з телефону. Вхід через Google для вас вимкнено.')}
            </p>
            <Field label={t('Поточний пароль')}>
              <input
                type="password"
                autoComplete="current-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
              />
            </Field>
            {error && <div className="error">{error}</div>}
            <footer>
              <button type="button" className="secondary" disabled={busy || !password} onClick={() => void disable()}>
                {t('Вимкнути')}
              </button>
            </footer>
          </>
        ) : setup ? (
          <>
            <p className="muted small">
              {t(
                'Відскануйте QR-код у Google Authenticator, Microsoft Authenticator чи іншому застосунку й введіть код, який він покаже.',
              )}
            </p>
            <img className="totp-qr" src={setup.qr} alt={t('QR-код для застосунку-автентифікатора')} width={200} />
            <p className="muted small">
              {t('Або введіть ключ вручну')}: <code>{setup.secret}</code>
            </p>
            <Field label={t('Код із застосунку')}>
              <input
                inputMode="numeric"
                autoComplete="one-time-code"
                maxLength={6}
                placeholder="123456"
                value={code}
                onChange={(e) => setCode(e.target.value.replace(/\D/g, ''))}
              />
            </Field>
            {error && <div className="error">{error}</div>}
            <footer>
              <button type="button" disabled={busy || code.length !== 6} onClick={() => void confirm()}>
                {t('Підтвердити й увімкнути')}
              </button>
            </footer>
          </>
        ) : (
          <>
            <p className="muted small">
              {t(
                'Окрім пароля, під час входу знадобиться код із застосунку на телефоні: украдений пароль сам по собі не відкриє програму. Радимо адміністраторам.',
              )}
            </p>
            {error && <div className="error">{error}</div>}
            <footer>
              <button type="button" disabled={busy} onClick={() => void start()}>
                {t('Увімкнути')}
              </button>
            </footer>
          </>
        )}
      </div>
    </section>
  );
}

export default function Profile() {
  const { me } = useAuth();
  if (!me) return null;
  return (
    <>
      <PageHeader title={t('Мій профіль')} sub={t('Особисті дані, фото, мова, тема і пароль')} />
      <section className="card profile-hero">
        <AvatarEditor name={me.full_name} url={me.avatar_url} />
        <div className="meta">
          <h2>{me.full_name}</h2>
          <p>
            <Badge kind="info">{me.role_name}</Badge> {me.position && <span className="muted">· {me.position}</span>}
          </p>
          <p className="muted small">
            {t('Логін')}: <b>{me.username}</b>
          </p>
        </div>
      </section>
      <div className="profile-grid">
        <PersonalCard />
        <div className="stack">
          <PrefsCard />
          <PasswordCard />
          <TwoFactorCard enabled={!!me.totp_enabled} />
        </div>
      </div>
    </>
  );
}
