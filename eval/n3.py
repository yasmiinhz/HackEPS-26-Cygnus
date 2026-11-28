"""Evaluación del N3 contra el profundímetro.

    python eval/n3.py                              # data/n3/ + eval/n3_gt.csv
    python eval/n3.py --gt data/n3_sintetico/gt.csv --fotos data/n3_sintetico   # solo prueba
    python eval/n3.py --calibrar                   # ajusta y guarda vision/n3_calibracion.json

CSV: columnas ``foto,zona,mm`` (una fila por moneda). Una foto con 3 monedas lleva 3
filas (interior, centro, exterior); una foto con 1 moneda, una fila con su zona.

Con --calibrar: separa train/test de forma determinista (70/30 por nombre de foto),
mide en bruto (sin calibración), ajusta una corrección constante o lineal en train,
la valida en test y solo la guarda si mejora el error en test.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import sys
from collections import OrderedDict
from datetime import date
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

import numpy as np  # noqa: E402

from vision import n3_dibujo  # noqa: E402


def leer_gt(ruta: Path) -> "OrderedDict[str, dict[str, float]]":
    fotos: OrderedDict[str, dict[str, float]] = OrderedDict()
    with ruta.open(encoding="utf-8") as f:
        for fila in csv.DictReader(f):
            if not fila.get("foto") or fila["foto"].startswith("#"):
                continue
            fotos.setdefault(fila["foto"].strip(), {})[fila["zona"].strip()] = float(fila["mm"])
    return fotos


def medir(gt, carpeta: Path, sin_calibrar: bool, moneda: str = "1eur"):
    n3_dibujo._SIN_CALIBRAR = sin_calibrar
    filas = []  # (foto, zona, real, medida | None, confianza, errores)
    for foto, zonas in gt.items():
        zonas_arg = list(zonas) if len(zonas) == 1 else None
        r = n3_dibujo.analizar_n3([carpeta / foto], id_elemento=Path(foto).stem, zonas=zonas_arg, moneda=moneda)
        for z, real in zonas.items():
            filas.append((foto, z, real, r["profundidad_mm"][z], r["confianza"], r["errores"]))
    n3_dibujo._SIN_CALIBRAR = False
    return filas


def metricas(filas, titulo=""):
    med = [(f, z, real, m) for f, z, real, m, *_ in filas if m is not None]
    rech = len(filas) - len(med)
    out = {"n": len(filas), "rechazadas": rech}
    if not med:
        return out
    err = np.array([m - real for *_, real, m in med])
    ae = np.abs(err)
    out.update(
        mae=float(ae.mean()), max=float(ae.max()), sesgo=float(err.mean()),
        std=float(err.std(ddof=1)) if len(err) > 1 else 0.0,
        p05=float((ae <= 0.5 + 1e-9).mean() * 100), p10=float((ae <= 1.0 + 1e-9).mean() * 100),
    )
    return out


def imprimir(filas, titulo):
    print(f"\n=== {titulo} ===")
    g = metricas(filas)
    def linea(nombre, m):
        if "mae" not in m:
            return f"{nombre:<9} n={m['n']:<3} rechazadas={m['rechazadas']:<3} (sin medidas válidas)"
        return (f"{nombre:<9} n={m['n']:<3} rech={m['rechazadas']:<3} MAE={m['mae']:.2f}  máx={m['max']:.2f}  "
                f"sesgo={m['sesgo']:+.2f}  <=0,5mm={m['p05']:.0f}%  <=1mm={m['p10']:.0f}%")
    print(linea("global", g))
    for z in n3_dibujo.ZONAS:
        sub = [f for f in filas if f[1] == z]
        if sub:
            print(linea(z, metricas(sub)))
    peores = sorted(filas, key=lambda f: -(abs(f[3] - f[2]) if f[3] is not None else 1e9))[:5]
    print("Peores 5:")
    for foto, z, real, m, conf, errs in peores:
        if m is None:
            print(f"  {foto} [{z}] real={real:.1f} -> RECHAZADA: {errs[0] if errs else ''}")
        else:
            print(f"  {foto} [{z}] real={real:.1f} medida={m:.1f} error={m - real:+.1f} conf={conf}")
    if "sesgo" in g and g.get("std", 0) > 0:
        n_ok = g["n"] - g["rechazadas"]
        t = g["sesgo"] / (g["std"] / math.sqrt(n_ok))
        signif = abs(t) > 2 and abs(g["sesgo"]) >= 0.1
        print(f"Sesgo {g['sesgo']:+.2f} mm (t={t:.1f}): {'SIGNIFICATIVO, probar --calibrar' if signif else 'no significativo'}")
    return g


def _es_test(foto: str) -> bool:
    return int(hashlib.md5(foto.encode()).hexdigest(), 16) % 10 < 3


def calibrar(filas_brutas, origen: str):
    med = [(f, real, m) for f, _, real, m, *_ in filas_brutas if m is not None]
    train = [(real, m) for f, real, m in med if not _es_test(f)]
    test = [(real, m) for f, real, m in med if _es_test(f)]
    if len(train) < 8:
        print(f"\nCalibración: solo {len(train)} medidas en train, hacen falta >= 8. No se guarda nada.")
        return
    y, x = np.array([t[0] for t in train]), np.array([t[1] for t in train])
    modelos = {"identidad": (1.0, 0.0), "constante": (1.0, float((y - x).mean()))}
    if len(train) >= 20:
        a, b = np.polyfit(x, y, 1)
        modelos["lineal"] = (float(a), float(b))
    eval_set = test if len(test) >= 5 else train
    nombre_eval = "test" if eval_set is test else "train (test demasiado pequeño)"
    print(f"\nCalibración (train={len(train)}, evaluado en {nombre_eval}={len(eval_set)}):")
    mejor, mae_mejor = "identidad", None
    for nombre, (a, b) in modelos.items():
        mae = float(np.mean([abs(a * m + b - real) for real, m in eval_set]))
        print(f"  {nombre:<10} pendiente={a:.3f} desplazamiento={b:+.3f} mm -> MAE={mae:.3f}")
        if mae_mejor is None or mae < mae_mejor - 0.02:  # exige mejora real
            mejor, mae_mejor = nombre, mae
    a, b = modelos[mejor]
    n3_dibujo.ARCHIVO_CALIBRACION.write_text(json.dumps({
        "pendiente": round(a, 4), "desplazamiento_mm": round(b, 3), "modelo": mejor,
        "n_train": len(train), "n_test": len(test), "mae_validacion_mm": round(mae_mejor, 3),
        "origen": origen, "fecha": date.today().isoformat(),
        "nota": "profundidad_corregida = pendiente * profundidad_bruta + desplazamiento_mm (eval/n3.py --calibrar)",
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    n3_dibujo._CALIB_CACHE = None
    print(f"  -> guardado '{mejor}' en {n3_dibujo.ARCHIVO_CALIBRACION.relative_to(RAIZ)}")


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--gt", type=Path, default=RAIZ / "eval" / "n3_gt.csv")
    p.add_argument("--fotos", type=Path, default=RAIZ / "data" / "n3")
    p.add_argument("--calibrar", action="store_true")
    p.add_argument("--moneda", default="1eur", choices=sorted(n3_dibujo.MONEDAS))
    a = p.parse_args(argv)
    gt = leer_gt(a.gt)
    if not gt:
        print(f"{a.gt} no tiene filas. Añade fotos a {a.fotos}/ y sus medidas de profundímetro.")
        return 1
    sintetico = any(f.startswith("SINTETICA") for f in gt)
    if sintetico:
        print("AVISO: conjunto SINTÉTICO. Sirve para probar el pipeline, NO para medir ni calibrar.")
    brutas = medir(gt, a.fotos, sin_calibrar=True, moneda=a.moneda)
    imprimir(brutas, "Sin calibración (bruto)")
    if a.calibrar:
        if sintetico:
            print("\nNo se calibra con fotos sintéticas.")
        else:
            calibrar(brutas, origen=str(a.gt.relative_to(RAIZ) if a.gt.is_relative_to(RAIZ) else a.gt))
    cal = n3_dibujo._leer_calibracion()
    if cal != (1.0, 0.0):
        imprimir(medir(gt, a.fotos, sin_calibrar=False, moneda=a.moneda), f"Con calibración (a={cal[0]:.3f}, b={cal[1]:+.3f})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
