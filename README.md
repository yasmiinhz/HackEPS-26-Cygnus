# Rodi Vision

**Reto de Rodi Motor Services · HackEPS 2026 (Universitat de Lleida)**

App para la recepción del taller: con la cámara del móvil, el recepcionista lee los neumáticos, mide el
dibujo con una moneda y graba una vuelta de 360° al coche. La app genera un **informe para el cliente**
con el estado de los neumáticos y la **ficha de entrada** con los daños de carrocería localizados y
fotografiados. Objetivo de Rodi: menos de 3 minutos por vehículo, sin formación previa.

```
 Móvil (web, HTTPS)                   Backend · FastAPI (api/main.py)                 Servicios
┌───────────────────┐  fotos, vídeo  ┌──────────────────────────────────┐  imágenes ┌──────────────┐
│ 1 Matrícula       │ ─────────────► │ N1  core/n1_parser.py            │ ────────► │ Gemini API   │
│ 2 Flancos   (N2)  │                │ N2  vision/n2_flanco.py  ────────┼─(N2, N5)─►│ (Google AI)  │
│ 3 Bandas    (N3)  │ ◄───────────── │ N3  vision/n3_dibujo.py  (local) │ ◄──────── │              │
│ 4 Vuelta 360 (N5) │ JSON, informes │ N4  core/n4_informe.py   (local) │   JSON    └──────────────┘
│ 5 Informe   (N4)  │                │ N5  vision/n5_360.py + n5_ficha  │
└───────────────────┘                └──────────────────────────────────┘  OpenCV · ffmpeg · Playwright
```

| Nivel | Qué hace | Cómo | Módulo |
|---|---|---|---|
| N1 · Descifra el código | Texto del flanco → datos del neumático | Reglas y tablas, sin IA | `core/n1_parser.py` |
| N2 · Lee el flanco | Foto real → datos del neumático | Gemini en dos pasadas + validación con N1 | `vision/n2_flanco.py` |
| N3 · Profundidad | 1–3 fotos con una moneda → mm en interior, centro y exterior | Visión por computador clásica (OpenCV), sin IA | `vision/n3_dibujo.py` |
| N4 · Informe | 4 neumáticos → semáforo, avisos, recomendación, PDF | Reglas fijas, sin IA | `core/n4_informe.py` |
| N5 · Vuelta 360° | Vídeo → daños localizados y ficha de entrada | Gemini + OpenCV | `vision/n5_360.py`, `vision/n5_ficha.py` |

---

## Puesta en marcha

### 1. Requisitos

- Python 3.10 o superior
- [ffmpeg](https://ffmpeg.org/) (`brew install ffmpeg` en macOS): comprime los vídeos grandes antes de enviarlos a Gemini
- Una clave de la API de Gemini ([Google AI Studio](https://aistudio.google.com))

### 2. Instalación

```bash
git clone <repo> && cd HackEPS-26-Cygnus
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium        # para el PDF del informe (solo la primera vez)
```

Si tenías instaladas a la vez `opencv-python` y `opencv-python-headless`, deja solo la segunda
(`pip uninstall -y opencv-python`): tener las dos da errores al importar OpenCV.

Los datos de Rodi (`data/`) **no están en el repositorio** (ver [Datos y privacidad](#datos-y-privacidad)):
cópialos a mano en la raíz del proyecto.

### 3. Configuración (`.env` en la raíz; nunca se sube a git)

```bash
GEMINI_API_KEY=tu_clave
GEMINI_MODEL=gemini-4-neon

# Envío del informe por correo (SMTP; funciona en cualquier sistema)
SMTP_HOST=smtp.gmail.com          # Brevo: smtp-relay.brevo.com
SMTP_PORT=465                     # 465 = SSL; 587 = STARTTLS (Brevo)
SMTP_USER=cuenta@gmail.com
SMTP_PASSWORD=xxxx xxxx xxxx xxxx # Gmail: contraseña de aplicación, no la normal
SMTP_FROM=cuenta@gmail.com        # opcional; en Brevo, el remitente verificado
```

Sin `SMTP_USER`, el correo se envía con Outlook de escritorio (solo en Windows, con `pywin32`).

La clave solo hace falta en el ordenador que ejecuta el backend; el resto del equipo usa la app.

<details>
<summary>Opciones avanzadas (todas tienen un valor por defecto)</summary>

| Variable | Por defecto | Qué hace |
|---|---|---|
| `N2_UMBRAL_NITIDEZ` | `40` | Por debajo, la foto del flanco se avisa como movida |
| `N2_PENSAR_P1` / `N2_PENSAR_P2` | `low` / — | Nivel de razonamiento de Gemini en cada pasada del N2 |
| `N2_LADO_P1` | `2048` | Tamaño máximo (px) de la imagen en la primera pasada del N2 |
| `N5_FPS` | `3` | Fotogramas por segundo que analiza Gemini en el vídeo (por defecto mira 1) |
| `N5_ALTA_RES` | `1` | Imágenes del vídeo en alta resolución |
| `N5_CORREGIR_LADOS` | `1` | Corrige izquierda/derecha según el recorrido de la cámara |
| `N5_MODELO_CAJAS` | `gemini-4-hydrogen` | Modelo rápido para localizar y verificar cada daño |
| `N5_UMBRAL_OSCURO` | `75` | Brillo medio (0–255) por debajo del cual el vídeo se considera con poca luz |
| `N5_MAX_MB` | `20` | Tamaño a partir del cual el vídeo se comprime antes de enviarlo |
| `N5_THINKING` | *(vacío)* | `low` / `medium`: más rápido, pero detecta menos daños (ver evaluación) |

</details>

### 4. Arrancar

```bash
uvicorn api.main:app --host 0.0.0.0 --port 8000 --reload
```

Abre **http://localhost:8000**: el backend sirve también la app web, las fichas (`/fichas/…`) y los
informes (`/informes/…`). `GET /salud` indica qué niveles están disponibles.

Para usarla **desde el móvil** hace falta HTTPS (sin él, el navegador no da acceso a la cámara):

- **Tailscale** (lo que usamos para probar; privado, solo los dispositivos del equipo):
  `tailscale serve 8000` → `https://<tu-mac>.<tailnet>.ts.net`
- **ngrok** (enlace público, útil si se prueba en un móvil ajeno): `ngrok http 8000`

**Acceso con token** (recomendado con un enlace público). Con `API_TOKEN=una_clave_larga` en el `.env`, la
app, la API, las fichas y los informes piden el token: se abre una vez con `https://<enlace>/?token=una_clave_larga`
y una cookie lo recuerda 30 días (desde scripts: cabecera `Authorization: Bearer una_clave_larga`). Sin
`API_TOKEN`, acceso libre.

Si la API no responde, la app funciona con datos de prueba y lo avisa; `?mock` en la URL lo fuerza.

---

## La app (`web/`)

Web móvil sin instalación (HTML + JS), en 5 pasos con cronómetro (aviso a los 2:24, rojo a los 3:00):

1. **Matrícula.**
2. **Flancos:** una foto por neumático (DI, DD, TI, TD). Se ve la miniatura, se puede ampliar o quitar
   y elegir otra, y se pulsa *Leer flanco*. La medida y el DOT leídos se pueden corregir a mano.
3. **Bandas:** una foto por zona (interior, centro, exterior) con la moneda, con las mismas opciones de
   revisar y quitar. El backend le dice al N3 qué zona es cada foto, aunque falte alguna.
4. **Vuelta de 360°**, grabada con guía (ver abajo) o subiendo un vídeo ya grabado (MOV o MP4), con
   vista previa antes de analizar. Si la matrícula que se lee en el vídeo no coincide con la tecleada,
   la app avisa y deja elegir la buena.
5. **Informe:** una lista de comprobación muestra qué falta (con un botón *Ir* a cada paso) y el botón
   *Generar informe* no se activa hasta tener los 4 flancos, las 4 bandas y el vídeo.

Se puede volver atrás en cualquier momento (botón *Atrás* o tocando los pasos de arriba) sin perder lo
hecho. Si un nivel falla, el recepcionista **escribe el dato a mano** y el flujo sigue, como pide Rodi.
Las fotos HEIC del iPhone se analizan aunque algún navegador de escritorio no pueda mostrar la miniatura.

**Grabación guiada de la vuelta de 360°.** Para que todos los vídeos se graben igual, la cámara se abre
dentro de la página con un marco para encuadrar el coche, una barra de 8 tramos, un croquis con un punto
que indica dónde colocarse e instrucciones que cambian solas (frontal → lado del conductor → trasera →
lado del copiloto). La app envía con el vídeo el segundo en que empieza cada tramo, así el N5 sabe con
certeza qué lado se ve en cada momento.

## Backend (`api/main.py`)

| Método | Ruta | Entrada | Devuelve |
|---|---|---|---|
| POST | `/inspeccion` | `{"matricula"}` | `{"id_inspeccion"}` |
| POST | `/inspeccion/{id}/flanco/{pos}` | `foto` | `ResultadoN2` |
| POST | `/inspeccion/{id}/banda/{pos}` | `fotos` (1–3, nombre `interior_…`, `centro_…`, `exterior_…`) + `moneda` (`1eur` por defecto o `50cent`) | `ResultadoN3` |
| PUT | `/inspeccion/{id}/neumatico/{pos}` | corrección manual (`medida`, `dot`, `profundidad_mm`) | neumático actualizado |
| POST | `/inspeccion/{id}/video360` | `video` + `tramos` (opcional) | `FichaN5` |
| PUT | `/inspeccion/{id}/matricula` | `{"matricula"}` | matrícula confirmada |
| GET | `/inspeccion/{id}/informe` | — | `InformeN4` + `informe_url` (PDF o HTML) |

`pos` ∈ `DI`, `DD`, `TI`, `TD`. Los datos siguen los contratos de `core/schemas.py`. Cada endpoint importa
la función de su nivel; si no existe o falla, devuelve el modelo vacío con el motivo en `errores`. Las
inspecciones se guardan en memoria (se pierden al reiniciar) y los archivos en `datos_app/`.

---

## Niveles

### N1 · Descifra el código (`core/n1_parser.py`)

`analizar_n1(texto) -> dict` (contrato `ResultadoN1`). Reglas y tablas (`core/tablas.py`), sin IA:

- Medida tolerante a variantes: `205/55R16`, `205/55 ZR16`, prefijos `P` / `LT`, espacios y mayúsculas.
- Índice de carga (también doble, p. ej. `90/88`) → kg, y código de velocidad → km/h.
- DOT: los 4 últimos dígitos son semana y año (`3423` = semana 34 de 2023). Se guarda como **texto**
  para no perder el cero de `0423`. Un DOT de 3 dígitos indica un neumático anterior al año 2000.
- Valores fuera de rango → `null` con el motivo en `errores`. Nunca se inventa un dato.

### N2 · Lee el flanco (`vision/n2_flanco.py`)

`analizar_n2(ruta_img) -> dict` (contrato `ResultadoN2`). El texto del flanco es relieve negro sobre goma
negra, donde el OCR clásico falla, así que se usa Gemini (`gemini-4-neon`) en dos pasadas:

1. **Lectura completa:** se envían la foto original y una versión en gris con el relieve realzado (CLAHE).
   Gemini devuelve medida, índices, DOT, marcas, confianza por campo y la caja del código DOT.
2. **DOT ampliado:** se recorta la zona del DOT, se amplía y se envía con varias rotaciones para leer la
   fecha, que es lo que más falla.

Después, lo leído se **revalida con el parser del N1** (`corregir.combinar_n2_n1`). Si la foto está
movida (nitidez baja) se avisa para repetirla. Acepta HEIC (`pillow-heif`).

Evaluación: `eval/N2.py` con `eval/n2_gt.csv` (fotos del taller con su valor real) — **93 % de campos
correctos en 7 fotos**.

### N3 · Profundidad del dibujo (`vision/n3_dibujo.py`)

`analizar_n3(rutas_img, id_elemento=None, zonas=None, moneda="1eur") -> dict` (contrato `ResultadoN3`).
Todo en CPU, sin servicios de IA.

**Método (`moneda_1eur`).** Una moneda de 1 € (23,25 mm) se mete de canto en la ranura. La goma del taco de
delante tapa la parte hundida, así que `profundidad = 23,25 − altura visible`. Se detecta la moneda
(Hough + manchas claras, borde fino con rayos radiales + RANSAC, elipse si la foto está algo inclinada) y
la línea de la goma sobre la moneda (columna a columna + RANSAC). Como
`profundidad = 11,625 · (1 − d/R)` (d = distancia centro→línea, R = radio en esa dirección), no hace falta
la escala en px/mm. También vale una moneda de 50 céntimos (24,25 mm): `moneda="50cent"` (en la app, el
selector «Moneda» del paso Bandas). El N3 comprueba la moneda por el color: la de 1 € tiene el centro plateado y
la de 50 céntimos es toda dorada; si no cuadra con la indicada, o es una de 2 € (anillo plateado), esa zona va a
`null` con el motivo en `errores`. Con 50 céntimos solo cuentan como moneda los círculos dorados por dentro.

**Protocolo de fotos.**

1. Mete una moneda de 1 € **de canto** hasta el fondo de la ranura y haz la foto **de frente a la cara de la
   moneda**, con el móvil a la altura de la banda (ni desde arriba ni desde abajo) y recto.
2. Buena luz, sin sombras fuertes ni reflejos sobre la moneda, móvil quieto (toca la pantalla sobre la
   moneda para enfocar). La moneda debe ocupar al menos 1/5 del ancho de la foto.

```
        móvil a la altura de la banda, de frente
                       [ 📱 ]
                         │
                         ▼
              ╭───────────────╮
             ╱   cara de la    ╲     ← parte visible de la moneda
            │     moneda 1 €    │
   ═════════╪═══════════════════╪═════════  ← borde del taco (superficie de la goma)
   ▓▓▓▓▓▓▓▓▓│░░░░░░░░░░░░░░░░░░░│▓▓▓▓▓▓▓▓▓
   ▓ taco  ▓ ╲ parte hundida  ╱  ▓ taco  ▓     profundidad = 23,25 mm − altura visible
   ▓▓▓▓▓▓▓▓▓  ╰───────────────╯  ▓▓▓▓▓▓▓▓▓
   ▓▓▓▓▓▓▓▓▓▓▓▓ fondo de la ranura ▓▓▓▓▓▓▓
```

| Fotos | Qué se mide |
|---|---|
| 3 | En orden: interior (hacia el centro del coche), centro, exterior. Una moneda por foto. |
| 2 | Foto 1 = interior, foto 2 = exterior (salvo que se indiquen las `zonas`). |
| 1 con 3 monedas | De izquierda a derecha en la foto: interior, centro, exterior. |
| 1 con 1 moneda | Se asigna a `centro` (salvo que se indique la zona). |

**Control de calidad:** foto oscura o quemada, borrosa, moneda no encontrada, muy pequeña, muy inclinada,
varias formas redondas, moneda entera (no metida en la ranura), línea de la goma ambigua o medida fuera de
rango → esa zona va a `null` y `errores` dice cómo repetir la foto. Las señales intermedias bajan la
`confianza`. El informe (N4) no usa una banda con confianza `baja`: el recepcionista la confirma
a mano con «Guardar corrección».

**Calibración:** `vision/n3_calibracion.json` permite corregir un sesgo sistemático
(`python eval/n3.py --calibrar`). Ahora mismo está **sin calibrar**: falta medir con el profundímetro los
neumáticos de la sala y anotarlo en `eval/n3_gt.csv` (`foto,zona,mm`).

Uso: `python -m vision.n3_dibujo foto_int.jpg foto_cen.jpg foto_ext.jpg --id neum_DI [--moneda 50cent] [--depurar carpeta/]`
(`--depurar` guarda las fotos con la moneda y la línea dibujadas). Evaluación: `python eval/n3.py`
(MAE global y por zona, sesgo, % ≤ 0,5 mm y ≤ 1 mm). `eval/n3_sintetico.py` genera fotos sintéticas solo
para probar el pipeline.

### N4 · Informe para el cliente (`core/n4_informe.py`)

`generar_n4({"DI": {"flanco": N2, "banda": N3, ...}, ...}, matricula) -> dict` (contrato `InformeN4`).
Las decisiones las toman **reglas fijas, sin IA**:

- **Semáforo** según la zona más gastada: ilegal < 1,6 mm ≤ cambiar < 3 mm ≤ planificar < 4 mm ≤ correcto.
- **Avisos:** por debajo del mínimo legal; antigüedad según el DOT (≥ 6 años: revisar grietas;
  ≥ 10 años: cambiar aunque tenga dibujo); desgaste irregular (> 1 mm entre interior y exterior);
  medidas distintas en un mismo eje.
- **Recomendación por eje** (por ejemplo, "Cambiar el eje trasero") e indicación de lo que falta revisar.
- Las **correcciones manuales** de la app mandan sobre lo leído.

`guardar_informe()` genera el informe con `templates/informe_cliente.html` — que junta neumáticos y la
ficha de carrocería del N5 con sus fotos — y lo imprime a PDF con Playwright (Chromium). Uso por consola:
`python -m core.n4_informe entrada.json --salida informes/ --pdf`.

### N5 · Vuelta de 360° y ficha de entrada (`vision/n5_360.py`, `vision/n5_ficha.py`)

```
vídeo ─► [comprimir si es grande] ─► Gemini (gemini-4-neon) ─► daños + recorrido ─► corregir lados ─► regla de luz
                                                                                                │
ficha HTML ◄── plantilla ◄── croquis ◄── círculo + ampliación ◄── caja + verificación (Hydrogen) ◄── fotograma (OpenCV)
```

1. **Análisis del vídeo.** Gemini recibe el vídeo a 3 fps y en alta resolución con un prompt que fija las
   reglas del taller: izquierda y derecha **siempre desde el conductor**, un vocabulario cerrado de piezas
   y tipos de daño, cuidado con reflejos, gotas y líneas de diseño, y "ante la duda, anótalo con confianza
   baja". Devuelve matrícula, modelo, color, daños con su segundo de inicio y fin, agrupados por golpe, el
   recorrido de la cámara y la calidad de la luz. Los vídeos grandes (p. ej. los de la cámara del iPhone)
   se comprimen antes con ffmpeg (110 MB → 3 MB).
2. **Corrección de lados.** Para saber qué lateral ve, Gemini busca el volante a través de las ventanillas.
   Después, cada daño se comprueba contra el recorrido (el de la grabación guiada si lo hay; si no, el que
   deduce Gemini) y se corrige izquierda/derecha si no cuadra.
3. **Regla de poca luz.** De noche, las sombras parecen abolladuras. Si el vídeo es oscuro o Gemini dice que
   la luz es mala, las abolladuras pasan a *Pendiente de verificar*.
4. **Estados.** Confianza alta → *Confirmado*; media o baja → *Pendiente de verificar*. Si un daño de un
   golpe está confirmado, todo el golpe lo está.
5. **Verificación y fotos.** Para cada daño se extrae su fotograma y un modelo rápido (Hydrogen), en una sola
   llamada y todos en paralelo, localiza el daño **y comprueba si se ve de verdad**. Si un daño confirmado no
   se aprecia, pasa a pendiente y la ficha lo explica. Se dibuja el círculo rojo numerado, la ampliación y un
   croquis del coche visto desde arriba.
6. **Ficha de entrada** (`templates/ficha.html`), con la estructura de las fichas de ejemplo de Rodi:
   datos del vehículo, resumen, tabla de daños, foto, croquis, zonas sin daños, detalle con vista general y
   ampliación de cada daño, notas y página de conformidad y firma.

Uso por consola:

```bash
python -m vision.n5_360 data/elisenda.mp4                # análisis -> eval/salidas/elisenda.json
python -m vision.n5_ficha data/elisenda.mp4              # ficha    -> eval/fichas/elisenda/ficha.html
python -m vision.n5_ficha VIDEO FICHA.json               # rehace una ficha existente sin reanalizar
```

---

## Script de corrección (`corregir.py`)

```bash
python corregir.py --nivel 1 --entrada carpeta/ --salida resultados/
python corregir.py --nivel 2 --entrada fotos/   --salida resultados/
python corregir.py --nivel 3 --entrada bandas/  --salida resultados/ [--moneda 50cent]
python corregir.py --nivel completo --entrada neumaticos/ --salida resultados/
```

Escribe un `.json` por elemento con el mismo nombre que la entrada (`img_001.jpg` → `img_001.json`),
con el contrato de `core/schemas.py`. Si un elemento falla, su JSON sale igualmente con los campos a `null`
y el motivo en `errores`, y se sigue con el resto.

- **Nivel 1:** carpeta con un `.txt` por neumático, un `.txt` con un código por línea, un `.csv`
  (`id`, `texto`) o un `.json`.
- **Nivel 2:** carpeta de fotos del flanco (`.jpg`, `.png`, `.heic`…) o una sola foto.
- **Nivel 3:** una foto, una carpeta de fotos (cada foto es un neumático, salvo que el nombre lleve la
  zona: `neum1_interior.jpg`, `neum1_centro.jpg`… se juntan en `neum1.json`) o una subcarpeta por
  neumático con 1–3 fotos. `--moneda 50cent` si no se ha usado 1 €.
- **Flujo completo (N2 → N1 → N3):** una subcarpeta por neumático con la foto del flanco (`flanco` en el
  nombre, o la única foto sin zona) y 1–3 fotos de la banda con la zona en el nombre. Cada JSON lleva
  `flanco` (`ResultadoN2` revalidado con N1), `banda` (`ResultadoN3`), `minima_mm`, `estado` y `errores`.
  Si falla el flanco, la banda se mide igualmente (y al revés).

Tests: `python -m pytest` (`eval/test_corregir.py`, `tests/test_n3.py`).

---

## Evaluación

### N5

`eval/n5.py` compara nuestras fichas con las 5 fichas de ejemplo de Rodi (`eval/gt_n5.json`, pasadas a mano a
nuestro vocabulario de piezas). Un daño cuenta como encontrado si coinciden la pieza y el momento del vídeo
(±3 s). `python -m eval.n5` reutiliza los análisis guardados; `--rehacer` vuelve a llamar a Gemini.

| Versión | Daños de referencia encontrados |
|---|---|
| Primera versión (Hydrogen, 1 fps) | 10 de 28 (36 %) |
| + 3 fps, alta resolución, prompt con piezas vecinas | 13 de 28 (46 %) |
| + truco del volante y corrección de lados | 15 de 28 (54 %) |
| **+ Gemini 4 Neon** | **18 de 28 (64 %)** |

| Modo de razonamiento (elisenda + jordi) | Análisis por vídeo | Encontrados (de 15) |
|---|---|---|
| `low` | ~25 s | 9 |
| `medium` | ~50 s | 10 |
| **normal (por defecto)** | ~1,5 min | **12** |

Rodi no cuenta el tiempo de proceso, así que usamos el modo normal.

**Errores en las fichas de referencia.** Al revisar los fotogramas encontramos dos fallos en las fichas de
ejemplo, en los que nuestro sistema tenía razón:

- **sergi:** la ficha tiene **los lados invertidos**. A los 6–9 s se ve el volante (lateral izquierdo) y a
  los ~30 s la tapa del depósito del BMW X1 (lateral derecho). Corregido en `eval/gt_n5.json`.
- **elisenda:** la ficha dice que el frontal no tiene daños, pero hay una **rayada visible en la esquina
  izquierda del paragolpes delantero** (se ve en la ampliación de nuestra ficha).

Además, parte de los daños "sobrantes" son daños reales que la referencia cuenta de otra forma, así que la
cifra real es algo mejor que la que da el script.

**Prueba con un coche real** (vídeo nocturno con un iPhone): con la regla de poca luz y la verificación, de
6 daños confirmados 5 eran reales; los falsos (sobre todo abolladuras por las sombras) quedaron como
*Pendiente de verificar*.

### N2 y N3

- **N2:** `eval/N2.py` con `eval/n2_gt.csv` → 93 % de campos correctos en 7 fotos.
- **N3:** `eval/n3.py` con `eval/n3_gt.csv` — pendiente de llenar con medidas reales del profundímetro.

---

## Servicios y librerías

| Servicio / librería | Para qué |
|---|---|
| **Google Gemini API** — `gemini-4-neon` | Lectura del flanco (N2) y análisis del vídeo de 360° (N5) |
| **Google Gemini API** — `gemini-4-hydrogen` | Localizar y verificar cada daño en su fotograma (N5) |
| FastAPI + Uvicorn | Backend |
| Pydantic | Contratos de datos (`core/schemas.py`) |
| OpenCV + NumPy | N3 completo; fotogramas, círculos, ampliaciones y brillo del vídeo (N5); realce del flanco (N2) |
| Pillow + pillow-heif | Abrir fotos, también HEIC del iPhone |
| ffmpeg | Comprimir vídeos grandes antes de enviarlos a Gemini |
| Jinja2 | Plantillas del informe y de la ficha |
| Playwright (Chromium) | Informe a PDF |

N1, N3 y N4 funcionan en local, sin ningún servicio externo.

## Datos y privacidad

- Los datos de Rodi (`data/`) y todo lo generado a partir de ellos (`eval/salidas*`, `eval/fichas/`,
  `datos_app/`) están en `.gitignore`: **no se publican ni se reutilizan fuera de la HackEPS**, como pide Rodi.
- Usamos la API de Gemini en modalidad de pago (no la capa gratuita), en la que el contenido enviado no se
  usa para mejorar los productos de Google.
- Cada vídeo se **borra de los servidores de Gemini** en cuanto termina el análisis.
- Las claves de API están en `.env`, que tampoco se sube.

## Estructura del repositorio

```
api/main.py              backend (FastAPI)
core/schemas.py          contratos de datos de todos los niveles
core/n1_parser.py        N1
core/tablas.py           tablas de índices de carga y velocidad
core/n4_informe.py       N4
vision/n2_flanco.py      N2
vision/n3_dibujo.py      N3 (+ n3_calibracion.json)
vision/n5_360.py         N5 · análisis del vídeo
vision/n5_ficha.py       N5 · ficha visual
web/                     app móvil
templates/               informe del cliente (N4 + N5) y ficha de entrada (N5)
corregir.py              script de corrección
eval/                    evaluación (N2, N3, N5) y tests del script
tests/                   tests del N3
data/                    datos de Rodi (no se sube)
```

## Equipo

Yasmin, Nicole, Carla y Gerard - Cygnus
