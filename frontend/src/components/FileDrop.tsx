import { type DragEvent, type ReactNode, useEffect, useRef, useState } from 'react';
import { t } from '../lib/i18n';
import { filesFromDrop, formatSize, matchesAccept } from '../lib/files';
import { useThumbnail } from '../lib/useThumbnail';

/**
 * Спільний вибір файлів для всього сайту, як у «Макет у макет»: перетягнути файли чи цілу папку в зону або
 * натиснути «Вибрати файли» / «Вибрати папку». З папки береться лише те, що підходить за `accept`.
 */

/**
 * The drop zone itself: dashed area, «Вибрати файли» and «Вибрати папку». Gives every file it got, folders
 * opened; filtering is the caller's. `label` names the hidden file field (for screen readers and tests).
 */
export function DropArea({
  label,
  accept,
  multiple = true,
  folder = true,
  compact = false,
  title,
  hint,
  onFiles,
  children,
}: {
  label: string;
  accept?: string;
  multiple?: boolean;
  folder?: boolean;
  compact?: boolean;
  title?: ReactNode;
  hint?: ReactNode;
  onFiles: (files: File[]) => void;
  children?: ReactNode;
}) {
  const [over, setOver] = useState(false);
  const filesInput = useRef<HTMLInputElement>(null);
  const folderInput = useRef<HTMLInputElement>(null);

  useEffect(() => {
    // not in the JSX types: lets the input choose a whole folder
    folderInput.current?.setAttribute('webkitdirectory', '');
  }, []);

  const drop = (e: DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    setOver(false);
    void filesFromDrop(e.dataTransfer).then(onFiles);
  };
  const className = ['dropzone', compact ? 'compact' : '', over ? 'over' : ''].filter(Boolean).join(' ');

  return (
    <div
      className={className}
      onDragOver={(e) => {
        e.preventDefault();
        setOver(true);
      }}
      onDragLeave={() => setOver(false)}
      onDrop={drop}
    >
      <input
        ref={filesInput}
        type="file"
        multiple={multiple}
        accept={accept}
        className="visually-hidden"
        tabIndex={-1}
        aria-label={label}
        onChange={(e) => {
          onFiles(Array.from(e.target.files ?? []));
          e.target.value = ''; // the same file can be chosen again
        }}
      />
      {folder && (
        <input
          ref={folderInput}
          type="file"
          className="visually-hidden"
          tabIndex={-1}
          aria-label={t('{{label}}: папка', { label })}
          onChange={(e) => {
            onFiles(Array.from(e.target.files ?? []));
            e.target.value = '';
          }}
        />
      )}
      {(title || hint) && (
        <span className="dropzone-text">
          {title && <strong>{title}</strong>}
          {hint && <span className="muted small">{hint}</span>}
        </span>
      )}
      <span className="dropzone-actions">
        <button type="button" className="secondary" onClick={() => filesInput.current?.click()}>
          {multiple ? t('Вибрати файли') : t('Вибрати файл')}
        </button>
        {folder && (
          <button type="button" className="secondary" onClick={() => folderInput.current?.click()}>
            {t('Вибрати папку')}
          </button>
        )}
        {children}
      </span>
    </div>
  );
}

/**
 * Вибір файлу чи файлів: зона перетягування з кнопками й список вибраного. Для одного файлу з папки, де
 * підходящих кілька, показує їх — клацніть потрібний.
 */
export function FileDrop({
  label,
  accept,
  multiple = false,
  onFiles,
  title,
  hint,
}: {
  label: string;
  accept?: string;
  multiple?: boolean;
  onFiles: (files: File[]) => void;
  title?: ReactNode;
  hint?: ReactNode;
}) {
  const [chosen, setChosen] = useState<File[]>([]);
  const [choices, setChoices] = useState<File[]>([]);
  const [skipped, setSkipped] = useState(0);

  const set = (files: File[]) => {
    setChosen(files);
    onFiles(files);
  };
  const add = (files: File[]) => {
    const fit = files.filter((f) => matchesAccept(f, accept));
    setSkipped(files.length - fit.length);
    if (!fit.length) return;
    if (multiple) {
      const key = (f: File) => `${f.name}|${f.size}|${f.lastModified}`;
      const have = new Set(chosen.map(key));
      set([...chosen, ...fit.filter((f) => !have.has(key(f)))]);
      setChoices([]);
      return;
    }
    set([fit[0]]);
    setChoices(fit.length > 1 ? fit : []);
  };
  const remove = (file: File) => set(chosen.filter((f) => f !== file));
  const clear = () => {
    set([]);
    setChoices([]);
    setSkipped(0);
  };

  return (
    <div className="file-drop">
      <DropArea
        label={label}
        accept={accept}
        multiple={multiple}
        compact={!multiple}
        title={title ?? (multiple ? t('Перетягніть сюди файли або папку') : t('Перетягніть файл сюди'))}
        hint={hint}
        onFiles={add}
      >
        {chosen.length > 0 && (
          <button type="button" className="ghost" onClick={clear}>
            {t('Очистити')}
          </button>
        )}
      </DropArea>
      {!multiple && chosen[0] && (
        <div className="file-drop-chosen small" title={chosen[0].name}>
          <b>{chosen[0].name}</b> <span className="muted">· {formatSize(chosen[0].size)}</span>
        </div>
      )}
      {choices.length > 1 && (
        <div className="file-drop-choices">
          <span className="muted small">{t('Підходять кілька файлів — виберіть потрібний:')}</span>
          {choices.map((f) => (
            <button
              key={`${f.name}|${f.size}|${f.lastModified}`}
              type="button"
              className={f === chosen[0] ? 'secondary small active' : 'ghost small'}
              aria-pressed={f === chosen[0]}
              onClick={() => set([f])}
            >
              {f.name}
            </button>
          ))}
        </div>
      )}
      {multiple && chosen.length > 0 && (
        <ul className="file-drop-list small">
          {chosen.map((f) => (
            <li key={`${f.name}|${f.size}|${f.lastModified}`}>
              <span title={f.name}>{f.name}</span>
              <span className="muted">{formatSize(f.size)}</span>
              <button
                type="button"
                className="ghost small"
                aria-label={t('Прибрати «{{name}}»', { name: f.name })}
                onClick={() => remove(f)}
              >
                ✕
              </button>
            </li>
          ))}
        </ul>
      )}
      {skipped > 0 && (
        <p className="muted small">{t('Пропущено файлів, що не підходять за типом: {{n}}.', { n: skipped })}</p>
      )}
    </div>
  );
}

/** A chosen file as a card: its role, the first page, the name, the size and whatever the caller adds. */
export function FileCard({ role, file, children }: { role: ReactNode; file: File; children?: ReactNode }) {
  const thumb = useThumbnail(file);
  return (
    <figure className="layout-card">
      <figcaption>
        <b>{role}</b>
      </figcaption>
      <div className="layout-card-thumb">
        {thumb === 'loading' && <span className="muted small">{t('Готую мініатюру…')}</span>}
        {thumb === null && <span className="layout-card-ext">{file.name.split('.').pop()?.toUpperCase()}</span>}
        {thumb && thumb !== 'loading' && <img src={thumb} alt={file.name} />}
      </div>
      <div className="layout-card-name" title={file.name}>
        {file.name}
      </div>
      {children ?? <div className="muted small">{formatSize(file.size)}</div>}
    </figure>
  );
}
