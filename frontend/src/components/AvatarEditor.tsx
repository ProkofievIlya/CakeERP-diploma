import { Camera, Trash2 } from 'lucide-react';
import { useRef, useState } from 'react';
import { useAvatar } from '../api/hooks';
import { t } from '../lib/i18n';
import { filesFromDrop } from '../lib/files';
import { Avatar } from './Avatar';
import { ACCEPT, fileProblem } from '../lib/avatarFile';
import { AvatarCropper } from './AvatarCropper';
import { useToast } from './toast';

/** Avatar with "upload" (file → crop → server) and "remove"; own (no userId) or another user's (administrator). */
export function AvatarEditor({
  name,
  url,
  userId,
  size = 96,
}: {
  name: string;
  url: string | null | undefined;
  userId?: number;
  size?: number;
}) {
  const toast = useToast();
  const input = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [over, setOver] = useState(false);
  const save = useAvatar(userId);

  const pick = (f: File | undefined) => {
    if (input.current) input.current.value = ''; // the same file can be chosen again
    if (!f) return;
    const problem = fileProblem(f);
    if (problem) toast(problem, 'error');
    else setFile(f);
  };

  return (
    <div
      className={over ? 'avatar-editor over' : 'avatar-editor'}
      title={t('Фото можна перетягнути сюди')}
      onDragOver={(e) => {
        e.preventDefault();
        setOver(true);
      }}
      onDragLeave={() => setOver(false)}
      onDrop={(e) => {
        e.preventDefault();
        setOver(false);
        // a folder or several files: the first picture in them
        void filesFromDrop(e.dataTransfer).then((files) =>
          pick(files.find((f) => f.type.startsWith('image/')) ?? files[0]),
        );
      }}
    >
      <Avatar name={name} url={url} size={size} />
      <div className="avatar-actions">
        <input
          ref={input}
          type="file"
          accept={ACCEPT}
          hidden
          aria-label={t('Файл зображення')}
          onChange={(e) => pick(e.target.files?.[0])}
        />
        <button type="button" className="secondary" onClick={() => input.current?.click()}>
          <Camera size={16} /> {url ? t('Змінити фото') : t('Завантажити фото')}
        </button>
        {url && (
          <button
            type="button"
            className="ghost"
            disabled={save.isPending}
            onClick={() =>
              save.mutate(null, {
                onSuccess: () => toast(t('Фото прибрано'), 'ok'),
                onError: (e) => toast(e.message, 'error'),
              })
            }
          >
            <Trash2 size={16} /> {t('Прибрати')}
          </button>
        )}
      </div>
      {file && (
        <AvatarCropper
          file={file}
          onCancel={() => setFile(null)}
          onDone={async (blob) => {
            await save.mutateAsync(blob);
            setFile(null);
            toast(t('Фото оновлено'), 'ok');
          }}
        />
      )}
    </div>
  );
}
