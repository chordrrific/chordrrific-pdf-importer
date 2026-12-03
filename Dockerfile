FROM python:3.12-alpine

WORKDIR /app

COPY requirements.txt .
# Pillow/pypdfium2 (deps de pdfplumber) solo se usan para renderizar imágenes
# (pdfplumber.display), no para extraer texto; se instalan y retiran en la
# misma capa para no pesar en la imagen. --no-compile evita los .pyc.
RUN pip install --no-cache-dir --no-compile -r requirements.txt \
    && pip uninstall -y Pillow pypdfium2

COPY converter/ converter/
COPY server.py .

ENV HOST=0.0.0.0
ENV PORT=8099
EXPOSE 8099

USER nobody

CMD ["python", "-u", "server.py"]
