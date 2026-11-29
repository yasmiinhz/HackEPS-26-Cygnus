"""Genera los audios de la vuelta 360 con Inworld TTS (se ejecuta una vez).

    INWORLD_API_KEY=... python tools/generar_voz.py            # solo los que faltan
    INWORLD_API_KEY=... python tools/generar_voz.py --forzar   # regenera todos

Lee los textos de web/audio/frases.json y guarda web/audio/<id>.mp3.
Voz por defecto: Alvaro (castellano). Cámbiala con INWORLD_VOZ=Borja, etc.
"""

import base64
import json
import os
import ssl
import sys
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import certifi
from dotenv import load_dotenv

load_dotenv()

CARPETA = Path(__file__).resolve().parent.parent / "web" / "audio"
VOZ = os.getenv("INWORLD_VOZ", "Alvaro")
MODELO = os.getenv("INWORLD_MODELO", "inworld-tts-2")
SSL = ssl.create_default_context(cafile=certifi.where())


def sintetizar(texto: str, destino: Path) -> None:
    payload = {
        "text": texto,
        "voiceId": VOZ,
        "modelId": MODELO,
        "audioConfig": {"audioEncoding": "MP3", "speakingRate": 1.05, "sampleRateHertz": 48000},
        "deliveryMode": "BALANCED",
    }
    peticion = Request(
        "https://api.inworld.ai/tts/v1/voice:stream",
        data=json.dumps(payload).encode(),
        headers={"Authorization": f"Basic {os.environ['INWORLD_API_KEY']}", "Content-Type": "application/json"},
    )
    try:
        with urlopen(peticion, context=SSL) as respuesta, open(destino, "wb") as audio:
            for linea in respuesta:
                if not linea.strip():
                    continue
                mensaje = json.loads(linea)
                if "error" in mensaje:
                    raise RuntimeError(mensaje["error"].get("message", "Falló la síntesis"))
                trozo = mensaje.get("result", {}).get("audioContent")
                if trozo:
                    audio.write(base64.b64decode(trozo))
    except HTTPError as e:
        destino.unlink(missing_ok=True)
        raise RuntimeError(f"HTTP {e.code}: {e.read().decode(errors='replace')}") from e


def main() -> None:
    forzar = "--forzar" in sys.argv
    frases = json.loads((CARPETA / "frases.json").read_text(encoding="utf-8"))
    for id_, texto in frases.items():
        destino = CARPETA / f"{id_}.mp3"
        if destino.exists() and not forzar:
            print(f"= {id_} (ya existe)")
            continue
        sintetizar(texto, destino)
        print(f"+ {id_}: {texto}  ({destino.stat().st_size // 1024} KB)")
    print(f"Voz: {VOZ}. Audios en {CARPETA}")


if __name__ == "__main__":
    main()
