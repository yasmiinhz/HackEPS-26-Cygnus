import sys
from pathlib import Path

import cv2
import numpy as np


def variantes(img):
    gris = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    clahe = cv2.createCLAHE(clipLimit=3.0, tileGridSize=(8, 8)).apply(gris)
    clahe_fuerte = cv2.createCLAHE(clipLimit=8.0, tileGridSize=(16, 16)).apply(gris)

    desenfoque = cv2.GaussianBlur(clahe, (0, 0), 3)
    nitido = cv2.addWeighted(clahe, 2.0, desenfoque, -1.0, 0)

    fondo = cv2.GaussianBlur(gris, (0, 0), 25)
    pasa_altos = cv2.normalize(cv2.subtract(gris.astype(np.int16), fondo.astype(np.int16)),
                               None, 0, 255, cv2.NORM_MINMAX).astype(np.uint8)
    pasa_altos = cv2.createCLAHE(clipLimit=3.0, tileGridSize=(8, 8)).apply(pasa_altos)

    relieve = cv2.filter2D(gris, -1, np.array([[-2, -1, 0], [-1, 1, 1], [0, 1, 2]]))
    relieve = cv2.createCLAHE(clipLimit=3.0, tileGridSize=(8, 8)).apply(relieve)

    return {
        "1_clahe": clahe,
        "2_clahe_fuerte": clahe_fuerte,
        "3_nitido": nitido,
        "4_pasa_altos": pasa_altos,
        "5_relieve": relieve,
        "6_invertido": 255 - clahe,
    }


def main(rutas):
    salida = Path("realce")
    salida.mkdir(exist_ok=True)
    for ruta in rutas:
        img = cv2.imread(ruta)
        if img is None:
            print(f"No se puede abrir {ruta}")
            continue
        nombre = Path(ruta).stem
        for sufijo, v in variantes(img).items():
            cv2.imwrite(str(salida / f"{nombre}_{sufijo}.jpg"), v)
        print(f"{nombre}: 6 variantes en {salida}/")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Uso: python realce.py foto1.jpg foto2.jpg ...")
        sys.exit(1)
    main(sys.argv[1:])