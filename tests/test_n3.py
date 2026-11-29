"""Tests del N3 (profundidad del dibujo).

Las fotos se generan al vuelo con eval/n3_sintetico.py (SINTÉTICAS): sirven para
comprobar contrato, robustez y que el pipeline mide, no para medir el error real.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import cv2
import pytest

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(RAIZ / "eval"))

from core.schemas import ResultadoN3, estado_semaforo  # noqa: E402
from n3_sintetico import generar  # noqa: E402
from vision import n3_dibujo  # noqa: E402
from vision.n3_dibujo import Medida, analizar_n3  # noqa: E402

CLAVES = {"nivel", "id", "profundidad_mm", "minima_mm", "estado", "confianza", "metodo", "errores"}


@pytest.fixture(autouse=True)
def _sin_calibracion(monkeypatch):
    """Los tests no dependen de la calibración guardada."""
    monkeypatch.setattr(n3_dibujo, "_CALIB_CACHE", (1.0, 0.0))


def _foto(tmp_path, nombre, **kw) -> Path:
    ruta = tmp_path / f"{nombre}.jpg"
    kw.setdefault("profundidades", (5.0,))
    cv2.imwrite(str(ruta), generar(**kw))
    return ruta


def _comprobar_contrato(r: dict) -> None:
    assert isinstance(r, dict)
    assert set(r) == CLAVES
    assert r["nivel"] == 3
    assert isinstance(r["id"], str)
    assert set(r["profundidad_mm"]) == {"interior", "centro", "exterior"}
    for v in r["profundidad_mm"].values():
        assert v is None or (isinstance(v, float) and round(v, 1) == v)
    assert r["minima_mm"] is None or isinstance(r["minima_mm"], float)
    assert r["estado"] in (None, "ilegal", "cambiar", "planificar", "correcto")
    assert r["confianza"] in ("alta", "media", "baja")
    assert r["metodo"] in ("moneda_1eur", "moneda_50cent", "borde_dorado", "luz_rasante")
    assert isinstance(r["errores"], list) and all(isinstance(e, str) for e in r["errores"])
    json.dumps(r)  # serializable
    ResultadoN3.model_validate(r)  # respeta core/schemas.py


# ---------------------------------------------------------------------------
# Contrato y medida
# ---------------------------------------------------------------------------


def test_tres_fotos_contrato_y_medida(tmp_path):
    fotos = [_foto(tmp_path, f"z{i}", profundidades=(p,), semilla=i) for i, p in enumerate((3.2, 6.0, 7.4))]
    r = analizar_n3(fotos, id_elemento="neum_DI")
    _comprobar_contrato(r)
    assert r["id"] == "neum_DI"
    assert r["metodo"] == "moneda_1eur"
    assert r["errores"] == []
    for z, real in zip(("interior", "centro", "exterior"), (3.2, 6.0, 7.4)):
        assert r["profundidad_mm"][z] == pytest.approx(real, abs=0.3)
    assert r["minima_mm"] == r["profundidad_mm"]["interior"]
    assert r["estado"] == "planificar"


def test_una_foto_tres_monedas_izquierda_a_derecha(tmp_path):
    foto = _foto(tmp_path, "tres", profundidades=(2.5, 5.0, 7.5), radio_px=120, semilla=7)
    r = analizar_n3([foto])
    _comprobar_contrato(r)
    p = r["profundidad_mm"]
    assert p["interior"] == pytest.approx(2.5, abs=0.3)
    assert p["centro"] == pytest.approx(5.0, abs=0.3)
    assert p["exterior"] == pytest.approx(7.5, abs=0.3)
    assert r["estado"] == "cambiar"


def test_una_foto_una_moneda_va_a_centro(tmp_path):
    r = analizar_n3(_foto(tmp_path, "una", semilla=2))  # también admite una ruta suelta
    _comprobar_contrato(r)
    assert r["profundidad_mm"]["interior"] is None and r["profundidad_mm"]["exterior"] is None
    assert r["profundidad_mm"]["centro"] == pytest.approx(5.0, abs=0.3)
    assert r["confianza"] == "baja"  # 2 zonas sin medir
    assert any("Sin medir" in e for e in r["errores"])


def test_zonas_explicitas(tmp_path):
    r = analizar_n3([_foto(tmp_path, "ext", semilla=4)], zonas=["exterior"])
    assert r["profundidad_mm"]["exterior"] is not None
    assert r["profundidad_mm"]["centro"] is None


def test_dos_fotos_interior_y_exterior(tmp_path):
    a = _foto(tmp_path, "a", profundidades=(4.0,), semilla=1)
    b = _foto(tmp_path, "b", profundidades=(6.0,), semilla=2)
    r = analizar_n3([a, b])
    _comprobar_contrato(r)
    assert r["profundidad_mm"]["centro"] is None
    assert r["profundidad_mm"]["interior"] == pytest.approx(4.0, abs=0.3)
    assert r["profundidad_mm"]["exterior"] == pytest.approx(6.0, abs=0.3)
    assert r["confianza"] in ("media", "baja")


@pytest.mark.parametrize("prof", [2.0, 5.0, 8.0])
def test_moneda_50_centimos(tmp_path, prof):
    foto = _foto(tmp_path, f"m50_{prof}", profundidades=(prof,), moneda="50cent", semilla=5)
    r = analizar_n3([foto], zonas=["centro"], moneda="50cent")
    _comprobar_contrato(r)
    assert r["metodo"] == "moneda_50cent"
    assert r["profundidad_mm"]["centro"] == pytest.approx(prof, abs=0.3)


def test_moneda_equivocada_da_otra_medida(tmp_path):
    """Con 50 céntimos medidos como 1 € la profundidad sale ~4 % menor: hay que indicar la moneda."""
    foto = _foto(tmp_path, "m50", profundidades=(8.0,), moneda="50cent", semilla=5)
    bien = analizar_n3([foto], zonas=["centro"], moneda="50cent")["profundidad_mm"]["centro"]
    mal = analizar_n3([foto], zonas=["centro"])["profundidad_mm"]["centro"]
    assert mal == pytest.approx(bien * 23.25 / 24.25, abs=0.15)


def test_moneda_no_admitida():
    r = analizar_n3(["x.jpg"], moneda="2eur")
    _comprobar_contrato(r)
    assert r["profundidad_mm"] == {"interior": None, "centro": None, "exterior": None}
    assert "Moneda no admitida" in r["errores"][0]


def test_determinista(tmp_path):
    foto = _foto(tmp_path, "det", semilla=9)
    assert analizar_n3([foto]) == analizar_n3([foto])


# ---------------------------------------------------------------------------
# Semáforo y mínima (con medidas simuladas)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("mm,estado", [
    (1.59, "ilegal"), (1.6, "cambiar"), (2.99, "cambiar"), (3.0, "planificar"),
    (3.99, "planificar"), (4.0, "correcto"), (0.0, "ilegal"),
])
def test_semaforo_fronteras(mm, estado):
    assert estado_semaforo(mm) == estado


@pytest.mark.parametrize("mm,estado", [
    (1.5, "ilegal"), (1.6, "cambiar"), (2.9, "cambiar"), (3.0, "planificar"),
    (3.9, "planificar"), (4.0, "correcto"),
])
def test_semaforo_en_la_salida(monkeypatch, mm, estado):
    """La mínima (zona más gastada) decide el estado, ya redondeada a 1 decimal."""
    valores = iter([mm, 8.0, 7.0])
    monkeypatch.setattr(n3_dibujo, "medir_foto", lambda *a, **k: ([Medida(mm=next(valores))], None))
    r = analizar_n3(["i.jpg", "c.jpg", "e.jpg"])
    _comprobar_contrato(r)
    assert r["minima_mm"] == mm
    assert r["estado"] == estado
    assert r["confianza"] == "alta"


def test_minima_es_la_zona_mas_gastada(monkeypatch):
    valores = iter([5.2, 2.8, 4.4])
    monkeypatch.setattr(n3_dibujo, "medir_foto", lambda *a, **k: ([Medida(mm=next(valores))], None))
    r = analizar_n3(["i.jpg", "c.jpg", "e.jpg"])
    assert r["minima_mm"] == 2.8
    assert r["estado"] == "cambiar"


def test_zona_nula_no_cuenta_en_la_minima(monkeypatch):
    salidas = iter([([Medida(mm=5.2)], None), ([], "Foto 2 (centro): no se detecta la moneda."),
                    ([Medida(mm=4.4)], None)])
    monkeypatch.setattr(n3_dibujo, "medir_foto", lambda *a, **k: next(salidas))
    r = analizar_n3(["i.jpg", "c.jpg", "e.jpg"])
    _comprobar_contrato(r)
    assert r["profundidad_mm"] == {"interior": 5.2, "centro": None, "exterior": 4.4}
    assert r["minima_mm"] == 4.4
    assert r["estado"] == "correcto"
    assert r["confianza"] == "media"
    assert r["errores"] == ["Foto 2 (centro): no se detecta la moneda."]


def test_todas_nulas(monkeypatch):
    monkeypatch.setattr(n3_dibujo, "medir_foto", lambda *a, **k: ([], "Foto: no se detecta la moneda."))
    r = analizar_n3(["i.jpg", "c.jpg", "e.jpg"])
    _comprobar_contrato(r)
    assert r["minima_mm"] is None and r["estado"] is None
    assert r["confianza"] == "baja"
    assert len(r["errores"]) == 3


# ---------------------------------------------------------------------------
# Control de calidad: pedir repetir en vez de dar un número malo
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("nombre,kw,palabra", [
    ("borrosa", dict(sigma_desenfoque=10), "borrosa"),
    ("sin_moneda", dict(sin_moneda=True), "moneda"),
    ("oscura", dict(brillo=0.25), "oscura"),
    ("entera", dict(profundidades=(-3.0,)), "entera"),
    ("pequena", dict(radio_px=25), "pequeña"),
    ("inclinada", dict(aplastado=0.7), "moneda"),
])
def test_rechaza_fotos_malas(tmp_path, nombre, kw, palabra):
    r = analizar_n3([_foto(tmp_path, nombre, semilla=3, **kw)], zonas=["centro"])
    _comprobar_contrato(r)
    assert r["profundidad_mm"]["centro"] is None
    assert r["minima_mm"] is None
    assert r["confianza"] == "baja"
    assert any(palabra in e for e in r["errores"]), r["errores"]


def test_varias_monedas_en_foto_de_una_zona(tmp_path):
    buena = _foto(tmp_path, "b", semilla=1)
    dos = _foto(tmp_path, "dos", profundidades=(4.0, 6.0), radio_px=150, semilla=4)
    r = analizar_n3([buena, dos, buena])
    _comprobar_contrato(r)
    assert r["profundidad_mm"]["centro"] is None
    assert any("varias monedas" in e for e in r["errores"])


@pytest.mark.parametrize("entrada", [
    [], None, ["/no/existe.jpg"], 12345, [None], [b"\x00"], ["a.jpg"] * 5,
])
def test_nunca_lanza_excepciones(entrada):
    r = analizar_n3(entrada)
    _comprobar_contrato(r)
    assert r["errores"]


def test_archivo_que_no_es_imagen(tmp_path):
    basura = tmp_path / "basura.jpg"
    basura.write_text("no soy una imagen")
    r = analizar_n3([basura])
    _comprobar_contrato(r)
    assert r["profundidad_mm"] == {"interior": None, "centro": None, "exterior": None}
    assert "no se puede abrir" in r["errores"][0]


def test_error_interno_se_convierte_en_errores(monkeypatch):
    def revienta(*a, **k):
        raise RuntimeError("fallo")
    monkeypatch.setattr(n3_dibujo, "medir_foto", revienta)
    r = analizar_n3(["x.jpg"], id_elemento="neum_TD")
    _comprobar_contrato(r)
    assert r["id"] == "neum_TD"
    assert "error interno" in r["errores"][0].lower()


def test_una_foto_que_revienta_no_tumba_las_demas(monkeypatch):
    llamadas = iter([([Medida(mm=5.2)], None), RuntimeError("fallo"), ([Medida(mm=4.4)], None)])

    def medir(*a, **k):
        r = next(llamadas)
        if isinstance(r, Exception):
            raise r
        return r
    monkeypatch.setattr(n3_dibujo, "medir_foto", medir)
    r = analizar_n3(["i.jpg", "c.jpg", "e.jpg"])
    _comprobar_contrato(r)
    assert r["profundidad_mm"] == {"interior": 5.2, "centro": None, "exterior": 4.4}
    assert "Foto 2 (centro)" in r["errores"][0]
