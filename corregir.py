"""Script de corrección (P1): lo ejecuta Rodi para puntuar los niveles 1 a 3.

    python corregir.py --nivel 1 --entrada carpeta/ --salida resultados/

Escribe un ``.json`` por elemento en ``--salida``, con el mismo nombre que el
elemento de entrada (``img_001.txt`` -> ``img_001.json``).

Nivel 1 · la entrada puede ser:
  - una carpeta con un ``.txt`` por neumático (el nombre del fichero es el id);
  - un ``.txt`` con un código por línea (ids ``linea_001``, ``linea_002``...);
  - un ``.csv`` con columnas ``id`` y ``texto``;
  - un ``.json`` con {"id": "texto", ...} o [{"id": ..., "texto": ...}, ...].

La salida es directamente nuestro contrato de ``core/schemas.py`` (formato libre).

Si un elemento falla, se escribe igualmente su JSON con los campos a null y el
motivo en ``errores``, y se sigue con el resto.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from pathlib import Path
from typing import Callable, Iterable, Iterator, Optional

from core.n1_parser import analizar_n1
from core.schemas import ResultadoN1

# ---------------------------------------------------------------------------
# Entrada
# ---------------------------------------------------------------------------


def _leer_texto(ruta: Path) -> str:
    return ruta.read_text(encoding="utf-8-sig").strip()  # -sig: tolera el BOM de Windows


def leer_entrada_n1(entrada: Path) -> Iterator[tuple[str, str]]:
    """Devuelve pares (id, texto del flanco) a partir de lo que pase Rodi."""
    if entrada.is_dir():
        for ruta in sorted(entrada.glob("*.txt")):
            yield ruta.stem, _leer_texto(ruta)
        return

    sufijo = entrada.suffix.lower()
    if sufijo == ".csv":
        with entrada.open(encoding="utf-8-sig", newline="") as f:
            for i, fila in enumerate(csv.DictReader(f), start=1):
                fila = {(k or "").strip().lower(): (v or "") for k, v in fila.items()}
                yield fila.get("id") or f"linea_{i:03d}", fila.get("texto", "")
    elif sufijo == ".json":
        datos = json.loads(_leer_texto(entrada))
        if isinstance(datos, dict):
            yield from ((str(k), str(v)) for k, v in datos.items())
        else:
            for i, d in enumerate(datos, start=1):
                yield str(d.get("id") or f"linea_{i:03d}"), str(d.get("texto", ""))
    else:  # .txt: un código por línea, se saltan las vacías
        lineas = [l.strip() for l in _leer_texto(entrada).splitlines()]
        for i, linea in enumerate((l for l in lineas if l), start=1):
            yield f"linea_{i:03d}", linea


# ---------------------------------------------------------------------------
# Salida
# ---------------------------------------------------------------------------


def _nombre_seguro(id_: str) -> str:
    return re.sub(r"[^\w.-]+", "_", id_).strip("._") or "sin_id"


def escribir_salida(salida: Path, id_: str, resultado: dict) -> Path:
    salida.mkdir(parents=True, exist_ok=True)
    ruta = salida / f"{_nombre_seguro(id_)}.json"
    ruta.write_text(json.dumps(resultado, ensure_ascii=False, indent=2), encoding="utf-8")
    return ruta


# ---------------------------------------------------------------------------
# Bucle común a todos los niveles
# ---------------------------------------------------------------------------


def procesar(elementos: Iterable[tuple[str, object]], analizar: Callable[..., dict],
             vacio: Callable[[str, str], dict], salida: Path) -> tuple[int, int]:
    """Analiza cada elemento sin que un fallo pare a los demás. Devuelve (total, sin errores)."""
    total = limpios = 0
    for id_, dato in elementos:
        total += 1
        try:
            resultado = analizar(dato, id=id_)
        except Exception as exc:  # noqa: BLE001 - un elemento roto no puede tumbar la corrección
            resultado = vacio(id_, f"error interno: {type(exc).__name__}: {exc}")
        limpios += not resultado.get("errores")
        escribir_salida(salida, id_, resultado)
    return total, limpios


def _vacio_n1(id_: str, motivo: str) -> dict:
    return ResultadoN1(id=id_, errores=[motivo]).model_dump()


def corregir(nivel: int, entrada: Path, salida: Path) -> tuple[int, int]:
    if nivel == 1:
        return procesar(leer_entrada_n1(entrada), analizar_n1, _vacio_n1, salida)
    raise NotImplementedError(f"El nivel {nivel} todavía no está conectado al script.")


def main(argv: Optional[list[str]] = None) -> int:
    p = argparse.ArgumentParser(description="Script de corrección de Rodi Vision (niveles 1 a 3).")
    p.add_argument("--nivel", type=int, required=True, choices=[1, 2, 3])
    p.add_argument("--entrada", type=Path, required=True, help="carpeta o fichero de entrada")
    p.add_argument("--salida", type=Path, required=True, help="carpeta donde escribir los .json")
    args = p.parse_args(argv)

    if not args.entrada.exists():
        print(f"No existe la entrada: {args.entrada}", file=sys.stderr)
        return 1
    try:
        total, limpios = corregir(args.nivel, args.entrada, args.salida)
    except NotImplementedError as exc:
        print(exc, file=sys.stderr)
        return 2

    print(f"Nivel {args.nivel}: {total} elementos, {limpios} sin errores -> {args.salida}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
