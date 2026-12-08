import { zodResolver } from '@hookform/resolvers/zod';
import { ArrowLeftRight, Calculator, CakeSlice, Tag, type LucideIcon } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { useForm } from 'react-hook-form';
import { ApiError } from '../api/client';
import { useAuth } from '../auth/useAuth';
import { Field } from '../components/Field';
import { LangToggle, LogoMark, ThemeToggle } from '../components/Shell';
import { loginSchema, type LoginForm } from '../lib/schemas';
import { fetchSignInOptions, loadGoogle, type SignInOptions } from '../lib/google';
import i18n, { t } from '../lib/i18n';
import { useTheme } from '../lib/theme';

const FEATURES: Array<[LucideIcon, string]> = [
  [CakeSlice, 'Рецептури з версіями й погодженням'],
  [Calculator, 'Планова собівартість і калькуляції'],
  [Tag, 'Склад етикетки, харчова цінність, алергени'],
  [ArrowLeftRight, 'Ціни й номенклатура з 1С'],
];

/** "Sign in with Google": rendered by Google's own script, only when the server has a Client ID. */
export function GoogleButton({ clientId, onError }: { clientId: string; onError: (msg: string) => void }) {
  const { loginGoogle } = useAuth();
  const theme = useTheme();
  const dark =
    theme === 'dark' || (theme === 'system' && !!window.matchMedia?.('(prefers-color-scheme: dark)').matches);
  const box = useRef<HTMLDivElement>(null);
  const onErrorRef = useRef(onError);
  useEffect(() => {
    onErrorRef.current = onError;
  });
  useEffect(() => {
    let cancelled = false;
    loadGoogle()
      .then((g) => {
        if (cancelled || !box.current) return;
        g.initialize({
          client_id: clientId,
          ux_mode: 'popup',
          callback: ({ credential }) =>
            void loginGoogle(credential).catch((e: unknown) =>
              onErrorRef.current(e instanceof ApiError ? e.message : String(e)),
            ),
        });
        g.renderButton(box.current, {
          theme: dark ? 'filled_black' : 'outline',
          size: 'large',
          shape: 'pill',
          text: 'signin_with',
          width: 320,
          locale: i18n.language,
        });
      })
      .catch(() => !cancelled && onErrorRef.current(t('Не вдалося завантажити вхід через Google')));
    return () => {
      cancelled = true;
    };
  }, [clientId, loginGoogle, dark]);
  return <div className="google-btn" ref={box} data-testid="google-button" />;
}

export default function Login() {
  const { login } = useAuth();
  const [error, setError] = useState('');
  // two-factor sign-in: the password was right, the server asks for the authenticator code
  const [needOtp, setNeedOtp] = useState(false);
  const [otp, setOtp] = useState('');
  const [options, setOptions] = useState<SignInOptions | null>(null);
  useEffect(() => {
    void fetchSignInOptions().then(setOptions);
  }, []);
  const {
    register,
    handleSubmit,
    formState: { errors, isSubmitting },
  } = useForm<LoginForm>({ resolver: zodResolver(loginSchema), defaultValues: { username: '', password: '' } });

  const onSubmit = handleSubmit(async ({ username, password }) => {
    setError('');
    try {
      await login(username, password, needOtp ? otp : undefined);
    } catch (e) {
      const otpError = e instanceof ApiError && e.status === 400 ? e.fieldErrors().otp : undefined;
      if (otpError) {
        setError(needOtp ? otpError : '');
        setNeedOtp(true);
        setOtp('');
        return;
      }
      setError(
        e instanceof ApiError && e.status === 401 ? t('Невірний логін або пароль') : String((e as Error).message),
      );
    }
  });

  return (
    <div className="login-wrap">
      <section className="login-hero" aria-hidden>
        <div className="logo">
          <LogoMark />
          CakeERP
        </div>
        <div>
          <h2>{t('Робоче місце технолога кондитерського виробництва')}</h2>
          <p>{t('Рецептури, калькуляції, техкарти, етикетки й проробки — поверх даних 1С.')}</p>
          <ul>
            {FEATURES.map(([Icon, text]) => (
              <li key={text}>
                <Icon size={18} /> {t(text)}
              </li>
            ))}
          </ul>
        </div>
        <small className="hero-foot">PostgreSQL · SQLite · {t('обмін з 1С')}</small>
      </section>
      <div className="login-side">
        <div className="login-tools">
          <LangToggle />
          <ThemeToggle />
        </div>
        <form className="login" onSubmit={onSubmit} noValidate>
          <h1>{t('Вхід')}</h1>
          <p className="sub">{t('Облік кондитерського виробництва')}</p>
          <Field label={t('Логін')} error={errors.username?.message}>
            <input autoFocus autoComplete="username" {...register('username')} />
          </Field>
          <Field label={t('Пароль')} error={errors.password?.message}>
            <input type="password" autoComplete="current-password" {...register('password')} />
          </Field>
          {needOtp && (
            <Field label={t('Код із застосунку-автентифікатора')}>
              <input
                autoFocus
                inputMode="numeric"
                autoComplete="one-time-code"
                maxLength={6}
                placeholder="123456"
                value={otp}
                onChange={(e) => setOtp(e.target.value.replace(/\D/g, ''))}
              />
            </Field>
          )}
          {error && (
            <div className="box danger" role="alert">
              {error}
            </div>
          )}
          <button type="submit" disabled={isSubmitting}>
            {isSubmitting ? t('Входимо…') : t('Увійти')}
          </button>
          <a className="forgot" href={options?.password_reset_url ?? '/api/account/password-reset/'}>
            {t('Забули пароль?')}
          </a>
          {options?.google_client_id && (
            <>
              <div className="or">
                <span>{t('або')}</span>
              </div>
              <GoogleButton clientId={options.google_client_id} onError={setError} />
            </>
          )}
        </form>
      </div>
    </div>
  );
}
