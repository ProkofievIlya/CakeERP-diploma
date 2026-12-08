import { FileDrop } from './FileDrop';

/**
 * Поле вибору файлу з підписами програми. Тепер це спільна зона вибору (components/FileDrop): файл можна
 * перетягнути, вибрати кнопкою або взяти з папки — так само, як у «Макет у макет».
 */
export function FileInput({
  label,
  accept,
  multiple = false,
  onFiles,
}: {
  label: string;
  accept?: string;
  multiple?: boolean;
  onFiles: (files: File[]) => void;
}) {
  return <FileDrop label={label} accept={accept} multiple={multiple} onFiles={onFiles} />;
}
