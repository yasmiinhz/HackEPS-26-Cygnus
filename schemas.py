from __future__ import annotations

import json
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, Field


# ---------- comunes ----------

class Position(str, Enum):
    FL = "FL"
    FR = "FR"
    RL = "RL"
    RR = "RR"


class Status(str, Enum):
    ILLEGAL = "illegal"
    CHANGE = "change"
    PLAN = "plan"
    OK = "ok"


def status_from_depth(mm: float) -> Status:
    if mm < 1.6:
        return Status.ILLEGAL
    if mm < 3.0:
        return Status.CHANGE
    if mm < 4.0:
        return Status.PLAN
    return Status.OK


class Vehicle(BaseModel):
    plate: str | None = None
    brand: str | None = None
    model: str | None = None
    km: int | None = None


# ---------- N1 / N2: flanco ----------

class TireSpec(BaseModel):
    kind: Literal["tire"] = "tire"
    width_mm: int | None = None
    aspect_ratio: int | None = None
    construction: str | None = Field(None, description="R, D o B")
    rim_in: float | None = None
    load_index: int | None = None
    load_kg: int | None = None
    speed_index: str | None = None
    speed_kmh: int | None = None
    dot_week: int | None = Field(None, ge=1, le=53)
    dot_year: int | None = None
    age_years: float | None = None
    brand: str | None = None
    model: str | None = None
    raw_text: str | None = None
    confidence: dict[str, float] = Field(default_factory=dict, description="campo -> 0..1")
    manual: bool = False


# ---------- N3: dibujo ----------

class WearPattern(str, Enum):
    UNIFORM = "uniform"
    INNER = "inner"
    OUTER = "outer"
    CENTER = "center"
    EDGES = "edges"


class TreadDepth(BaseModel):
    kind: Literal["tread"] = "tread"
    inner_mm: float | None = None
    center_mm: float | None = None
    outer_mm: float | None = None
    min_mm: float | None = None
    status: Status | None = None
    wear: WearPattern | None = None
    method: str | None = Field(None, description="coin, lidar, raking_light, manual...")
    confidence: float | None = None
    manual: bool = False


# ---------- N4: informe ----------

class TireReport(BaseModel):
    position: Position
    spec: TireSpec | None = None
    tread: TreadDepth | None = None
    status: Status | None = None
    notes: list[str] = Field(default_factory=list)


class Recommendation(BaseModel):
    action: str = Field(..., description="replace, plan, check_alignment, check_pressure, too_old...")
    positions: list[Position] = Field(default_factory=list)
    text: str


class ClientReport(BaseModel):
    vehicle: Vehicle
    created_at: datetime
    tires: list[TireReport] = Field(..., min_length=4, max_length=4)
    recommendations: list[Recommendation] = Field(default_factory=list)
    summary: str = ""
    inspection_seconds: float | None = None


# ---------- N5: daños 360 ----------

class Part(str, Enum):
    FRONT_BUMPER = "front_bumper"
    REAR_BUMPER = "rear_bumper"
    HOOD = "hood"
    TRUNK = "trunk"
    ROOF = "roof"
    WINDSHIELD = "windshield"
    REAR_WINDOW = "rear_window"
    FRONT_LEFT_DOOR = "front_left_door"
    FRONT_RIGHT_DOOR = "front_right_door"
    REAR_LEFT_DOOR = "rear_left_door"
    REAR_RIGHT_DOOR = "rear_right_door"
    FRONT_LEFT_FENDER = "front_left_fender"
    FRONT_RIGHT_FENDER = "front_right_fender"
    REAR_LEFT_FENDER = "rear_left_fender"
    REAR_RIGHT_FENDER = "rear_right_fender"
    LEFT_MIRROR = "left_mirror"
    RIGHT_MIRROR = "right_mirror"
    FRONT_LEFT_WHEEL = "front_left_wheel"
    FRONT_RIGHT_WHEEL = "front_right_wheel"
    REAR_LEFT_WHEEL = "rear_left_wheel"
    REAR_RIGHT_WHEEL = "rear_right_wheel"
    HEADLIGHT_LEFT = "headlight_left"
    HEADLIGHT_RIGHT = "headlight_right"
    TAILLIGHT_LEFT = "taillight_left"
    TAILLIGHT_RIGHT = "taillight_right"
    OTHER = "other"


class DamageType(str, Enum):
    SCRATCH = "scratch"
    DENT = "dent"
    CRACK = "crack"
    BROKEN = "broken"
    RIM_SCUFF = "rim_scuff"
    PAINT = "paint"
    OTHER = "other"


class Severity(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class Damage(BaseModel):
    id: str
    part: Part
    type: DamageType
    severity: Severity = Severity.LOW
    description: str = ""
    frame_s: float | None = Field(None, description="segundo del vídeo")
    bbox: list[float] | None = Field(None, description="[x, y, w, h] normalizado 0..1")
    photo: str | None = None
    confidence: float | None = None


class InspectionKind(str, Enum):
    ENTRY = "entry"
    EXIT = "exit"


class DamageSheet(BaseModel):
    kind: Literal["damage_sheet"] = "damage_sheet"
    vehicle: Vehicle
    inspection: InspectionKind = InspectionKind.ENTRY
    created_at: datetime
    source_video: str | None = None
    damages: list[Damage] = Field(default_factory=list)


class SheetDiff(BaseModel):
    new: list[Damage] = Field(default_factory=list)
    existing: list[Damage] = Field(default_factory=list)
    missing: list[Damage] = Field(default_factory=list)


# ---------- script de corrección ----------

class Level(int, Enum):
    N1 = 1
    N2 = 2
    N3 = 3
    N5 = 5


class ElementResult(BaseModel):
    input: str = Field(..., description="ruta de la imagen o texto de entrada")
    level: Level
    ok: bool
    result: Annotated[TireSpec | TreadDepth | DamageSheet, Field(discriminator="kind")] | None = None
    error: str | None = None


MODELS = [TireSpec, TreadDepth, ClientReport, DamageSheet, SheetDiff, ElementResult]

if __name__ == "__main__":
    out = Path(__file__).parent / "schemas"
    out.mkdir(exist_ok=True)
    for m in MODELS:
        (out / f"{m.__name__}.json").write_text(
            json.dumps(m.model_json_schema(), indent=2, ensure_ascii=False)
        )
    print(f"{len(MODELS)} schemas -> {out}")
