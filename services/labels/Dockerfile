# Сервіс етикеток CakeERP: FastAPI + рушій Labels (OpenCV, Tesseract OCR).
FROM python:3.13-slim
# MALLOC_ARENA_MAX=2: потоки задач не плодять окремі купи glibc (менше пам'яті на малому сервері)
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 MALLOC_ARENA_MAX=2 \
    LABELS_TESSDATA_DIR=/usr/share/tesseract-ocr/5/tessdata \
    LABELS_DATA_DIR=/app/data
WORKDIR /app
# Tesseract 5 з мовами (бібліотека читається в процесі через ctypes, без запуску програми на кожен фрагмент);
# шрифти DejaVu з кирилицею — для PDF-протоколу «макет у макет»; Ghostscript і rsvg-convert — макети EPS/AI і SVG
RUN apt-get update && apt-get install -y --no-install-recommends \
      tesseract-ocr tesseract-ocr-ukr tesseract-ocr-rus tesseract-ocr-deu tesseract-ocr-pol fonts-dejavu-core \
      ghostscript librsvg2-bin \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt requirements-translate.txt ./
RUN pip install --no-cache-dir -r requirements.txt
# WITH_TRANSLATION=1 (власний сервер): офлайн-переклад — CTranslate2 і розпізнавання тексту всіх мов перекладу.
# Самі моделі (≈100 МБ на мову) сервіс докачує в том /app/data на старті (LABELS_TRANSLATION_DOWNLOAD).
ARG WITH_TRANSLATION=0
RUN if [ "$WITH_TRANSLATION" = "1" ]; then \
      apt-get update && apt-get install -y --no-install-recommends \
        tesseract-ocr-eng tesseract-ocr-fra tesseract-ocr-ita tesseract-ocr-spa tesseract-ocr-nld tesseract-ocr-por \
        tesseract-ocr-tur tesseract-ocr-ces tesseract-ocr-slk tesseract-ocr-ron tesseract-ocr-hun tesseract-ocr-bul \
        tesseract-ocr-lit tesseract-ocr-lav tesseract-ocr-est \
      && rm -rf /var/lib/apt/lists/* \
      && pip install --no-cache-dir -r requirements-translate.txt; \
    fi
COPY . .
RUN useradd --create-home app && mkdir -p /app/data && chown -R app /app
USER app
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
  CMD python -c "import os, urllib.request; urllib.request.urlopen('http://localhost:' + os.environ.get('PORT', '8000') + '/health', timeout=4)"
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn labels_service.main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips='*'"]
