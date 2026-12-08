import { type ReactNode, useEffect, useMemo, useState } from 'react';
import { t } from '../lib/i18n';
import { matchesAccept } from '../lib/files';
import { DropArea, FileCard } from './FileDrop';

/**
 * Два файли з різними ролями (макет і еталон, старий і новий еталон) в одній зоні: перетягнути обидва чи
 * папку з ними або вибрати. Роль кожного програма визначає сама (`assign`), показує дві картки, а ⇄ міняє
 * їх місцями, якщо вона помилилася.
 */

export interface PairRole {
  label: string;
  /** The second role may stay empty. */
  optional?: boolean;
}

export interface Assigned {
  first: File | null;
  second: File | null;
  /** Why the program put them so, for the person: «за типом файлу», «за назвою»… */
  why: string;
}

export function FilePair({
  label,
  accept,
  roles,
  assign,
  onChange,
  title,
  hint,
  cardNote,
}: {
  label: string;
  accept: string;
  roles: [PairRole, PairRole];
  assign: (files: File[]) => Assigned;
  onChange: (first: File | null, second: File | null) => void;
  title: ReactNode;
  hint?: ReactNode;
  cardNote?: (file: File) => ReactNode;
}) {
  const [files, setFiles] = useState<File[]>([]);
  const [swapped, setSwapped] = useState(false);
  const [notes, setNotes] = useState<string[]>([]);

  const shown = useMemo<Assigned>(() => {
    const got = assign(files);
    return swapped ? { first: got.second, second: got.first, why: t('поміняно вручну') } : got;
  }, [files, swapped, assign]);

  useEffect(() => onChange(shown.first, shown.second), [shown, onChange]);

  const add = (picked: File[]) => {
    const fit = picked.filter((f) => matchesAccept(f, accept));
    const next = [...files, ...fit].slice(-2); // the last two chosen
    const out: string[] = [];
    if (picked.length > fit.length)
      out.push(t('Пропущено файлів, що не підходять за типом: {{n}}.', { n: picked.length - fit.length }));
    if (files.length + fit.length > 2)
      out.push(t('Тут потрібні два файли — узято два останні. Для багатьох одразу є вкладка «Пакет».'));
    setFiles(next);
    setSwapped(false);
    setNotes(out);
  };
  const clear = () => {
    setFiles([]);
    setSwapped(false);
    setNotes([]);
  };
  const card = (role: PairRole, file: File | null) =>
    file ? (
      <FileCard role={role.label} file={file}>
        {cardNote?.(file)}
      </FileCard>
    ) : (
      <figure className="layout-card empty">
        <figcaption>
          <b>{role.label}</b>
        </figcaption>
        <div className="layout-card-thumb">
          <span className="muted small">{role.optional ? t('Не вибрано (необов’язково)') : t('Додайте файл')}</span>
        </div>
      </figure>
    );

  return (
    <div className="layout-picker">
      <DropArea label={label} accept={accept} title={title} hint={hint} onFiles={add}>
        {files.length > 0 && (
          <button type="button" className="ghost" onClick={clear}>
            {t('Очистити')}
          </button>
        )}
      </DropArea>
      {files.length > 0 && (
        <div className="layout-pair">
          {card(roles[0], shown.first)}
          <div className="layout-pair-swap">
            <button
              type="button"
              className="secondary"
              title={t('Поміняти місцями')}
              aria-label={t('Поміняти місцями: {{a}} і {{b}}', { a: roles[0].label, b: roles[1].label })}
              onClick={() => setSwapped((s) => !s)}
            >
              ⇄
            </button>
            <span className="muted small">{shown.why}</span>
          </div>
          {card(roles[1], shown.second)}
        </div>
      )}
      {notes.length > 0 && (
        <ul className="muted small layout-notes">
          {notes.map((n) => (
            <li key={n}>{n}</li>
          ))}
        </ul>
      )}
    </div>
  );
}
