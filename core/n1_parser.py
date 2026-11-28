"""N1: parser mínimo del flanco (P1).

Solo lee el formato básico: "205/55 R16 91V 3423".
Sin IA ni red: una regex y las tablas normalizadas. Lo que no se ve o no se
reconoce queda a None y el motivo se añade a `errores` (nunca se inventa).
"""

import re

from core.schemas import ResultadoN1
from core.tablas import CARGA_KG, CONSTRUCCION_TEXTO, VELOCIDAD_KMH

# medida · índice de carga + velocidad · código DOT (4 dígitos al final)
_FLANCO = re.compile(
    # ancho / perfil · construcción · llanta · índice + velocidad · fecha DOT
    r"(?P<ancho>\d{3})\s*/\s*(?P<perfil>\d{2})\s*"
    r"(?P<constr>R)\s*(?P<llanta>\d{2})\s+"
    r"(?P<carga>\d{2,3})\s*(?P<vel>[A-Z])\s+"
    r"(?P<dot>\d{4})\s*$"
)


def analizar_n1(texto: str, id: str = "n1") -> dict:
    """Convierte "205/55 R16 91V 3423" en el JSON del N1.
    """
    clean_text = " ".join((texto or "").upper().split())
    m = _FLANCO.search(clean_text)

    if not m:
        return ResultadoN1(
            id=id,
            errores=["formato no reconocido: se espera '205/55 R16 91V 3423'"],
        ).model_dump()

    g = m.groupdict()
    errores: list[str] = []
    campos: dict = {
        "ancho_mm": int(g["ancho"]),
        "perfil_pct": int(g["perfil"]),
        "construccion": g["constr"],
        "construccion_texto": CONSTRUCCION_TEXTO[g["constr"]],
        "llanta_pulgadas": int(g["llanta"]),
    }

    indice = int(g["carga"])
    if indice in CARGA_KG:
        campos["indice_carga"] = indice
        campos["carga_max_kg"] = CARGA_KG[indice]
    else:
        errores.append(f"índice de carga desconocido: {indice}")

    vel = g["vel"]
    if vel in VELOCIDAD_KMH:
        campos["codigo_velocidad"] = vel
        campos["velocidad_max_kmh"] = VELOCIDAD_KMH[vel]
    else:
        errores.append(f"código de velocidad desconocido: {vel}")

    dot = g["dot"]  # se queda como texto para no perder el cero de "0423"

    return ResultadoN1(id=id, **campos, dot=dot, errores=errores).model_dump()
