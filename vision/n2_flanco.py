import json
import os
import re
import sys
import time
from datetime import date
from pathlib import Path

import cv2
import numpy as np
from dotenv import load_dotenv
from google import genai
from google.genai import types
from PIL import Image
from pillow_heif import register_heif_opener

register_heif_opener()
load_dotenv()

MODELO = os.getenv("GEMINI_MODEL", "gemini-4-neon")
UMBRAL_NITIDEZ = float(os.getenv("N2_UMBRAL_NITIDEZ", "40"))
PENSAR_P1 = os.getenv("N2_PENSAR_P1", "low") or None
PENSAR_P2 = os.getenv("N2_PENSAR_P2")
LADO_P1 = int(os.getenv("N2_LADO_P1", "2048"))

PROMPT_FLANCO = """Eres un experto en neumáticos que lee el texto en relieve del flanco a partir de fotos.
Recibes 2 imágenes del MISMO neumático y mismo encuadre: la original y una versión en gris con el
relieve realzado. Combina lo que veas en ambas.
El texto es negro sobre goma negra y puede estar curvado, girado o boca abajo.
Lee SOLO el neumático principal (el más grande y centrado). Ignora otros neumáticos de fondo.

QUÉ BUSCAR
- Medida: como 205/55 R16 91V. Puede llevar prefijo (P, LT), "ZR" o doble índice de carga (91/89).
- DOT: "DOT" seguido de grupos de letras y números. La fecha son 4 dígitos (semana+año, 3423 = semana 34
  de 2023), normalmente en un óvalo aparte al final. Si solo hay 3 dígitos, devuélvelos tal cual.
- Marcas extra: M+S, 3PMSF, XL, Run Flat (RFT, ROF, SSR...).
- Fabricante y modelo.

Devuelve SOLO este JSON:
{"texto_leido": "texto relevante tal cual, separado por |",
 "ancho_mm": 205, "perfil_pct": 55, "construccion": "R", "llanta_pulgadas": 16,
 "indice_carga": "91", "codigo_velocidad": "V", "dot": "3423", "marcas": ["M+S"],
 "fabricante": "Michelin", "modelo": "Primacy 4",
 "confianza": {"medida": "alta", "indice_carga": "alta", "codigo_velocidad": "alta", "dot": "media"},
 "dudosos": ["dot"],
 "dot_bbox": [ymin, xmin, ymax, xmax]}

REGLAS
- Campo no legible -> null. NUNCA inventes.
- confianza: "alta" claro, "media" algún carácter dudoso, "baja" casi no se ve.
- Confianza media o baja -> también en "dudosos".
- Confusiones típicas: 8/B, 0/O/D, 1/I/7, 5/S, 2/Z, 6/G.
- Rangos normales: ancho 125-355, perfil 25-85, llanta 12-24, semana 01-53.
- dot_bbox: caja de TODO el código DOT (incluido el grupo de la fecha), coordenadas 0-1000.
  Si ves la palabra DOT aunque no leas los dígitos, da igualmente la caja. Si no hay DOT, null."""

PROMPT_DOT = """Estas imágenes son recortes ampliados de la MISMA zona del flanco de un neumático,
con distintas rotaciones. Contienen el código DOT.
Lee el código completo. La fecha son los 4 últimos dígitos (semana+año), normalmente en un óvalo aparte.
Devuelve SOLO: {"dot_completo": "DOT 1A50F WX1R 2124", "dot": "2124", "confianza": "alta"}
Si no se ve la fecha, "dot": null. NUNCA inventes."""


PROMPT_TIRAS = """Eres un experto en neumáticos que lee el texto en relieve del flanco.
Recibes varias TIRAS del flanco de UN neumático, ya desenrolladas: el anillo se ha convertido en
bandas rectas, así que el texto está horizontal y del derecho. Las tiras van en orden y se solapan
un poco; un mismo texto puede salir en dos tiras seguidas. El texto es negro sobre goma negra.

QUÉ BUSCAR
- Medida: como 205/55 R16 91V. Puede llevar prefijo (P, LT), "ZR" o doble índice de carga (91/89).
- DOT: "DOT" seguido de grupos de letras y números. La fecha son 4 dígitos (semana+año, 3423 = semana 34
  de 2023), normalmente en un óvalo aparte al final. Si solo hay 3 dígitos, devuélvelos tal cual.
- Marcas extra: M+S, 3PMSF, XL, Run Flat (RFT, ROF, SSR...).
- Fabricante y modelo.

Devuelve SOLO este JSON:
{"texto_leido": "texto relevante tal cual, separado por |",
 "ancho_mm": 205, "perfil_pct": 55, "construccion": "R", "llanta_pulgadas": 16,
 "indice_carga": "91", "codigo_velocidad": "V", "dot": "3423", "marcas": ["M+S"],
 "fabricante": "Michelin", "modelo": "Primacy 4",
 "confianza": {"medida": "alta", "indice_carga": "alta", "codigo_velocidad": "alta", "dot": "media"},
 "dudosos": ["dot"],
 "dot_tira": 2}

REGLAS
- Campo no legible -> null. NUNCA inventes.
- confianza: "alta" claro, "media" algún carácter dudoso, "baja" casi no se ve.
- Confianza media o baja -> también en "dudosos".
- Confusiones típicas: 8/B, 0/O/D, 1/I/7, 5/S, 2/Z, 6/G.
- Rangos normales: ancho 125-355, perfil 25-85, llanta 12-24, semana 01-53.
- dot_tira: índice (empezando en 0) de la tira donde está el código DOT con la fecha. Si no hay DOT, null."""

R_LLANTA = float(os.getenv("N2_R_LLANTA", "0.6"))
N_TIRAS = int(os.getenv("N2_N_TIRAS", "4"))


def desenrollar(img, cx, cy, r, r_int=R_LLANTA):
    """Convierte el anillo del flanco en una tira recta: radio exterior arriba, texto del derecho."""
    largo = int(2 * np.pi * r)
    polar = cv2.warpPolar(img, (int(r), largo), (cx, cy), r, cv2.WARP_POLAR_LINEAR)
    return cv2.rotate(polar[:, int(r * r_int):], cv2.ROTATE_90_COUNTERCLOCKWISE)


def _tiras(img, circulo, n=N_TIRAS, solape=0.2):
    h, w = img.shape[:2]
    cx, cy, r = circulo[0] * w, circulo[1] * h, circulo[2] * min(w, h)
    tira = desenrollar(img, cx, cy, r)
    tira = np.concatenate([tira, tira[:, : int(tira.shape[1] * solape / n)]], axis=1)
    paso = tira.shape[1] // (n + solape)
    ancho = int(paso * (1 + solape))
    trozos = [tira[:, int(i * paso): int(i * paso) + ancho] for i in range(n)]
    return [cv2.cvtColor(_clahe(t), cv2.COLOR_GRAY2BGR) for t in trozos]


def _cliente():
    timeout_ms = int(float(os.getenv("N2_TIMEOUT_S", "90")) * 1000)
    return genai.Client(api_key=os.environ["GEMINI_API_KEY"],
                        http_options=types.HttpOptions(timeout=timeout_ms))


def _cargar(ruta):
    img = Image.open(ruta).convert("RGB")
    return cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)


def _jpg(img, lado_max=3072):
    h, w = img.shape[:2]
    escala = min(1.0, lado_max / max(h, w))
    if escala < 1:
        img = cv2.resize(img, None, fx=escala, fy=escala, interpolation=cv2.INTER_AREA)
    return cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 92])[1].tobytes()


def _clahe(img):
    gris = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    return cv2.createCLAHE(clipLimit=3.0, tileGridSize=(8, 8)).apply(gris)


def _pedir(cliente, imagenes, prompt, intentos=3, pensar=None, lado_max=3072):
    partes = [types.Part.from_bytes(data=_jpg(i, lado_max), mime_type="image/jpeg") for i in imagenes]
    extra = {"thinking_config": types.ThinkingConfig(thinking_level=pensar)} if pensar else {}
    for i in range(intentos):
        try:
            resp = cliente.models.generate_content(
                model=MODELO,
                contents=partes + ["Lee el neumático."],
                config=types.GenerateContentConfig(
                    system_instruction=prompt,
                    response_mime_type="application/json",
                    media_resolution=types.MediaResolution.MEDIA_RESOLUTION_HIGH,
                    temperature=0,
                    **extra,
                ),
            )
            r = json.loads(resp.text)
            return r[0] if isinstance(r, list) else r
        except Exception:
            if i == intentos - 1:
                raise
            time.sleep(2 * (i + 1))


def _nitidez(img):
    gris = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    f = 1024 / max(gris.shape)
    if f < 1:
        gris = cv2.resize(gris, None, fx=f, fy=f, interpolation=cv2.INTER_AREA)
    return cv2.Laplacian(gris, cv2.CV_64F).var()


DEBUG = bool(os.getenv("N2_DEBUG"))


def _log(msg):
    if DEBUG:
        print(msg, file=sys.stderr)


RANGOS = {"ancho_mm": (125, 355), "perfil_pct": (25, 85), "llanta_pulgadas": (12, 24)}
VELOCIDADES = set("LMNPQRSTUHVWYZ")


def _validar(r, confianza, errores):
    for campo, (lo, hi) in RANGOS.items():
        v = r.get(campo)
        if v is None:
            continue
        try:
            v = float(v)
        except (TypeError, ValueError):
            v = None
        if v is None or not lo <= v <= hi:
            errores.append(f"{campo} fuera de rango: {r.get(campo)}")
            r[campo] = None
            confianza["medida"] = "baja"
    ic = r.get("indice_carga")
    if ic is not None:
        partes = str(ic).replace(" ", "").split("/")
        if not all(p.isdigit() and 50 <= int(p) <= 130 for p in partes):
            errores.append(f"indice_carga fuera de rango: {ic}")
            r["indice_carga"] = None
            confianza["indice_carga"] = "baja"
    cv = r.get("codigo_velocidad")
    if cv is not None and str(cv).upper() not in VELOCIDADES:
        errores.append(f"codigo_velocidad desconocido: {cv}")
        r["codigo_velocidad"] = None
        confianza["codigo_velocidad"] = "baja"
    if r.get("construccion") and str(r["construccion"]).upper() not in ("R", "ZR", "D", "B"):
        r["construccion"] = None


def _recortes_dot(img, bbox, margen=0.4, ancho_min=1600):
    h, w = img.shape[:2]
    y0, x0, y1, x1 = [v / 1000 for v in bbox]
    dy, dx = (y1 - y0) * margen, (x1 - x0) * margen
    y0, y1 = max(0, y0 - dy), min(1, y1 + dy)
    x0, x1 = max(0, x0 - dx), min(1, x1 + dx)
    rec = img[int(y0 * h):int(y1 * h), int(x0 * w):int(x1 * w)]
    if rec.size == 0:
        return []
    if max(rec.shape[:2]) < ancho_min:
        f = ancho_min / max(rec.shape[:2])
        rec = cv2.resize(rec, None, fx=f, fy=f, interpolation=cv2.INTER_CUBIC)
    rec = cv2.cvtColor(_clahe(rec), cv2.COLOR_GRAY2BGR)
    if rec.shape[0] > rec.shape[1]:
        return [cv2.rotate(rec, cv2.ROTATE_90_CLOCKWISE), cv2.rotate(rec, cv2.ROTATE_90_COUNTERCLOCKWISE)]
    return [rec, cv2.rotate(rec, cv2.ROTATE_180)]


def _limpiar_dot(codigo):
    """Deja solo la fecha: "34 23" -> "3423", "DOT 4B2X 3423" -> "3423", "3423)" -> "3423"."""
    if codigo is None:
        return None
    texto = str(codigo)
    solo_cifras = re.sub(r"\D", "", texto)
    if len(solo_cifras) in (3, 4):
        return solo_cifras
    grupos = [g for g in re.findall(r"\d+", texto) if len(g) >= 3]
    return grupos[-1][-4:] if grupos else texto.strip()


def _parsear_dot(codigo, hoy=None):
    hoy = hoy or date.today()
    codigo = _limpiar_dot(codigo)
    if not codigo or not codigo.isdigit() or len(codigo) not in (3, 4):
        return None, "dot ilegible"
    if len(codigo) == 3:
        return {"codigo": codigo, "semana": None, "anio": None, "antiguedad_anios": None}, \
            "DOT de 3 dígitos: fabricado antes del año 2000"
    semana, anio = int(codigo[:2]), 2000 + int(codigo[2:])
    if not 1 <= semana <= 53 or anio > hoy.year:
        return None, f"dot fuera de rango: {codigo}"
    fabricado = date.fromisocalendar(anio, min(semana, 52), 1)
    return {"codigo": codigo, "semana": semana, "anio": anio,
            "antiguedad_anios": round((hoy - fabricado).days / 365.25, 1)}, None


def formato_corto(r):
    def v(x):
        if x is None:
            return "?"
        return str(int(x)) if isinstance(x, float) and x.is_integer() else str(x)
    texto = (f'{v(r.get("ancho_mm"))}/{v(r.get("perfil_pct"))} '
             f'{r.get("construccion") or "R"}{v(r.get("llanta_pulgadas"))} '
             f'{v(r.get("indice_carga"))}{v(r.get("codigo_velocidad"))}')
    if r.get("dot"):
        texto += f' {r["dot"]["codigo"]}'
    return texto


def analizar_n2(ruta_img, cliente=None, circulo=None):
    """circulo=(cx, cy, r) en fracciones de la imagen: la rueda está encajada en ese círculo
    (foto hecha con la guía de la app). Entonces se desenrolla el flanco antes de leerlo."""
    cliente = cliente or _cliente()
    errores = []
    t0 = time.time()
    img = _cargar(ruta_img)
    if _nitidez(img) < UMBRAL_NITIDEZ:
        errores.append("foto posiblemente movida o desenfocada, repetir")

    tiras = _tiras(img, circulo) if circulo else None
    if tiras:
        if DEBUG:
            Path("debug").mkdir(exist_ok=True)
            for i, t in enumerate(tiras):
                cv2.imwrite(f"debug/{Path(ruta_img).stem}_tira_{i}.jpg", t)
        r = _pedir(cliente, tiras, PROMPT_TIRAS, pensar=PENSAR_P1, lado_max=4096)
    else:
        r = _pedir(cliente, [img, cv2.cvtColor(_clahe(img), cv2.COLOR_GRAY2BGR)], PROMPT_FLANCO,
                   pensar=PENSAR_P1, lado_max=LADO_P1)
    confianza = r.get("confianza") or {}
    _validar(r, confianza, errores)
    dot_txt = r.get("dot")

    _log(f"pasada 1: {time.time() - t0:.1f}s")
    recortes = None
    if tiras and confianza.get("dot") != "alta" and isinstance(r.get("dot_tira"), int) \
            and 0 <= r["dot_tira"] < len(tiras):
        t = tiras[r["dot_tira"]]
        recortes = [cv2.resize(t, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)]
    elif not tiras and r.get("dot_bbox"):
        recortes = _recortes_dot(img, r["dot_bbox"])
    if recortes is not None:
        t1 = time.time()
        if recortes and DEBUG:
            Path("debug").mkdir(exist_ok=True)
            for i, rec in enumerate(recortes):
                cv2.imwrite(f"debug/{Path(ruta_img).stem}_dot_{i}.jpg", rec)
        if recortes:
            r2 = _pedir(cliente, recortes, PROMPT_DOT, pensar=PENSAR_P2)
            _log(f"pasada 2 (dot): {time.time() - t1:.1f}s")
            if r2.get("dot"):
                confianza["dot"] = "alta" if r2["dot"] == dot_txt else r2.get("confianza") or "media"
                dot_txt = r2["dot"]
                r["texto_leido"] = f'{r.get("texto_leido", "")} | {r2.get("dot_completo", "")}'
            elif dot_txt:
                confianza["dot"] = "baja"

    dot, err = _parsear_dot(dot_txt)
    if err:
        if dot is None:
            err = "DOT: necesaria revisión manual"
            if "INSIDE" in (r.get("texto_leido") or "").upper():
                err += " (es el flanco interior: la fecha está en el exterior)"
        errores.append(err)
        if dot is None:
            confianza["dot"] = "baja"

    salida = {
        "nivel": 2,
        "id": Path(ruta_img).stem,
        "ancho_mm": r.get("ancho_mm"),
        "perfil_pct": r.get("perfil_pct"),
        "construccion": r.get("construccion"),
        "llanta_pulgadas": r.get("llanta_pulgadas"),
        "indice_carga": r.get("indice_carga"),
        "codigo_velocidad": r.get("codigo_velocidad"),
        "dot": dot,
        "marcas": r.get("marcas") or [],
        "fabricante": r.get("fabricante"),
        "modelo": r.get("modelo"),
        "texto_leido": r.get("texto_leido"),
        "confianza": confianza,
        "errores": errores,
    }
    salida["codigo_neumatico"] = formato_corto(salida)
    return salida


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    corto = "--corto" in sys.argv
    circulo = next((tuple(map(float, a.split("=", 1)[1].split(","))) for a in sys.argv
                    if a.startswith("--circulo=")), None)
    if not args:
        print("Uso: python -m vision.n2_flanco [--corto] [--circulo=cx,cy,r] foto1.jpg [foto2.heic ...]")
        sys.exit(1)
    cliente = _cliente()
    for ruta in args:
        t = time.time()
        r = analizar_n2(ruta, cliente, circulo=circulo)
        print(r["codigo_neumatico"] if corto else json.dumps(r, ensure_ascii=False, indent=2))
        if os.getenv("N2_DEBUG"):
            print(f"nitidez={_nitidez(_cargar(ruta)):.0f}  tiempo={time.time() - t:.1f}s", file=sys.stderr)
