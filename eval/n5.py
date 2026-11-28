"""Evaluación del N5 con los 5 vídeos de ejemplo de Rodi (P4).

Uso (desde la raíz del repo):
    python -m eval.n5              # analiza los vídeos que no tengan salida guardada y evalúa
    python -m eval.n5 --rehacer    # vuelve a llamar a Gemini para todos
    python -m eval.n5 elisenda     # solo ese vídeo

Compara eval/salidas/<video>.json con eval/gt_n5.json (sacada a mano de data/*.txt).
Un daño detectado acierta si la pieza es una de las aceptadas y los segundos se solapan (±3 s).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from core.schemas import FichaN5

RAIZ = Path(__file__).resolve().parent.parent
GT = json.loads((RAIZ / "eval" / "gt_n5.json").read_text(encoding="utf-8"))
SALIDAS = RAIZ / "eval" / "salidas"
TOLERANCIA_S = 3.0

ESPEJO = {"izq": "dcha", "dcha": "izq", "DI": "DD", "DD": "DI", "TI": "TD", "TD": "TI"}


def espejo(pieza: str) -> str:
    for a, b in ESPEJO.items():
        if pieza.endswith("_" + a):
            return pieza[: -len(a)] + b
    return pieza


def solapa(t_ref, d) -> bool:
    if t_ref is None or d.t_inicio is None:
        return True  # sin tiempos (p. ej. "todo el vídeo"): basta con la pieza
    fin = d.t_fin if d.t_fin is not None else d.t_inicio
    return d.t_inicio <= t_ref[1] + TOLERANCIA_S and fin >= t_ref[0] - TOLERANCIA_S


def distancia(t_ref, d) -> float:
    if t_ref is None or d.t_inicio is None:
        return 0.0
    centro = (d.t_inicio + (d.t_fin if d.t_fin is not None else d.t_inicio)) / 2
    return abs(centro - (t_ref[0] + t_ref[1]) / 2)


def evaluar(video: str, ficha: FichaN5) -> dict:
    ref = GT[video]
    usados: set[int] = set()
    aciertos, lados_cambiados = [], []
    for i, r in enumerate(ref):  # para cada daño de referencia, el detectado más cercano en el tiempo
        candidatos = [d for d in ficha.danos if d.n not in usados and d.pieza in r["piezas"] and solapa(r["t"], d)]
        if candidatos:
            mejor = min(candidatos, key=lambda d: distancia(r["t"], d))
            usados.add(mejor.n)
            aciertos.append(i)
    for i, r in enumerate(ref):  # se le escapó porque confundió izquierda y derecha?
        if i in aciertos:
            continue
        for d in ficha.danos:
            if d.n not in usados and espejo(d.pieza) in r["piezas"] and solapa(r["t"], d):
                lados_cambiados.append((r["desc"], d.pieza))
                break
    obligatorios = [i for i, r in enumerate(ref) if not r.get("opcional")]
    encontrados = [i for i in aciertos if i in obligatorios]
    return {
        "video": video,
        "ref": len(obligatorios),
        "encontrados": len(encontrados),
        "detectados": len(ficha.danos),
        "falsos": len(ficha.danos) - len(usados),
        "fallados": [ref[i]["desc"] for i in obligatorios if i not in aciertos],
        "sobrantes": [f"{d.pieza} ({d.confianza}, {d.t_inicio}s)" for d in ficha.danos if d.n not in usados],
        "lados_cambiados": lados_cambiados,
        "errores": ficha.errores,
    }


def obtener_ficha(video: str, rehacer: bool) -> FichaN5:
    salida = SALIDAS / f"{video}.json"
    if salida.exists() and not rehacer:
        return FichaN5.model_validate_json(salida.read_text(encoding="utf-8"))
    from vision.n5_360 import analizar_n5  # solo si hay que llamar a Gemini

    print(f"  analizando {video}.mp4 con Gemini…", flush=True)
    ficha = analizar_n5(RAIZ / "data" / f"{video}.mp4")
    SALIDAS.mkdir(parents=True, exist_ok=True)
    salida.write_text(ficha.model_dump_json(indent=2), encoding="utf-8")
    return ficha


def main() -> None:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    rehacer = "--rehacer" in sys.argv
    videos = args or [v for v in GT if not v.startswith("_")]

    resultados = [evaluar(v, obtener_ficha(v, rehacer)) for v in videos]

    print(f"\n{'vídeo':<10} {'encontrados':>12} {'detectados':>11} {'sobrantes':>10}")
    for r in resultados:
        print(f"{r['video']:<10} {r['encontrados']:>5} de {r['ref']:<4} {r['detectados']:>11} {r['falsos']:>10}")
    total_ref = sum(r["ref"] for r in resultados)
    total_ok = sum(r["encontrados"] for r in resultados)
    total_det = sum(r["detectados"] for r in resultados)
    total_falsos = sum(r["falsos"] for r in resultados)
    print(f"{'TOTAL':<10} {total_ok:>5} de {total_ref:<4} {total_det:>11} {total_falsos:>10}")
    if total_ref:
        print(f"\nDetectamos {total_ok} de {total_ref} daños de referencia ({100 * total_ok / total_ref:.0f} %).")

    for r in resultados:
        print(f"\n· {r['video']}")
        for f in r["fallados"]:
            print(f"    falta:     {f}")
        for s in r["sobrantes"]:
            print(f"    sobra:     {s}")
        for desc, pieza in r["lados_cambiados"]:
            print(f"    ¡lado cambiado!: '{desc}' detectado como {pieza}")
        for e in r["errores"]:
            print(f"    error:     {e}")


if __name__ == "__main__":
    main()
