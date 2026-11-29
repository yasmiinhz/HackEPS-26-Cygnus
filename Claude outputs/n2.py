import csv
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from vision.n2_flanco import _cliente, analizar_n2

CAMPOS = ["medida", "indice_carga", "codigo_velocidad", "dot"]


def _norm(v):
    return "" if v is None else str(v).replace(" ", "").upper()


def _leido(r):
    medida = None
    if r["ancho_mm"] and r["perfil_pct"] and r["llanta_pulgadas"]:
        medida = f'{r["ancho_mm"]}/{r["perfil_pct"]}{r["construccion"] or "R"}{int(float(r["llanta_pulgadas"]))}'
    return {
        "medida": medida,
        "indice_carga": r["indice_carga"],
        "codigo_velocidad": r["codigo_velocidad"],
        "dot": r["dot"]["codigo"] if r["dot"] else None,
    }


def _conf(r, campo):
    c = r["confianza"]
    return c.get(campo) or c.get("medida") or "?"


def main(csv_gt="eval/n2_gt.csv", carpeta="data"):
    filas = list(csv.DictReader(open(csv_gt, encoding="utf-8")))
    cliente = _cliente()
    aciertos = {c: 0 for c in CAMPOS}
    fallos_marcados = fallos = 0
    salida = []

    faltan = [f["foto"] for f in filas if not (Path(carpeta) / f["foto"]).exists()]
    for nombre in faltan:
        print(f"AVISO: {nombre} no está en {carpeta}/, se salta")
    filas = [f for f in filas if f["foto"] not in faltan]

    for f in filas:
        ruta = Path(carpeta) / f["foto"]
        t = time.time()
        try:
            r = analizar_n2(str(ruta), cliente)
        except Exception as e:
            print(f"{f['foto']}: ERROR {e}")
            continue
        seg = time.time() - t
        leido = _leido(r)
        linea = []
        for c in CAMPOS:
            ok = _norm(leido[c]) == _norm(f[c])
            conf = _conf(r, c)
            if ok:
                aciertos[c] += 1
                linea.append(f"{c}=✅")
            else:
                fallos += 1
                fallos_marcados += conf != "alta"
                linea.append(f"{c}=❌({leido[c]}≠{f[c]},{conf})")
        print(f"{f['foto']:<28} {seg:5.1f}s  " + "  ".join(linea))
        salida.append({"foto": f["foto"], "esperado": f, "resultado": r, "segundos": round(seg, 1)})

    n = len(filas)
    print("\nACIERTO POR CAMPO")
    for c in CAMPOS:
        print(f"  {c:<18} {aciertos[c]}/{n}  {100 * aciertos[c] / n:.0f} %")
    total = sum(aciertos.values())
    print(f"  {'TOTAL':<18} {total}/{n * len(CAMPOS)}  {100 * total / (n * len(CAMPOS)):.0f} %")
    if fallos:
        print(f"\nFallos marcados como dudosos: {fallos_marcados}/{fallos}  "
              f"(los que no, el recepcionista no los revisaría)")

    Path("eval/resultados").mkdir(parents=True, exist_ok=True)
    out = Path("eval/resultados") / f"n2_{time.strftime('%H%M')}.json"
    out.write_text(json.dumps(salida, ensure_ascii=False, indent=2))
    print(f"\nDetalle en {out}")


if __name__ == "__main__":
    main(*sys.argv[1:])
