"""N4: informe de neumáticos para el cliente (P1).

Recibe, por cada posición (DI, DD, TI, TD), lo que han devuelto los otros niveles
con los contratos de ``core/schemas.py``:

    {
      "matricula": "6494 MGP",
      "neumaticos": {
        "DI": {"flanco": <JSON N1/N2>, "banda": <JSON N3>},
        "DD": {"flanco": {...}, "banda": {...}},
        "TI": {"minima_mm": 2.7, "medida": "205/55 R16 91V"},   # corregido a mano
        "TD": null                                              # no se pudo revisar
      }
    }

``neumaticos`` también puede ser una lista con ``posicion`` en cada elemento.
Los campos sueltos (``medida``, ``antiguedad_anios``, ``minima_mm``, ``profundidad_mm``)
son correcciones manuales de la app y mandan sobre lo calculado.

Devuelve el JSON del N4 (``InformeN4``). Las decisiones (estado, avisos y
recomendación) las toman reglas fijas, sin IA. Si falta un dato, va a ``None``
y el motivo se anota en ``errores``: nunca se inventa. Una banda del N3 con
confianza "baja" no se usa (hay que confirmarla a mano).

Uso desde consola:
    python -m core.n4_informe entrada.json --salida informes/
"""

from __future__ import annotations

import argparse
import json
import re
from datetime import date
from pathlib import Path
from typing import Any, Iterable, Optional

from pydantic import ValidationError

from core.schemas import (
    UMBRAL_ILEGAL_MM,
    InformeN4,
    NeumaticoInforme,
    Profundidades,
    ResultadoN3,
    estado_semaforo,
)

POSICIONES = ("DI", "DD", "TI", "TD")
NOMBRES = {"DI": "delantero izquierdo", "DD": "delantero derecho",
           "TI": "trasero izquierdo", "TD": "trasero derecho"}
EJES = {"delantero": ("DI", "DD"), "trasero": ("TI", "TD")}

# Gravedad de cada estado (más alto = peor) para decidir por eje.
GRAVEDAD = {"correcto": 0, "planificar": 1, "cambiar": 2, "ilegal": 3}

# Reglas de avisos
ANTIGUEDAD_REVISAR = 6      # años: revisar grietas en el flanco
ANTIGUEDAD_CAMBIAR = 10     # años: cambiar aunque tenga dibujo
DIFERENCIA_IRREGULAR_MM = 1.0  # entre zonas de la banda

RAIZ = Path(__file__).resolve().parent.parent
PLANTILLA = "informe_cliente.html"


# ---------------------------------------------------------------------------
# Lectura de los JSON de entrada
# ---------------------------------------------------------------------------


def _a_dict(obj: Any) -> Optional[dict]:
    """Acepta dicts o modelos pydantic; cualquier otra cosa vacía -> None."""
    if obj is None:
        return None
    if hasattr(obj, "model_dump"):
        return obj.model_dump()
    return dict(obj) if obj else None


def _por_posicion(neumaticos: Any) -> dict[str, Optional[dict]]:
    """Normaliza la entrada a {"DI": {...} | None, ...}."""
    if neumaticos is None:
        return {}
    if isinstance(neumaticos, dict):
        return {str(pos).upper(): _a_dict(v) for pos, v in neumaticos.items()}
    salida: dict[str, Optional[dict]] = {}
    for item in neumaticos:
        d = _a_dict(item) or {}
        pos = str(d.get("posicion", "")).upper()
        if pos:
            salida[pos] = d
    return salida


def medida_desde_flanco(flanco: dict) -> Optional[str]:
    """JSON N1/N2 -> "205/55 R16 91V". Si falta la base de la medida, None."""
    ancho, perfil, llanta = flanco.get("ancho_mm"), flanco.get("perfil_pct"), flanco.get("llanta_pulgadas")
    if not (ancho and perfil and llanta):
        return None
    texto = f"{ancho}/{perfil} {flanco.get('construccion') or 'R'}{llanta}"
    carga, vel = flanco.get("indice_carga"), flanco.get("codigo_velocidad")
    if carga and flanco.get("indice_carga_2"):
        carga = f"{carga}/{flanco['indice_carga_2']}"
    if carga or vel:
        texto += f" {carga or ''}{vel or ''}"
    return texto


def antiguedad_desde_dot(dot: Any, hoy: date) -> tuple[Optional[int], list[str]]:
    """Código DOT (semana + año, "3423") -> años cumplidos desde la fabricación.

    Admite el texto del N1 y también el formato del plan
    {"codigo": "3423", "antiguedad_anios": 3}. Devuelve (años, avisos/errores).
    """
    if dot is None or dot == "":
        return None, []
    if isinstance(dot, dict):
        if dot.get("antiguedad_anios") is not None:
            return int(dot["antiguedad_anios"]), []
        dot = dot.get("codigo")
        if dot is None:
            return None, []

    codigo = str(dot).strip()
    if not codigo.isdigit():
        # Texto escrito a mano: "DOT 4B2X 3423", "34 23", "4B2X3423" -> la fecha del final
        solo_cifras = re.sub(r"\D", "", codigo)
        grupos = [g for g in re.findall(r"\d+", codigo) if len(g) >= 3]
        if len(solo_cifras) in (3, 4):
            codigo = solo_cifras
        elif grupos:
            codigo = grupos[-1][-4:]
    if not codigo.isdigit():
        return None, [f"DOT ilegible: {codigo!r}"]
    if len(codigo) == 3:
        return None, ["DOT de 3 cifras: neumático fabricado antes del año 2000"]
    if len(codigo) != 4:
        return None, [f"DOT con formato desconocido: {codigo}"]

    semana, anio = int(codigo[:2]), 2000 + int(codigo[2:])
    if not 1 <= semana <= 53:
        return None, [f"DOT con semana imposible: {semana}"]
    fabricado = date.fromisocalendar(anio, min(semana, 52), 1)
    if fabricado > hoy:
        return None, [f"DOT con fecha futura: semana {semana} de {anio}"]

    anios = hoy.year - fabricado.year - ((hoy.month, hoy.day) < (fabricado.month, fabricado.day))
    return anios, []


def _fmt_mm(v: float) -> str:
    return f"{v:.1f}".replace(".", ",") + " mm"


# ---------------------------------------------------------------------------
# Reglas
# ---------------------------------------------------------------------------


def avisos_de_neumatico(n: NeumaticoInforme, zonas: Optional[dict]) -> list[str]:
    """Avisos en lenguaje de cliente para un neumático."""
    avisos: list[str] = []

    if n.estado == "ilegal":
        avisos.append(f"Por debajo del mínimo legal ({_fmt_mm(UMBRAL_ILEGAL_MM)}): no es seguro circular así.")

    if n.antiguedad_anios is not None:
        if n.antiguedad_anios >= ANTIGUEDAD_CAMBIAR:
            avisos.append(f"Tiene {n.antiguedad_anios} años: la goma envejece y conviene cambiarlo aunque tenga dibujo.")
        elif n.antiguedad_anios >= ANTIGUEDAD_REVISAR:
            avisos.append(f"Tiene {n.antiguedad_anios} años: revisaremos que no haya grietas en el flanco.")

    if zonas:
        i, c, e = zonas.get("interior"), zonas.get("centro"), zonas.get("exterior")
        if i is not None and e is not None and abs(i - e) > DIFERENCIA_IRREGULAR_MM:
            lado = "interior" if i < e else "exterior"
            avisos.append(f"Desgaste irregular, más gastado por el lado {lado}: "
                          "recomendamos revisar la alineación.")
        elif c is not None and i is not None and e is not None:
            if c < min(i, e) - DIFERENCIA_IRREGULAR_MM:
                avisos.append("Más gastado por el centro: puede ir con demasiada presión.")
            elif c > max(i, e) + DIFERENCIA_IRREGULAR_MM:
                avisos.append("Más gastado por los bordes: puede ir con poca presión.")

    return avisos


def _estado_para_eje(n: Optional[NeumaticoInforme]) -> Optional[str]:
    """Estado que cuenta para decidir el eje (la antigüedad extrema obliga a cambiar)."""
    if n is None or n.estado is None:
        return None
    if n.antiguedad_anios is not None and n.antiguedad_anios >= ANTIGUEDAD_CAMBIAR:
        return max(n.estado, "cambiar", key=GRAVEDAD.__getitem__)
    return n.estado


def recomendacion(neumaticos: dict[str, NeumaticoInforme]) -> Optional[str]:
    """Regla por eje: si un neumático del eje está en cambiar o ilegal, se cambia el eje entero."""
    cambiar, planificar, ilegal = [], [], False
    for eje, posiciones in EJES.items():
        estados = [_estado_para_eje(neumaticos.get(p)) for p in posiciones]
        conocidos = [e for e in estados if e is not None]
        if not conocidos:
            continue
        peor = max(conocidos, key=GRAVEDAD.__getitem__)
        ilegal = ilegal or peor == "ilegal"
        if GRAVEDAD[peor] >= GRAVEDAD["cambiar"]:
            cambiar.append(eje)
        elif peor == "planificar":
            planificar.append(eje)

    faltan = [NOMBRES[p] for p in POSICIONES if neumaticos.get(p) is None or neumaticos[p].estado is None]
    if len(faltan) == len(POSICIONES):
        return None

    partes = []
    if len(cambiar) == 2:
        partes.append("Cambiar los cuatro neumáticos")
    elif cambiar:
        partes.append(f"Cambiar el eje {cambiar[0]}")
    if ilegal:
        partes[-1] += " cuanto antes: hay neumáticos por debajo del mínimo legal"
    if planificar:
        texto = f"planificar el cambio del eje {' y del eje '.join(planificar)} en los próximos meses"
        partes.append(texto if partes else texto[0].upper() + texto[1:])

    frase = " y ".join(partes) + "." if partes else "Los neumáticos revisados están en buen estado."
    if faltan:
        frase += f" Falta revisar: {', '.join(faltan)}."
    return frase


# ---------------------------------------------------------------------------
# Función pura del nivel
# ---------------------------------------------------------------------------


def generar_n4(neumaticos: Any, matricula: Optional[str] = None, hoy: Optional[date] = None) -> dict:
    """Datos de N1/N2 + N3 de los 4 neumáticos -> JSON del N4 (``InformeN4``)."""
    hoy = hoy or date.today()
    entrada = _por_posicion(neumaticos)
    errores: list[str] = []
    resultado: dict[str, NeumaticoInforme] = {}

    for pos in sorted(set(entrada) - set(POSICIONES)):
        errores.append(f"Posición desconocida ignorada: {pos}")

    for pos in POSICIONES:
        datos = entrada.get(pos)
        if not datos:
            errores.append(f"{pos}: sin datos del neumático")
            continue

        flanco = _a_dict(datos.get("flanco")) or {}
        banda = _a_dict(datos.get("banda"))
        errores += [f"{pos} (flanco): {e}" for e in flanco.get("errores") or []]

        # Flanco (N1/N2): medida y antigüedad
        medida = medida_desde_flanco(flanco) if flanco else None
        antiguedad, errores_dot = antiguedad_desde_dot(flanco.get("dot"), hoy)
        errores += [f"{pos}: {e}" for e in errores_dot]

        # Banda (N3): profundidad por zonas, mínima y estado
        minima, zonas = None, None
        if banda:
            try:
                n3 = ResultadoN3(**{"id": f"neum_{pos}", **banda})
                errores += [f"{pos} (banda): {e}" for e in n3.errores]
                if n3.confianza == "baja":  # no se afirma un estado con una medida poco fiable
                    if not datos.get("profundidad_mm") and datos.get("minima_mm") is None:
                        errores.append(f"{pos} (banda): medida automática poco fiable (confianza baja), "
                                       "no se usa: compruébala con el profundímetro y corrígela a mano")
                else:
                    minima = n3.minima_mm
                    zonas = n3.profundidad_mm.model_dump()
            except ValidationError as exc:
                errores.append(f"{pos} (banda): datos no válidos ({exc.error_count()} errores)")

        # Correcciones manuales de la app: mandan sobre lo calculado
        medida = datos.get("medida") or medida
        if datos.get("antiguedad_anios") is not None:
            antiguedad = datos["antiguedad_anios"]
        if datos.get("profundidad_mm"):
            try:
                zonas = Profundidades(**_a_dict(datos["profundidad_mm"])).model_dump()
                minima = None  # la mínima sale de las zonas corregidas, no de la del N3
            except ValidationError as exc:
                errores.append(f"{pos}: profundidad por zonas no válida ({exc.error_count()} errores)")
        if datos.get("minima_mm") is not None:
            minima = datos["minima_mm"]
        elif zonas and minima is None:
            medidas = [v for v in zonas.values() if v is not None]
            minima = min(medidas) if medidas else None

        if minima is None:
            errores.append(f"{pos}: sin medida de profundidad")
        if medida is None:
            errores.append(f"{pos}: medida del neumático no leída")

        try:
            n = NeumaticoInforme(posicion=pos, medida=medida, antiguedad_anios=antiguedad,
                                 minima_mm=minima, estado=estado_semaforo(minima),
                                 profundidad_mm=zonas)
        except ValidationError as exc:
            errores.append(f"{pos}: datos no válidos ({exc.error_count()} errores)")
            continue
        n.avisos = avisos_de_neumatico(n, zonas)
        resultado[pos] = n

    # Aviso por eje: medidas distintas en el mismo eje
    for eje, (a, b) in EJES.items():
        na, nb = resultado.get(a), resultado.get(b)
        if na and nb and na.medida and nb.medida and na.medida != nb.medida:
            for n in (na, nb):
                n.avisos.append(f"Medida distinta a la del otro neumático del eje {eje}: "
                                "en un mismo eje deben ser iguales.")

    return InformeN4(
        matricula=matricula,
        neumaticos=[resultado[p] for p in POSICIONES if p in resultado],
        recomendacion=recomendacion(resultado),
        errores=errores,
    ).model_dump()


# ---------------------------------------------------------------------------
# HTML / PDF
# ---------------------------------------------------------------------------


def renderizar_html(informe: dict, fecha: Optional[str] = None, **contexto: Any) -> str:
    """Pinta el informe con ``templates/informe_cliente.html``.

    ``contexto`` admite lo mismo que la plantilla: ficha, imagenes, foto_vehiculo,
    vehiculo, datos.
    """
    from jinja2 import Environment, FileSystemLoader, select_autoescape

    env = Environment(loader=FileSystemLoader(str(RAIZ / "templates")),
                      autoescape=select_autoescape(["html", "xml"]))
    fecha = fecha or date.today().strftime("%d/%m/%Y")
    return env.get_template(PLANTILLA).render(informe=informe, fecha=fecha, **contexto)


def html_a_pdf(ruta_html: Path, ruta_pdf: Path) -> None:
    """Imprime un HTML a PDF A4 con Chromium (Playwright), como Ctrl+P en Chrome.

    Se abre el fichero (no un texto suelto) para que las rutas relativas de las
    imágenes se resuelvan respecto a su carpeta.
    """
    try:
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError("Para PDF instala Playwright: pip install playwright "
                           "y después: playwright install chromium") from exc

    try:
        with sync_playwright() as p:
            navegador = p.chromium.launch()
            try:
                pagina = navegador.new_page()
                # networkidle: espera a la fuente de Google; sin internet usa la de reserva
                pagina.goto(Path(ruta_html).resolve().as_uri(), wait_until="networkidle")
                pagina.pdf(path=str(ruta_pdf), format="A4",
                           print_background=True,      # colores del semáforo y etiquetas
                           prefer_css_page_size=True)  # márgenes y pie del @page de la plantilla
            finally:
                navegador.close()
    except PlaywrightError as exc:
        if "Executable doesn't exist" in str(exc):
            raise RuntimeError("Falta el navegador de Playwright: playwright install chromium") from exc
        raise


def guardar_informe(informe: dict, carpeta: str | Path = "informes", pdf: bool = False,
                    **contexto: Any) -> Path:
    """Guarda el informe como HTML y, con ``pdf=True``, también como PDF.

    Devuelve la ruta del PDF (o del HTML) y rellena ``informe_url`` con ella.
    """
    carpeta = Path(carpeta)
    carpeta.mkdir(parents=True, exist_ok=True)
    nombre = "".join(c for c in (informe.get("matricula") or "sin_matricula") if c.isalnum() or c == "_")

    ruta = carpeta / f"{nombre}.html"
    ruta.write_text(renderizar_html(informe, **contexto), encoding="utf-8")
    if pdf:
        ruta_pdf = carpeta / f"{nombre}.pdf"
        html_a_pdf(ruta, ruta_pdf)
        ruta = ruta_pdf

    informe["informe_url"] = f"/{carpeta.name}/{ruta.name}"
    return ruta


# ---------------------------------------------------------------------------
# Consola
# ---------------------------------------------------------------------------


def _main(argv: Optional[Iterable[str]] = None) -> None:
    p = argparse.ArgumentParser(description="Genera el informe de neumáticos (N4).")
    p.add_argument("entrada", help="JSON con matricula y neumaticos (y opcional ficha, datos, vehiculo)")
    p.add_argument("--salida", default="informes", help="carpeta donde guardar el informe")
    p.add_argument("--pdf", action="store_true", help="generar también el PDF (requiere Playwright)")
    args = p.parse_args(list(argv) if argv is not None else None)

    entrada = json.loads(Path(args.entrada).read_text(encoding="utf-8"))
    informe = generar_n4(entrada.get("neumaticos"), matricula=entrada.get("matricula"))
    extras = {k: entrada[k] for k in ("ficha", "imagenes", "foto_vehiculo", "vehiculo", "datos", "fecha")
              if k in entrada}
    ruta = guardar_informe(informe, args.salida, pdf=args.pdf, **extras)

    (Path(args.salida) / f"{ruta.stem}.json").write_text(
        json.dumps(informe, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(informe, ensure_ascii=False, indent=2))
    print(f"\nInforme guardado en {ruta}")


if __name__ == "__main__":
    _main()
