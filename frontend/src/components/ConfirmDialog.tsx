import { t } from '../lib/i18n';
import { Modal } from './Modal';

/** "Are you sure?" for a step that is hard to undo: the safe button is focused, the risky one is red. */
export function ConfirmDialog({
  title,
  text,
  confirmLabel,
  busy,
  onConfirm,
  onCancel,
}: {
  title: string;
  text: string;
  confirmLabel: string;
  busy?: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  return (
    <Modal
      title={title}
      onClose={onCancel}
      className="modal-narrow"
      footer={
        <>
          <button type="button" className="secondary" autoFocus onClick={onCancel}>
            {t('Скасувати')}
          </button>
          <button type="button" className="danger" disabled={busy} onClick={onConfirm}>
            {confirmLabel}
          </button>
        </>
      }
    >
      <p>{text}</p>
    </Modal>
  );
}
