"""N3: profundidad del dibujo (P3).

Plan A ("moneda_1eur"): una moneda de 1 EUR (23,25 mm) se mete de canto en la
ranura y se fotografía de frente. La goma del taco que queda delante tapa la parte
de la moneda hundida en la ranura, así que:

    profundidad = 23,25 mm - altura visible de la moneda

Si la línea de la goma está a una distancia ``d`` por debajo del centro de la
moneda y ``R`` es el radio de la moneda en esa misma dirección (todo en píxeles):

    profundidad = (23,25 / 2) * (1 - d / R)

La escala en px/mm se cancela: solo importa el cociente d/R. Con una elipse
ajustada (foto algo inclinada) se usa el radio en la dirección normal a la línea,
y el cociente sigue siendo correcto bajo proyección afín.

Pasos por foto: abrir -> exposición -> candidatos de moneda (Hough + manchas
claras) -> ajuste fino del borde (rayos radiales + RANSAC + elipse) -> línea de la
goma (columnas + RANSAC) -> profundidad -> control de calidad -> confianza.

Función pública única y pura: ``analizar_n3(rutas_img) -> dict``.
"""

from __future__ import annotations

import json
import math
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional, Sequence, Union

import cv2
import numpy as np

if __package__ in (None, ""):  # ejecutado como script: python vision/n3_dibujo.py
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.schemas import Profundidades, ResultadoN3  # noqa: E402

# ---------------------------------------------------------------------------
# Constantes (umbrales PROVISIONALES: recalibrar con fotos reales, ver eval/n3.py)
# ---------------------------------------------------------------------------

# Monedas admitidas: diámetro (mm), valor de "metodo" y nombre para los mensajes.
# El cálculo solo usa el diámetro: profundidad = (D/2) * (1 - d/R).
MONEDAS = {
    "1eur": {"diametro_mm": 23.25, "metodo": "moneda_1eur", "nombre": "1 €"},
    "50cent": {"diametro_mm": 24.25, "metodo": "moneda_50cent", "nombre": "50 céntimos"},
}
MONEDA_POR_DEFECTO = "1eur"
DIAMETRO_MONEDA_MM = MONEDAS[MONEDA_POR_DEFECTO]["diametro_mm"]
METODO = MONEDAS[MONEDA_POR_DEFECTO]["metodo"]
ZONAS = ("interior", "centro", "exterior")

LADO_TRABAJO_PX = 1600          # la foto se reduce a este lado mayor antes de medir
SIGMA_SUAVIZADO_PX = 1.2        # suavizado previo a buscar bordes

# Exposición (imagen completa, gris 0-255)
UMBRAL_OSCURA_MEDIA = 35.0      # media de gris por debajo -> foto oscura
UMBRAL_QUEMADA_FRAC = 0.25      # fracción de píxeles >= 250 por encima -> foto quemada
UMBRAL_REFLEJO_MONEDA_FRAC = 0.35  # fracción de la moneda saturada -> confianza media

# Nitidez
UMBRAL_NITIDEZ_GLOBAL = 12.0    # var. del laplaciano; solo para explicar un "no hay moneda"
UMBRAL_DESENFOQUE_MM_MEDIA = 0.25   # anchura (sigma) del borde de la moneda, en mm
UMBRAL_DESENFOQUE_MM_RECHAZO = 0.50

# Moneda
MIN_RADIO_MONEDA_PX = 40        # en la imagen de trabajo (~3,4 px/mm)
MAX_RADIO_MONEDA_FRAC = 0.48    # radio máx. respecto al lado menor
MIN_ARCO_VISIBLE_GRADOS = 150   # borde de la moneda visible; por debajo se rechaza
ARCO_CONFIANZA_BAJA_GRADOS = 165  # entre 150 y 165 se mide con confianza baja (dedos tapando el borde)
MIN_CONTRASTE_MONEDA = 25.0     # gris moneda - gris goma
MIN_PUNTUACION_MONEDA = 0.30
RATIO_ELIPSE_MEDIA = 0.93       # eje menor / eje mayor: por debajo -> confianza media
RATIO_ELIPSE_RECHAZO = 0.85     # por debajo -> foto demasiado inclinada
# La elipse sustituye al círculo si está achatada por debajo de esto y encaja claramente mejor. Con
# 0,965 se descartaban elipses buenas de monedas achatadas un 2-3 % y el círculo (radio del eje
# corto, centro desplazado) daba hasta 0,5 mm menos.
RATIO_ELIPSE_MODELO = 0.985
DIFERENCIA_MODELOS_MM_MEDIA = 0.25  # círculo vs elipse dan medidas distintas -> media
DIFERENCIA_MODELOS_MM_BAJA = 0.50   # -> baja
MAX_DIFERENCIA_RADIOS = 0.30    # varias monedas en una foto: radios parecidos
RADIO_HOUGH_PX = 45             # radio al que se reduce cada franja para buscar círculos (velocidad)
MAX_MONEDAS_POR_FOTO = 3
# Tipo de moneda por el color: amarillo (b - a de Lab) del anillo menos el del centro.
# 1 €: centro plateado (+13 a +25 en fotos reales); 50 céntimos: toda dorada (0 a +6);
# 2 €: anillo plateado (-26). Del centro dorado de una de 2 € solo, sale "toda dorada".
UMBRAL_PATRON_BIMETALICA = 9.0
# Con 50 céntimos (toda de oro nórdico) solo cuentan como moneda los círculos dorados por dentro:
# amarillo (b - a de Lab) de la mitad superior del disco. Monedas reales: +44 a +54; agujeros del
# tapacubos, muelles, nudillos o la mano: +20 como mucho.
UMBRAL_DORADO_50C = 25.0

# Línea de la goma
MIN_COLUMNAS_LINEA = 12
MIN_FRAC_INLIERS_LINEA = 0.60   # por debajo -> línea ambigua
RESIDUO_LINEA_MM_MEDIA = 0.20
RESIDUO_LINEA_MM_BAJA = 0.35
INCLINACION_LINEA_MEDIA_GRADOS = 12.0
INCLINACION_LINEA_RECHAZO_GRADOS = 30.0
MAX_FRAC_COLUMNAS_SIN_TAPAR = 0.5

# Rango físico plausible
MAX_PROFUNDIDAD_MM = 11.0       # turismo/SUV nuevo: 8-10 mm
MIN_PROFUNDIDAD_TOLERANCIA_MM = -0.5  # pequeños negativos se recortan a 0

ARCHIVO_CALIBRACION = Path(__file__).with_name("n3_calibracion.json")

_NIVEL_CONF = {"alta": 2, "media": 1, "baja": 0}
_CONF_NIVEL = {v: k for k, v in _NIVEL_CONF.items()}


# ---------------------------------------------------------------------------
# Estructuras internas
# ---------------------------------------------------------------------------


@dataclass
class Moneda:
    cx: float
    cy: float
    r: float
    elipse: tuple  # ((cx, cy), (w, h), ang) de OpenCV
    ratio_elipse: float
    arco_grados: float
    contraste: float
    gris_moneda: float
    gris_goma: float
    sigma_borde_px: float
    puntuacion: float
    elipse_alternativa: Optional[tuple] = None  # el otro modelo (círculo o elipse) para contrastar
    ajuste: float = 0.0  # fracción de puntos del canto a menos de ~1 % del radio (lo ceñido del círculo)


@dataclass
class Medida:
    mm: Optional[float] = None
    confianza: str = "alta"
    error: Optional[str] = None
    avisos: list = field(default_factory=list)
    x: float = 0.0  # centro de la moneda, para ordenar de izquierda a derecha
    moneda: Optional[Moneda] = None
    linea: Optional[tuple] = None  # (nx, ny, c) con nx*x + ny*y = c

    def bajar(self, nivel: str, aviso: str) -> None:
        self.confianza = _CONF_NIVEL[min(_NIVEL_CONF[self.confianza], _NIVEL_CONF[nivel])]
        self.avisos.append(aviso)


class _ErrorFoto(Exception):
    """Fallo de una foto con mensaje para recepción."""


# ---------------------------------------------------------------------------
# Utilidades geométricas
# ---------------------------------------------------------------------------


def _circulo_3p(p):
    (x1, y1), (x2, y2), (x3, y3) = p
    d = 2 * (x1 * (y2 - y3) + x2 * (y3 - y1) + x3 * (y1 - y2))
    if abs(d) < 1e-9:
        return None
    s1, s2, s3 = x1 * x1 + y1 * y1, x2 * x2 + y2 * y2, x3 * x3 + y3 * y3
    ux = (s1 * (y2 - y3) + s2 * (y3 - y1) + s3 * (y1 - y2)) / d
    uy = (s1 * (x3 - x2) + s2 * (x1 - x3) + s3 * (x2 - x1)) / d
    return ux, uy, math.hypot(x1 - ux, y1 - uy)


def _circulo_ls(pts):
    """Ajuste algebraico de Kåsa."""
    x, y = pts[:, 0], pts[:, 1]
    a = np.column_stack([x, y, np.ones_like(x)])
    b = x * x + y * y
    sol, *_ = np.linalg.lstsq(a, b, rcond=None)
    cx, cy = sol[0] / 2, sol[1] / 2
    return cx, cy, math.sqrt(max(sol[2] + cx * cx + cy * cy, 1e-9))


def _ransac_circulo(pts, tol, rng, iters=300):
    n = len(pts)
    if n < 8:
        return None, None
    mejor, mejor_in = None, None
    for _ in range(iters):
        c = _circulo_3p(pts[rng.choice(n, 3, replace=False)])
        if c is None:
            continue
        res = np.abs(np.hypot(pts[:, 0] - c[0], pts[:, 1] - c[1]) - c[2])
        inl = res < tol
        if mejor_in is None or inl.sum() > mejor_in.sum():
            mejor, mejor_in = c, inl
    if mejor_in is None or mejor_in.sum() < 8:
        return None, None
    c = _circulo_ls(pts[mejor_in])
    res = np.abs(np.hypot(pts[:, 0] - c[0], pts[:, 1] - c[1]) - c[2])
    inl = res < tol
    if inl.sum() >= 8:
        c = _circulo_ls(pts[inl])
    return c, inl


def _ransac_linea(pts, tol, rng, iters=300):
    n = len(pts)
    mejor_in = None
    for _ in range(iters):
        i, j = rng.choice(n, 2, replace=False)
        p, q = pts[i], pts[j]
        d = q - p
        norma = math.hypot(*d)
        if norma < 1e-6:
            continue
        nrm = np.array([-d[1], d[0]]) / norma
        inl = np.abs((pts - p) @ nrm) < tol
        if mejor_in is None or inl.sum() > mejor_in.sum():
            mejor_in = inl
    if mejor_in is None or mejor_in.sum() < 2:
        return None, None
    sel = pts[mejor_in]
    vx, vy, x0, y0 = cv2.fitLine(sel.astype(np.float32), cv2.DIST_L2, 0, 0.01, 0.01).ravel()
    nx, ny = -vy, vx
    if ny < 0:  # normal apuntando hacia abajo (hacia la goma)
        nx, ny = -nx, -ny
    c = nx * x0 + ny * y0
    inl = np.abs(pts @ np.array([nx, ny]) - c) < tol
    return (float(nx), float(ny), float(c)), inl


def _radio_en_direccion(elipse, nx, ny):
    """Semiancho de la elipse en la dirección (nx, ny) (función soporte)."""
    (_, _), (w, h), ang = elipse
    t = math.radians(ang)
    ux, uy = math.cos(t), math.sin(t)  # eje de anchura w
    vx, vy = -uy, ux                    # eje de altura h
    return math.hypot(w / 2 * (ux * nx + uy * ny), h / 2 * (vx * nx + vy * ny))


# ---------------------------------------------------------------------------
# Detección de la moneda
# ---------------------------------------------------------------------------


def _candidatos(gris_u8):
    h, w = gris_u8.shape
    lado = min(h, w)
    rmax = int(lado * MAX_RADIO_MONEDA_FRAC)
    cands = []
    suave = cv2.medianBlur(gris_u8, 5)
    # Por franjas de radio: si no, los arcos grandes (el perfil del neumático) se
    # llevan todos los votos y la moneda no sale entre los primeros candidatos.
    r_lo = MIN_RADIO_MONEDA_PX // 2
    while r_lo < rmax:
        r_hi = min(rmax, int(r_lo * 2.2))
        # Hough cuesta ~ bordes x rango de radios. La pasada con umbral bajo (p1=60) coge todo el
        # dibujo de la goma y era ~90 % del tiempo: se hace en una imagen reducida donde el radio
        # mínimo de la franja mide ~RADIO_HOUGH_PX. La de umbral alto (bordes fuertes, de donde sale
        # la moneda) sigue a tamaño completo. El círculo exacto lo da después _refinar.
        s = min(1.0, RADIO_HOUGH_PX / r_lo)
        reducida = suave if s == 1.0 else cv2.resize(suave, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
        for p1, img, esc in ((120, suave, 1.0), (60, reducida, s)):
            lo, hi = max(1, round(r_lo * esc)), max(2, round(r_hi * esc))
            circ = cv2.HoughCircles(
                img, cv2.HOUGH_GRADIENT, dp=1.5, minDist=max(lo, 10),
                param1=p1, param2=max(20, int(lo * 0.5)), minRadius=lo, maxRadius=hi,
            )
            if circ is not None:
                cands += [(float(x) / esc, float(y) / esc, float(rc) / esc) for x, y, rc in circ[0][:5]]
        if r_hi >= rmax:
            break
        r_lo = int(r_hi * 0.9)
    # Manchas claras (la moneda es metal claro sobre goma oscura)
    _, masc = cv2.threshold(suave, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    masc = cv2.morphologyEx(masc, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
    conts, _ = cv2.findContours(masc, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    for c in sorted(conts, key=cv2.contourArea, reverse=True)[:8]:
        (x, y), r = cv2.minEnclosingCircle(c)
        if MIN_RADIO_MONEDA_PX * 0.5 <= r <= rmax and cv2.contourArea(c) > 0.35 * math.pi * r * r:
            cands.append((float(x), float(y), float(r)))
    return cands


def _rayos_fuera_de_rango(gris_f, cx, cy, r0, f_max) -> bool:
    """Centro/radio no finitos o absurdos (ajuste sobre algo que no es la moneda): no se barre."""
    h, w = gris_f.shape[:2]
    return not all(map(math.isfinite, (cx, cy, r0))) or r0 <= 0 or f_max * r0 > 2 * max(h, w)


def _caidas_exteriores(perf, der, j, k: int, max_listel: int, media):
    """Canto de la moneda en cada rayo cuando hay sombra en el listel. Con luz lateral, la pared
    interior del listel (el borde en relieve) queda en sombra y su caída de luz puede ser más
    fuerte que la del canto. Si tras la caída j la luz se recupera (el listel iluminado) y vuelve
    a caer poco después, se toma esa caída exterior. Vectorizado: un valor por rayo."""
    n = perf.shape[1]
    filas, idx = np.arange(len(j)), np.arange(n)[None, :]
    fin = np.minimum(n - 1, j + max_listel)
    ok = fin - j >= 4
    j2 = np.argmin(np.where((idx >= (j + 2)[:, None]) & (idx <= fin[:, None]), der, np.inf), axis=1)
    ok &= der[filas, j2] <= 0.4 * der[filas, j]  # la segunda caída no es mucho más floja
    tramo = (idx >= j[:, None]) & (idx <= j2[:, None])
    v = np.argmin(np.where(tramo, perf, np.inf), axis=1)
    valle = perf[filas, v]
    meseta = np.max(np.where(tramo & (idx >= v[:, None]), perf, -np.inf), axis=1)
    dentro = media(np.maximum(0, j - k), np.maximum(1, j - 2))
    a = np.minimum(j2 + 2, n - 1)
    fuera = np.where(j2 + 2 < n, media(a, np.maximum(np.minimum(j2 + k, n), a + 1)), perf[:, -1])
    ok &= (meseta - valle >= 0.5 * (dentro - valle)) & (meseta - fuera >= MIN_CONTRASTE_MONEDA * 0.6)
    return np.where(ok, j2, j)


_PASO_RAYO = 0.5


def _perfiles(gris_f, cx, cy, r0, f_min, f_max, n_rayos):
    """Luz a lo largo de n_rayos rayos desde (cx, cy), de f_min*r0 a f_max*r0, y su derivada,
    más la media por tramos de cada rayo (sumas acumuladas)."""
    radios = np.arange(f_min * r0, f_max * r0, _PASO_RAYO, dtype=np.float32)
    ang = np.arange(n_rayos, dtype=np.float32) * (2 * math.pi / n_rayos)
    xs = (cx + np.cos(ang)[:, None] * radios[None, :]).astype(np.float32)
    ys = (cy + np.sin(ang)[:, None] * radios[None, :]).astype(np.float32)
    perf = cv2.remap(gris_f, xs, ys, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    der = np.gradient(perf, _PASO_RAYO, axis=1)
    filas = np.arange(n_rayos)
    acum = np.concatenate([np.zeros((n_rayos, 1)), np.cumsum(perf, axis=1, dtype=np.float64)], axis=1)

    def media(a, b):  # media de perf[i, a_i:b_i] en cada rayo (a < b)
        return (acum[filas, b] - acum[filas, a]) / (b - a)

    return radios, ang, perf, der, media


def _fraccion_listel(gris_f, cx, cy, r0, n_rayos=180) -> float:
    """Fracción de rayos en los que el canto exterior (fuera del listel en sombra) no coincide con
    la caída de luz más fuerte: si es pequeña, no hace falta ajustar con el canto exterior."""
    if _rayos_fuera_de_rango(gris_f, cx, cy, r0, 1.35):
        return 0.0
    radios, _ang, perf, der, media = _perfiles(gris_f, cx, cy, r0, 0.7, 1.35, n_rayos)
    if len(radios) < 8:
        return 0.0
    j = np.argmin(der, axis=1)
    k = max(3, int(0.07 * r0 / _PASO_RAYO))
    j2 = _caidas_exteriores(perf, der, j, k, max(4, int(0.12 * r0 / _PASO_RAYO)), media)
    return float((j2 != j).mean())


def _bordes_radiales(gris_f, cx, cy, r0, f_min, f_max, n_rayos=180, exterior=False):
    """Canto en cada uno de n_rayos rayos: la caída de luz más fuerte (o, con ``exterior``, la de
    fuera del listel en sombra). Devuelve (puntos, salto de luz, pendiente) de los rayos válidos."""
    paso = _PASO_RAYO
    if _rayos_fuera_de_rango(gris_f, cx, cy, r0, f_max):
        return np.zeros((0, 2)), np.zeros(0), np.zeros(0)
    radios, ang, perf, der, media = _perfiles(gris_f, cx, cy, r0, f_min, f_max, n_rayos)
    n = len(radios)
    if n < 4:  # rayo demasiado corto (radio diminuto): sin bordes
        return np.zeros((0, 2)), np.zeros(0), np.zeros(0)
    k = max(3, int(0.07 * r0 / paso))
    filas = np.arange(n_rayos)
    j = np.argmin(der, axis=1)
    if exterior:
        j = _caidas_exteriores(perf, der, j, k, max(4, int(0.12 * r0 / paso)), media)
    valido = (j >= 1) & (j < n - 1)
    j = np.clip(j, 1, n - 2)
    dentro = media(np.maximum(0, j - k), np.maximum(1, j - 2))
    a = np.minimum(j + 2, n - 1)
    fuera = np.where(j + 2 < n, media(a, np.maximum(np.minimum(j + k, n), a + 1)), perf[:, -1])
    s = dentro - fuera
    valido &= s >= MIN_CONTRASTE_MONEDA * 0.6
    da, db, dc = der[filas, j - 1], der[filas, j], der[filas, j + 1]
    den = da - 2 * db + dc
    off = np.where(np.abs(den) > 1e-9, 0.5 * (da - dc) / np.where(den == 0, 1, den), 0.0)
    r = radios[j] + np.clip(off, -1, 1) * paso
    pts = np.column_stack([cx + np.cos(ang) * r, cy + np.sin(ang) * r]).astype(np.float64)
    return pts[valido].reshape(-1, 2), s[valido], -db[valido]


def _elipse_alineada(pts):
    """Elipse con ejes horizontal/vertical: A x² + C y² + D x + E y = 1 (mínimos cuadrados).

    Una foto inclinada hacia arriba/abajo o a un lado da una elipse alineada con los
    ejes; con solo el arco superior visible, este modelo de 4 parámetros es mucho más
    estable que una elipse general."""
    x, y = pts[:, 0], pts[:, 1]
    mx, my = x.mean(), y.mean()
    sc = max(x.std(), y.std(), 1e-6)
    xn, yn = (x - mx) / sc, (y - my) / sc
    m = np.column_stack([xn * xn, yn * yn, xn, yn])
    sol, *_ = np.linalg.lstsq(m, np.ones_like(xn), rcond=None)
    a_, c_, d_, e_ = sol
    if a_ <= 0 or c_ <= 0:
        return None
    x0, y0 = -d_ / (2 * a_), -e_ / (2 * c_)
    k = 1 + a_ * x0 * x0 + c_ * y0 * y0
    if k <= 0:
        return None
    ax, ay = math.sqrt(k / a_) * sc, math.sqrt(k / c_) * sc
    return ((float(x0 * sc + mx), float(y0 * sc + my)), (float(2 * ax), float(2 * ay)), 0.0)


def _residuo_elipse(pts, el):
    (ex, ey), (ew, eh), ang = el
    t = math.radians(ang)
    dx, dy = pts[:, 0] - ex, pts[:, 1] - ey
    u = (dx * math.cos(t) + dy * math.sin(t)) / (ew / 2)
    v = (-dx * math.sin(t) + dy * math.cos(t)) / (eh / 2)
    return (np.hypot(u, v) - 1) * (ew + eh) / 4


def _ajustar_elipse(pts, cx, cy, r, previa=None):
    """Elipse sobre los puntos cercanos al círculo (o a la elipse ``previa``).

    Devuelve (elipse, inliers, rms_px) o (None, None, None)."""
    if previa is None:
        cerca = np.abs(np.hypot(pts[:, 0] - cx, pts[:, 1] - cy) - r) < 0.2 * r
    else:
        cerca = np.abs(_residuo_elipse(pts, previa)) < 0.1 * r
    if cerca.sum() < 10:
        return None, None, None
    sel = pts[cerca]
    for tol in (0.05 * r, 0.03 * r, 0.02 * r):
        if len(sel) < 10:
            return None, None, None
        el = _elipse_alineada(sel)
        if el is None:
            return None, None, None
        if min(el[1]) <= 0:
            return None, None, None
        res = _residuo_elipse(pts, el)
        inl = np.abs(res) < max(1.5, tol)
        sel = pts[inl]
    return el, inl, float(np.sqrt(np.mean(res[inl] ** 2))) if inl.any() else None


def _puntos_ajustados(pts, circ) -> int:
    """Puntos a menos de un 1,2 % del radio (mínimo 1 px) del círculo: lo ceñido que es el ajuste."""
    cx, cy, r = circ
    return int((np.abs(np.hypot(pts[:, 0] - cx, pts[:, 1] - cy) - r) < max(1.0, 0.012 * r)).sum())


def _refinar(gris_f, cand, rng):
    """Moneda a partir de un candidato de Hough.

    Con luz lateral, la pared interior del listel queda en sombra y en esos rayos el canto
    detectado es la sombra: el ajuste da un círculo "de compromiso", algo pequeño y desplazado,
    que pasa cerca del canto y de la sombra pero justo por ninguno. Si eso pasa en bastantes rayos
    se repite el ajuste completo (círculo y elipse) con el canto exterior y gana el más ceñido,
    cada uno medido con su propio modelo: así una moneda inclinada no pierde su elipse."""
    normal = _refinar_con_canto(gris_f, cand, rng, exterior=False)
    if _fraccion_listel(gris_f, *cand) < 0.05:
        return normal
    ext = _refinar_con_canto(gris_f, cand, np.random.default_rng(1), exterior=True)
    if ext is not None and (normal is None or ext.ajuste > normal.ajuste + 0.05):
        return ext
    return normal


def _refinar_con_canto(gris_f, cand, rng, exterior: bool):
    cx, cy, r = cand
    for f_min, f_max in ((0.7, 1.35), (0.8, 1.2)):
        pts, salto, pend = _bordes_radiales(gris_f, cx, cy, r, f_min, f_max, exterior=exterior)
        circ, inl = _ransac_circulo(pts, max(2.0, 0.035 * r), rng)
        if circ is None or not 0 < circ[2] <= max(gris_f.shape):
            return None  # sin círculo, o uno absurdo (puntos casi en línea: radio enorme)
        cx, cy, r = circ
    if r < MIN_RADIO_MONEDA_PX * 0.5:
        return None
    elipse, ratio = ((cx, cy), (2 * r, 2 * r), 0.0), 1.0
    alternativa = None
    # Elipse (foto inclinada): se reescanea desde su propio centro para no heredar el
    # sesgo del círculo, y se compara con el círculo, cada uno con sus puntos.
    el, inl_el, rms_el = _ajustar_elipse(pts, cx, cy, r)
    pts_el = pts
    for _ in range(2):
        if el is None or rms_el is None:
            break
        (ex, ey), (ew, eh), _a = el
        if not 0.3 * r < (ew + eh) / 4 < 3 * r or math.hypot(ex - cx, ey - cy) > 2 * r:
            break  # elipse disparatada: se descartará por inestable; no se vuelve a barrer
        pts_el, _s, pend_el = _bordes_radiales(gris_f, ex, ey, (ew + eh) / 4, 0.8, 1.2, exterior=exterior)
        el, inl_el, rms_el = _ajustar_elipse(pts_el, ex, ey, (ew + eh) / 4, previa=el)
    if el is not None and rms_el is not None:
        (ex, ey), (ew, eh), _a = el
        ratio_el = min(ew, eh) / max(ew, eh)
        estable = math.hypot(ex - cx, ey - cy) < 0.15 * r and abs((ew + eh) / 4 - r) < 0.15 * r
        res_c = np.abs(np.hypot(pts[:, 0] - cx, pts[:, 1] - cy) - r)
        inl_c = res_c < max(1.5, 0.02 * r)  # misma tolerancia que la elipse
        rms_c = float(np.sqrt(np.mean(res_c[inl_c] ** 2))) if inl_c.any() else 99.0
        # la elipse solo sustituye al círculo si la foto está inclinada de verdad:
        # se nota en que el círculo ajusta claramente peor (o deja muchos puntos fuera)
        if estable and ratio_el < RATIO_ELIPSE_MODELO and (rms_el < 0.8 * rms_c or inl_el.sum() > 1.2 * inl_c.sum()):
            alternativa = elipse
            elipse, ratio, inl, pts, pend = el, ratio_el, inl_el, pts_el, pend_el
            (cx, cy), r = (ex, ey), (ew + eh) / 4
        elif estable:
            alternativa = el
    sel = pts[inl]
    ang = np.degrees(np.arctan2(sel[:, 1] - cy, sel[:, 0] - cx)) % 360
    arco = len(np.unique((ang // 2).astype(int))) * 2.0
    # contraste: mitad superior de la moneda frente a la goma de alrededor
    h, w = gris_f.shape
    x0, x1 = max(0, int(cx - 1.45 * r)), min(w, int(cx + 1.45 * r) + 1)
    y0, y1 = max(0, int(cy - 1.45 * r)), min(h, int(cy) + 1)
    if x1 <= x0 or y1 <= y0:
        return None
    roi = gris_f[y0:y1, x0:x1]
    yy, xx = np.ogrid[y0:y1, x0:x1]
    dist = np.hypot(xx - cx, yy - cy)
    arriba = yy < cy
    m_in = (dist < 0.85 * r) & (dist > 0.2 * r) & arriba
    m_out = (dist > 1.12 * r) & (dist < 1.4 * r) & arriba
    if m_in.sum() < 20 or m_out.sum() < 20:
        return None
    g_in, g_out = float(np.median(roi[m_in])), float(np.median(roi[m_out]))
    contraste = g_in - g_out
    # escalón suavizado con gaussiana: pendiente máx = contraste / (sigma * sqrt(2*pi))
    p_med = float(np.median(pend[inl])) if inl.sum() else 0.0
    sig = contraste / (p_med * math.sqrt(2 * math.pi)) if p_med > 1e-6 else 99.0
    sig = math.sqrt(max(sig * sig - SIGMA_SUAVIZADO_PX ** 2, 0.0))
    # inliers del modelo elegido, con la misma tolerancia que el círculo (0,035 r): si la elipse se
    # puntuara con su tolerancia más estricta, un círculo casi bueno le ganaba en monedas inclinadas
    if ratio < 1.0:
        inl = np.abs(_residuo_elipse(pts, elipse)) < max(2.0, 0.035 * r)
    frac_in = inl.sum() / max(len(pts), 1)
    frac_in = min(1.0, frac_in / 0.8)
    punt = (arco / 360.0) * frac_in * min(1.0, max(contraste, 0) / 60.0)
    if ratio < 1.0:  # modelo elipse: lo ceñido se mide contra la elipse, no contra un círculo
        ajuste = float((np.abs(_residuo_elipse(pts, elipse)) < max(1.0, 0.012 * r)).sum()) / max(len(pts), 1)
    else:
        ajuste = _puntos_ajustados(pts, (cx, cy, r)) / max(len(pts), 1)
    return Moneda(cx, cy, r, elipse, ratio, arco, contraste, g_in, g_out, sig, punt, alternativa, ajuste)


def _misma_moneda_mas_ajustada(m: Moneda, u: Moneda) -> bool:
    """m y u son la misma moneda (centro y radio parecidos), puntúan parecido y m encaja más
    ceñida. Con una sombra en el listel o una moneda inclinada, un círculo algo desviado "toca" más
    puntos con la tolerancia amplia y puntuaba un poco más que el modelo bueno (p. ej. la elipse)."""
    return (math.hypot(m.cx - u.cx, m.cy - u.cy) < 0.5 * max(m.r, u.r) and abs(m.r - u.r) < 0.15 * u.r
            and m.puntuacion >= 0.85 * u.puntuacion and m.ajuste > u.ajuste + 0.05)


def _gana(m: Moneda, u: Moneda) -> bool:
    """¿m es mejor candidata que u? La más ceñida si son la misma moneda; si no, la mejor puntuada."""
    if _misma_moneda_mas_ajustada(m, u):
        return True
    if _misma_moneda_mas_ajustada(u, m):
        return False
    return m.puntuacion > u.puntuacion


def _amarillo_por_sectores(lab_f, m: Moneda, dentro, cuantil: float = 75) -> Optional[float]:
    """Cuartil alto, entre 6 sectores de 30° de la mitad superior de la moneda, de la mediana del
    amarillo (b - a) de los puntos con distancia relativa al centro en ``dentro`` (función de
    dist/R -> máscara). Un dedo o una sombra en algún sector no cambian el resultado."""
    h, w = lab_f.shape[:2]
    x0, x1 = max(0, int(m.cx - m.r)), min(w, int(m.cx + m.r) + 1)
    y0, y1 = max(0, int(m.cy - m.r)), min(h, int(m.cy) + 1)
    if x1 <= x0 or y1 <= y0:
        return None
    yy, xx = np.ogrid[y0:y1, x0:x1]
    dist = np.hypot(xx - m.cx, yy - m.cy) / m.r
    sector = (((np.degrees(np.arctan2(yy - m.cy, xx - m.cx)) % 360) - 180) // 30).astype(int)
    amarillo = lab_f[y0:y1, x0:x1, 2] - lab_f[y0:y1, x0:x1, 1]
    mascara = dentro(dist)
    medianas = [np.median(amarillo[mascara & (sector == s)]) for s in range(6) if (mascara & (sector == s)).sum() >= 10]
    return float(np.percentile(medianas, cuantil)) if medianas else None


def _es_dorada(lab_f, m: Moneda) -> bool:
    """Con 50 céntimos: ¿el círculo es una moneda (y no un agujero, un muelle o un dedo)? Dorado por
    dentro, o al menos en el anillo: así una de 1 € pasa y luego se avisa de que no es de 50 cts.
    Con la mediana de los sectores: un círculo demasiado grande que solo roza la moneda (moneda +
    dedos) no pasa; una moneda con un dedo encima de algún sector, sí."""
    for zona in (lambda d: d < 0.9, lambda d: (d > 0.75) & (d < 0.93)):
        amarillo = _amarillo_por_sectores(lab_f, m, zona, cuantil=50)
        if amarillo is not None and amarillo >= UMBRAL_DORADO_50C:
            return True
    return False


def _detectar_monedas(gris_u8, gris_f, rng, filtro=None):
    """Devuelve (monedas aceptadas, hay_ambiguedad). ``filtro(moneda) -> bool`` descarta antes de
    contar monedas los círculos que no pueden serlo (p. ej. sin color de moneda)."""
    refinadas = []
    for cand in _candidatos(gris_u8):
        try:
            m = _refinar(gris_f, cand, rng)
        except (cv2.error, ValueError, ArithmeticError, np.linalg.LinAlgError):
            continue  # un candidato raro no debe tumbar la foto
        if m is not None and m.contraste >= MIN_CONTRASTE_MONEDA and (filtro is None or filtro(m)):
            refinadas.append(m)
    refinadas.sort(key=lambda m: -m.puntuacion)
    if refinadas:  # las formas flojas no cuentan ni para la ambigüedad
        corte = max(MIN_PUNTUACION_MONEDA * 0.5, 0.5 * refinadas[0].puntuacion)
        refinadas = [m for m in refinadas if m.puntuacion >= corte]
    unicas: list[Moneda] = []
    ambigua = False
    corte_fuerte = max(MIN_PUNTUACION_MONEDA, 0.5 * refinadas[0].puntuacion) if refinadas else 0.0
    for m in refinadas:
        dup = False
        for i, u in enumerate(unicas):
            dc = math.hypot(m.cx - u.cx, m.cy - u.cy)
            if dc < 0.5 * max(m.r, u.r):  # mismo objeto (o anillo interior concéntrico)
                if _misma_moneda_mas_ajustada(m, u):
                    unicas[i] = m
                dup = True
                break
            grande, peque = (u, m) if u.r >= m.r else (m, u)
            if dc + peque.r <= 1.1 * grande.r:  # dentro de otra: relieve de la misma moneda
                dup = True
                break
            if dc < (m.r + u.r) * 0.95:
                # solo hay ambigüedad si las dos formas podrían ser la moneda
                if min(m.puntuacion, u.puntuacion) >= corte_fuerte and m.puntuacion >= 0.6 * u.puntuacion:
                    ambigua = True
                dup = True
                break
        if not dup:
            unicas.append(m)
    if not unicas:
        return [], False
    mejor = unicas[0].puntuacion
    aceptadas = [m for m in unicas if m.puntuacion >= max(MIN_PUNTUACION_MONEDA, 0.5 * mejor)]
    if not aceptadas and unicas[0].puntuacion >= MIN_PUNTUACION_MONEDA * 0.5:
        aceptadas = [unicas[0]]  # candidata floja: se mide, pero el arco/QC decidirá
    if len(aceptadas) > 1:  # manchas mucho menores que la moneda principal: brillos, no monedas
        rmax = max(m.r for m in aceptadas)
        aceptadas = [m for m in aceptadas if m.r >= 0.6 * rmax]
    if len(aceptadas) > 1:
        radios = [m.r for m in aceptadas]
        if (max(radios) - min(radios)) / max(radios) > MAX_DIFERENCIA_RADIOS:
            ambigua = True
    return aceptadas, ambigua


# ---------------------------------------------------------------------------
# Línea de la goma y profundidad
# ---------------------------------------------------------------------------


def _mapa_moneda_goma(lab_f, m: Moneda):
    """Mapa 0-255 (moneda ~200, goma ~0) aprendido en esta foto con un discriminante de Fisher.

    Muestras de moneda: mitad superior de la moneda (siempre visible). Muestras de goma:
    justo debajo de la moneda (la parte hundida está detrás del taco). Así da igual si
    la goma es más clara u oscura que la moneda, o de qué color es la moneda.
    Devuelve (mapa_float32, valor_moneda, valor_goma) o None si no se puede separar."""
    h, w = lab_f.shape[:2]
    (ecx, ecy), (ew, eh), _ = m.elipse
    rx, ry = ew / 2, eh / 2
    x0, x1 = max(0, int(ecx - 0.6 * rx)), min(w, int(ecx + 0.6 * rx) + 1)
    sup = lab_f[max(0, int(ecy - 0.8 * ry)):max(1, int(ecy - 0.2 * ry)), x0:x1].reshape(-1, 3)
    inf = lab_f[min(h - 1, int(ecy + 1.08 * ry)):min(h, int(ecy + 1.4 * ry)), x0:x1].reshape(-1, 3)
    if len(sup) < 50 or len(inf) < 50:
        return None
    mu_c, mu_g = sup.mean(0), inf.mean(0)
    cov = np.cov(sup.T) + np.cov(inf.T) + np.eye(3)
    wv = np.linalg.solve(cov, mu_c - mu_g)
    escala = float((mu_c - mu_g) @ wv)
    if escala <= 1e-6:
        return None
    sep = escala / math.sqrt(float(wv @ (np.cov(sup.T) + np.cov(inf.T)) @ wv) + 1e-9)
    if sep < 1.0:  # moneda y goma no se distinguen
        return None
    mapa = ((lab_f - mu_g) @ wv / escala * 200.0).astype(np.float32)
    return np.clip(mapa, -60, 260), 200.0, 0.0


def _patron_color(lab_f, m: Moneda, cuantil_anillo: float = 75) -> float:
    """Amarillo del anillo (0,78-0,93 R) menos el del centro (< 0,55 R), en la mitad superior
    de la moneda, que siempre se ve (la inferior la tapa la goma).

    Por sectores de 30° y con el cuartil alto de cada zona: un dedo o una sombra que tapen
    parte de la moneda (la piel es tan poco amarilla como la plata) no cambian el resultado."""
    anillo = _amarillo_por_sectores(lab_f, m, lambda d: (d > 0.78) & (d < 0.93), cuantil_anillo)
    centro = _amarillo_por_sectores(lab_f, m, lambda d: d < 0.55)
    if anillo is None or centro is None:
        return 0.0
    return anillo - centro


def _anillo_plateado_exterior(lab_f, m: Moneda) -> bool:
    """¿El disco dorado es solo el centro de una moneda de 2 €? Entonces por fuera hay un anillo
    menos amarillo que acaba en un borde claro -> oscuro a ~1,37 R (25,75 / 18,75 mm)."""
    luz = np.ascontiguousarray(lab_f[..., 0])
    pts, _s, _p = _bordes_radiales(luz, m.cx, m.cy, m.r, 1.15, 1.6)
    if len(pts) == 0:
        return False
    dx, dy = pts[:, 0] - m.cx, pts[:, 1] - m.cy
    ratio = np.hypot(dx, dy) / m.r
    arriba = dy / np.maximum(np.hypot(dx, dy), 1e-9) < -0.25  # mitad superior (la de abajo la tapa la goma)
    ang = np.arange(180) * (2 * math.pi / 180)  # mismos rayos que _bordes_radiales
    en_borde = (arriba & (ratio > 1.30) & (ratio < 1.45)).sum()
    if en_borde < 0.5 * (np.sin(ang) < -0.25).sum():
        return False
    h, w = lab_f.shape[:2]
    x0, x1 = max(0, int(m.cx - 1.3 * m.r)), min(w, int(m.cx + 1.3 * m.r) + 1)
    y0, y1 = max(0, int(m.cy - 1.3 * m.r)), min(h, int(m.cy) + 1)
    yy, xx = np.ogrid[y0:y1, x0:x1]
    dist = np.hypot(xx - m.cx, yy - m.cy) / m.r
    amarillo = lab_f[y0:y1, x0:x1, 2] - lab_f[y0:y1, x0:x1, 1]
    luz_zona = lab_f[y0:y1, x0:x1, 0]
    en_anillo, en_disco = (dist > 1.08) & (dist < 1.28), dist < 0.9
    if not (en_anillo.any() and en_disco.any()):
        return False
    # el anillo de una de 2 € es metal claro (tan luminoso como el oro); dedos o fondo, no
    return bool(np.median(amarillo[en_anillo]) - np.median(amarillo[en_disco]) <= -UMBRAL_PATRON_BIMETALICA
                and np.median(luz_zona[en_anillo]) >= 0.8 * np.median(luz_zona[en_disco]))


def _comprobar_tipo_moneda(lab_f, m: Moneda, moneda: str, etiqueta: str) -> None:
    """Rechaza la moneda si su color no cuadra con la indicada (p. ej. una de 2 €, cuyo centro
    dorado se confunde con una moneda entera y da una profundidad falsa)."""
    patron = _patron_color(lab_f, m)
    plateada_en_el_centro = patron >= UMBRAL_PATRON_BIMETALICA
    # anillo plateado = plateado en todos los sectores: con el más dorado, un dedo que tape casi
    # todo el borde de arriba de una de 50 cts no la convierte en una de 2 €
    anillo_plateado = _patron_color(lab_f, m, cuantil_anillo=100) <= -UMBRAL_PATRON_BIMETALICA
    if anillo_plateado or (not plateada_en_el_centro and _anillo_plateado_exterior(lab_f, m)):
        raise _ErrorFoto(f"{etiqueta}: parece una moneda de 2 € (anillo plateado). "
                         "Usa una de 1 € o de 50 céntimos y repite la foto.")
    if moneda == "1eur" and not plateada_en_el_centro:
        raise _ErrorFoto(f"{etiqueta}: la moneda no parece de 1 € (no se ve el centro plateado). "
                         "Si es de 50 céntimos, elige esa moneda; si es de 2 €, usa una de 1 € o de 50 céntimos.")
    if moneda == "50cent" and plateada_en_el_centro:
        raise _ErrorFoto(f"{etiqueta}: la moneda parece de 1 € (centro plateado), no de 50 céntimos. "
                         "Elige la moneda de 1 €.")


def _medir_moneda(gris_f, m: Moneda, rng, etiqueta: str, diametro_mm: float = DIAMETRO_MONEDA_MM,
                  lab_f=None, gris_real=None, moneda: Optional[str] = None) -> Medida:
    med = Medida(x=m.cx, moneda=m)
    px_mm = m.r / (diametro_mm / 2)
    h, w = gris_f.shape

    if m.r < MIN_RADIO_MONEDA_PX:
        raise _ErrorFoto(f"{etiqueta}: la moneda sale muy pequeña. Acerca el móvil hasta que la "
                         "moneda ocupe al menos una quinta parte del ancho de la foto.")
    if m.ratio_elipse < RATIO_ELIPSE_RECHAZO:
        raise _ErrorFoto(f"{etiqueta}: la moneda se ve muy inclinada. Repite la foto con el móvil "
                         "de frente, perpendicular a la cara de la moneda.")
    if m.arco_grados < MIN_ARCO_VISIBLE_GRADOS and m.ratio_elipse < RATIO_ELIPSE_MEDIA:
        raise _ErrorFoto(f"{etiqueta}: la moneda se ve muy inclinada. Repite la foto con el móvil "
                         "de frente, perpendicular a la cara de la moneda.")
    if m.arco_grados < MIN_ARCO_VISIBLE_GRADOS:
        raise _ErrorFoto(f"{etiqueta}: no se ve bien el borde de la moneda. Repite la foto de frente, "
                         "sujetando la moneda por arriba (que los dedos no tapen el borde) y sin "
                         "sombras ni reflejos fuertes.")
    sig_mm = m.sigma_borde_px / px_mm
    if sig_mm > UMBRAL_DESENFOQUE_MM_RECHAZO:
        raise _ErrorFoto(f"{etiqueta}: la foto está borrosa. Repítela con el móvil quieto y "
                         "enfocando la moneda (toca la pantalla sobre la moneda).")
    if m.arco_grados < ARCO_CONFIANZA_BAJA_GRADOS:
        med.bajar("baja", f"{etiqueta}: se ve poco borde de la moneda (los dedos lo tapan).")
    if sig_mm > UMBRAL_DESENFOQUE_MM_MEDIA:
        med.bajar("media", f"{etiqueta}: la foto está algo desenfocada.")
    if m.ratio_elipse < RATIO_ELIPSE_MEDIA:
        med.bajar("media", f"{etiqueta}: la moneda se ve algo inclinada.")
    if moneda is not None and lab_f is not None:
        _comprobar_tipo_moneda(lab_f, m, moneda, etiqueta)

    # Semiejes en vertical/horizontal para delimitar la búsqueda
    rv = _radio_en_direccion(m.elipse, 0.0, 1.0)
    rh = _radio_en_direccion(m.elipse, 1.0, 0.0)
    (ecx, ecy), _, _ = m.elipse
    umbral = (m.gris_moneda + m.gris_goma) / 2
    if lab_f is not None:
        aprendido = _mapa_moneda_goma(lab_f, m)
        if aprendido is not None:
            gris_f, v_moneda, v_goma = aprendido
            umbral = (v_moneda + v_goma) / 2
    persist = max(3, int(round(0.08 * rv)))
    y0 = int(max(0, ecy - 0.3 * rv))
    y1 = int(min(h - 1, ecy + 1.15 * rv + persist))
    pts, sin_tapar, total = [], 0, 0
    for x in range(int(ecx - 0.6 * rh), int(ecx + 0.6 * rh) + 1):
        if x < 0 or x >= w:
            continue
        total += 1
        col = gris_f[y0:y1, x]
        if len(col) < persist + 2 or col[0] < umbral:
            continue
        oscuro = col < umbral
        # primer cruce claro -> oscuro que se mantiene oscuro 'persist' píxeles
        acc = np.convolve(oscuro.astype(np.int32), np.ones(persist, np.int32), "valid")
        idx = np.flatnonzero((acc == persist) & ~np.r_[True, oscuro[:-1]][: len(acc)])
        if len(idx) == 0:
            continue
        j = int(idx[0])
        a, b = col[j - 1], col[j]
        y_cruce = y0 + (j - 1) + (a - umbral) / (a - b if a != b else 1.0)
        dx = (x - ecx) / rh
        y_borde = ecy + rv * math.sqrt(max(0.0, 1 - dx * dx))
        if y_cruce > y_borde - 0.03 * rv:
            sin_tapar += 1
            continue
        pts.append((float(x), float(y_cruce)))

    if total and sin_tapar / total > MAX_FRAC_COLUMNAS_SIN_TAPAR:
        raise _ErrorFoto(f"{etiqueta}: la moneda se ve entera, parece que no está metida en la ranura. "
                         "Métela de canto hasta el fondo de la ranura y repite la foto.")
    if len(pts) < MIN_COLUMNAS_LINEA:
        raise _ErrorFoto(f"{etiqueta}: no se distingue dónde empieza la goma sobre la moneda. "
                         "Repite la foto con la cámara a la altura de la banda y sin sombras fuertes.")
    pts = np.array(pts)
    linea, inl = _ransac_linea(pts, max(1.5, 0.02 * rv), rng)
    if linea is None or inl.sum() / len(pts) < MIN_FRAC_INLIERS_LINEA:
        raise _ErrorFoto(f"{etiqueta}: la línea de la goma sobre la moneda es ambigua. "
                         "Repite la foto con la cámara a la altura de la banda y luz uniforme.")
    nx, ny, c = linea
    incl = math.degrees(math.atan2(abs(nx), abs(ny)))
    if incl > INCLINACION_LINEA_RECHAZO_GRADOS:
        raise _ErrorFoto(f"{etiqueta}: la foto está muy torcida. Repítela con el móvil recto.")
    if incl > INCLINACION_LINEA_MEDIA_GRADOS:
        med.bajar("media", f"{etiqueta}: la foto está algo torcida.")
    residuo_mm = float(np.std(pts[inl] @ np.array([nx, ny]) - c)) / px_mm
    if residuo_mm > RESIDUO_LINEA_MM_BAJA:
        med.bajar("baja", f"{etiqueta}: el borde de la goma sobre la moneda es irregular.")
    elif residuo_mm > RESIDUO_LINEA_MM_MEDIA:
        med.bajar("media", f"{etiqueta}: el borde de la goma sobre la moneda es algo irregular.")

    # Profundidad = (D/2) * (1 - d/R) en la dirección normal a la línea
    def _prof(elipse):
        (qx, qy), _, _ = elipse
        return (diametro_mm / 2) * (1 - (c - (nx * qx + ny * qy)) / _radio_en_direccion(elipse, nx, ny))

    prof = _prof(m.elipse)
    if m.elipse_alternativa is not None:
        # círculo y elipse ajustan casi igual pero dan medidas distintas: forma dudosa
        dif = abs(prof - _prof(m.elipse_alternativa))
        if dif > DIFERENCIA_MODELOS_MM_BAJA:
            med.bajar("baja", f"{etiqueta}: la moneda se ve algo inclinada y la medida es dudosa.")
        elif dif > DIFERENCIA_MODELOS_MM_MEDIA:
            med.bajar("media", f"{etiqueta}: la moneda se ve algo inclinada.")
    prof = _calibrar(prof)
    if prof > MAX_PROFUNDIDAD_MM or prof < MIN_PROFUNDIDAD_TOLERANCIA_MM:
        raise _ErrorFoto(f"{etiqueta}: la medida sale fuera de rango ({prof:.1f} mm). Comprueba que la "
                         "moneda toca el fondo de la ranura y repite la foto.")
    med.mm = round(float(max(prof, 0.0)), 1)
    med.linea = linea

    # reflejos sobre la moneda
    yy, xx = np.ogrid[:h, :w]
    dentro = (np.hypot(xx - m.cx, yy - m.cy) < 0.9 * m.r) & ((xx * nx + yy * ny) < c)
    if dentro.sum() and gris_real is not None and (gris_real[dentro] >= 250).mean() > UMBRAL_REFLEJO_MONEDA_FRAC:
        med.bajar("media", f"{etiqueta}: hay reflejos fuertes sobre la moneda.")
    return med


# ---------------------------------------------------------------------------
# Calibración (corrección de sesgo, ver eval/n3.py --calibrar)
# ---------------------------------------------------------------------------

_CALIB_CACHE: Optional[tuple] = None


def _leer_calibracion() -> tuple:
    global _CALIB_CACHE
    if _CALIB_CACHE is None:
        try:
            datos = json.loads(ARCHIVO_CALIBRACION.read_text(encoding="utf-8"))
            _CALIB_CACHE = (float(datos.get("pendiente", 1.0)), float(datos.get("desplazamiento_mm", 0.0)))
        except (OSError, ValueError):
            _CALIB_CACHE = (1.0, 0.0)
    return _CALIB_CACHE


_SIN_CALIBRAR = False  # eval/n3.py lo pone a True para medir el error en bruto


def _calibrar(mm: float) -> float:
    if _SIN_CALIBRAR:
        return mm
    a, b = _leer_calibracion()
    return a * mm + b


# ---------------------------------------------------------------------------
# Una foto
# ---------------------------------------------------------------------------


def _cargar_pil(ruta) -> Optional[np.ndarray]:
    """HEIC/HEIF (iPhone) y demás formatos que OpenCV no lee, vía Pillow."""
    try:
        from PIL import Image, ImageOps
        try:
            from pillow_heif import register_heif_opener
            register_heif_opener()
        except ImportError:
            pass
        with Image.open(str(ruta)) as im:
            im = ImageOps.exif_transpose(im).convert("RGB")  # misma orientación que imdecode
            return cv2.cvtColor(np.asarray(im), cv2.COLOR_RGB2BGR)
    except Exception:
        return None


def _cargar(ruta) -> Optional[np.ndarray]:
    try:
        datos = np.fromfile(str(ruta), dtype=np.uint8)  # admite rutas con acentos
        img = cv2.imdecode(datos, cv2.IMREAD_COLOR) if datos.size else None
    except (OSError, ValueError):
        return None
    if img is None and datos.size:
        img = _cargar_pil(ruta)
    return img


def _canales(img_bgr, gris):
    """Canales donde buscar la moneda: lista de (uint8 para Hough, float sin recortar).

    El float sin recortar se usa para refinar el borde y estimar el desenfoque (si se
    recortara a 0-255, el borde parecería más nítido de lo que es)."""
    lab = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2LAB).astype(np.float32)
    amarillo = lab[..., 2] - lab[..., 1]  # b - a: alto en el dorado, bajo en goma, piel, uñas y pared
    # escala fija: el dorado queda ~10-15 unidades por encima de la mediana de la foto
    amarillo = (amarillo - np.median(amarillo)) * 15.0
    return [(gris, gris.astype(np.float32)),
            (np.clip(amarillo, 0, 255).astype(np.uint8), amarillo)]


def medir_foto(ruta, etiqueta: str = "Foto", max_monedas: int = 1,
               moneda: str = MONEDA_POR_DEFECTO) -> tuple[list[Medida], Optional[str]]:
    """Mide todas las monedas de una foto. Devuelve (medidas ordenadas de izq. a dcha., error_global).

    Cada Medida puede traer su propio ``error`` (moneda vista pero no medible)."""
    datos_moneda = MONEDAS[moneda]
    img = _cargar(ruta)
    if img is None:
        return [], (f"{etiqueta}: no se puede abrir el archivo ({Path(str(ruta)).name}). "
                    "Usa una foto JPG, PNG o HEIC.")
    h, w = img.shape[:2]
    esc = LADO_TRABAJO_PX / max(h, w)
    if esc < 1:
        img = cv2.resize(img, (int(round(w * esc)), int(round(h * esc))), interpolation=cv2.INTER_AREA)
    gris = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)

    if float(gris.mean()) < UMBRAL_OSCURA_MEDIA:
        return [], (f"{etiqueta}: la foto está demasiado oscura. Repítela con más luz "
                    "(mejor luz de día o una linterna de lado, sin flash directo).")
    if float((gris >= 250).mean()) > UMBRAL_QUEMADA_FRAC:
        return [], (f"{etiqueta}: la foto tiene demasiada luz o reflejos. Repítela evitando "
                    "el sol directo y el flash sobre la moneda.")

    # Se busca la moneda en dos canales y se queda el que la separa mejor:
    # - gris: moneda clara sobre goma oscura (y el centro plateado de la de 1 €);
    # - amarillo: moneda dorada frente a goma gris clara, piel, uñas o pared.
    # Gana el canal con la moneda mejor puntuada; el número de monedas y la ambigüedad
    # se juzgan en ese canal (no se elige un canal por "ver menos monedas").
    lab_f = cv2.GaussianBlur(cv2.cvtColor(img, cv2.COLOR_BGR2LAB).astype(np.float32), (0, 0), SIGMA_SUAVIZADO_PX)
    # con 50 céntimos, los círculos que no son dorados por dentro (agujeros del tapacubos, muelles,
    # nudillos) no cuentan como monedas: antes daban "varias monedas" o se medía el que no era
    filtro = (lambda m: _es_dorada(lab_f, m)) if moneda == "50cent" else None
    mejor = None  # (mejor moneda, monedas, ambigua, canal_f)
    for canal_u8, canal in _canales(img, gris):
        canal_f = cv2.GaussianBlur(canal, (0, 0), SIGMA_SUAVIZADO_PX)
        rng = np.random.default_rng(0)  # determinista: mismas fotos -> mismo resultado
        mon, amb = _detectar_monedas(canal_u8, canal_f, rng, filtro)
        if mon:
            top = max(mon, key=lambda m: m.puntuacion)
            if mejor is None or _gana(top, mejor[0]):
                mejor = (top, mon, amb, canal_f)
    monedas, ambigua, gris_f = (mejor[1], mejor[2], mejor[3]) if mejor else ([], False, None)
    rng = np.random.default_rng(0)

    if not monedas:
        nitidez = float(cv2.Laplacian(gris, cv2.CV_64F).var())
        if nitidez < UMBRAL_NITIDEZ_GLOBAL:
            return [], (f"{etiqueta}: la foto está borrosa y no se encuentra la moneda. Repítela con el "
                        "móvil quieto y enfocando la moneda.")
        return [], (f"{etiqueta}: no se detecta la moneda. Repite la foto de frente, con la moneda de "
                    f"{datos_moneda['nombre']} de canto en la ranura y con buena luz.")
    if ambigua or len(monedas) > max_monedas:
        if max_monedas == 1:
            return [], (f"{etiqueta}: se ven varias monedas o formas redondas y no se sabe cuál medir. "
                        "Repite la foto con una sola moneda en la ranura.")
        return [], (f"{etiqueta}: se ven más de {max_monedas} monedas o formas redondas parecidas. "
                    f"Repite la foto con {max_monedas} monedas como máximo, una por zona.")

    medidas = []
    for m in sorted(monedas, key=lambda m: m.cx):
        try:
            medidas.append(_medir_moneda(gris_f, m, rng, etiqueta, datos_moneda["diametro_mm"],
                                         lab_f=lab_f, gris_real=gris, moneda=moneda))
        except _ErrorFoto as e:
            medidas.append(Medida(error=str(e), x=m.cx, moneda=m, confianza="baja"))
    return medidas, None


# ---------------------------------------------------------------------------
# Función pública
# ---------------------------------------------------------------------------

_ZONAS_POR_N_FOTOS = {1: ("centro",), 2: ("interior", "exterior"), 3: ZONAS}


def _normalizar_rutas(rutas_img) -> list:
    if rutas_img is None:
        return []
    if isinstance(rutas_img, (str, Path)):
        return [rutas_img]
    try:
        return list(rutas_img)
    except TypeError:
        return [rutas_img]


def analizar_n3(
    rutas_img: Union[Sequence[Union[str, Path]], str, Path],
    id_elemento: Optional[str] = None,
    zonas: Optional[Sequence[str]] = None,
    moneda: str = MONEDA_POR_DEFECTO,
) -> dict:
    """Profundidad del dibujo en interior / centro / exterior a partir de 1-3 fotos.

    - 3 fotos: en orden interior, centro, exterior (una moneda por foto).
    - 2 fotos: interior y exterior; el centro queda sin medir.
    - 1 foto: puede llevar 1-3 monedas. Con 3 monedas, de izquierda a derecha en la
      foto: interior, centro, exterior. Con 1 moneda se asigna a "centro". Con 2
      monedas no se sabe qué zona falta: error.
    - ``zonas`` indica la zona de cada foto (o de cada moneda, de izquierda a
      derecha, si hay una sola foto), p. ej. ``zonas=["exterior"]``.
    - ``moneda``: "1eur" (23,25 mm, por defecto) o "50cent" (24,25 mm). Todas las
      fotos de una llamada deben usar la misma moneda.
    - ``id_elemento``: id del resultado (p. ej. "neum_DI"); por defecto, el nombre
      de la primera foto sin extensión.

    Nunca lanza excepciones: siempre devuelve un dict con el contrato ResultadoN3.
    """
    id_txt = "neum" if id_elemento is None else str(id_elemento)
    clave_moneda = str(moneda).strip().lower()
    metodo = MONEDAS.get(clave_moneda, MONEDAS[MONEDA_POR_DEFECTO])["metodo"]
    if clave_moneda not in MONEDAS:
        return ResultadoN3(
            id=id_txt, confianza="baja", metodo=metodo,
            errores=[f"Moneda no admitida: {moneda!r}. Usa una de: {', '.join(MONEDAS)}."],
        ).model_dump(mode="json")
    try:
        rutas = _normalizar_rutas(rutas_img)
        if id_elemento is None and rutas:
            id_txt = Path(str(rutas[0])).stem
        return _analizar(rutas, id_txt, zonas, clave_moneda)
    except Exception as e:  # red de seguridad: nunca romper el script de corrección
        return ResultadoN3(
            id=id_txt, confianza="baja", metodo=metodo,
            errores=[f"Error interno al medir el dibujo ({type(e).__name__}). Repite las fotos; "
                     "si vuelve a pasar, mide con el profundímetro."],
        ).model_dump(mode="json")


def _medir_foto_segura(ruta, etiqueta, **kw):
    try:
        return medir_foto(ruta, etiqueta, **kw)
    except Exception as e:  # solo se pierde esta foto, no el neumático
        return [], (f"{etiqueta}: error interno al analizar la foto ({type(e).__name__}). Repítela; "
                    "si vuelve a pasar, mide esta zona con el profundímetro.")


def _asignar_una_foto(n_monedas: int, zonas_usuario, errores: list) -> list:
    if zonas_usuario is not None:
        if len(zonas_usuario) == n_monedas:
            return list(zonas_usuario)
        errores.append(f"Foto 1: se indican {len(zonas_usuario)} zonas pero se ven {n_monedas} monedas. "
                       "Repite la foto con una moneda por zona indicada.")
        return []
    if n_monedas == 3:
        return list(ZONAS)  # de izquierda a derecha
    if n_monedas == 1:
        return ["centro"]
    errores.append("Foto 1: se ven 2 monedas y no se sabe qué zona falta. Pon 3 monedas "
                   "(interior, centro y exterior) o haz una foto por zona.")
    return []


def _analizar(rutas: list, id_elemento: str, zonas_usuario, moneda: str = MONEDA_POR_DEFECTO) -> dict:
    errores: list[str] = []
    nombre_moneda = MONEDAS[moneda]["nombre"]
    por_zona: dict[str, Medida] = {}

    if zonas_usuario is not None:
        zonas_usuario = [str(z).strip().lower() for z in zonas_usuario]
        if any(z not in ZONAS for z in zonas_usuario) or len(set(zonas_usuario)) != len(zonas_usuario):
            errores.append(f"Zonas no válidas: {', '.join(zonas_usuario)}. Usa interior, centro y "
                           "exterior, sin repetir. Se usa el orden estándar.")
            zonas_usuario = None

    if not rutas:
        errores.append(f"No se ha recibido ninguna foto del dibujo. Haz de 1 a 3 fotos con la moneda de {nombre_moneda}.")
    elif len(rutas) > 3:
        errores.append(f"Se han recibido {len(rutas)} fotos; solo se usan las 3 primeras "
                       "(interior, centro, exterior).")
        rutas = rutas[:3]

    asign: list[str] = []
    if len(rutas) == 1:
        medidas, err = _medir_foto_segura(rutas[0], "Foto 1", max_monedas=MAX_MONEDAS_POR_FOTO, moneda=moneda)
        if err:
            errores.append(err)
        else:
            asign = _asignar_una_foto(len(medidas), zonas_usuario, errores)
            for z, med in zip(asign, medidas):
                med.avisos = [a.replace("Foto 1:", f"Foto 1 ({z}):", 1) for a in med.avisos]
                if med.error:
                    med.error = med.error.replace("Foto 1:", f"Foto 1 ({z}):", 1)
                por_zona[z] = med
    elif rutas:
        if zonas_usuario is not None and len(zonas_usuario) == len(rutas):
            asign = list(zonas_usuario)
        else:
            if zonas_usuario is not None:
                errores.append(f"Se indican {len(zonas_usuario)} zonas para {len(rutas)} fotos; "
                               "se usa el orden estándar.")
            asign = list(_ZONAS_POR_N_FOTOS[len(rutas)])
        for i, (ruta, z) in enumerate(zip(rutas, asign), start=1):
            medidas, err = _medir_foto_segura(ruta, f"Foto {i} ({z})", max_monedas=1, moneda=moneda)
            if err:
                errores.append(err)
            else:
                por_zona[z] = medidas[0]

    # Zonas que el protocolo deja sin foto (solo si alguna foto se pudo asignar)
    faltan = [z for z in ZONAS if z not in asign]
    if asign and faltan:
        errores.append(f"Sin medir: {', '.join(faltan)} (no hay foto ni moneda de esa zona). "
                       "Para medir las 3 zonas haz 3 fotos (interior, centro, exterior) "
                       "o una foto con 3 monedas.")

    profundidad: dict[str, Optional[float]] = {}
    niveles = []
    for z in ZONAS:
        med = por_zona.get(z)
        if med is not None and med.error:
            errores.append(med.error)
            med = None
        if med is not None:
            if med.confianza == "baja" and med.avisos:
                errores.append(med.avisos[0] + " Medida poco fiable: si puedes, repite la foto.")
            niveles.append(_NIVEL_CONF[med.confianza])
        profundidad[z] = med.mm if med is not None else None

    if not niveles:
        confianza = "baja"
    else:
        nulas = 3 - len(niveles)  # 1 zona sin medir -> como mucho media; 2 -> baja
        confianza = _CONF_NIVEL[max(0, min(min(niveles), 2 - nulas))]

    return ResultadoN3(
        id=id_elemento,
        profundidad_mm=Profundidades(**profundidad),
        confianza=confianza,
        metodo=MONEDAS[moneda]["metodo"],
        errores=errores,
    ).model_dump(mode="json")


# ---------------------------------------------------------------------------
# Depuración y CLI
# ---------------------------------------------------------------------------


def dibujar_depuracion(ruta, salida, max_monedas: int = MAX_MONEDAS_POR_FOTO,
                       moneda: str = MONEDA_POR_DEFECTO) -> None:
    """Guarda la foto con la moneda, la línea de la goma y la medida dibujadas."""
    img = _cargar(ruta)
    if img is None:
        return
    h, w = img.shape[:2]
    esc = min(1.0, LADO_TRABAJO_PX / max(h, w))
    img = cv2.resize(img, (int(round(w * esc)), int(round(h * esc)))) if esc < 1 else img
    medidas, err = medir_foto(ruta, "Foto", max_monedas=max_monedas, moneda=moneda)
    for med in medidas:
        m = med.moneda
        cv2.ellipse(img, m.elipse, (0, 255, 0), 2)
        if med.linea:
            nx, ny, c = med.linea
            xa, xb = m.cx - 1.2 * m.r, m.cx + 1.2 * m.r
            ya, yb = (c - nx * xa) / ny, (c - nx * xb) / ny
            cv2.line(img, (int(xa), int(ya)), (int(xb), int(yb)), (0, 0, 255), 2)
        txt = f"{med.mm} mm ({med.confianza})" if med.mm is not None else "sin medida"
        cv2.putText(img, txt, (int(m.cx - m.r), int(m.cy - m.r - 10)), cv2.FONT_HERSHEY_SIMPLEX,
                    0.9, (0, 255, 255), 2)
    if err:
        cv2.putText(img, err[:80], (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 255), 2)
    cv2.imwrite(str(salida), img)


def main(argv=None) -> int:
    import argparse

    p = argparse.ArgumentParser(description="N3: profundidad del dibujo con una moneda (1 € o 50 céntimos).")
    p.add_argument("fotos", nargs="+", help="1 a 3 fotos (interior, centro, exterior)")
    p.add_argument("--id", default=None, help="id del elemento, p. ej. neum_DI")
    p.add_argument("--zonas", default=None, help="zonas separadas por comas, p. ej. interior,exterior")
    p.add_argument("--depurar", default=None, help="carpeta donde guardar las fotos anotadas")
    p.add_argument("--moneda", default=MONEDA_POR_DEFECTO, choices=sorted(MONEDAS),
                   help="moneda usada como galga (por defecto 1eur)")
    a = p.parse_args(argv)
    zonas = a.zonas.split(",") if a.zonas else None
    res = analizar_n3(a.fotos, id_elemento=a.id, zonas=zonas, moneda=a.moneda)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    if a.depurar:
        Path(a.depurar).mkdir(parents=True, exist_ok=True)
        for f in a.fotos:
            try:
                dibujar_depuracion(f, Path(a.depurar) / (Path(f).stem + "_n3.jpg"), moneda=a.moneda)
            except Exception as e:
                print(f"No se pudo dibujar {f}: {type(e).__name__}: {e}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
