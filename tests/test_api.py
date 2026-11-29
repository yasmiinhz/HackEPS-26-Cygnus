"""Tests de la API (api/main.py) con el TestClient de FastAPI.

Las fotos de la banda son SINTÉTICAS (eval/n3_sintetico.py). No llaman a Gemini.
"""

from __future__ import annotations

import sys
from pathlib import Path

import cv2
import pytest
from fastapi.testclient import TestClient

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(RAIZ / "eval"))

import api.main as api  # noqa: E402
from n3_sintetico import generar  # noqa: E402
from vision import n3_dibujo  # noqa: E402


@pytest.fixture
def cliente(tmp_path, monkeypatch):
    monkeypatch.setattr(api, "SUBIDAS", tmp_path / "subidas")  # las subidas no van a datos_app/
    monkeypatch.setattr(n3_dibujo, "_CALIB_CACHE", (1.0, 0.0))
    monkeypatch.delenv("API_TOKEN", raising=False)
    return TestClient(api.app)


def _foto(tmp_path, **kw) -> tuple:
    ruta = tmp_path / "banda.jpg"
    cv2.imwrite(str(ruta), generar(**kw))
    return ("banda.jpg", ruta.read_bytes(), "image/jpeg")


def _nueva(c) -> str:
    return c.post("/inspeccion", json={"matricula": "1234 abc"}).json()["id_inspeccion"]


# ---------------------------------------------------------------------------
# Banda (N3)
# ---------------------------------------------------------------------------


def test_banda_lleva_el_id_del_neumatico(cliente, tmp_path):
    r = cliente.post(f"/inspeccion/{_nueva(cliente)}/banda/DI",
                     files={"fotos": _foto(tmp_path, profundidades=(5.0,), semilla=1)}).json()
    assert r["id"] == "neum_DI"
    assert r["profundidad_mm"]["centro"] == pytest.approx(5.0, abs=0.3)


def test_banda_con_moneda_de_50_centimos(cliente, tmp_path):
    foto = _foto(tmp_path, profundidades=(6.0,), moneda="50cent", semilla=2)
    ident = _nueva(cliente)
    sin_elegir = cliente.post(f"/inspeccion/{ident}/banda/DI", files={"fotos": foto}).json()
    assert sin_elegir["profundidad_mm"]["centro"] is None  # se mide como 1 € y el color no cuadra
    assert any("no parece de 1 €" in e for e in sin_elegir["errores"])
    elegida = cliente.post(f"/inspeccion/{ident}/banda/DI", files={"fotos": foto}, data={"moneda": "50cent"}).json()
    assert elegida["metodo"] == "moneda_50cent"
    assert elegida["profundidad_mm"]["centro"] == pytest.approx(6.0, abs=0.3)


# ---------------------------------------------------------------------------
# Acceso con token
# ---------------------------------------------------------------------------


def test_sin_token_configurado_el_acceso_es_libre(cliente):
    assert cliente.get("/salud").status_code == 200
    assert cliente.get("/").status_code == 200


def test_con_token_todo_lo_pide(cliente, monkeypatch):
    monkeypatch.setenv("API_TOKEN", "secreto")
    for ruta in ("/", "/app.js", "/salud", "/informes/x/informe.pdf", "/fichas/x/ficha.html"):
        assert cliente.get(ruta).status_code == 401, ruta
    assert cliente.post("/inspeccion", json={"matricula": "X"}).status_code == 401
    assert cliente.get("/salud?token=malo").status_code == 401
    assert cliente.get("/salud", headers={"Authorization": "Bearer malo"}).status_code == 401


def test_token_por_cabecera(cliente, monkeypatch):
    monkeypatch.setenv("API_TOKEN", "secreto")
    assert cliente.get("/salud", headers={"Authorization": "Bearer secreto"}).status_code == 200


def test_el_enlace_con_token_deja_una_cookie(cliente, monkeypatch):
    monkeypatch.setenv("API_TOKEN", "secreto")
    r = cliente.get("/?token=secreto")
    assert r.status_code == 200 and "Rodi Vision" in r.text
    assert "httponly" in r.headers["set-cookie"].lower()
    # sin volver a pasar el token: la cookie basta para la app y la API
    assert cliente.get("/app.js").status_code == 200
    assert cliente.post("/inspeccion", json={"matricula": "X"}).status_code == 200
