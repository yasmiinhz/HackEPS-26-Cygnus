# Rodi Vision

**Reto de Rodi Motor Services · HackEPS 2026 (10ª edición, Universitat de Lleida)**

App para la recepción del taller: con la cámara del móvil, el recepcionista lee los neumáticos, mide el
dibujo y graba una vuelta de 360° al coche. La app genera el informe para el cliente y la **ficha de
entrada** con los daños localizados y fotografiados. Objetivo de Rodi: menos de 3 minutos por vehículo,
sin formación previa.

```
 Móvil (web, HTTPS)                    Portátil / servidor (FastAPI)                     Servicios
┌──────────────────┐   fotos, vídeo   ┌───────────────────────────────┐   vídeo, fotos   ┌────────────────┐
│ 1 Matrícula      │ ───────────────► │ api/main.py                   │ ───────────────► │ Gemini API     │
│ 2 Flancos (N2)   │                  │  ├─ N1/N2  core · vision      │                  │ (Google AI)    │
│ 3 Bandas  (N3)   │ ◄─────────────── │  ├─ N3     vision/n3_dibujo   │ ◄─────────────── │                │
│ 4 Vuelta 360 (N5)│   JSON, fichas   │  ├─ N4     core/n4_informe    │      JSON        └────────────────┘
│ 5 Informe (N4)   │                  │  └─ N5     vision/n5_360 +    │
└──────────────────┘                  │            vision/n5_ficha    │  OpenCV · ffmpeg (local)
                                      └───────────────────────────────┘
```

---

## Puesta en marcha

### 1. Requisitos

- Python 3.10 o superior
- [ffmpeg](https://ffmpeg.org/) (`brew install ffmpeg` en macOS) — opcional, pero recomendado: comprime los vídeos grandes antes de enviarlos a Gemini
- Una clave de la API de Gemini ([Google AI Studio](https://aistudio.google.com))

### 2. Instalación

```bash
git clone <repo> && cd HackEPS-26-Cygnus
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Los datos de Rodi (`data/`) **no están en el repositorio** (ver [Datos y privacidad](#datos-y-privacidad)):
cópialos a mano en la raíz del proyecto.

### 3. Configuración (`.env` en la raíz, nunca se sube a git)

```bash
GEMINI_API_KEY=tu_clave
GEMINI_MODEL=gemini-4-neon
```

Opciones avanzadas del N5 (todas tienen un valor por defecto razonable):

| Variable | Por defecto | Qué hace |
|---|---|---|
| `N5_FPS` | `3` | Fotogramas por segundo que analiza Gemini (por defecto mira 1) |
| `N5_ALTA_RES` | `1` | Pide a Gemini las imágenes del vídeo en alta resolución |
| `N5_CORREGIR_LADOS` | `1` | Corrige izquierda/derecha según el recorrido de la cámara |
| `N5_MODELO_CAJAS` | `gemini-4-hydrogen` | Modelo rápido para localizar cada daño en su fotograma |
| `N5_UMBRAL_OSCURO` | `75` | Brillo medio (0–255) por debajo del cual el vídeo se considera con poca luz |
| `N5_MAX_MB` | `20` | Tamaño a partir del cual el vídeo se comprime antes de enviarlo |
| `N5_THINKING` | *(vacío)* | `low` / `medium` para respuestas más rápidas (detecta menos daños; ver evaluación) |

### 4. Arrancar

```bash
uvicorn api.main:app --host 0.0.0.0 --port 8000 --reload
```

Abre **http://localhost:8000**: el backend sirve también la app web y las fichas generadas.
`GET /salud` indica qué niveles están disponibles.

Para usarla **desde el móvil** hace falta HTTPS (el navegador no da acceso a la cámara sin él):

- **Tailscale** (lo que usamos para probar; privado, solo los dispositivos del equipo):
  `tailscale serve 8000` → `https://<tu-mac>.<tailnet>.ts.net`
- **ngrok** (enlace público, útil si se prueba en un móvil ajeno): `ngrok http 8000`

Si la API no responde, la app funciona con datos de prueba y lo avisa; `?mock` en la URL lo fuerza.

---

## Cómo funciona

### La app (`web/`)

Web móvil sin instalación (HTML + JS). Flujo en 5 pasos con cronómetro (aviso a los 2:24, rojo a los 3:00).
Si un nivel falla o aún no está implementado, el recepcionista **corrige a mano** y el flujo sigue: así lo
pide Rodi ("si un nivel no os sale, introducid los datos a mano y seguid").

**Grabación guiada de la vuelta de 360°.** Para que todos los vídeos se graben igual, la cámara se abre
dentro de la página con un marco para encuadrar el coche, una barra de 8 tramos, un croquis con un punto que
indica dónde colocarse e instrucciones que cambian solas (frontal → lado del conductor → trasera → lado del
copiloto). La app envía con el vídeo el segundo en que empieza cada tramo, así el N5 sabe con certeza qué
lado del coche se ve en cada momento. También se puede subir un vídeo ya grabado (MOV o MP4).

### Backend (`api/main.py`)

| Método | Ruta | Entrada | Devuelve |
|---|---|---|---|
| POST | `/inspeccion` | `{"matricula"}` | `{"id_inspeccion"}` |
| POST | `/inspeccion/{id}/flanco/{pos}` | `foto` | `ResultadoN2` |
| POST | `/inspeccion/{id}/banda/{pos}` | `fotos` (1–3) | `ResultadoN3` |
| PUT | `/inspeccion/{id}/neumatico/{pos}` | corrección manual | neumático actualizado |
| POST | `/inspeccion/{id}/video360` | `video` + `tramos` (opcional) | `FichaN5` |
| GET | `/inspeccion/{id}/informe` | — | `InformeN4` |

`pos` ∈ `DI`, `DD`, `TI`, `TD`. Todos los datos siguen los contratos de `core/schemas.py`. Cada endpoint
importa la función de su nivel; si no existe o falla, devuelve el modelo vacío con el motivo en `errores`.

### Niveles 1 a 4

| Nivel | Módulo | Responsable | Estado |
|---|---|---|---|
| N1 · Descifra el código | `core/n1_parser.py` | P1 | *pendiente de documentar* |
| N2 · Lee el flanco | `vision/n2_flanco.py` | P2 | *pendiente de documentar* |
| N3 · Profundidad del dibujo | `vision/n3_dibujo.py` | P3 | *pendiente de documentar* |
| N4 · Informe para el cliente | `core/n4_informe.py` | P1 | *pendiente de documentar* (el backend ya genera un informe básico con el semáforo y la recomendación por eje) |

### Nivel 5 · Vuelta de 360° y ficha de entrada

```
vídeo ─► [comprimir si es grande] ─► Gemini (gemini-4-neon) ─► daños + recorrido ─► corregir lados ─► regla de luz
                                                                                                │
ficha HTML/PDF ◄─ plantilla ◄─ croquis ◄─ círculo rojo + ampliación ◄─ caja del daño (Hydrogen) ◄─ fotograma (OpenCV)
```

1. **Análisis del vídeo** (`vision/n5_360.py`). Gemini recibe el vídeo a 3 fps y en alta resolución con un
   prompt en castellano que fija las reglas del taller: izquierda y derecha **siempre desde el conductor**,
   un vocabulario cerrado de piezas y tipos de daño, cuidado con reflejos, gotas y líneas de diseño, y
   "ante la duda, anótalo con confianza baja" (la ficha protege al taller). Devuelve matrícula, modelo,
   color, daños con su segundo de inicio y fin, agrupados por golpe, y qué lado se ve en cada momento.
2. **Corrección de lados.** Para saber qué lateral está viendo, Gemini busca el volante a través de las
   ventanillas. Después, el código comprueba cada daño contra el recorrido (el de la grabación guiada si lo
   hay; si no, el que deduce Gemini) y corrige izquierda/derecha si no cuadra.
3. **Regla de poca luz.** De noche, las sombras parecen abolladuras. Si el brillo medio del vídeo es bajo o
   Gemini indica que la iluminación es mala, las abolladuras pasan a *Pendiente de verificar*.
4. **Estados.** Confianza alta → *Confirmado*; media o baja → *Pendiente de verificar*. Si un daño de un
   golpe está confirmado, todo el golpe lo está (como en las fichas de ejemplo de Rodi).
5. **Ficha visual y verificación** (`vision/n5_ficha.py`). Para cada daño se extrae su fotograma y un
   modelo rápido (Hydrogen), en una sola llamada, **localiza el daño y comprueba si se ve de verdad** (todas
   las llamadas en paralelo). Si un daño *Confirmado* no se aprecia en su fotograma, pasa a *Pendiente de
   verificar* y la ficha lo explica en las notas: así lo confirmado es más fiable. Después se dibuja el
   círculo rojo numerado y la ampliación, y un croquis del coche visto desde arriba con los daños numerados.
6. **Ficha de entrada** (`templates/ficha.html`), con la estructura de las fichas de ejemplo de Rodi:
   datos del vehículo, resumen, tabla de daños, foto, croquis, zonas sin daños, detalle de cada daño con
   vista general y ampliación, notas de la inspección y página de conformidad y firma. Se guarda como PDF
   desde el navegador (Cmd/Ctrl + P).

Uso desde la terminal, sin la app:

```bash
python -m vision.n5_360 data/elisenda.mp4     # análisis -> eval/salidas/elisenda.json
python -m vision.n5_ficha data/elisenda.mp4   # ficha    -> eval/fichas/elisenda/ficha.html
python -m vision.n5_ficha VIDEO FICHA.json    # rehace una ficha existente (p. ej. de la app) sin reanalizar
```

---

## Evaluación del N5

`eval/n5.py` compara nuestras fichas con las 5 fichas de ejemplo de Rodi (`eval/gt_n5.json`, pasadas a
mano a nuestro vocabulario de piezas). Un daño cuenta como encontrado si coincide la pieza y el momento del
vídeo (±3 s).

```bash
python -m eval.n5            # reutiliza los análisis guardados (no gasta)
python -m eval.n5 --rehacer  # vuelve a analizar con Gemini
```

| Versión | Daños de referencia encontrados |
|---|---|
| Primera versión (Hydrogen, 1 fps) | 10 de 28 (36 %) |
| + 3 fps, alta resolución, prompt con piezas vecinas | 13 de 28 (46 %) |
| + truco del volante y corrección de lados | 15 de 28 (54 %) |
| **+ Gemini 4 Neon** | **18 de 28 (64 %)** |

Velocidad frente a calidad (Elisenda + Jordi, 15 daños de referencia):

| Modo de razonamiento | Análisis por vídeo | Encontrados |
|---|---|---|
| `low` | ~25 s | 9 |
| `medium` | ~50 s | 10 |
| **normal (por defecto)** | ~1,5 min | **12** |

Rodi no cuenta el tiempo de proceso, así que usamos el modo normal.

**Errores en las fichas de referencia.** Al revisar los fotogramas encontramos dos fallos en las fichas de
ejemplo, en los que nuestro sistema tenía razón:

- **sergi**: la ficha tiene **los lados invertidos**. A los 6–9 s se ve el volante (lateral izquierdo) y a
  los ~30 s la tapa del depósito del BMW X1 (lateral derecho). Lo hemos corregido en `eval/gt_n5.json`.
- **elisenda**: la ficha dice que el frontal no tiene daños, pero hay una **rayada visible en la esquina
  izquierda del paragolpes delantero** (se ve claramente en la ampliación de nuestra ficha).

Además, muchos de los daños "sobrantes" son daños reales que la referencia cuenta de otra forma (por
ejemplo, los dos retrovisores descoloridos de jordi son un único daño en la referencia), así que la cifra
real es algo mejor que la que da el script.

**Prueba con un coche real** (grabación de noche con un iPhone, 15 daños detectados): de los daños que
salieron como *Confirmado*, casi todos eran reales; los falsos (sobre todo abolladuras por las sombras)
quedaron como *Pendiente de verificar* o pasan a ese estado con la regla de poca luz.

---

## Servicios y librerías

| Servicio / librería | Para qué |
|---|---|
| **Google Gemini API** — `gemini-4-neon` | Análisis del vídeo de 360° (N5) |
| **Google Gemini API** — `gemini-4-hydrogen` | Localizar cada daño en su fotograma (N5) |
| FastAPI + Uvicorn | Backend |
| Pydantic | Contratos de datos (`core/schemas.py`) |
| OpenCV | Fotogramas, círculos, ampliaciones, brillo del vídeo |
| ffmpeg | Comprimir vídeos grandes antes de enviarlos a Gemini |
| Jinja2 | Plantilla de la ficha de entrada |

*(Los responsables de N1–N4 añaden aquí los servicios que usen.)*

---

## Datos y privacidad

- Los datos de Rodi (`data/`) y todo lo que se genera a partir de ellos (`eval/salidas*`, `eval/fichas/`,
  `datos_app/`) están en `.gitignore`: **no se publican ni se reutilizan fuera de la HackEPS**, como pide Rodi.
- Usamos la API de Gemini en modalidad de pago (no la capa gratuita), en la que el contenido enviado no se
  usa para mejorar los productos de Google.
- Cada vídeo se **borra de los servidores de Gemini** en cuanto termina el análisis.
- Las claves de API están en `.env`, que tampoco se sube.

---

## Estructura del repositorio

```
api/main.py          backend (FastAPI)
core/schemas.py      contratos de datos de todos los niveles
core/n1_parser.py    N1 · P1
core/n4_informe.py   N4 · P1
vision/n2_flanco.py  N2 · P2
vision/n3_dibujo.py  N3 · P3
vision/n5_360.py     N5 · análisis del vídeo · P4
vision/n5_ficha.py   N5 · ficha visual · P4
web/                 app móvil · P4
templates/ficha.html plantilla de la ficha de entrada
corregir.py          script de corrección · P1
eval/                evaluación (N5: n5.py + gt_n5.json)
data/                datos de Rodi (no se sube)
```

## Equipo

*(Nombres del equipo.)*
## Estructura

```
core/           # P1: modelos de datos, tablas, reglas, semáforo
  schemas.py    #     modelos pydantic de TODOS los contratos
  n1_parser.py
  n4_informe.py
vision/
  n2_flanco.py  # P2
  n3_dibujo.py  # P3
  n5_360.py     # P4
api/main.py     # FastAPI: endpoints de la app
web/            # P4: app móvil (HTML/JS)
templates/      # informe cliente (N4) y ficha de taller (N5)
corregir.py     # script de corrección (P1)
eval/           # scripts de evaluación con nuestros datos
data/           # datos de Rodi, NO se sube a GitHub (.gitignore)
```

`data/` no viene con el clon: cada uno tiene que copiarla en la raíz del repo.

## N3 · Profundidad del dibujo (P3)

`vision/n3_dibujo.py` → `analizar_n3(rutas_img, id_elemento=None, zonas=None) -> dict` (contrato `ResultadoN3`).

**Método (plan A, `moneda_1eur`).** La moneda de 1 € (23,25 mm) se mete de canto en la ranura. La goma
del taco de delante tapa la parte hundida, así que `profundidad = 23,25 − altura visible`. Se detecta la
moneda (Hough + manchas claras, borde fino con rayos radiales + RANSAC, elipse si la foto está algo
inclinada) y la línea de la goma sobre la moneda (columna a columna + RANSAC). Como
`profundidad = 11,625 · (1 − d/R)` (d = distancia centro→línea, R = radio en esa dirección), no hace falta
la escala en px/mm. Corrección de sesgo opcional en `vision/n3_calibracion.json` (`eval/n3.py --calibrar`).
Todo en CPU, sin servicios de IA externos.

### Protocolo de fotos N3

1. Mete una moneda de 1 € **de canto** hasta el fondo de la ranura, y haz la foto **de frente a la cara de la moneda**, con el móvil a la altura de la banda (ni desde arriba ni desde abajo) y recto.
2. Buena luz, sin sombras fuertes ni reflejos sobre la moneda, móvil quieto (toca la pantalla sobre la moneda para enfocar). La moneda debe ocupar al menos 1/5 del ancho de la foto.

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

Cuántas fotos y qué zona es cada una:

| Fotos | Qué se mide |
|---|---|
| 3 | En orden: interior (hacia el centro del coche), centro, exterior. Una moneda por foto. |
| 2 | Foto 1 = interior, foto 2 = exterior. El centro queda `null` con su aviso. |
| 1 con 3 monedas | De **izquierda a derecha en la foto**: interior, centro, exterior. |
| 1 con 1 moneda | Se asigna a `centro`; interior y exterior quedan `null`. |
| 1 con 2 monedas | Error: no se sabe qué zona falta. |

Si la app sabe la zona de cada foto, puede pasarla: `analizar_n3(fotos, zonas=["exterior"])`.

**Moneda de 50 céntimos.** También vale una de 50 céntimos (24,25 mm, toda dorada), con el mismo protocolo:
`analizar_n3(fotos, moneda="50cent")` → `metodo: "moneda_50cent"`. Hay que indicar qué moneda se ha usado: si
se mide una de 50 céntimos como si fuera de 1 €, la profundidad sale un ~4 % más baja (−0,3 mm con 8 mm).
Todas las fotos de una misma llamada deben llevar la misma moneda.

**Control de calidad** (umbrales al principio del módulo): foto oscura/quemada, borrosa (anchura del borde
de la moneda en mm), moneda no encontrada, muy pequeña, muy inclinada, varias monedas ambiguas, moneda
entera (no metida en la ranura), línea de la goma ambigua o medida fuera de rango → la zona va a `null` y se
pide repetir la foto en `errores`. Las señales intermedias bajan la `confianza` (alta/media/baja).

**Uso por línea de comandos:**
`python -m vision.n3_dibujo foto_int.jpg foto_cen.jpg foto_ext.jpg --id neum_DI [--moneda 50cent] [--depurar carpeta/]`
(`--depurar` guarda las fotos con la moneda y la línea dibujadas).

**Evaluación:** fotos en `data/n3/` y medidas del profundímetro en `eval/n3_gt.csv` (`foto,zona,mm`), y
`python eval/n3.py` da MAE global y por zona, error máximo, sesgo, % ≤ 0,5 mm y ≤ 1 mm, rechazadas y las 5
peores. `python eval/n3_sintetico.py` crea fotos **SINTÉTICAS** en `data/n3_sintetico/`, solo para probar el
pipeline (no sirven para calibrar). Tests: `python -m pytest tests/test_n3.py`.
