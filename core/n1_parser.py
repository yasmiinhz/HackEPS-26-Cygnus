"""N1: parser del código del flanco (P1).

Texto transcrito -> JSON del N1. Sin IA ni red: regex tolerantes y tablas.
Lee, por separado y en cualquier orden:

- Medida (ancho, perfil, construcción, llanta): "205/55 R16", "205/55R16",
  "205/55 ZR16", "P205/55R16", "LT215/85R16".
- Índice de carga y velocidad máxima: "91V", "91 V", "94/91V" (carga doble), "(94Y)".
- DOT: "DOT 4B2X 3423", "DOT4B2X3423" o un "3423" suelto al final.

Si una parte no aparece o no es válida, ese campo va a None y el motivo se añade
a ``errores``; el resto se devuelve igual (mejor un JSON parcial que nada).
"""

from __future__ import annotations

import re
from datetime import date
from typing import Optional

from core.schemas import ResultadoN1
from core.tablas import CARGA_KG, CONSTRUCCION_TEXTO, VELOCIDAD_KMH

# Rangos válidos (fuera de rango -> None + error)
RANGO_ANCHO = (125, 355)
RANGO_PERFIL = (25, 85)
RANGO_LLANTA = (12, 24)
RANGO_SEMANA = (1, 53)

# ancho / perfil · construcción · llanta · [índice de carga (/doble)] [velocidad]
_MEDIDA = re.compile(
    r"(?P<tipo>P|LT)?\s*"
    r"(?P<ancho>\d{3})\s*/\s*(?P<perfil>\d{2})\s*"
    r"(?P<constr>ZR|R|D|B)\s*(?P<llanta>\d{2})"
    r"(?:\s*\(?\s*(?P<carga>\d{2,3})(?:\s*/\s*(?P<carga2>\d{2,3}))?\s*(?P<vel>[A-Z])?\s*\)?)?"
    r"(?![A-Z0-9])"
)

_DOT = re.compile(r"\bDOT\s*(?P<resto>.*)$")  # sin \b final: "DOT4B2X3423" va todo junto
_FECHA_SUELTA = re.compile(r"(?<![A-Z0-9])(\d{4})(?![A-Z0-9])")


def _en_rango(nombre: str, valor: int, rango: tuple[int, int], errores: list[str]) -> Optional[int]:
    if rango[0] <= valor <= rango[1]:
        return valor
    errores.append(f"{nombre} fuera de rango ({rango[0]}–{rango[1]}): {valor}")
    return None


def _leer_dot(texto: str, desde: int, hoy: date, errores: list[str]) -> Optional[str]:
    """Busca la fecha DOT (semana + año) y la valida. Devuelve el texto o None."""
    m = _DOT.search(texto)
    if m:
        codigo = None
        for token in reversed(m.group("resto").split()):
            if token.isdigit() and len(token) in (3, 4):
                codigo = token
                break
            pegado = re.fullmatch(r"[A-Z0-9]*[A-Z](\d{4})", token)  # "4B2X3423"
            if pegado:
                codigo = pegado.group(1)
                break
        if codigo is None:
            errores.append("DOT sin fecha legible")
            return None
    else:
        # Sin la palabra DOT: solo se acepta un bloque de 4 cifras suelto tras la medida
        sueltas = _FECHA_SUELTA.findall(texto[desde:])
        if not sueltas:
            errores.append("DOT no encontrado")
            return None
        codigo = sueltas[-1]

    if len(codigo) == 3:
        errores.append("DOT de 3 cifras: neumático fabricado antes del año 2000")
        return codigo

    semana, anio = int(codigo[:2]), 2000 + int(codigo[2:])
    if not RANGO_SEMANA[0] <= semana <= RANGO_SEMANA[1]:
        errores.append(f"DOT con semana imposible: {codigo}")
        return None
    if date.fromisocalendar(anio, min(semana, 52), 1) > hoy:
        errores.append(f"DOT con fecha futura: {codigo}")
        return None
    return codigo


def analizar_n1(texto: str, id: str = "n1", hoy: Optional[date] = None) -> dict:
    """Convierte el texto del flanco ("205/55 R16 91V 3423") en el JSON del N1."""
    hoy = hoy or date.today()
    limpio = " ".join((texto or "").upper().split())
    errores: list[str] = []
    campos: dict = {}

    m = _MEDIDA.search(limpio)
    if m:
        g = m.groupdict()
        campos["ancho_mm"] = _en_rango("ancho", int(g["ancho"]), RANGO_ANCHO, errores)
        campos["perfil_pct"] = _en_rango("perfil", int(g["perfil"]), RANGO_PERFIL, errores)
        campos["llanta_pulgadas"] = _en_rango("llanta", int(g["llanta"]), RANGO_LLANTA, errores)

        constr = "R" if g["constr"] == "ZR" else g["constr"]
        campos["construccion"] = constr
        campos["construccion_texto"] = CONSTRUCCION_TEXTO[constr]

        if g["carga"]:
            # Carga doble (94/91): la primera es rueda simple, la segunda rueda gemela
            for sufijo, valor in (("", g["carga"]), ("_2", g["carga2"])):
                if not valor:
                    continue
                indice = int(valor)
                if indice in CARGA_KG:
                    campos[f"indice_carga{sufijo}"] = indice
                    campos[f"carga_max_kg{sufijo}"] = CARGA_KG[indice]
                else:
                    errores.append(f"índice de carga desconocido: {indice}")
        else:
            errores.append("índice de carga no encontrado")

        vel = g["vel"]
        if vel in VELOCIDAD_KMH:
            campos["codigo_velocidad"] = vel
            campos["velocidad_max_kmh"] = VELOCIDAD_KMH[vel]
        elif vel:
            errores.append(f"código de velocidad desconocido: {vel}")
        elif g["constr"] == "ZR":
            errores.append("ZR sin código de velocidad: más de 240 km/h, valor exacto desconocido")
        else:
            errores.append("código de velocidad no encontrado")
        fin_medida = m.end()
    else:
        errores.append("medida no reconocida: se espera algo como '205/55 R16 91V'")
        fin_medida = 0

    dot = _leer_dot(limpio, fin_medida, hoy, errores)

    return ResultadoN1(id=id, **campos, dot=dot, errores=errores).model_dump()
