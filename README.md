# PDF ChordPro importer provider

Implementación del protocolo de proveedores de Chordrrific (v0, ver `../../Provider2.md`):
recibe un PDF por HTTP y devuelve una canción ChordPro. Es una copia recortada
del conversor de `../../convert-doc-chord` (solo PDF: sin DOCX/ODT ni LibreOffice);
el código original no se modifica.

Pipeline: `extract()` (pdfplumber) → `align()` → `song_to_chordpro()`.

## Requisitos

Python 3.10+ con `pdfplumber` (ver `requirements.txt`).

## Arranque local

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
PROVIDER_TOKEN=dev-token .venv/bin/python server.py
```

Escucha en `http://127.0.0.1:8099`. Variables de entorno:

| Variable | Defecto | Descripción |
|---|---|---|
| `PROVIDER_TOKEN` | *(obligatoria)* | Token bearer esperado; el servicio no arranca sin ella |
| `HOST` | `127.0.0.1` | Dirección de escucha |
| `PORT` | `8099` | Puerto |
| `BASE_PATH` | *(vacío)* | Prefijo opcional si la URL base registrada tiene path |

## Docker

```sh
docker build -t chordrrific-pdf-importer .
docker run --rm -p 127.0.0.1:8099:8099 -e PROVIDER_TOKEN=dev-token chordrrific-pdf-importer
```

O con el ejemplo de compose (token en `.env`):

```sh
cp .env.example .env        # edita PROVIDER_TOKEN
docker compose up --build   # o: podman compose up --build
./smoke.sh
```

El compose publica el puerto solo en loopback (para probar desde el host),
limita la memoria (`PROVIDER_MEM_LIMIT`, 512 MB por defecto) y define un
healthcheck contra `/api/health/v0` con el token. En producción quita
`ports:` y deja solo `expose:`: el servicio queda solo alcanzable desde la
red privada con Chordrrific.

La imagen es `python:3.12-alpine` + `pdfplumber`: sin LibreOffice, sin base de
datos, sin red saliente; solo publica el puerto HTTP interno.

## Registro en Chordrrific

1. Arranca el servicio y, en Chordrrific, ve a **Administración → Proveedores**.
2. Añade un proveedor con URL base `http://127.0.0.1:8099` (o la host/port donde
   corra; en red interna, el nombre del servicio y su puerto) y el mismo token
   que `PROVIDER_TOKEN`.
3. Al guardar, Chordrrific llama a `/api`, `/api/auth/v0` y
   `/api/importer/file/v0/formats` y cachea el formato `.pdf`.
4. Al abrir el menú de Importar y al listar proveedores, comprueba
   `/api/health/v0` (timeout 3 s) y solo ofrece los proveedores en `204`.
5. Importa un `.pdf`: la respuesta es una canción ChordPro (una petición, una
   canción; las páginas del PDF forman parte de la misma canción).

## Pruebas

Con el servicio arrancado:

```sh
./smoke.sh                       # contra 127.0.0.1:8099
./smoke.sh http://otro-host:8099
```

Cubre los endpoints, autenticación, límites y errores (vacío → 400, no PDF →
415, corrupto/cifrado → 422, sin texto extraíble → 422). `sample.pdf` es una
hoja sintética generada con reportlab.

## Errores

| Caso | Estado |
|---|---|
| Token ausente/inválido | 401 + `WWW-Authenticate: Bearer` |
| Sin campo `file`, fichero vacío, no multipart | 400 |
| Cuerpo > 20 MB | 413 |
| No empieza por `%PDF-` | 415 |
| PDF corrupto/cifrado/ilegible o sin texto extraíble | 422 |
| Salida inválida del conversor | 502 |

El fichero original se guarda siempre en un directorio temporal con nombre
fijo (`upload.pdf`), nunca se modifica y se elimina en todos los caminos.
