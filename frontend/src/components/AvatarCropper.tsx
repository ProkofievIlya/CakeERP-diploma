import { ZoomIn, ZoomOut } from 'lucide-react';
import { useEffect, useRef, useState, type PointerEvent, type WheelEvent } from 'react';
import { centred, clampCrop, MAX_ZOOM, MIN_ZOOM, sourceRect, zoomTo, type CropState } from '../lib/crop';
import { t } from '../lib/i18n';
import { Modal } from './Modal';

const STAGE = 280;
const OUT = 512; // sent to the server, which stores a 256×256 WebP

/**
 * Avatar crop: drag to move, wheel or slider to zoom; the circle shows what the avatar will look like.
 * The square result goes to the server as JPEG; the server re-encodes it anyway (EXIF, size).
 */
export function AvatarCropper({
  file,
  onCancel,
  onDone,
}: {
  file: File;
  onCancel: () => void;
  onDone: (blob: Blob) => Promise<void>;
}) {
  const [src, setSrc] = useState('');
  const [img, setImg] = useState<HTMLImageElement | null>(null);
  const [crop, setCrop] = useState<CropState>({ zoom: 1, x: 0, y: 0 });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const drag = useRef<{ px: number; py: number; x: number; y: number } | null>(null);

  // a data URL, not an object URL: nothing to revoke, so StrictMode's extra unmount cannot break the picture
  useEffect(() => {
    const reader = new FileReader();
    reader.onload = () => setSrc(String(reader.result));
    reader.readAsDataURL(file);
    return () => reader.abort();
  }, [file]);

  const onLoad = (el: HTMLImageElement) => {
    setImg(el);
    setCrop(centred(el.naturalWidth, el.naturalHeight, STAGE));
  };
  const w = img?.naturalWidth ?? 1;
  const h = img?.naturalHeight ?? 1;
  const k = img ? Math.max(STAGE / w, STAGE / h) * crop.zoom : 1;

  const down = (e: PointerEvent<HTMLDivElement>) => {
    e.currentTarget.setPointerCapture(e.pointerId);
    drag.current = { px: e.clientX, py: e.clientY, x: crop.x, y: crop.y };
  };
  const move = (e: PointerEvent<HTMLDivElement>) => {
    const d = drag.current;
    if (!d || !img) return;
    setCrop(clampCrop(w, h, STAGE, { zoom: crop.zoom, x: d.x + e.clientX - d.px, y: d.y + e.clientY - d.py }));
  };
  const wheel = (e: WheelEvent<HTMLDivElement>) => {
    if (img) setCrop(zoomTo(w, h, STAGE, crop, crop.zoom * (e.deltaY < 0 ? 1.1 : 1 / 1.1)));
  };

  const save = async () => {
    if (!img) return;
    setBusy(true);
    setError('');
    try {
      const canvas = document.createElement('canvas');
      canvas.width = OUT;
      canvas.height = OUT;
      const ctx = canvas.getContext('2d');
      if (!ctx) throw new Error(t('Браузер не зміг обробити зображення.'));
      ctx.fillStyle = '#fff';
      ctx.fillRect(0, 0, OUT, OUT);
      const r = sourceRect(w, h, STAGE, crop);
      ctx.drawImage(img, r.sx, r.sy, r.size, r.size, 0, 0, OUT, OUT);
      const blob = await new Promise<Blob | null>((ok) => canvas.toBlob(ok, 'image/jpeg', 0.92));
      if (!blob) throw new Error(t('Браузер не зміг обробити зображення.'));
      await onDone(blob);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal title={t('Аватар')} onClose={onCancel}>
      <div className="form cropper">
        <div
          className="crop-stage"
          style={{ width: STAGE, height: STAGE }}
          onPointerDown={down}
          onPointerMove={move}
          onPointerUp={() => (drag.current = null)}
          onWheel={wheel}
          aria-label={t('Перетягніть, щоб вибрати частину зображення')}
        >
          {src && (
            <img
              src={src}
              alt=""
              draggable={false}
              onLoad={(e) => onLoad(e.currentTarget)}
              style={{ width: w * k, height: h * k, transform: `translate(${crop.x}px, ${crop.y}px)` }}
            />
          )}
          <div className="crop-ring" aria-hidden />
        </div>
        <label className="crop-zoom">
          <ZoomOut size={16} aria-hidden />
          <input
            type="range"
            min={MIN_ZOOM}
            max={MAX_ZOOM}
            step={0.01}
            value={crop.zoom}
            aria-label={t('Масштаб')}
            onChange={(e) => img && setCrop(zoomTo(w, h, STAGE, crop, Number(e.target.value)))}
          />
          <ZoomIn size={16} aria-hidden />
        </label>
        <p className="muted small">{t('Перетягніть зображення і змініть масштаб: у колі те, що побачать колеги.')}</p>
        {error && <div className="error">{error}</div>}
        <footer>
          <button type="button" className="secondary" onClick={onCancel}>
            {t('Скасувати')}
          </button>
          <button type="button" onClick={() => void save()} disabled={!img || busy}>
            {busy ? t('Збереження…') : t('Зберегти')}
          </button>
        </footer>
      </div>
    </Modal>
  );
}
