"""Envío del informe al cliente por correo usando Outlook (win32com, solo Windows).

Necesita Outlook clásico de escritorio con una cuenta configurada, y pywin32:
    pip install pywin32

No hace falta tener Outlook abierto: si está cerrado se arranca en segundo plano y se
mantiene vivo hasta que el correo sale de la Bandeja de salida (o se agota la espera).

El informe HTML se convierte a PDF (``core.n4_informe.html_a_pdf``) y se adjunta.

Estados que devuelve ``enviar_informe``:
    "enviado"   el correo ha salido de la Bandeja de salida (está en Elementos enviados)
    "en_cola"   sigue en la Bandeja de salida al acabar la espera (Outlook sin conexión,
                servidor lento...): saldrá cuando Outlook sincronice
    "borrador"  con ``mostrar=True``: se abre en Outlook y no se envía

Uso desde consola:
    python -m core.envio_correo datos_app/informes/<id>/6494MGP.html cliente@correo.com
    python -m core.envio_correo informe.pdf cliente@correo.com --mostrar   # abre el borrador
"""

from __future__ import annotations

import argparse
import html
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Optional

from core.schemas import UMBRAL_ILEGAL_MM

OL_MAIL_ITEM = 0        # olMailItem
OL_FOLDER_OUTBOX = 4    # olFolderOutbox
OL_FOLDER_SENT = 5      # olFolderSentMail

ESPERA_ENVIO_S = 30     # máximo que esperamos a que el correo salga de la Bandeja de salida

# Outlook atiende las llamadas COM de una en una: serializamos los envíos
_CANDADO = threading.Lock()


@dataclass
class ResultadoEnvio:
    estado: str             # "enviado" | "en_cola" | "borrador"
    adjunto: Path
    remitente: Optional[str] = None
    segundos: float = 0.0
    aviso: Optional[str] = None


def asegurar_pdf(ruta: str | Path) -> Path:
    """Devuelve la ruta del PDF del informe; si se pasa el HTML, lo convierte a PDF al lado."""
    ruta = Path(ruta).resolve()
    if not ruta.exists():
        raise FileNotFoundError(f"No existe el informe: {ruta}")
    if ruta.suffix.lower() == ".pdf":
        return ruta
    from core.n4_informe import html_a_pdf

    ruta_pdf = ruta.with_suffix(".pdf")
    if not ruta_pdf.exists() or ruta_pdf.stat().st_mtime < ruta.stat().st_mtime:
        html_a_pdf(ruta, ruta_pdf)
    return ruta_pdf


def _bloque(titulo: str, texto: str) -> str:
    """Recuadro destacado (tabla: es lo que mejor respetan Outlook y Gmail)."""
    return (
        "<table role=\"presentation\" cellpadding=\"0\" cellspacing=\"0\" width=\"100%\" "
        "style=\"margin:12px 0;border-collapse:collapse\"><tr>"
        "<td style=\"border-left:4px solid #f5c400;background:#f7f7f7;padding:12px 16px\">"
        "<div style=\"font-size:12px;color:#666;text-transform:uppercase;letter-spacing:.5px\">"
        f"{html.escape(titulo)}</div>"
        "<div style=\"font-size:15px;font-weight:600;color:#1a1a1a;margin-top:4px\">"
        f"{html.escape(texto)}</div>"
        "</td></tr></table>"
    )


def _cuerpo_html(matricula: Optional[str], recomendacion: Optional[str],
                 desperfectos: Optional[int] = None) -> str:
    """Cuerpo del correo. Estilos en línea: es lo único que respetan todos los clientes de correo.

    ``desperfectos``: nº de daños de carrocería de la ficha N5; ``None`` si no se hizo la vuelta 360.
    """
    fecha = datetime.now().strftime("%d/%m/%Y")
    vehiculo = (f"su vehículo con matrícula <b>{html.escape(matricula)}</b>" if matricula
                else "su vehículo")
    con_carroceria = desperfectos is not None

    if con_carroceria:
        contenido = (
            "<p>En el documento encontrará:</p>"
            "<ul style=\"margin:0 0 12px;padding-left:20px\">"
            "<li><b>Neumáticos:</b> profundidad del dibujo, antigüedad y observaciones de cada "
            "uno, junto con nuestra valoración.</li>"
            "<li><b>Carrocería:</b> los desperfectos registrados durante la inspección exterior "
            "del vehículo, con su localización e imágenes.</li>"
            "</ul>"
        )
    else:
        contenido = ("<p>En el documento encontrará, para cada neumático, la profundidad del "
                     "dibujo, su antigüedad y las observaciones detectadas, junto con nuestra "
                     "valoración.</p>")

    resumen = ""
    if recomendacion:
        resumen += _bloque("Neumáticos · recomendación del taller", recomendacion)
    if con_carroceria:
        texto = ("Sin desperfectos registrados" if desperfectos == 0 else
                 f"{desperfectos} desperfecto{'s' if desperfectos != 1 else ''} registrado"
                 f"{'s' if desperfectos != 1 else ''}")
        resumen += _bloque("Carrocería", texto)
    if resumen:
        resumen = f"<div style=\"margin:18px 0\">{resumen}</div>"

    return (
        "<div style=\"font-family:'Segoe UI',Arial,sans-serif;font-size:14px;line-height:1.6;"
        "color:#222;max-width:600px\">"
        "<p>Estimado/a cliente:</p>"
        f"<p>Le agradecemos que haya confiado en Rodi. Tras la inspección realizada el {fecha}, "
        f"le remitimos adjunto el informe del estado de {vehiculo}.</p>"
        f"{contenido}"
        f"{resumen}"
        "<p>Le recordamos que la profundidad mínima legal del dibujo es de "
        f"{str(UMBRAL_ILEGAL_MM).replace('.', ',')}&nbsp;mm y que "
        "unos neumáticos en buen estado son clave para su seguridad en la carretera.</p>"
        + ("<p>La relación de desperfectos de carrocería deja constancia del estado del vehículo "
           "a su llegada al taller.</p>" if con_carroceria else "")
        + "<p>Si desea pedir cita o tiene cualquier consulta sobre el informe, puede responder "
        "a este correo y le atenderemos con mucho gusto.</p>"
        "<p style=\"margin-top:24px\">Atentamente,<br><b>Equipo de Rodi</b></p>"
        "<hr style=\"border:none;border-top:1px solid #e5e5e5;margin:24px 0 12px\">"
        "<p style=\"font-size:11px;color:#888;line-height:1.5\">Este informe se ha elaborado a "
        "partir de la inspección visual del vehículo realizada en nuestro taller y tiene carácter informativo. "
        "Este mensaje y su adjunto van dirigidos exclusivamente a su destinatario. Si lo ha "
        "recibido por error, le rogamos que nos lo comunique y lo elimine.</p>"
        "</div>"
    )


# ---------------------------------------------------------------------------
# Outlook
# ---------------------------------------------------------------------------


def _outlook():
    """Devuelve (Outlook.Application, ya_estaba_abierto)."""
    import win32com.client

    try:
        return win32com.client.GetActiveObject("Outlook.Application"), True
    except Exception:
        pass
    try:
        return win32com.client.Dispatch("Outlook.Application"), False
    except Exception as exc:
        raise RuntimeError("No se pudo abrir Outlook. Hace falta el Outlook clásico de escritorio "
                           "(el 'nuevo Outlook' no se puede controlar desde Python)") from exc


def _comprobar_cuenta(sesion) -> Optional[str]:
    """Error si no hay cuenta; devuelve la dirección de la cuenta con la que se enviará."""
    if sesion.Accounts.Count == 0:
        raise RuntimeError("Outlook no tiene ninguna cuenta de correo configurada")
    try:
        return sesion.Accounts.Item(1).SmtpAddress or None
    except Exception:
        return None


def _en_carpeta(carpeta, asunto: str, destinatario: str, desde: datetime) -> bool:
    """¿Hay en la carpeta un correo con este asunto y destinatario creado después de ``desde``?"""
    destinatario = destinatario.lower()
    items = carpeta.Items
    for i in range(items.Count, 0, -1):  # los más recientes suelen estar al final
        try:
            it = items.Item(i)
            if it.Subject != asunto or destinatario not in (it.To or "").lower():
                continue
            creado = it.CreationTime
            # pywintypes.datetime lleva zona horaria; comparamos sin ella
            if datetime(creado.year, creado.month, creado.day, creado.hour,
                        creado.minute, creado.second) >= desde:
                return True
        except Exception:
            continue  # elementos que no son correos (informes de lectura, etc.)
    return False


def _esperar_salida(outlook, sesion, asunto: str, destinatario: str, desde: datetime,
                    espera_s: float) -> bool:
    """Fuerza Enviar/Recibir y espera a que el correo salga de la Bandeja de salida."""
    import pythoncom

    salida = sesion.GetDefaultFolder(OL_FOLDER_OUTBOX)
    try:
        sesion.SendAndReceive(False)  # False: sin ventana de progreso
    except Exception:
        pass
    limite = time.monotonic() + espera_s
    while time.monotonic() < limite:
        pythoncom.PumpWaitingMessages()  # deja a Outlook procesar el envío
        if not _en_carpeta(salida, asunto, destinatario, desde):
            return True
        time.sleep(0.5)
    return False


def enviar_informe(destinatario: str, ruta_informe: str | Path, matricula: Optional[str] = None,
                   recomendacion: Optional[str] = None, desperfectos: Optional[int] = None,
                   asunto: Optional[str] = None, mostrar: bool = False, espera_s: float = ESPERA_ENVIO_S) -> ResultadoEnvio:
    """Manda el informe en PDF por Outlook y espera a que salga de verdad.

    ``desperfectos``: nº de daños de carrocería (N5); ``None`` si no se hizo la vuelta 360.
    Con ``mostrar=True`` abre el borrador sin enviarlo.
    """
    try:
        import pythoncom
    except ImportError as exc:
        raise RuntimeError("Para enviar por correo instala pywin32: pip install pywin32 "
                           "(solo Windows, con Outlook de escritorio)") from exc

    pdf = asegurar_pdf(ruta_informe)
    asunto = asunto or f"Rodi · Informe de inspección del vehículo{' – ' + matricula if matricula else ''}"
    t0 = time.monotonic()

    with _CANDADO:
        # FastAPI ejecuta los endpoints síncronos en hilos: cada hilo debe iniciar COM
        pythoncom.CoInitialize()
        try:
            outlook, ya_abierto = _outlook()
            sesion = outlook.GetNamespace("MAPI")
            sesion.Logon()  # no hace nada si ya hay sesión; si estaba cerrado, carga el perfil
            remitente = _comprobar_cuenta(sesion)

            correo = outlook.CreateItem(OL_MAIL_ITEM)
            correo.To = destinatario
            correo.Subject = asunto
            correo.HTMLBody = _cuerpo_html(matricula, recomendacion, desperfectos)
            correo.Attachments.Add(str(pdf))

            if mostrar:
                correo.Display(False)
                return ResultadoEnvio("borrador", pdf, remitente, time.monotonic() - t0)

            desde = datetime.now().replace(microsecond=0)
            correo.Send()
            del correo  # el objeto deja de ser válido tras Send()

            aviso = None
            if sesion.Offline:
                aviso = "Outlook está en modo sin conexión"
                salido = False
            else:
                # Mientras esperamos, mantenemos viva la instancia de Outlook aunque la
                # hayamos arrancado nosotros: así no se cierra con el correo en la cola.
                salido = _esperar_salida(outlook, sesion, asunto, destinatario, desde, espera_s)
            if not salido and not aviso:
                aviso = (f"Sigue en la Bandeja de salida tras {espera_s:.0f} s"
                         + ("" if ya_abierto else "; abre Outlook para que termine de enviarlo"))
            return ResultadoEnvio("enviado" if salido else "en_cola", pdf, remitente,
                                  time.monotonic() - t0, aviso)
        finally:
            pythoncom.CoUninitialize()


def _main() -> None:
    p = argparse.ArgumentParser(description="Envía el informe (HTML o PDF) por Outlook.")
    p.add_argument("informe", help="ruta al .html o .pdf del informe")
    p.add_argument("destinatario", help="correo del cliente")
    p.add_argument("--matricula")
    p.add_argument("--desperfectos", type=int, help="nº de daños de carrocería (si se hizo la vuelta 360)")
    p.add_argument("--mostrar", action="store_true", help="abrir el borrador en Outlook en vez de enviarlo")
    p.add_argument("--espera", type=float, default=ESPERA_ENVIO_S,
                   help="segundos máximos esperando a que el correo salga")
    args = p.parse_args()
    r = enviar_informe(args.destinatario, args.informe, matricula=args.matricula,
                       desperfectos=args.desperfectos, mostrar=args.mostrar, espera_s=args.espera)
    print(f"Estado: {r.estado} · adjunto {r.adjunto.name} · enviado a {r.remitente or '?'} · {r.segundos:.1f} s")
    if r.aviso:
        print(f"Aviso: {r.aviso}")


if __name__ == "__main__":
    _main()
