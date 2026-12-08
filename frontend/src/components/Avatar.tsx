import { initials } from '../lib/format';

/** User picture: the uploaded avatar, or the initials on a warm gradient when there is none. */
export function Avatar({
  name,
  url,
  size = 34,
  className = '',
}: {
  name: string;
  url?: string | null;
  size?: number;
  className?: string;
}) {
  const style = { width: size, height: size, fontSize: Math.max(11, Math.round(size * 0.38)) };
  if (url) return <img className={`avatar ${className}`} src={url} alt={name} style={style} />;
  return (
    <span className={`avatar ${className}`} style={style} aria-hidden>
      {initials(name)}
    </span>
  );
}
