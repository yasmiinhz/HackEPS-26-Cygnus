"""SINTÉTICO · Generador de fotos falsas de la moneda en la ranura (N3).

SOLO para comprobar que el pipeline funciona de punta a punta y para los tests.
NO sirve para calibrar umbrales ni para medir el error real: la goma, la moneda y la
luz están muy simplificadas. Las fotos generadas llevan el prefijo ``SINTETICA_``.

Uso: python eval/n3_sintetico.py  -> crea data/n3_sintetico/ + data/n3_sintetico/gt.csv
"""

from __future__ import annotations

import csv
import math
import sys
from pathlib import Path

import cv2
import numpy as np

DIAMETRO_MM = 23.25
DIAMETROS_MM = {"1eur": 23.25, "50cent": 24.25, "2eur": 25.75}


def _textura(h, w, base, rng, amp=10.0):
    ruido = rng.normal(0, 1, (h // 8 + 1, w // 8 + 1)).astype(np.float32)
    ruido = cv2.resize(ruido, (w, h), interpolation=cv2.INTER_CUBIC)
    fino = rng.normal(0, 1, (h, w)).astype(np.float32)
    return base + amp * ruido + amp * 0.4 * fino


def generar(
    profundidades=(5.0,),
    radio_px: float = 180,
    ancho: int = 1600,
    alto: int = 1200,
    inclinacion_grados: float = 0.0,
    aplastado: float = 1.0,
    sigma_desenfoque: float = 0.8,
    brillo: float = 1.0,
    sombra: float = 0.25,
    sin_moneda: bool = False,
    semilla: int = 0,
    moneda: str = "1eur",
) -> np.ndarray:
    """Imagen BGR con una moneda por profundidad, repartidas de izquierda a derecha."""
    rng = np.random.default_rng(semilla)
    img = np.zeros((alto, ancho, 3), np.float32)
    fondo = _textura(alto, ancho, 32, rng, 6)  # ranura / taco del fondo
    for c in range(3):
        img[..., c] = fondo
    n = len(profundidades)
    yy, xx = np.mgrid[:alto, :ancho].astype(np.float32)
    taco = _textura(alto, ancho, 58, rng, 8)
    tapada = np.zeros((alto, ancho), bool)
    for k, prof in enumerate(profundidades):
        cx = ancho * (k + 1) / (n + 1)
        cy = alto * 0.45
        r = radio_px
        ry = r * aplastado
        diam = DIAMETROS_MM[moneda]
        d = ry * (1 - prof / (diam / 2))  # distancia (perpendicular) línea - centro
        if not sin_moneda:
            # moneda: anillo dorado + centro plateado, con relieve y degradado de luz
            dist = np.sqrt(((xx - cx) / r) ** 2 + ((yy - cy) / ry) ** 2)
            disco = dist <= 1.0
            # 1 €: centro plateado; 50 céntimos: toda dorada (oro nórdico); 2 €: anillo plateado
            if moneda == "1eur":
                centro = dist <= 16.25 / 23.25
            elif moneda == "2eur":
                centro = dist > 18.75 / 25.75  # aquí "centro" = zona plateada
            else:
                centro = np.zeros_like(disco)
            luz = 1.0 - 0.25 * ((yy - (cy - ry)) / (2 * ry))
            relieve = 1 - 0.12 * (rng.random((alto, ancho)) < 0.01)
            relieve = cv2.GaussianBlur(relieve.astype(np.float32), (0, 0), 1.5)
            oro = np.array([70, 165, 205], np.float32)
            plata = np.array([185, 185, 180], np.float32)
            for c in range(3):
                canal = np.where(centro, plata[c], oro[c]) * luz * relieve
                img[..., c] = np.where(disco, canal, img[..., c])
        # taco delantero: tapa todo lo que queda por debajo de la línea (con irregularidad)
        t = math.tan(math.radians(inclinacion_grados))
        irreg = cv2.resize(rng.normal(0, 0.6, (1, ancho // 20 + 1)).astype(np.float32), (ancho, 1))[0]
        x_lo, x_hi = (cx - ancho / (2 * (n + 1)), cx + ancho / (2 * (n + 1)))
        franja = (xx >= x_lo) & (xx < x_hi)
        # línea girada 'inclinacion' pero a distancia perpendicular d del centro (= foto girada)
        y_linea = cy + d / math.cos(math.radians(inclinacion_grados)) + (xx - cx) * t + irreg[None, :]
        tap = franja & (yy >= y_linea)
        tapada |= tap
        if not sin_moneda and sombra > 0:  # sombra del taco sobre la moneda
            sobre = franja & (yy < y_linea) & (yy > y_linea - 0.06 * r)
            f = 1 - sombra * (1 - (y_linea - yy) / (0.06 * r))
            for c in range(3):
                img[..., c] = np.where(sobre, img[..., c] * f, img[..., c])
    for c in range(3):
        img[..., c] = np.where(tapada, taco, img[..., c])
    img *= brillo
    img = cv2.GaussianBlur(img, (0, 0), sigma_desenfoque) if sigma_desenfoque > 0 else img
    img += rng.normal(0, 3, img.shape).astype(np.float32)
    img = np.clip(img, 0, 255).astype(np.uint8)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 88])
    return cv2.imdecode(buf, cv2.IMREAD_COLOR)


def crear_conjunto(carpeta: Path) -> Path:
    carpeta.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(123)
    filas = []
    for i in range(18):
        zona = ("interior", "centro", "exterior")[i % 3]
        prof = round(float(rng.uniform(1.0, 8.5)), 1)
        img = generar(
            (prof,), radio_px=float(rng.uniform(110, 260)), inclinacion_grados=float(rng.uniform(-6, 6)),
            aplastado=float(rng.uniform(0.95, 1.0)), sigma_desenfoque=float(rng.uniform(0.5, 2.0)),
            brillo=float(rng.uniform(0.8, 1.15)), semilla=i,
        )
        nombre = f"SINTETICA_{i:02d}.jpg"
        cv2.imwrite(str(carpeta / nombre), img)
        filas.append((nombre, zona, prof))
    gt = carpeta / "gt.csv"
    with gt.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["foto", "zona", "mm"])
        w.writerows(filas)
    return gt


if __name__ == "__main__":
    raiz = Path(__file__).resolve().parent.parent
    destino = Path(sys.argv[1]) if len(sys.argv) > 1 else raiz / "data" / "n3_sintetico"
    print("SINTÉTICO: no usar para calibrar ->", crear_conjunto(destino))
