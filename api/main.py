"""Backend de Rodi Vision (FastAPI).

Arrancar (desde la raíz del repo, con el .venv activado):
    uvicorn api.main:app --host 0.0.0.0 --port 8000 --reload
y abrir http://localhost:8000  (la app web se sirve desde aquí mismo).

Cada endpoint llama a la función de su nivel. Si esa función todavía no existe o falla,
devuelve el resultado vacío con el motivo en `errores`: la app sigue funcionando y el
recepcionista puede corregir a mano. En cuanto alguien sube su nivel, se activa solo.

Funciones que busca:
    vision.n2_flanco.analizar_n2(ruta_img) -> ResultadoN2
    vision.n3_dibujo.analizar_n3(rutas_img, moneda=...) -> ResultadoN3
    core.n4_informe.generar_n4({"DI": {"flanco", "banda", ...}}, matricula) -> InformeN4 (+ guardar_informe)
    vision.n5_360.analizar_n5(ruta_video, tramos) -> FichaN5      (+ vision.n5_ficha.generar_ficha)

Las inspecciones se guardan en memoria (se pierden al reiniciar el servidor) y los archivos
subidos en datos_app/ (en .gitignore: son datos de Rodi y de clientes).
"""

from __future__ import annotations

import hmac
import importlib
import json
import os
import re
import shutil
import time
import traceback
import uuid
from datetime import date
from pathlib import Path
from typing import Callable, Optional

from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from core.schemas import (
    FichaN5,
    InformeN4,
    NeumaticoInforme,
    Profundidades,
    ResultadoN2,
    ResultadoN3,
)

RAIZ = Path(__file__).resolve().parent.parent
DATOS = RAIZ / "datos_app"
SUBIDAS = DATOS / "subidas"
FICHAS = DATOS / "fichas"
INFORMES = DATOS / "informes"
for carpeta in (SUBIDAS, FICHAS, INFORMES):
    carpeta.mkdir(parents=True, exist_ok=True)

POSICIONES_VALIDAS = ("DI", "DD", "TI", "TD")

load_dotenv()  # API_TOKEN (y la clave de Gemini) desde el .env

app = FastAPI(title="Rodi Vision")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

# Acceso con token (opcional). Con API_TOKEN en el .env, todo (app, API, fichas e informes) lo pide:
# se abre la app una vez con https://.../?token=XXX y una cookie lo recuerda; desde scripts, cabecera
# "Authorization: Bearer XXX". Sin API_TOKEN, acceso libre (como en local).
COOKIE_TOKEN = "rodi_token"


@app.middleware("http")
async def _exigir_token(request: Request, call_next):
    token = os.getenv("API_TOKEN", "")
    if not token:
        return await call_next(request)
    en_url = request.query_params.get("token", "")
    dado = (en_url or request.cookies.get(COOKIE_TOKEN, "")
            or request.headers.get("authorization", "").removeprefix("Bearer ").strip())
    if not hmac.compare_digest(dado.encode(), token.encode()):
        return PlainTextResponse("Acceso restringido: abre la app con el enlace que lleva ?token=...",
                                 status_code=401)
    respuesta = await call_next(request)
    if en_url:
        https = "https" in (request.url.scheme, request.headers.get("x-forwarded-proto", ""))
        respuesta.set_cookie(COOKIE_TOKEN, token, max_age=30 * 24 * 3600, httponly=True,
                             samesite="strict", secure=https)
    return respuesta


@app.middleware("http")
async def _sin_cache_web(request, call_next):
    """Que el móvil no se quede con una versión vieja de la app (HTML/JS/CSS): revalida siempre."""
    respuesta = await call_next(request)
    if request.url.path == "/" or request.url.path.endswith((".html", ".js", ".css")):
        respuesta.headers["Cache-Control"] = "no-cache"
    return respuesta


# ---------------------------------------------------------------------------
# Estado en memoria
# ---------------------------------------------------------------------------


class Neumatico(BaseModel):
    n2: Optional[ResultadoN2] = None
    n3: Optional[ResultadoN3] = None
    manual: dict = {}


class Inspeccion(BaseModel):
    id: str
    matricula: str
    neumaticos: dict[str, Neumatico]
    ficha: Optional[FichaN5] = None
    informe: Optional[dict] = None


INSPECCIONES: dict[str, Inspeccion] = {}


def _inspeccion(id_inspeccion: str) -> Inspeccion:
    insp = INSPECCIONES.get(id_inspeccion)
    if insp is None:
        raise HTTPException(404, f"Inspección {id_inspeccion} no encontrada (¿se reinició el servidor?)")
    return insp


def _posicion(pos: str) -> str:
    pos = pos.upper()
    if pos not in POSICIONES_VALIDAS:
        raise HTTPException(422, f"Posición no válida: {pos}. Usa DI, DD, TI o TD.")
    return pos


# ---------------------------------------------------------------------------
# Carga de las funciones de cada nivel (sin romper si aún no existen)
# ---------------------------------------------------------------------------


def _funcion(modulo: str, nombre: str) -> Optional[Callable]:
    try:
        return getattr(importlib.import_module(modulo), nombre, None)
    except Exception:
        traceback.print_exc()
        return None


def _como(modelo, resultado):
    """Las funciones de los niveles pueden devolver un dict o el modelo: lo normalizamos al modelo."""
    if isinstance(resultado, modelo):
        return resultado
    return modelo.model_validate(resultado)


def _guardar(subida: UploadFile, carpeta: Path, nombre: str) -> Path:
    carpeta.mkdir(parents=True, exist_ok=True)
    extension = Path(subida.filename or "").suffix.lower() or ".bin"
    destino = carpeta / f"{nombre}{extension}"
    with destino.open("wb") as f:
        shutil.copyfileobj(subida.file, f)
    return destino


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


class NuevaInspeccion(BaseModel):
    matricula: str


@app.get("/salud")
def salud():
    niveles = {
        "N2": _funcion("vision.n2_flanco", "analizar_n2") is not None,
        "N3": _funcion("vision.n3_dibujo", "analizar_n3") is not None,
        "N4": _funcion("core.n4_informe", "generar_n4") is not None,
        "N5": _funcion("vision.n5_360", "analizar_n5") is not None,
    }
    return {"ok": True, "niveles_disponibles": niveles, "inspecciones": len(INSPECCIONES)}


@app.post("/inspeccion")
def crear_inspeccion(datos: NuevaInspeccion):
    id_inspeccion = uuid.uuid4().hex[:10]
    INSPECCIONES[id_inspeccion] = Inspeccion(
        id=id_inspeccion,
        matricula=datos.matricula.strip().upper(),
        neumaticos={p: Neumatico() for p in POSICIONES_VALIDAS},
    )
    return {"id_inspeccion": id_inspeccion}


@app.post("/inspeccion/{id_inspeccion}/flanco/{pos}", response_model=ResultadoN2)
def subir_flanco(id_inspeccion: str, pos: str, foto: UploadFile = File(...), guia: Optional[str] = Form(None)):
    """guia="circulo": la foto viene recortada de la cámara con guía, con la rueda inscrita en ella."""
    insp, pos = _inspeccion(id_inspeccion), _posicion(pos)
    ruta = _guardar(foto, SUBIDAS / id_inspeccion, f"flanco_{pos}")
    analizar_n2 = _funcion("vision.n2_flanco", "analizar_n2")
    if analizar_n2 is None:
        resultado = ResultadoN2(id=f"flanco_{pos}", errores=["N2 aún no implementado: introduce los datos a mano"])
    else:
        try:
            if guia and guia.startswith("circulo"):
                # "circulo" o "circulo:<radio>": radio de la rueda en fracción del lado de la foto recortada
                radio = float(guia.split(":", 1)[1]) if ":" in guia else 0.5
                lectura = analizar_n2(str(ruta), circulo=(0.5, 0.5, radio))
            else:
                lectura = analizar_n2(str(ruta))
            # La lectura de N2 se revalida con el parser de N1: DOT como texto, carga doble,
            # una sola confianza... Si no está, se intenta tal cual.
            combinar = _funcion("corregir", "combinar_n2_n1")
            if combinar is not None and isinstance(lectura, dict):
                lectura = combinar(lectura, f"flanco_{pos}")
            resultado = _como(ResultadoN2, lectura)
        except Exception as e:
            traceback.print_exc()
            resultado = ResultadoN2(id=f"flanco_{pos}", errores=[f"N2 falló: {type(e).__name__}: {e}"])
    insp.neumaticos[pos].n2 = resultado
    return resultado


@app.post("/inspeccion/{id_inspeccion}/banda/{pos}", response_model=ResultadoN3)
def subir_banda(id_inspeccion: str, pos: str, fotos: list[UploadFile] = File(...),
                moneda: str = Form("1eur")):
    insp, pos = _inspeccion(id_inspeccion), _posicion(pos)
    if not 1 <= len(fotos) <= 3:
        raise HTTPException(422, "Hay que enviar de 1 a 3 fotos de la banda")
    # La app manda cada foto como "interior_xxx.jpg", "centro_xxx.jpg"...: así el N3 sabe la zona
    # de cada una aunque falte alguna (sin esto, 2 fotos = interior y exterior, 1 foto = centro).
    zonas = [next((z for z in ("interior", "centro", "exterior") if (f.filename or "").lower().startswith(z)), None)
             for f in fotos]
    rutas = [str(_guardar(f, SUBIDAS / id_inspeccion, f"banda_{pos}_{zonas[i] or i + 1}")) for i, f in enumerate(fotos)]
    analizar_n3 = _funcion("vision.n3_dibujo", "analizar_n3")
    if analizar_n3 is None:
        resultado = ResultadoN3(id=f"neum_{pos}", errores=["N3 aún no implementado: mide a mano con el profundímetro"])
    else:
        try:
            if all(zonas):
                resultado = _como(ResultadoN3, analizar_n3(rutas, id_elemento=f"neum_{pos}", zonas=zonas, moneda=moneda))
            else:
                resultado = _como(ResultadoN3, analizar_n3(rutas, id_elemento=f"neum_{pos}", moneda=moneda))
        except Exception as e:
            traceback.print_exc()
            resultado = ResultadoN3(id=f"neum_{pos}", errores=[f"N3 falló: {type(e).__name__}: {e}"])
    insp.neumaticos[pos].n3 = resultado
    return resultado


@app.delete("/inspeccion/{id_inspeccion}/flanco/{pos}")
def borrar_flanco(id_inspeccion: str, pos: str):
    """Descartar la foto del flanco: borra la lectura y las correcciones de medida y DOT."""
    insp, pos = _inspeccion(id_inspeccion), _posicion(pos)
    n = insp.neumaticos[pos]
    n.n2 = None
    n.manual.pop("medida", None)
    n.manual.pop("dot", None)
    return {"posicion": pos, "ok": True}


@app.delete("/inspeccion/{id_inspeccion}/banda/{pos}")
def borrar_banda(id_inspeccion: str, pos: str):
    """Descartar las fotos de la banda: borra la medición y la corrección de profundidad."""
    insp, pos = _inspeccion(id_inspeccion), _posicion(pos)
    n = insp.neumaticos[pos]
    n.n3 = None
    n.manual.pop("profundidad_mm", None)
    return {"posicion": pos, "ok": True}


@app.put("/inspeccion/{id_inspeccion}/neumatico/{pos}")
def corregir_neumatico(id_inspeccion: str, pos: str, correccion: dict):
    """Corrección manual del recepcionista: {"medida", "dot"} y/o {"profundidad_mm": {...}}."""
    insp, pos = _inspeccion(id_inspeccion), _posicion(pos)
    permitidos = {k: v for k, v in correccion.items() if k in ("medida", "dot", "profundidad_mm")}
    if "profundidad_mm" in permitidos:
        permitidos["profundidad_mm"] = Profundidades(**(permitidos["profundidad_mm"] or {})).model_dump()
    insp.neumaticos[pos].manual.update(permitidos)
    return {"posicion": pos, "manual": insp.neumaticos[pos].manual}


class CambioMatricula(BaseModel):
    matricula: str


@app.put("/inspeccion/{id_inspeccion}/matricula")
def cambiar_matricula(id_inspeccion: str, datos: CambioMatricula):
    """El recepcionista confirma la matrícula buena (p. ej. si la del vídeo no coincide con la tecleada).
    Se actualiza en la inspección y en la ficha del N5; la ficha se vuelve a pintar sin llamar a Gemini."""
    insp = _inspeccion(id_inspeccion)
    insp.matricula = datos.matricula.strip().upper()
    if insp.ficha is not None:
        insp.ficha.vehiculo.matricula = insp.matricula
        generar_ficha = _funcion("vision.n5_ficha", "generar_ficha")
        video = next(iter(sorted((SUBIDAS / id_inspeccion).glob("video360.*"))), None)
        if generar_ficha is not None and video is not None:
            try:  # las cajas ya están calculadas: localizar=None no hace ninguna llamada
                generar_ficha(video, insp.ficha, carpeta=FICHAS / id_inspeccion, localizar=None)
                insp.ficha.ficha_url = f"/fichas/{id_inspeccion}/ficha.html"
            except Exception:
                traceback.print_exc()
    return {"matricula": insp.matricula, "ficha_url": insp.ficha.ficha_url if insp.ficha else None}


@app.post("/inspeccion/{id_inspeccion}/video360", response_model=FichaN5)
def subir_video360(id_inspeccion: str, video: UploadFile = File(...), tramos: Optional[str] = Form(None)):
    insp = _inspeccion(id_inspeccion)
    t0 = time.time()
    ruta = _guardar(video, SUBIDAS / id_inspeccion, "video360")
    print(f"[N5] vídeo recibido: {ruta.stat().st_size / 1e6:.1f} MB", flush=True)
    lista_tramos = None
    if tramos:
        try:
            lista_tramos = json.loads(tramos)
        except json.JSONDecodeError:
            lista_tramos = None

    analizar_n5 = _funcion("vision.n5_360", "analizar_n5")
    if analizar_n5 is None:
        insp.ficha = FichaN5(id=id_inspeccion, errores=["N5 no disponible"])
        return insp.ficha

    ficha = analizar_n5(ruta, lista_tramos)  # nunca lanza: si falla, devuelve la ficha con errores
    ficha.id = id_inspeccion
    if not ficha.vehiculo.matricula:
        ficha.vehiculo.matricula = insp.matricula  # la matrícula que tecleó el recepcionista
    generar_ficha = _funcion("vision.n5_ficha", "generar_ficha")
    if generar_ficha is not None:
        try:
            generar_ficha(ruta, ficha, carpeta=FICHAS / id_inspeccion)
            ficha.ficha_url = f"/fichas/{id_inspeccion}/ficha.html"
        except Exception as e:
            traceback.print_exc()
            ficha.errores.append(f"No se pudo generar la ficha visual: {type(e).__name__}: {e}")
    insp.ficha = ficha
    print(f"[N5] total endpoint: {time.time() - t0:.0f} s", flush=True)
    return ficha


# ---------------------------------------------------------------------------
# N4 · informe
# ---------------------------------------------------------------------------


def _antiguedad_desde_dot(dot: str) -> Optional[int]:
    """'3423' -> años desde la semana 34 de 2023."""
    m = re.search(r"(\d{2})(\d{2})\s*$", dot or "")
    if not m:
        return None
    semana, anio = int(m.group(1)), 2000 + int(m.group(2))
    if not 1 <= semana <= 53:
        return None
    hoy = date.today()
    return max(0, hoy.year - anio - (1 if hoy.isocalendar()[1] < semana else 0))


def _medida_de(n2: Optional[ResultadoN2]) -> Optional[str]:
    if n2 is None or n2.ancho_mm is None:
        return None
    carga = n2.indice_carga or ""
    if carga and n2.indice_carga_2:
        carga = f"{carga}/{n2.indice_carga_2}"
    return f"{n2.ancho_mm}/{n2.perfil_pct or '?'} {n2.construccion or ''}{n2.llanta_pulgadas or '?'} " \
           f"{carga}{n2.codigo_velocidad or ''}".strip()


def _neumaticos_para_informe(insp: Inspeccion) -> list[NeumaticoInforme]:
    lista = []
    for pos in POSICIONES_VALIDAS:
        n = insp.neumaticos[pos]
        prof = n.manual.get("profundidad_mm") or (n.n3.profundidad_mm.model_dump() if n.n3 else {})
        medidas = [v for v in prof.values() if v is not None]
        minima = min(medidas) if medidas else None
        dot = n.manual.get("dot") or (n.n2.dot if n.n2 else None)
        antiguedad = _antiguedad_desde_dot(dot) if dot else None
        lista.append(NeumaticoInforme(
            posicion=pos,
            medida=n.manual.get("medida") or _medida_de(n.n2),
            antiguedad_anios=antiguedad,
            minima_mm=minima,
        ))
    return lista


def _informe_basico(neumaticos: list[NeumaticoInforme], matricula: str) -> InformeN4:
    """Solo mientras core/n4_informe.generar_n4 no exista."""
    malos = [n.posicion for n in neumaticos if n.estado in ("cambiar", "ilegal")]
    ejes = [e for e, letra in (("delantero", "D"), ("trasero", "T")) if any(p.startswith(letra) for p in malos)]
    recomendacion = f"Cambiar el eje {' y el '.join(ejes)}" if ejes else "Neumáticos en buen estado"
    return InformeN4(matricula=matricula, neumaticos=neumaticos, recomendacion=recomendacion,
                     errores=["Informe básico: N4 aún no implementado"])


def _entrada_n4(insp: Inspeccion) -> dict:
    """Formato que espera core.n4_informe.generar_n4: {"DI": {"flanco", "banda", correcciones}, ...}."""
    entrada = {}
    for pos in POSICIONES_VALIDAS:
        n = insp.neumaticos[pos]
        flanco = n.n2.model_dump() if n.n2 else {}
        if n.manual.get("dot"):
            flanco["dot"] = n.manual["dot"]  # la corrección manual del DOT manda
        datos = {"flanco": flanco or None, "banda": n.n3.model_dump() if n.n3 else None}
        if n.manual.get("medida"):
            datos["medida"] = n.manual["medida"]
        if n.manual.get("profundidad_mm"):
            datos["profundidad_mm"] = n.manual["profundidad_mm"]
        if datos["flanco"] or datos["banda"] or len(datos) > 2:
            entrada[pos] = datos
    return entrada


def _contexto_ficha(insp: Inspeccion, carpeta_informe: Path) -> dict:
    """Ficha N5 + rutas de sus imágenes, relativas al HTML del informe (sirven en web y en el PDF)."""
    if insp.ficha is None:
        return {}
    carpeta_ficha = FICHAS / insp.id
    rel = os.path.relpath(carpeta_ficha, carpeta_informe)
    imagenes = {}
    for d in insp.ficha.danos:
        general, zoom = carpeta_ficha / f"dano_{d.n}_general.jpg", carpeta_ficha / f"dano_{d.n}_zoom.jpg"
        imagenes[d.n] = {"general": f"{rel}/{general.name}" if general.exists() else None,
                         "zoom": f"{rel}/{zoom.name}" if zoom.exists() else None}
    contexto = {"ficha": insp.ficha.model_dump(), "imagenes": imagenes}
    if (carpeta_ficha / "portada.jpg").exists():
        contexto["foto_vehiculo"] = f"{rel}/portada.jpg"
    return contexto


@app.get("/inspeccion/{id_inspeccion}/informe", response_model=InformeN4)
def informe(id_inspeccion: str, pdf: bool = True):
    insp = _inspeccion(id_inspeccion)
    generar_n4 = _funcion("core.n4_informe", "generar_n4")
    if generar_n4 is None:
        return _informe_basico(_neumaticos_para_informe(insp), insp.matricula)
    try:
        resultado = generar_n4(_entrada_n4(insp), insp.matricula)
        informe_dict = resultado.model_dump() if hasattr(resultado, "model_dump") else dict(resultado)
    except Exception as e:
        traceback.print_exc()
        inf = _informe_basico(_neumaticos_para_informe(insp), insp.matricula)
        inf.errores = [f"N4 falló: {type(e).__name__}: {e}"]
        return inf

    # Informe para el cliente (HTML y, si Playwright está instalado, PDF) con la ficha del N5
    guardar_informe = _funcion("core.n4_informe", "guardar_informe")
    if guardar_informe is not None:
        carpeta = INFORMES / id_inspeccion
        contexto = _contexto_ficha(insp, carpeta)
        try:
            ruta = guardar_informe(informe_dict, carpeta, pdf=pdf, **contexto)
        except Exception as e:  # sin Playwright/Chromium: nos quedamos con el HTML
            print(f"[N4] PDF no disponible ({e}); se sirve el HTML", flush=True)
            ruta = guardar_informe(informe_dict, carpeta, pdf=False, **contexto)
        informe_dict["informe_url"] = f"/informes/{id_inspeccion}/{ruta.name}"
    insp.informe = informe_dict
    return informe_dict


class EnvioCorreo(BaseModel):
    email: str
    mostrar: bool = False  # True: borrador (Outlook) o .eml (SMTP), sin enviar


@app.post("/inspeccion/{id_inspeccion}/informe/enviar")
def enviar_informe(id_inspeccion: str, datos: EnvioCorreo):
    """Manda el informe en PDF al cliente por SMTP (si hay SMTP_USER en el .env) o por Outlook."""
    insp = _inspeccion(id_inspeccion)
    if "@" not in datos.email:
        raise HTTPException(422, "Correo no válido")
    if insp.informe is None:
        informe(id_inspeccion)  # todavía no se había generado
    carpeta = INFORMES / id_inspeccion
    candidatos = sorted(carpeta.glob("*.pdf")) or sorted(carpeta.glob("*.html"))
    if not candidatos:
        raise HTTPException(409, "No hay informe generado para esta inspección")

    enviar = _funcion("core.envio_correo", "enviar_informe")
    if enviar is None:
        raise HTTPException(501, "Envío por correo no disponible (falta core/envio_correo.py)")
    try:
        r = enviar(datos.email, candidatos[0], matricula=insp.matricula,
                   recomendacion=(insp.informe or {}).get("recomendacion"),
                   desperfectos=len(insp.ficha.danos) if insp.ficha else None,
                   mostrar=datos.mostrar)
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(500, f"No se pudo enviar el correo: {type(e).__name__}: {e}")
    return {"estado": r.estado, "enviado": r.estado == "enviado", "email": datos.email,
            "adjunto": r.adjunto.name, "remitente": r.remitente, "aviso": r.aviso,
            "segundos": round(r.segundos, 1)}


# ---------------------------------------------------------------------------
# Archivos estáticos: fichas generadas y la app web (siempre al final)
# ---------------------------------------------------------------------------

app.mount("/fichas", StaticFiles(directory=FICHAS), name="fichas")
app.mount("/informes", StaticFiles(directory=INFORMES), name="informes")
app.mount("/", StaticFiles(directory=RAIZ / "web", html=True), name="web")
