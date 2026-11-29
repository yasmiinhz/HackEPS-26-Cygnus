"""Script de corrección (P1): lo ejecuta Rodi para puntuar los niveles 1 a 3.

    python corregir.py --nivel 1 --entrada carpeta/ --salida resultados/

Escribe un ``.json`` por elemento en ``--salida``, con el mismo nombre que el
elemento de entrada (``img_001.txt`` -> ``img_001.json``).

Nivel 1 · la entrada puede ser:
  - una carpeta con un ``.txt`` por neumático (el nombre del fichero es el id);
  - un ``.txt`` con un código por línea (ids ``linea_001``, ``linea_002``...);
  - un ``.csv`` con columnas ``id`` y ``texto``;
  - un ``.json`` con {"id": "texto", ...} o [{"id": ..., "texto": ...}, ...].

Nivel 2 · la entrada puede ser una carpeta de fotos del flanco (.jpg, .png,
.heic...) o una sola foto. Cada foto pasa por ``vision.n2_flanco`` (Gemini) y
lo que lee se vuelve a validar con el parser del N1.

Nivel 3 · la entrada puede ser:
  - una sola foto de la banda (1 a 3 monedas);
  - una carpeta de fotos: cada foto es un neumático, salvo que el nombre lleve la
    zona (``neum1_interior.jpg``, ``neum1_centro.jpg``...): entonces las fotos con
    el mismo prefijo se juntan en un solo neumático (``neum1``);
  - una carpeta con una subcarpeta por neumático (1 a 3 fotos; la zona sale del
    nombre de cada foto o, si no lo lleva, del orden alfabético).
  ``--moneda 50cent`` si se ha usado una moneda de 50 céntimos (por defecto 1 €).

Flujo completo (``--nivel completo``) · N2 -> N1 -> N3 por neumático. La entrada
es una carpeta con una subcarpeta por neumático (o directamente las fotos de un
solo neumático) con la foto del flanco (nombre con ``flanco``; si no, la única
foto sin zona en el nombre) y de 1 a 3 fotos de la banda con la zona en el
nombre. La salida lleva ``{"flanco": ResultadoN2, "banda": ResultadoN3}``, que
es lo que espera el N4 por posición.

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
from core.schemas import ResultadoN1, ResultadoN2, ResultadoN3

EXTENSIONES_FOTO = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif", ".bmp", ".tif", ".tiff"}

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


def leer_entrada_n2(entrada: Path) -> Iterator[tuple[str, Path]]:
    """Devuelve pares (id, ruta de la foto). El id es el nombre del fichero sin extensión."""
    if entrada.is_dir():
        for ruta in sorted(entrada.iterdir()):
            if ruta.is_file() and ruta.suffix.lower() in EXTENSIONES_FOTO:
                yield ruta.stem, ruta
    else:
        yield entrada.stem, entrada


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


# ---------------------------------------------------------------------------
# Nivel 2: foto -> vision.n2_flanco -> core.n1_parser
# ---------------------------------------------------------------------------

_ORDEN_CONFIANZA = {"baja": 0, "media": 1, "alta": 2}


def _num(x) -> str:
    return str(int(x)) if isinstance(x, float) and x.is_integer() else str(x)


def texto_desde_n2(r2: dict) -> str:
    """Rehace el código del flanco ("205/55 R16 91V DOT 3423") con lo que leyó N2.

    No usa ``formato_corto`` porque mete "?" en los huecos (y N1 tiraría toda la
    medida) y deja el DOT suelto (N1 no reconoce un DOT de 3 cifras sin "DOT").
    """
    partes = []
    if all(r2.get(k) is not None for k in ("ancho_mm", "perfil_pct", "llanta_pulgadas")):
        partes.append(f'{_num(r2["ancho_mm"])}/{_num(r2["perfil_pct"])} '
                      f'{r2.get("construccion") or "R"}{_num(r2["llanta_pulgadas"])}')
        carga_vel = f'{r2.get("indice_carga") or ""}{r2.get("codigo_velocidad") or ""}'.replace(" ", "")
        if carga_vel:
            partes.append(carga_vel)
    if r2.get("dot"):
        partes.append(f'DOT {r2["dot"]["codigo"]}')
    return " ".join(partes)


def _confianza_global(confianza: dict) -> Optional[str]:
    """El schema guarda una sola confianza: nos quedamos con la peor de los campos."""
    valores = [c for c in (confianza or {}).values() if c in _ORDEN_CONFIANZA]
    return min(valores, key=_ORDEN_CONFIANZA.get) if valores else None


def combinar_n2_n1(r2: dict, id_: str) -> dict:
    """Pasa la lectura de N2 por el parser de N1 y la devuelve como ResultadoN2."""
    r1 = analizar_n1(texto_desde_n2(r2), id=id_)
    errores = list(r2.get("errores") or [])
    dot_avisado = any(e.startswith("DOT") for e in errores)
    errores += [e for e in r1["errores"] if e not in errores and not (dot_avisado and e.startswith("DOT"))]
    datos = {k: v for k, v in r1.items() if k not in ("nivel", "errores")}
    return ResultadoN2(
        **datos,
        texto_leido=r2.get("texto_leido"),
        confianza=_confianza_global(r2.get("confianza")),
        errores=errores,
    ).model_dump()


_cliente_n2 = None


def analizar_foto_n2(ruta: Path, id: str) -> dict:
    """Foto -> Gemini (N2) -> parser N1. El import es aquí para que el nivel 1 no necesite Gemini."""
    global _cliente_n2
    from vision.n2_flanco import _cliente, analizar_n2

    if _cliente_n2 is None:
        _cliente_n2 = _cliente()
    return combinar_n2_n1(analizar_n2(str(ruta), _cliente_n2), id)


def _vacio_n2(id_: str, motivo: str) -> dict:
    return ResultadoN2(id=id_, errores=[motivo]).model_dump()


# ---------------------------------------------------------------------------
# Nivel 3: fotos de la banda -> vision.n3_dibujo
# ---------------------------------------------------------------------------

ZONAS = ("interior", "centro", "exterior")
_RE_ZONA = re.compile(r"(?:^|[_\-\s.])(interior|centro|exterior)(?=$|[_\-\s.])", re.IGNORECASE)
_RE_FLANCO = re.compile(r"flanco", re.IGNORECASE)


def _fotos(carpeta: Path) -> list[Path]:
    return sorted(r for r in carpeta.iterdir() if r.is_file() and r.suffix.lower() in EXTENSIONES_FOTO)


def zona_de(ruta: Path) -> Optional[str]:
    """Zona que indica el nombre de la foto (``x_interior.jpg`` -> "interior") o None."""
    m = _RE_ZONA.search(ruta.stem)
    return m.group(1).lower() if m else None


def _ordenar_por_zona(fotos: list[Path]) -> list[Path]:
    """Interior, centro, exterior; las que no dicen zona, al final por nombre."""
    return sorted(fotos, key=lambda r: (ZONAS.index(zona_de(r)) if zona_de(r) else len(ZONAS), r.name))


def _prefijo_sin_zona(ruta: Path) -> str:
    return _RE_ZONA.sub("", ruta.stem).strip("_- .") or ruta.stem


def leer_entrada_n3(entrada: Path) -> Iterator[tuple[str, list[Path]]]:
    """Devuelve pares (id del neumático, lista de fotos de la banda)."""
    if not entrada.is_dir():
        yield entrada.stem, [entrada]
        return
    for d in sorted(d for d in entrada.iterdir() if d.is_dir()):
        fotos = _fotos(d)
        if fotos:
            yield d.name, _ordenar_por_zona(fotos)
    grupos: dict[str, list[Path]] = {}
    for ruta in _fotos(entrada):
        grupos.setdefault(_prefijo_sin_zona(ruta) if zona_de(ruta) else ruta.stem, []).append(ruta)
    for id_, fotos in sorted(grupos.items()):
        yield id_, _ordenar_por_zona(fotos)


_moneda_n3 = "1eur"


def analizar_fotos_n3(fotos: list[Path], id: str) -> dict:
    """1-3 fotos -> N3. Si todas dicen su zona en el nombre (sin repetir), se le pasa al N3."""
    from vision.n3_dibujo import analizar_n3

    zonas = [zona_de(f) for f in fotos]
    zonas_arg = zonas if all(zonas) and len(set(zonas)) == len(zonas) else None
    return analizar_n3([str(f) for f in fotos], id_elemento=id, zonas=zonas_arg, moneda=_moneda_n3)


def _vacio_n3(id_: str, motivo: str) -> dict:
    return ResultadoN3(id=id_, errores=[motivo]).model_dump(mode="json")


# ---------------------------------------------------------------------------
# Flujo completo: flanco (N2 -> N1) + banda (N3) de cada neumático
# ---------------------------------------------------------------------------


def separar_fotos_neumatico(fotos: list[Path]) -> tuple[Optional[Path], list[Path], list[str]]:
    """Separa la foto del flanco de las de la banda. Devuelve (flanco, banda, errores)."""
    errores: list[str] = []
    flancos = [f for f in fotos if _RE_FLANCO.search(f.stem)]
    if not flancos:
        sin_zona = [f for f in fotos if not zona_de(f)]
        if len(sin_zona) == 1:
            flancos = sin_zona
        elif len(sin_zona) > 1:
            errores.append('No se sabe cuál es la foto del flanco: ponle "flanco" en el nombre '
                           f"({', '.join(f.name for f in sin_zona)}).")
            fotos = [f for f in fotos if zona_de(f)]
    elif len(flancos) > 1:
        errores.append(f"Hay {len(flancos)} fotos del flanco; se usa {flancos[0].name}.")
    flanco = flancos[0] if flancos else None
    banda = _ordenar_por_zona([f for f in fotos if f not in flancos])
    if flanco is None:
        errores.append("Falta la foto del flanco.")
    if not banda:
        errores.append("Faltan las fotos de la banda (interior, centro, exterior).")
    return flanco, banda, errores


def leer_entrada_completo(entrada: Path) -> Iterator[tuple[str, list[Path]]]:
    """Pares (id del neumático, todas sus fotos). Una subcarpeta por neumático."""
    if not entrada.is_dir():
        raise NotImplementedError("El flujo completo necesita una carpeta (una subcarpeta por neumático).")
    subcarpetas = sorted(d for d in entrada.iterdir() if d.is_dir()) or [entrada]
    for d in subcarpetas:
        fotos = _fotos(d)
        if fotos:
            yield d.name, fotos


def _seguro(funcion: Callable[..., dict], vacio: Callable[[str, str], dict], dato, id_: str) -> dict:
    try:
        return funcion(dato, id=id_)
    except Exception as exc:  # noqa: BLE001 - si falla el flanco, la banda sigue (y al revés)
        return vacio(id_, f"error interno: {type(exc).__name__}: {exc}")


def analizar_neumatico(fotos: list[Path], id: str) -> dict:
    """Fotos de un neumático -> {"flanco": N2 revalidado con N1, "banda": N3}."""
    flanco_foto, banda_fotos, errores = separar_fotos_neumatico(fotos)
    flanco = _seguro(analizar_foto_n2, _vacio_n2, flanco_foto, id) if flanco_foto else _vacio_n2(id, "Falta la foto del flanco.")
    banda = _seguro(analizar_fotos_n3, _vacio_n3, banda_fotos, id) if banda_fotos else _vacio_n3(id, "Faltan las fotos de la banda.")
    if flanco_foto:
        errores += [f"flanco: {e}" for e in flanco.get("errores") or []]
    if banda_fotos:
        errores += [f"banda: {e}" for e in banda.get("errores") or []]
    return {"nivel": "completo", "id": id, "flanco": flanco, "banda": banda,
            "minima_mm": banda.get("minima_mm"), "estado": banda.get("estado"), "errores": errores}


def _vacio_completo(id_: str, motivo: str) -> dict:
    return {"nivel": "completo", "id": id_, "flanco": _vacio_n2(id_, motivo), "banda": _vacio_n3(id_, motivo),
            "minima_mm": None, "estado": None, "errores": [motivo]}


def corregir(nivel, entrada: Path, salida: Path, moneda: str = "1eur") -> tuple[int, int]:
    global _moneda_n3
    _moneda_n3 = moneda
    nivel = str(nivel)
    if nivel == "1":
        return procesar(leer_entrada_n1(entrada), analizar_n1, _vacio_n1, salida)
    if nivel == "2":
        return procesar(leer_entrada_n2(entrada), analizar_foto_n2, _vacio_n2, salida)
    if nivel == "3":
        return procesar(leer_entrada_n3(entrada), analizar_fotos_n3, _vacio_n3, salida)
    if nivel == "completo":
        return procesar(leer_entrada_completo(entrada), analizar_neumatico, _vacio_completo, salida)
    raise NotImplementedError(f"El nivel {nivel} no está conectado al script.")


def main(argv: Optional[list[str]] = None) -> int:
    p = argparse.ArgumentParser(description="Script de corrección de Rodi Vision (niveles 1 a 3 y flujo completo).")
    p.add_argument("--nivel", required=True, choices=["1", "2", "3", "completo"],
                   help="1, 2, 3 o 'completo' (flanco N2->N1 + banda N3 de cada neumático)")
    p.add_argument("--entrada", type=Path, required=True, help="carpeta o fichero de entrada")
    p.add_argument("--salida", type=Path, required=True, help="carpeta donde escribir los .json")
    p.add_argument("--moneda", default="1eur", choices=["1eur", "50cent"],
                   help="moneda usada en las fotos de la banda (N3); por defecto 1eur")
    args = p.parse_args(argv)

    if not args.entrada.exists():
        print(f"No existe la entrada: {args.entrada}", file=sys.stderr)
        return 1
    try:
        total, limpios = corregir(args.nivel, args.entrada, args.salida, args.moneda)
    except NotImplementedError as exc:
        print(exc, file=sys.stderr)
        return 2

    print(f"Nivel {args.nivel}: {total} elementos, {limpios} sin errores -> {args.salida}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
