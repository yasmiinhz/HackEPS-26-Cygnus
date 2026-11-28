"""N5 · ficha de entrada visual (P4).

Pasos 2-6 del pipeline: a partir de la FichaN5 (paso 1, vision/n5_360.py):
  2. saca el fotograma de cada daño (OpenCV, sin ffmpeg),
  3. pide a Gemini la caja del daño en ese fotograma y dibuja el círculo rojo numerado + ampliación,
  4. (el agrupado y los estados ya vienen de schemas.py),
  5. dibuja el croquis del coche con los daños numerados,
  6. genera la ficha HTML con el formato del PDF de Rodi (se imprime a PDF desde el navegador).

Uso (desde la raíz del repo):
    python -m vision.n5_ficha data/elisenda.mp4
    python -m vision.n5_ficha VIDEO FICHA.json   # rehace la ficha de otro análisis (p. ej. de la app)
Usa eval/salidas/elisenda.json si existe (no vuelve a analizar el vídeo) y escribe
eval/fichas/elisenda/ficha.html con sus imágenes.
"""

from __future__ import annotations

import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date
from pathlib import Path
from typing import Callable, Optional

import cv2
from jinja2 import Environment, FileSystemLoader, select_autoescape

from core.schemas import Dano, FichaN5

RAIZ = Path(__file__).resolve().parent.parent
ROJO = (40, 40, 210)  # BGR

# ---------------------------------------------------------------------------
# Textos para el cliente
# ---------------------------------------------------------------------------

NOMBRES = {
    "paragolpes_delantero": "Paragolpes delantero", "paragolpes_trasero": "Paragolpes trasero",
    "capo": "Capó", "techo": "Techo", "porton": "Portón trasero", "lunas": "Lunas",
    "aleta_delantera_izq": "Aleta delantera izquierda", "aleta_delantera_dcha": "Aleta delantera derecha",
    "aleta_trasera_izq": "Aleta trasera izquierda", "aleta_trasera_dcha": "Aleta trasera derecha",
    "puerta_delantera_izq": "Puerta delantera izquierda", "puerta_delantera_dcha": "Puerta delantera derecha",
    "puerta_trasera_izq": "Puerta trasera izquierda", "puerta_trasera_dcha": "Puerta trasera derecha",
    "retrovisor_izq": "Retrovisor izquierdo", "retrovisor_dcha": "Retrovisor derecho",
    "faro_izq": "Faro izquierdo", "faro_dcha": "Faro derecho",
    "piloto_izq": "Piloto trasero izquierdo", "piloto_dcha": "Piloto trasero derecho",
    "llanta_DI": "Llanta delantera izquierda", "llanta_DD": "Llanta delantera derecha",
    "llanta_TI": "Llanta trasera izquierda", "llanta_TD": "Llanta trasera derecha",
    "taloneras_izq": "Talonera izquierda", "taloneras_dcha": "Talonera derecha",
}
NOMBRES_ZONA = {
    "frontal": "frontal", "trasera": "trasera", "capo": "capó", "techo": "techo", "lunas": "lunas",
    "lateral_izquierdo": "lateral izquierdo", "lateral_derecho": "lateral derecho",
}


def zona_texto(d: Dano) -> str:
    nombre = NOMBRES.get(d.pieza, d.pieza.replace("_", " ").capitalize())
    if d.posicion:
        return f"{nombre}, {d.posicion.replace('_', ' ')}"
    return nombre


def resumen_texto(ficha: FichaN5) -> str:
    n = len(ficha.danos)
    if n == 0:
        return "No se han detectado desperfectos en el exterior del vehículo."
    partes = [f"Se han detectado {n} desperfecto{'s' if n != 1 else ''} en el exterior del vehículo."]
    grupos: dict[int, list[int]] = {}
    for d in ficha.danos:
        if d.grupo is not None:
            grupos.setdefault(d.grupo, []).append(d.n)
    for nums in grupos.values():
        if len(nums) > 1:
            lista = ", ".join(map(str, nums[:-1])) + f" y {nums[-1]}"
            partes.append(f"Los puntos {lista} corresponden a un mismo golpe.")
    if any(d.estado == "Pendiente de verificar" for d in ficha.danos):
        partes.append("Los puntos marcados como pendiente de verificar se revisarán junto al cliente antes de firmar.")
    return " ".join(partes)


# ---------------------------------------------------------------------------
# Paso 2 · fotogramas
# ---------------------------------------------------------------------------


def fotograma(video: Path, t: float):
    """Fotograma en el segundo t (BGR). None si no se puede leer."""
    cap = cv2.VideoCapture(str(video))
    try:
        cap.set(cv2.CAP_PROP_POS_MSEC, max(0.0, t) * 1000)
        ok, img = cap.read()
        return img if ok else None
    finally:
        cap.release()


def t_central(d: Dano) -> float:
    if d.t_inicio is None:
        return 0.0
    return (d.t_inicio + d.t_fin) / 2 if d.t_fin is not None else d.t_inicio


# ---------------------------------------------------------------------------
# Paso 3 · localizar con Gemini y dibujar
# ---------------------------------------------------------------------------


def localizar_gemini(img, d: Dano):
    """Una sola llamada a Gemini (modelo rápido) que localiza el daño Y verifica si se ve de verdad.
    Devuelve (caja, veredicto): caja = (x1, y1, x2, y2) en 0-1 o None; veredicto = "si" | "no" | "dudoso"."""
    from dotenv import load_dotenv
    from google import genai
    from google.genai import types

    load_dotenv()
    cliente = genai.Client(api_key=os.getenv("GEMINI_API_KEY"))
    ok, jpg = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 92])
    if not ok:
        return None, "dudoso"
    prompt = (
        f"Eres perito de un taller. En esta foto de un coche se ha anotado este desperfecto: «{d.descripcion}» "
        f"({zona_texto(d)}).\n"
        "1) ¿Se ve REALMENTE en esta foto? Sé estricto: reflejos, sombras, gotas, suciedad o líneas de diseño "
        "de la carrocería NO son desperfectos. Responde \"si\" si se ve claramente, \"no\" si no hay ningún "
        "desperfecto en esa zona, \"dudoso\" si no se puede asegurar.\n"
        "2) Si se ve (o es dudoso), dónde está, como caja [ymin, xmin, ymax, xmax] normalizada de 0 a 1000.\n"
        "Responde SOLO con JSON: {\"visible\": \"si|no|dudoso\", \"box_2d\": [ymin, xmin, ymax, xmax] o null}"
    )
    r = cliente.models.generate_content(
        model=os.getenv("N5_MODELO_CAJAS", "gemini-4-hydrogen"),  # tarea fácil: modelo rápido
        contents=[types.Part.from_bytes(data=jpg.tobytes(), mime_type="image/jpeg"), prompt],
        config=types.GenerateContentConfig(response_mime_type="application/json", temperature=0.1),
    )
    texto = (r.text or "").strip()
    datos = json.loads(texto[texto.find("{"): texto.rfind("}") + 1])
    veredicto = str(datos.get("visible", "dudoso")).strip().lower().replace("í", "i")
    if veredicto not in ("si", "no", "dudoso"):
        veredicto = "dudoso"
    caja = datos.get("box_2d")
    if not caja or len(caja) != 4:
        return None, veredicto
    ymin, xmin, ymax, xmax = [max(0.0, min(1000.0, float(v))) / 1000 for v in caja]
    if xmax <= xmin or ymax <= ymin:
        return None, veredicto
    return (xmin, ymin, xmax, ymax), veredicto  # nuestro formato: x1, y1, x2, y2


def aplicar_verificacion(d: Dano, veredicto: Optional[str], ficha: FichaN5) -> None:
    """Un daño Confirmado que no se aprecia en su fotograma pasa a Pendiente de verificar.
    - "no": siempre.
    - "dudoso": solo si su confianza no era alta (los de confianza alta se mantienen: el
      fotograma elegido puede no ser el mejor momento del vídeo)."""
    if d.estado != "Confirmado" or veredicto in (None, "si"):
        return
    if veredicto == "no" or (veredicto == "dudoso" and d.confianza != "alta"):
        d.estado = "Pendiente de verificar"
        motivo = "no se aprecia en el fotograma" if veredicto == "no" else "no se aprecia con claridad en el fotograma"
        ficha.notas.append(f"El punto {d.n} pasa a pendiente de verificar: {motivo}.")


def _marcar(img, caja_px, n: int, grosor: int):
    x1, y1, x2, y2 = caja_px
    cx, cy = (x1 + x2) // 2, (y1 + y2) // 2
    ax, ay = max(12, int((x2 - x1) * 0.62)), max(12, int((y2 - y1) * 0.62))
    cv2.ellipse(img, (cx, cy), (ax, ay), 0, 0, 360, ROJO, grosor, cv2.LINE_AA)
    # chapa numerada arriba a la derecha del círculo
    r = max(13, img.shape[1] // 22)
    bx = min(img.shape[1] - r - 2, int(cx + ax * 0.7))
    by = max(r + 2, int(cy - ay * 0.7))
    cv2.circle(img, (bx, by), r, ROJO, -1, cv2.LINE_AA)
    escala = r / 16
    (tw, th), _ = cv2.getTextSize(str(n), cv2.FONT_HERSHEY_SIMPLEX, escala, 2)
    cv2.putText(img, str(n), (bx - tw // 2, by + th // 2), cv2.FONT_HERSHEY_SIMPLEX, escala, (255, 255, 255), 2, cv2.LINE_AA)


def dibujar(img, bbox, n: int) -> tuple:
    """Devuelve (vista_general, ampliacion) con el círculo rojo numerado."""
    h, w = img.shape[:2]
    general = img.copy()
    if bbox is None:
        return general, None
    x1, y1, x2, y2 = int(bbox[0] * w), int(bbox[1] * h), int(bbox[2] * w), int(bbox[3] * h)
    _marcar(general, (x1, y1, x2, y2), n, grosor=max(2, w // 200))

    # Ampliación: recorte alrededor de la caja (2,5 veces su tamaño, mínimo un 35 % del lado corto)
    lado = max(int(max(x2 - x1, y2 - y1) * 2.5), int(min(w, h) * 0.35))
    cx, cy = (x1 + x2) // 2, (y1 + y2) // 2
    rx1, ry1 = max(0, cx - lado // 2), max(0, cy - lado // 2)
    rx2, ry2 = min(w, rx1 + lado), min(h, ry1 + lado)
    rx1, ry1 = max(0, rx2 - lado), max(0, ry2 - lado)
    recorte = img[ry1:ry2, rx1:rx2].copy()
    escala = 600 / max(1, recorte.shape[1])
    recorte = cv2.resize(recorte, None, fx=escala, fy=escala, interpolation=cv2.INTER_CUBIC)
    caja_rec = tuple(int(v * escala) for v in (x1 - rx1, y1 - ry1, x2 - rx1, y2 - ry1))
    _marcar(recorte, caja_rec, n, grosor=4)
    return general, recorte


# ---------------------------------------------------------------------------
# Paso 5 · croquis (coche visto desde arriba, el frontal arriba)
# ---------------------------------------------------------------------------

POS_CROQUIS = {
    "paragolpes_delantero": (100, 22), "faro_izq": (62, 34), "faro_dcha": (138, 34), "capo": (100, 78),
    "lunas": (100, 118), "techo": (100, 175), "porton": (100, 292), "paragolpes_trasero": (100, 322),
    "piloto_izq": (62, 310), "piloto_dcha": (138, 310),
    "aleta_delantera_izq": (48, 70), "aleta_delantera_dcha": (152, 70),
    "puerta_delantera_izq": (44, 140), "puerta_delantera_dcha": (156, 140),
    "puerta_trasera_izq": (44, 205), "puerta_trasera_dcha": (156, 205),
    "aleta_trasera_izq": (48, 268), "aleta_trasera_dcha": (152, 268),
    "retrovisor_izq": (18, 112), "retrovisor_dcha": (182, 112),
    "llanta_DI": (22, 82), "llanta_DD": (178, 82), "llanta_TI": (22, 258), "llanta_TD": (178, 258),
    "taloneras_izq": (30, 172), "taloneras_dcha": (170, 172),
}


def croquis_svg(ficha: FichaN5) -> str:
    marcas, usados = [], {}
    for d in ficha.danos:
        x, y = POS_CROQUIS.get(d.pieza, (100, 175))
        k = usados.get(d.pieza, 0)
        usados[d.pieza] = k + 1
        # varios daños en la misma pieza: alrededor del punto, sin salirse del dibujo
        dx, dy = [(0, 0), (19, 0), (-19, 0), (10, -17), (-10, -17), (29, -17), (-29, -17), (0, -34)][k % 8]
        if y < 60:
            dy = -dy  # en el frontal se escalonan hacia abajo
        x, y = min(188, max(12, x + dx)), min(333, max(14, y + dy))
        color = "#c62828" if d.estado == "Confirmado" else "#b8860b"
        marcas.append(
            f'<circle cx="{x}" cy="{y}" r="9" fill="{color}"/>'
            f'<text x="{x}" y="{y + 4}" text-anchor="middle" font-size="11" font-weight="700" fill="#fff">{d.n}</text>'
        )
    return f"""<svg viewBox="0 0 200 345" xmlns="http://www.w3.org/2000/svg" class="croquis" role="img" aria-label="Croquis de daños">
  <text x="100" y="9" text-anchor="middle" font-size="9" fill="#6b7280">DELANTE</text>
  <rect x="26" y="66" width="12" height="34" rx="4" fill="#2b2f36"/><rect x="162" y="66" width="12" height="34" rx="4" fill="#2b2f36"/>
  <rect x="26" y="242" width="12" height="34" rx="4" fill="#2b2f36"/><rect x="162" y="242" width="12" height="34" rx="4" fill="#2b2f36"/>
  <path d="M60 14 Q100 6 140 14 L160 60 L162 300 Q160 330 140 334 L60 334 Q40 330 38 300 L40 60 Z" fill="#f4f5f7" stroke="#2b2f36" stroke-width="2"/>
  <path d="M58 100 Q100 88 142 100 L136 132 L64 132 Z" fill="#dfe3e8" stroke="#2b2f36" stroke-width="1"/>
  <rect x="64" y="132" width="72" height="110" rx="6" fill="none" stroke="#2b2f36" stroke-width="1"/>
  <path d="M64 242 L136 242 L140 272 Q100 280 60 272 Z" fill="#dfe3e8" stroke="#2b2f36" stroke-width="1"/>
  <rect x="8" y="106" width="22" height="10" rx="3" fill="#f4f5f7" stroke="#2b2f36"/><rect x="170" y="106" width="22" height="10" rx="3" fill="#f4f5f7" stroke="#2b2f36"/>
  <text x="10" y="200" font-size="8" fill="#6b7280" transform="rotate(-90 10 200)">IZQUIERDA</text>
  <text x="190" y="155" font-size="8" fill="#6b7280" transform="rotate(90 190 155)">DERECHA</text>
  {''.join(marcas)}
</svg>"""


# ---------------------------------------------------------------------------
# Paso 6 · ficha HTML
# ---------------------------------------------------------------------------


def generar_ficha(
    video: str | Path,
    ficha: FichaN5,
    carpeta: Optional[Path] = None,
    localizar: Optional[Callable] = localizar_gemini,
) -> Path:
    """Genera la ficha HTML con imágenes. Rellena bbox de cada daño y ficha_url. Devuelve la ruta."""
    video = Path(video)
    carpeta = carpeta or (RAIZ / "eval" / "fichas" / ficha.id)
    carpeta.mkdir(parents=True, exist_ok=True)

    portada = fotograma(video, 1.0)
    if portada is not None:
        cv2.imwrite(str(carpeta / "portada.jpg"), portada)

    t0 = time.time()
    imagenes = {d.n: fotograma(video, t_central(d)) for d in ficha.danos}

    # Cajas de todos los daños a la vez (antes, una detrás de otra: era lo más lento)
    pendientes = [d for d in ficha.danos if d.bbox is None and imagenes[d.n] is not None]
    if localizar is not None and pendientes:
        with ThreadPoolExecutor(max_workers=8) as pool:
            futuros = {pool.submit(localizar, imagenes[d.n], d): d for d in pendientes}
            for futuro in as_completed(futuros):
                d = futuros[futuro]
                try:
                    resultado = futuro.result()
                except Exception as e:  # sin caja: se enseña el fotograma sin círculo
                    ficha.notas.append(f"No se pudo localizar el daño {d.n} en la imagen ({type(e).__name__}).")
                    continue
                # localizar puede devolver solo la caja o (caja, veredicto)
                if isinstance(resultado, tuple) and len(resultado) == 2 and isinstance(resultado[1], str):
                    d.bbox, veredicto = resultado
                    aplicar_verificacion(d, veredicto, ficha)
                else:
                    d.bbox = resultado
    bajados = sum(1 for n in ficha.notas if "pasa a pendiente de verificar" in n)
    print(f"[N5] {len(pendientes)} daños localizados y verificados en {time.time() - t0:.0f} s"
          f" ({bajados} pasan a pendiente)", flush=True)

    detalles = []
    for d in ficha.danos:
        img = imagenes[d.n]
        item = {"d": d, "zona": zona_texto(d), "general": None, "zoom": None}
        if img is not None:
            general, zoom = dibujar(img, d.bbox, d.n)
            cv2.imwrite(str(carpeta / f"dano_{d.n}_general.jpg"), general)
            item["general"] = f"dano_{d.n}_general.jpg"
            if zoom is not None:
                cv2.imwrite(str(carpeta / f"dano_{d.n}_zoom.jpg"), zoom)
                item["zoom"] = f"dano_{d.n}_zoom.jpg"
        detalles.append(item)

    env = Environment(loader=FileSystemLoader(RAIZ / "templates"), autoescape=select_autoescape(["html"]))
    html = env.get_template("ficha.html").render(
        ficha=ficha,
        fecha=date.today().strftime("%d/%m/%Y"),
        resumen=resumen_texto(ficha),
        detalles=detalles,
        croquis=croquis_svg(ficha),
        sin_danos=", ".join(NOMBRES_ZONA.get(z, z.replace("_", " ")) for z in ficha.sin_danos),
        portada="portada.jpg" if portada is not None else None,
    )
    salida = carpeta / "ficha.html"
    salida.write_text(html, encoding="utf-8")
    ficha.ficha_url = str(salida)
    (carpeta / "ficha.json").write_text(ficha.model_dump_json(indent=2), encoding="utf-8")
    return salida


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Uso: python -m vision.n5_ficha data/elisenda.mp4")
        sys.exit(1)
    ruta = Path(sys.argv[1])
    guardada = Path(sys.argv[2]) if len(sys.argv) > 2 else RAIZ / "eval" / "salidas" / f"{ruta.stem}.json"
    if len(sys.argv) > 2:  # ficha existente: se borran cajas, estados y notas añadidas para rehacerlas
        datos = json.loads(guardada.read_text(encoding="utf-8"))
        for dd in datos.get("danos", []):
            dd["bbox"], dd["estado"] = None, None
        datos["notas"] = [n for n in datos.get("notas", []) if "pasa a pendiente de verificar" not in n]
        ficha = FichaN5.model_validate(datos)
        print(f"Rehaciendo la ficha a partir de {guardada}")
        salida = generar_ficha(ruta, ficha, carpeta=RAIZ / "eval" / "fichas" / f"{ruta.parent.name}_{ruta.stem}")
        print(f"Ficha generada: {salida}")
        sys.exit(0)
    if guardada.exists():
        ficha = FichaN5.model_validate_json(guardada.read_text(encoding="utf-8"))
        print(f"Usando el análisis guardado en {guardada}")
    else:
        from vision.n5_360 import analizar_n5

        print("Analizando el vídeo con Gemini…")
        ficha = analizar_n5(ruta)
    salida = generar_ficha(ruta, ficha)
    print(f"Ficha generada: {salida}\nÁbrela en el navegador (y Cmd+P para guardarla como PDF).")
