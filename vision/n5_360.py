"""N5: daños en vídeo 360 (P4).

Paso 1 del pipeline: vídeo -> Gemini -> FichaN5 (sin imágenes todavía).
Los pasos 2-6 (fotogramas, círculos, agrupado fino, croquis, PDF) van después.

Uso rápido desde la raíz del repo:
    python -m vision.n5_360 data/elisenda.mp4
Guarda el resultado en eval/salidas/elisenda.json y lo imprime.

Necesita en .env: GEMINI_API_KEY y, opcional, GEMINI_MODEL.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv
from pydantic import ValidationError

from core.schemas import Dano, FichaN5, Vehiculo

load_dotenv()

MODELO = os.getenv("GEMINI_MODEL", "gemini-4-hydrogen")
FPS = float(os.getenv("N5_FPS", "3"))  # Gemini mira 1 fps por defecto: poco para daños que se ven 2 s
CORREGIR_LADOS = os.getenv("N5_CORREGIR_LADOS", "1") == "1"  # corrige izq/dcha según el recorrido
ALTA_RESOLUCION = os.getenv("N5_ALTA_RES", "1") == "1"

# Tramos de la grabación guiada (web/app.js) -> lado general
_TRAMO_A_LADO = {
    "frontal": "frontal", "trasera": "trasera",
    "lateral_izquierdo": "lateral_izquierdo", "lateral_derecho": "lateral_derecho",
    "esquina_delantera_izq": "frontal", "esquina_trasera_izq": "trasera",
    "esquina_trasera_dcha": "trasera", "esquina_delantera_dcha": "frontal",
}

PIEZAS = (
    "paragolpes_delantero, paragolpes_trasero, capo, techo, porton, "
    "aleta_delantera_izq, aleta_delantera_dcha, aleta_trasera_izq, aleta_trasera_dcha, "
    "puerta_delantera_izq, puerta_delantera_dcha, puerta_trasera_izq, puerta_trasera_dcha, "
    "retrovisor_izq, retrovisor_dcha, faro_izq, faro_dcha, piloto_izq, piloto_dcha, "
    "llanta_DI, llanta_DD, llanta_TI, llanta_TD, taloneras_izq, taloneras_dcha, lunas"
)
TIPOS = "rayada, rozadura, golpe, abolladura, grieta, picotazos, pieza_falta, decoloracion, otro"
LADOS = "frontal, lateral_izquierdo, trasera, lateral_derecho"

PROMPT = f"""Eres el recepcionista experto de un taller. Analiza este vídeo de la vuelta de 360° a un coche
y prepara la ficha de entrada con TODOS los desperfectos visibles de la carrocería, llantas y lunas.

REGLAS IMPORTANTES
- Izquierda y derecha SIEMPRE desde el punto de vista del conductor sentado dentro del coche
  (izquierda = lado del conductor en España). Nunca desde el punto de vista de la cámara.
- Para saber qué lateral estás viendo, busca el VOLANTE a través de las ventanillas: el lateral
  donde está el volante es el IZQUIERDO. Si no se ve, deduce el lado por el sentido de la vuelta
  (de qué extremo del coche vienes y hacia cuál vas).
- Esta ficha protege al taller ante reclamaciones: un desperfecto que no se anota es un problema.
  Anota TODA marca visible, por pequeña que sea (picotazos, rayadas finas, rozaduras en esquinas de
  paragolpes, faros amarillentos, plásticos descoloridos). Si dudas, inclúyela con confianza baja.
- Usa SOLO estos valores:
  - pieza: {PIEZAS}
  - tipo: {TIPOS}
  - recorrido (lados en el orden en que aparecen): {LADOS}
  - confianza: alta, media, baja
- Cuidado con falsos positivos: gotas de agua, suciedad, reflejos (sobre todo en coches blancos o con
  sol) y líneas de diseño de la carrocería NO son daños. Pero ante una duda razonable, inclúyelo con
  confianza baja o media en vez de omitirlo: el recepcionista lo revisará con el cliente.
- Con poca luz o de noche, NO afirmes abolladuras salvo que el reflejo se deforme claramente: las
  sombras parecen deformaciones. En ese caso, confianza baja.
- Cuando encuentres un golpe, revisa con lupa las piezas vecinas: grietas en los bordes, deformaciones que
  continúan hacia la aleta o el portón, marcas cerca de logotipos. Cada pieza afectada es un daño aparte,
  todos con el mismo número de "grupo" (1, 2, ...). Un daño independiente lleva "grupo": null.
- Antes de responder, repasa el vídeo lado por lado buscando también rayadas finas, rozaduras en
  paragolpes, llantas rascadas, piezas que faltan y pintura decolorada.
- t_inicio y t_fin: segundos del vídeo (números) en los que mejor se ve el daño.
- No inventes datos: si no se lee la matrícula o no sabes el modelo, pon null.
{{contexto_tramos}}
RESPONDE SOLO CON ESTE JSON (sin texto antes ni después):
{{
  "vehiculo": {{"matricula": "1234 ABC" o null, "modelo": "marca y modelo" o null, "color": "color" o null}},
  "recorrido": ["frontal", ...],
  "recorrido_tiempos": [{{"lado": "frontal", "t_inicio": 0.0}}, {{"lado": "lateral_izquierdo", "t_inicio": 8.0}}, ...],
  "danos": [
    {{"n": 1, "pieza": "...", "posicion": "zona dentro de la pieza en snake_case, p. ej. esquina_derecha" o null,
      "tipo": "...", "descripcion": "frase corta en castellano para el cliente",
      "confianza": "alta|media|baja", "t_inicio": 0.0, "t_fin": 0.0, "grupo": 1 o null}}
  ],
  "iluminacion": "buena|regular|mala (mala = de noche o tan oscuro que no se distinguen bien los reflejos)",
  "sin_danos": ["SOLO zonas generales revisadas y limpias, de entre: frontal, capo, techo, lunas, lateral_izquierdo, lateral_derecho, trasera"],
  "notas": ["limitaciones del vídeo: resolución, reflejos, zonas tapadas..."]
}}
"""


def _contexto_tramos(tramos: Optional[list[dict]]) -> str:
    """Si el vídeo viene de la grabación guiada, le decimos a Gemini qué se ve en cada momento."""
    if not tramos:
        return ""
    lineas = [f"  - desde el segundo {t['t_inicio']}: {t['tramo']}" for t in tramos]
    return (
        "\nEste vídeo se grabó con la guía de la app, así que sabemos qué zona se ve en cada momento\n"
        "(izquierda = lado del conductor). Úsalo para no confundir los lados:\n" + "\n".join(lineas) + "\n"
    )


def _cliente():
    from google import genai  # import aquí para que el resto del repo no dependa de la clave

    clave = os.getenv("GEMINI_API_KEY")
    if not clave:
        raise RuntimeError("Falta GEMINI_API_KEY en el .env")
    return genai.Client(api_key=clave)


MAX_MB_SIN_COMPRIMIR = float(os.getenv("N5_MAX_MB", "20"))


def preparar_video(ruta: Path) -> Path:
    """Si el vídeo es grande (p. ej. grabado con la cámara del iPhone), lo reduce a 720p y 10 fps
    con ffmpeg antes de enviarlo a Gemini: sube mucho más rápido y Gemini solo mira unos pocos fps.
    Los tiempos del vídeo no cambian. Si no hay ffmpeg, se usa el original."""
    import shutil
    import subprocess

    tam_mb = ruta.stat().st_size / 1e6
    if tam_mb <= MAX_MB_SIN_COMPRIMIR:
        return ruta
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        print(f"[N5] vídeo de {tam_mb:.0f} MB sin comprimir: instala ffmpeg (brew install ffmpeg) para que vaya más rápido", flush=True)
        return ruta
    salida = ruta.with_name(ruta.stem + "_gemini.mp4")
    t0 = time.time()
    cmd = [ffmpeg, "-y", "-loglevel", "error", "-i", str(ruta),
           "-vf", "scale=-2:720,fps=10", "-c:v", "libx264", "-preset", "veryfast", "-crf", "26",
           "-pix_fmt", "yuv420p", "-an", str(salida)]
    try:
        subprocess.run(cmd, check=True, timeout=180)
        print(f"[N5] vídeo comprimido de {tam_mb:.0f} MB a {salida.stat().st_size / 1e6:.0f} MB en {time.time() - t0:.0f} s", flush=True)
        return salida
    except Exception as e:
        print(f"[N5] no se pudo comprimir ({e}); se envía el original", flush=True)
        return ruta


def _subir_video(cliente, ruta: Path):
    """Sube el vídeo a la Files API y espera a que Gemini lo procese."""
    fichero = cliente.files.upload(file=str(ruta))
    while fichero.state and fichero.state.name == "PROCESSING":
        time.sleep(2)
        fichero = cliente.files.get(name=fichero.name)
    if fichero.state and fichero.state.name != "ACTIVE":
        raise RuntimeError(f"Gemini no pudo procesar el vídeo (estado {fichero.state.name})")
    return fichero


def _extraer_json(texto: str) -> dict:
    texto = texto.strip()
    if texto.startswith("```"):
        texto = texto.strip("`")
        texto = texto[texto.find("{"):]
    inicio, fin = texto.find("{"), texto.rfind("}")
    return json.loads(texto[inicio:fin + 1])


def _lado_de(pieza: str) -> str:
    """Zona general a la que pertenece una pieza (para limpiar "sin_danos")."""
    if pieza in ("paragolpes_delantero", "faro_izq", "faro_dcha"):
        return "frontal"
    if pieza in ("paragolpes_trasero", "porton", "piloto_izq", "piloto_dcha"):
        return "trasera"
    if pieza.endswith("_izq") or pieza in ("llanta_DI", "llanta_TI"):
        return "lateral_izquierdo"
    if pieza.endswith("_dcha") or pieza in ("llanta_DD", "llanta_TD"):
        return "lateral_derecho"
    return pieza  # capo, techo, lunas


_LATERALES = ("aleta_", "puerta_", "retrovisor_", "taloneras_")


def _lado_en(t: Optional[float], tiempos: list[dict]) -> Optional[str]:
    """Qué lado del coche se estaba viendo en el segundo t."""
    if t is None or not tiempos:
        return None
    actual = None
    for tramo in sorted(tiempos, key=lambda x: x["t_inicio"]):
        if tramo["t_inicio"] <= t:
            actual = tramo["lado"]
    return actual


def _corregir_lado(d: dict, tiempos: list[dict]) -> Optional[str]:
    """Si el daño se vio en un lateral, la pieza tiene que ser de ese lado. Devuelve aviso si corrige."""
    pieza = d.get("pieza") or ""
    t = d.get("t_inicio")
    if t is not None and d.get("t_fin") is not None:
        t = (t + d["t_fin"]) / 2
    lado = _lado_en(t, tiempos)
    if lado not in ("lateral_izquierdo", "lateral_derecho"):
        return None
    if pieza.startswith(_LATERALES):
        bien, mal = ("_izq", "_dcha") if lado == "lateral_izquierdo" else ("_dcha", "_izq")
        if pieza.endswith(mal):
            d["pieza"] = pieza[: -len(mal)] + bien
            return f"{pieza} -> {d['pieza']} (en el segundo {t:.0f} se ve el {lado})"
    if pieza.startswith("llanta_"):
        eje = pieza[-2]  # D o T
        bien = eje + ("I" if lado == "lateral_izquierdo" else "D")
        if pieza[-2:] != bien:
            d["pieza"] = "llanta_" + bien
            return f"{pieza} -> {d['pieza']} (en el segundo {t:.0f} se ve el {lado})"
    return None


def _a_ficha(datos: dict, id_video: str, tramos: Optional[list[dict]] = None) -> FichaN5:
    """Convierte la respuesta de Gemini en FichaN5. Los daños inválidos se descartan con aviso."""
    errores: list[str] = []
    notas_extra: list[str] = []
    danos: list[Dano] = []
    # Recorrido con tiempos: el de la app (fiable) o, si no hay, el que dice Gemini.
    if tramos:
        tiempos = [{"lado": _TRAMO_A_LADO.get(t["tramo"], t["tramo"]), "t_inicio": t["t_inicio"]} for t in tramos]
    else:
        tiempos = [t for t in (datos.get("recorrido_tiempos") or [])
                   if isinstance(t, dict) and "lado" in t and isinstance(t.get("t_inicio"), (int, float))]
    for i, d in enumerate(datos.get("danos") or [], start=1):
        d = {**d, "n": len(danos) + 1}
        d.pop("estado", None)  # el estado lo calcula schemas.py, no Gemini
        if CORREGIR_LADOS:
            aviso = _corregir_lado(d, tiempos)
            if aviso:
                notas_extra.append("Lado corregido según el recorrido: " + aviso)
        try:
            danos.append(Dano(**d))
        except ValidationError as e:
            campo = '.'.join(str(x) for x in e.errors()[0].get('loc', ())) or '?'
            errores.append(f"daño {i} descartado: campo '{campo}' no válido ({d.get('pieza')}, {d.get('tipo')})")

    recorrido_validos = {"frontal", "lateral_izquierdo", "trasera", "lateral_derecho"}
    recorrido = [r for r in (datos.get("recorrido") or []) if r in recorrido_validos]

    try:
        vehiculo = Vehiculo(**(datos.get("vehiculo") or {}))
    except ValidationError:
        vehiculo = Vehiculo()
        errores.append("datos del vehículo no válidos")

    # Una zona con daños nunca puede salir como "sin daños".
    zonas_con_dano = set()
    for d in danos:
        zonas_con_dano.add(d.pieza)
        zonas_con_dano.add(_lado_de(d.pieza))
    sin_danos = [str(z) for z in (datos.get("sin_danos") or []) if str(z) not in zonas_con_dano]

    return FichaN5(
        id=id_video,
        vehiculo=vehiculo,
        recorrido=recorrido,
        danos=danos,
        sin_danos=sin_danos,
        notas=[str(n) for n in (datos.get("notas") or [])] + notas_extra,
        errores=errores,
    )


THINKING = os.getenv("N5_THINKING", "").strip().lower()  # "", "low", "medium", "high"


def _config(types, con_thinking: bool = True):
    opciones = dict(response_mime_type="application/json", temperature=0.2)
    if ALTA_RESOLUCION:
        try:
            opciones["media_resolution"] = types.MediaResolution.MEDIA_RESOLUTION_HIGH
        except Exception:  # SDK sin esta opción
            pass
    if THINKING and con_thinking:
        try:  # menos razonamiento = respuesta más rápida (medir con eval.n5 si pierde calidad)
            opciones["thinking_config"] = types.ThinkingConfig(thinking_level=THINKING)
        except Exception:
            print("[N5] este SDK no admite thinking_level; se ignora N5_THINKING", flush=True)
    return types.GenerateContentConfig(**opciones)


UMBRAL_OSCURO = float(os.getenv("N5_UMBRAL_OSCURO", "75"))  # brillo medio 0-255


def brillo_medio(ruta: Path, muestras: int = 12) -> Optional[float]:
    """Brillo medio de unos cuantos fotogramas repartidos por el vídeo (0 = negro, 255 = blanco)."""
    try:
        import cv2

        cap = cv2.VideoCapture(str(ruta))
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) or 0
        valores = []
        for i in range(muestras):
            if total:
                cap.set(cv2.CAP_PROP_POS_FRAMES, int(total * (i + 0.5) / muestras))
            ok, img = cap.read()
            if ok:
                valores.append(float(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY).mean()))
        cap.release()
        return sum(valores) / len(valores) if valores else None
    except Exception:
        return None


def _ajustar_por_luz(ficha: FichaN5, brillo: Optional[float], iluminacion: Optional[str] = None) -> None:
    """De noche o con poca luz, las abolladuras no se pueden afirmar: pasan a confianza baja.
    Se activa si el vídeo es oscuro (brillo medio) o si Gemini dice que la iluminación es mala."""
    oscuro = brillo is not None and brillo < UMBRAL_OSCURO
    if not oscuro and (iluminacion or "").lower() != "mala":
        return
    bajadas = 0
    for d in ficha.danos:
        if d.tipo == "abolladura" and d.confianza != "baja":
            d.confianza = "baja"
            d.estado = "Pendiente de verificar"
            bajadas += 1
    ficha.notas.append(
        "Vídeo con poca luz: las posibles abolladuras se marcan como pendientes de verificar, "
        "porque las sombras y los reflejos pueden parecer deformaciones."
        + (f" ({bajadas} afectada{'s' if bajadas != 1 else ''})" if bajadas else "")
    )


def analizar_n5(ruta_video: str | Path, tramos: Optional[list[dict]] = None) -> FichaN5:
    """Vídeo 360 -> FichaN5. `tramos` llega de la grabación guiada de la app (puede ser None)."""
    ruta = Path(ruta_video)
    id_video = ruta.stem
    cliente = _cliente()
    fichero = None
    t0 = time.time()
    try:
        fichero = _subir_video(cliente, preparar_video(ruta))
        print(f"[N5] vídeo subido y procesado por Gemini en {time.time() - t0:.0f} s", flush=True)
        prompt = PROMPT.replace("{contexto_tramos}", _contexto_tramos(tramos))
        from google.genai import types

        try:  # vídeo con más fotogramas por segundo
            parte_video = types.Part(
                file_data=types.FileData(file_uri=fichero.uri, mime_type=fichero.mime_type),
                video_metadata=types.VideoMetadata(fps=FPS),
            )
        except Exception:  # versión del SDK sin video_metadata: vídeo tal cual
            parte_video = fichero

        try:
            respuesta = cliente.models.generate_content(
                model=MODELO, contents=[parte_video, prompt], config=_config(types))
        except Exception as e:
            if not THINKING:
                raise
            print(f"[N5] la API no aceptó N5_THINKING={THINKING} ({type(e).__name__}); se repite sin él", flush=True)
            respuesta = cliente.models.generate_content(
                model=MODELO, contents=[parte_video, prompt], config=_config(types, con_thinking=False))
        print(f"[N5] análisis de Gemini ({MODELO}) terminado en {time.time() - t0:.0f} s", flush=True)
        datos = _extraer_json(respuesta.text or "")
        ficha = _a_ficha(datos, id_video, tramos)
        _ajustar_por_luz(ficha, brillo_medio(ruta), datos.get("iluminacion"))
        return ficha
    except Exception as e:  # nunca romper el flujo de la app: ficha vacía con el error
        return FichaN5(id=id_video, errores=[f"N5 falló: {type(e).__name__}: {e}"])
    finally:
        if fichero is not None:  # no dejar los vídeos de Rodi en los servidores de Google
            try:
                cliente.files.delete(name=fichero.name)
            except Exception:
                pass


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Uso: python -m vision.n5_360 data/elisenda.mp4")
        sys.exit(1)
    ficha = analizar_n5(sys.argv[1])
    salida = Path("eval/salidas") / f"{ficha.id}.json"
    salida.parent.mkdir(parents=True, exist_ok=True)
    salida.write_text(ficha.model_dump_json(indent=2), encoding="utf-8")
    print(ficha.model_dump_json(indent=2))
    print(f"\nGuardado en {salida} · {len(ficha.danos)} daños · errores: {ficha.errores or 'ninguno'}")
