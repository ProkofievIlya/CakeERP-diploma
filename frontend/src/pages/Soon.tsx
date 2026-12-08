import { Link } from 'react-router-dom';
import { t } from '../lib/i18n';

/** An address the program does not know. */
export default function Soon() {
  return (
    <>
      <h1>{t('Сторінку не знайдено')}</h1>
      <p className="muted">
        <Link to="/">{t('На робочий стіл')}</Link>
      </p>
    </>
  );
}
