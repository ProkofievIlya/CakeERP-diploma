/** Мініатюра першої сторінки вибраного файлу для карток вибору. */
import { useEffect, useState } from 'react';
import { pdfThumbnail } from './pdfRaster';

/** The first page as a small picture: images as they are, PDF/AI through pdf.js, the rest without a picture. */
export function useThumbnail(file: File): string | null | 'loading' {
  const [shown, setShown] = useState<{ file: File; url: string | null } | null>(null);
  useEffect(() => {
    let alive = true;
    let made: string | null = null;
    const done = (url: string | null) => {
      made = url;
      if (alive) setShown({ file, url });
      else if (url) URL.revokeObjectURL(url);
    };
    const make = /\.(jpe?g|png|webp|bmp|svg|gif)$/i.test(file.name)
      ? Promise.resolve(URL.createObjectURL(file))
      : /\.(pdf|ai)$/i.test(file.name)
        ? pdfThumbnail(file)
        : Promise.resolve(null);
    make.then(done, () => done(null));
    return () => {
      alive = false;
      if (made) URL.revokeObjectURL(made);
    };
  }, [file]);
  return shown?.file === file ? shown.url : 'loading';
}
