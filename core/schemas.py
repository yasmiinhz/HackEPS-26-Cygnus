"""
Contratos de datos de Rodi Vision (HackEPS 2026).

Convenciones:
- Izquierda / derecha: siempre desde el punto de vista del conductor sentado.
- Unidades: mm (1 decimal), kg, km/h, segundos, fechas ISO YYYY-MM-DD.
- Si algo falla: el campo va a None y el motivo se añade a `errores`. Nunca se inventa.
"""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator, model_validator

# ---------------------------------------------------------------------------
# Vocabularios cerrados
# ---------------------------------------------------------------------------

Posicion = Literal["DI", "DD", "TI", "TD"]  # delantero/trasero + izquierdo/derecho
Zona = Literal["interior", "centro", "exterior"]  # interior = hacia el centro del coche
Estado = Literal["ilegal", "cambiar", "planificar", "correcto"]
Confianza = Literal["alta", "media", "baja"]
EstadoDano = Literal["Confirmado", "Pendiente de verificar"]

Lado = Literal["frontal", "lateral_izquierdo", "trasera", "lateral_derecho"]

Pieza = Literal[
    "paragolpes_delantero",
    "paragolpes_trasero",
    "capo",
    "techo",
    "porton",
    "aleta_delantera_izq",
    "aleta_delantera_dcha",
    "aleta_trasera_izq",
    "aleta_trasera_dcha",
    "puerta_delantera_izq",
    "puerta_delantera_dcha",
    "puerta_trasera_izq",
    "puerta_trasera_dcha",
    "retrovisor_izq",
    "retrovisor_dcha",
    "faro_izq",
    "faro_dcha",
    "piloto_izq",
    "piloto_dcha",
    "llanta_DI",
    "llanta_DD",
    "llanta_TI",
    "llanta_TD",
    "taloneras_izq",
    "taloneras_dcha",
    "lunas",
]

TipoDano = Literal[
    "rayada",
    "rozadura",
    "golpe",
    "abolladura",
    "grieta",
    "picotazos",
    "pieza_falta",
    "decoloracion",
    "otro",
]

# ---------------------------------------------------------------------------
# Reglas compartidas
# ---------------------------------------------------------------------------

UMBRAL_ILEGAL_MM = 1.6
UMBRAL_CAMBIAR_MM = 3.0
UMBRAL_PLANIFICAR_MM = 4.0


def estado_semaforo(mm: Optional[float]) -> Optional[Estado]:
    """Semáforo de Rodi: ilegal < 1,6 <= cambiar < 3 <= planificar < 4 <= correcto."""
    if mm is None:
        return None
    if mm < UMBRAL_ILEGAL_MM:
        return "ilegal"
    if mm < UMBRAL_CAMBIAR_MM:
        return "cambiar"
    if mm < UMBRAL_PLANIFICAR_MM:
        return "planificar"
    return "correcto"


def estado_desde_confianza(confianza: Confianza) -> EstadoDano:
    """N5: alta -> Confirmado; media o baja -> Pendiente de verificar.
    Además, FichaN5 confirma los daños del mismo grupo (mismo golpe) que uno confirmado.
    Regla provisional: revisar cuando probemos con los vídeos."""
    return "Confirmado" if confianza == "alta" else "Pendiente de verificar"


def _redondear_mm(v: Optional[float]) -> Optional[float]:
    return None if v is None else round(float(v), 1)


# ---------------------------------------------------------------------------
# N1 y N2 · datos del flanco
# ---------------------------------------------------------------------------


class Dot(BaseModel):
    codigo: Optional[str] = None  # los 4 últimos dígitos, p. ej. "3423"
    semana: Optional[int] = Field(default=None, ge=1, le=53)
    anio: Optional[int] = None
    antiguedad_anios: Optional[int] = Field(default=None, ge=0)


class ResultadoN1(BaseModel):
    nivel: Literal[1] = 1
    id: str
    ancho_mm: Optional[int] = None
    perfil_pct: Optional[int] = None
    construccion: Optional[str] = None  # "R", "D", "B"
    construccion_texto: Optional[str] = None  # "radial"
    llanta_pulgadas: Optional[int] = None
    indice_carga: Optional[int] = None
    carga_max_kg: Optional[int] = None
    codigo_velocidad: Optional[str] = None
    velocidad_max_kmh: Optional[int] = None
    dot: Dot = Field(default_factory=Dot)
    marcas: list[str] = Field(default_factory=list)  # "M+S", "3PMSF", "XL"...
    errores: list[str] = Field(default_factory=list)


class ResultadoN2(ResultadoN1):
    nivel: Literal[2] = 2  # type: ignore[assignment]
    texto_leido: Optional[str] = None
    confianza: Optional[Confianza] = None


# ---------------------------------------------------------------------------
# N3 · profundidad del dibujo
# ---------------------------------------------------------------------------


class Profundidades(BaseModel):
    interior: Optional[float] = Field(default=None, ge=0, le=15)
    centro: Optional[float] = Field(default=None, ge=0, le=15)
    exterior: Optional[float] = Field(default=None, ge=0, le=15)

    @field_validator("interior", "centro", "exterior")
    @classmethod
    def _round(cls, v):
        return _redondear_mm(v)


class ResultadoN3(BaseModel):
    nivel: Literal[3] = 3
    id: str  # p. ej. "neum_DI"
    profundidad_mm: Profundidades = Field(default_factory=Profundidades)
    minima_mm: Optional[float] = None  # se calcula sola si no se da
    estado: Optional[Estado] = None  # se calcula sola si no se da
    confianza: Optional[Confianza] = None
    metodo: Optional[str] = None  # "moneda_1eur", "vlm", ...
    errores: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _completar(self) -> "ResultadoN3":
        p = self.profundidad_mm
        medidas = [m for m in (p.interior, p.centro, p.exterior) if m is not None]
        if self.minima_mm is None and medidas:
            self.minima_mm = min(medidas)
        self.minima_mm = _redondear_mm(self.minima_mm)
        if self.estado is None:
            self.estado = estado_semaforo(self.minima_mm)
        return self


# ---------------------------------------------------------------------------
# N4 · informe para el cliente
# ---------------------------------------------------------------------------


class NeumaticoInforme(BaseModel):
    posicion: Posicion
    medida: Optional[str] = None  # "205/55 R16 91V"
    antiguedad_anios: Optional[int] = None
    minima_mm: Optional[float] = None
    estado: Optional[Estado] = None
    avisos: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _completar(self) -> "NeumaticoInforme":
        self.minima_mm = _redondear_mm(self.minima_mm)
        if self.estado is None:
            self.estado = estado_semaforo(self.minima_mm)
        return self


class InformeN4(BaseModel):
    nivel: Literal[4] = 4
    matricula: Optional[str] = None
    neumaticos: list[NeumaticoInforme] = Field(default_factory=list)
    recomendacion: Optional[str] = None
    informe_url: Optional[str] = None
    errores: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# N5 · vuelta de 360° y ficha de entrada
# ---------------------------------------------------------------------------


class Vehiculo(BaseModel):
    matricula: Optional[str] = None
    modelo: Optional[str] = None
    color: Optional[str] = None


class Dano(BaseModel):
    n: int = Field(ge=1)
    pieza: Pieza
    posicion: Optional[str] = None  # texto libre dentro de la pieza: "esquina_derecha"
    tipo: TipoDano
    descripcion: str
    confianza: Confianza
    estado: Optional[EstadoDano] = None  # se calcula sola desde la confianza
    t_inicio: Optional[float] = Field(default=None, ge=0)  # segundos del vídeo
    t_fin: Optional[float] = Field(default=None, ge=0)
    bbox: Optional[tuple[float, float, float, float]] = None  # x1, y1, x2, y2 normalizados 0-1
    grupo: Optional[int] = None  # mismo número = mismo golpe

    @field_validator("bbox")
    @classmethod
    def _bbox_valida(cls, v):
        if v is None:
            return v
        x1, y1, x2, y2 = v
        if not all(0.0 <= c <= 1.0 for c in v) or x1 >= x2 or y1 >= y2:
            raise ValueError("bbox debe ser (x1, y1, x2, y2) normalizada a 0-1 con x1<x2 e y1<y2")
        return v

    @model_validator(mode="after")
    def _completar(self) -> "Dano":
        if self.estado is None:
            self.estado = estado_desde_confianza(self.confianza)
        if self.t_inicio is not None and self.t_fin is not None and self.t_fin < self.t_inicio:
            raise ValueError("t_fin no puede ser menor que t_inicio")
        return self


class FichaN5(BaseModel):
    nivel: Literal[5] = 5
    id: str  # nombre del vídeo sin extensión, p. ej. "elisenda"
    vehiculo: Vehiculo = Field(default_factory=Vehiculo)
    recorrido: list[Lado] = Field(default_factory=list)
    danos: list[Dano] = Field(default_factory=list)
    sin_danos: list[str] = Field(default_factory=list)  # "frontal", "capo", "techo", "lunas"...
    notas: list[str] = Field(default_factory=list)
    ficha_url: Optional[str] = None
    errores: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _confirmar_por_grupo(self) -> "FichaN5":
        """Si un daño de un grupo está confirmado, todo el grupo pasa a Confirmado
        (en el ejemplo de elisenda, la aleta con confianza media sale confirmada
        porque es parte del mismo golpe)."""
        grupos_confirmados = {
            d.grupo for d in self.danos if d.grupo is not None and d.estado == "Confirmado"
        }
        for d in self.danos:
            if d.grupo in grupos_confirmados:
                d.estado = "Confirmado"
        return self


__all__ = [
    "Posicion", "Zona", "Estado", "Confianza", "EstadoDano", "Lado", "Pieza", "TipoDano",
    "estado_semaforo", "estado_desde_confianza",
    "Dot", "ResultadoN1", "ResultadoN2",
    "Profundidades", "ResultadoN3",
    "NeumaticoInforme", "InformeN4",
    "Vehiculo", "Dano", "FichaN5",
]
