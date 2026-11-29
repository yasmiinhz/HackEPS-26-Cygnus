"""Tests del N4. Ejecutar desde la raíz:  python -m unittest core.test.test_n4_informe -v"""

import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from core.n1_parser import analizar_n1
from core.n4_informe import (
    _main,
    antiguedad_desde_dot,
    generar_n4,
    guardar_informe,
    medida_desde_flanco,
    recomendacion,
    renderizar_html,
)
from core.schemas import InformeN4, NeumaticoInforme

HOY = date(2026, 11, 28)


def flanco(texto="205/55 R16 91V 3423"):
    return analizar_n1(texto, hoy=HOY)


def banda(i, c, e):
    return {"nivel": 3, "id": "x", "profundidad_mm": {"interior": i, "centro": c, "exterior": e}}


def coche(*zonas):
    """4 neumáticos con el mismo flanco y las zonas dadas, en orden DI, DD, TI, TD."""
    return {pos: {"flanco": flanco(), "banda": banda(*z)} for pos, z in zip(("DI", "DD", "TI", "TD"), zonas)}


def generar(entrada, **kw):
    return generar_n4(entrada, hoy=HOY, **kw)


# ---------------------------------------------------------------------------
# Piezas sueltas
# ---------------------------------------------------------------------------


class TestDot(unittest.TestCase):
    def test_ejemplo_de_rodi(self):
        self.assertEqual(antiguedad_desde_dot("3423", HOY), (3, []))

    def test_conserva_el_cero_del_n1(self):
        dot = flanco("205/55 R16 91V 0423")["dot"]
        self.assertEqual(dot, "0423")
        self.assertEqual(antiguedad_desde_dot(dot, HOY), (3, []))

    def test_cuenta_anios_cumplidos(self):
        # Semana 50 de 2023 = 11/12/2023: el 28/11/2026 aún no ha cumplido 3 años
        self.assertEqual(antiguedad_desde_dot("5023", HOY)[0], 2)
        self.assertEqual(antiguedad_desde_dot("5023", date(2026, 12, 11))[0], 3)

    def test_formato_del_plan(self):
        self.assertEqual(antiguedad_desde_dot({"codigo": "3423", "antiguedad_anios": 3}, HOY), (3, []))
        self.assertEqual(antiguedad_desde_dot({"codigo": "3423"}, HOY), (3, []))

    def test_tres_cifras(self):
        anios, errores = antiguedad_desde_dot("423", HOY)
        self.assertIsNone(anios)
        self.assertIn("antes del año 2000", errores[0])

    def test_errores(self):
        for dot in ("9923", "0130", "3AB3", "12345"):
            with self.subTest(dot=dot):
                anios, errores = antiguedad_desde_dot(dot, HOY)
                self.assertIsNone(anios)
                self.assertEqual(len(errores), 1)

    def test_vacio(self):
        self.assertEqual(antiguedad_desde_dot(None, HOY), (None, []))
        self.assertEqual(antiguedad_desde_dot("", HOY), (None, []))


class TestMedida(unittest.TestCase):
    def test_completa(self):
        self.assertEqual(medida_desde_flanco(flanco()), "205/55 R16 91V")

    def test_sin_carga_ni_velocidad(self):
        self.assertEqual(medida_desde_flanco({"ancho_mm": 205, "perfil_pct": 55, "llanta_pulgadas": 16}),
                         "205/55 R16")

    def test_sin_base_no_se_inventa(self):
        self.assertIsNone(medida_desde_flanco({"ancho_mm": 205, "llanta_pulgadas": 16}))
        self.assertIsNone(medida_desde_flanco(flanco("texto ilegible")))


# ---------------------------------------------------------------------------
# generar_n4
# ---------------------------------------------------------------------------


class TestContrato(unittest.TestCase):
    def test_cumple_el_contrato(self):
        informe = generar(coche((5, 5, 5), (5, 5, 5), (5, 5, 5), (5, 5, 5)), matricula="6494 MGP")
        modelo = InformeN4(**informe)
        self.assertEqual(modelo.nivel, 4)
        self.assertEqual(modelo.matricula, "6494 MGP")
        self.assertEqual([n["posicion"] for n in informe["neumaticos"]], ["DI", "DD", "TI", "TD"])

    def test_profundidad_por_zonas(self):
        informe = generar(coche((4.8, 5.1, 4.9)))
        self.assertEqual(informe["neumaticos"][0]["profundidad_mm"],
                         {"interior": 4.8, "centro": 5.1, "exterior": 4.9})
        self.assertEqual(InformeN4(**informe).neumaticos[0].profundidad_mm.centro, 5.1)

    def test_minima_es_la_zona_mas_gastada(self):
        n = generar(coche((4.8, 5.1, 4.6)))["neumaticos"][0]
        self.assertEqual((n["minima_mm"], n["estado"]), (4.6, "correcto"))


class TestDiapositiva9(unittest.TestCase):
    """El ejemplo de la presentación de Rodi."""

    def setUp(self):
        self.informe = generar(coche((4.8, 5.1, 4.9), (4.5, 4.7, 4.6), (2.7, 2.9, 2.8), (2.9, 3.1, 3.0)),
                               matricula="6494 MGP")

    def test_mm_y_estados(self):
        resumen = [(n["minima_mm"], n["estado"]) for n in self.informe["neumaticos"]]
        self.assertEqual(resumen, [(4.8, "correcto"), (4.5, "correcto"), (2.7, "cambiar"), (2.9, "cambiar")])

    def test_recomendacion(self):
        self.assertEqual(self.informe["recomendacion"], "Cambiar el eje trasero.")

    def test_datos_del_flanco(self):
        di = self.informe["neumaticos"][0]
        self.assertEqual((di["medida"], di["antiguedad_anios"]), ("205/55 R16 91V", 3))
        self.assertEqual(self.informe["errores"], [])


class TestRecomendacion(unittest.TestCase):
    def test_todo_correcto(self):
        informe = generar(coche((7, 7, 7), (7, 7, 7), (7, 7, 7), (7, 7, 7)))
        self.assertEqual(informe["recomendacion"], "Los neumáticos revisados están en buen estado.")

    def test_un_neumatico_malo_cambia_el_eje_entero(self):
        informe = generar(coche((2.5, 2.6, 2.7), (7, 7, 7), (7, 7, 7), (7, 7, 7)))
        self.assertEqual(informe["recomendacion"], "Cambiar el eje delantero.")

    def test_ilegal(self):
        informe = generar(coche((1.2, 1.5, 1.4), (7, 7, 7), (7, 7, 7), (7, 7, 7)))
        self.assertEqual(informe["recomendacion"],
                         "Cambiar el eje delantero cuanto antes: hay neumáticos por debajo del mínimo legal.")

    def test_los_dos_ejes(self):
        informe = generar(coche((2, 2, 2), (7, 7, 7), (2.5, 2.5, 2.5), (7, 7, 7)))
        self.assertEqual(informe["recomendacion"], "Cambiar los cuatro neumáticos.")

    def test_planificar(self):
        informe = generar(coche((7, 7, 7), (3.5, 3.6, 3.7), (7, 7, 7), (7, 7, 7)))
        self.assertEqual(informe["recomendacion"],
                         "Planificar el cambio del eje delantero en los próximos meses.")

    def test_cambiar_y_planificar(self):
        informe = generar(coche((3.5, 3.5, 3.5), (7, 7, 7), (2.5, 2.5, 2.5), (7, 7, 7)))
        self.assertEqual(informe["recomendacion"],
                         "Cambiar el eje trasero y planificar el cambio del eje delantero en los próximos meses.")

    def test_planificar_los_dos_ejes(self):
        informe = generar(coche((3.5, 3.5, 3.5), (7, 7, 7), (3.5, 3.5, 3.5), (7, 7, 7)))
        self.assertEqual(informe["recomendacion"],
                         "Planificar el cambio del eje delantero y del eje trasero en los próximos meses.")

    def test_falta_algun_neumatico(self):
        entrada = coche((7, 7, 7), (7, 7, 7), (7, 7, 7))
        informe = generar(entrada)
        self.assertEqual(informe["recomendacion"],
                         "Los neumáticos revisados están en buen estado. Falta revisar: trasero derecho.")

    def test_sin_ningun_dato(self):
        self.assertIsNone(generar({})["recomendacion"])
        self.assertIsNone(recomendacion({}))

    def test_antiguedad_de_10_anios_obliga_a_cambiar(self):
        entrada = coche((7, 7, 7), (7, 7, 7), (7, 7, 7), (7, 7, 7))
        entrada["TI"]["flanco"] = flanco("205/55 R16 91V 1015")  # 11 años
        self.assertEqual(generar(entrada)["recomendacion"], "Cambiar el eje trasero.")


class TestAvisos(unittest.TestCase):
    def avisos(self, zonas=(7, 7, 7), texto="205/55 R16 91V 3423"):
        entrada = {"DI": {"flanco": flanco(texto), "banda": banda(*zonas)}}
        return generar(entrada)["neumaticos"][0]["avisos"]

    def test_sin_avisos(self):
        self.assertEqual(self.avisos(), [])

    def test_ilegal(self):
        self.assertIn("mínimo legal", self.avisos((1.2, 1.4, 1.3))[0])

    def test_antiguedad(self):
        self.assertIn("revisaremos que no haya grietas", self.avisos(texto="205/55 R16 91V 1019")[0])  # 7 años
        self.assertIn("conviene cambiarlo", self.avisos(texto="205/55 R16 91V 1015")[0])  # 11 años

    def test_desgaste_irregular_interior(self):
        aviso = self.avisos((3.5, 5.0, 5.2))[0]
        self.assertIn("lado interior", aviso)
        self.assertIn("alineación", aviso)

    def test_desgaste_irregular_exterior(self):
        self.assertIn("lado exterior", self.avisos((5.2, 5.0, 3.5))[0])

    def test_diferencia_justo_de_1_mm_no_avisa(self):
        self.assertEqual(self.avisos((5.0, 5.0, 6.0)), [])

    def test_presion_alta_y_baja(self):
        self.assertIn("demasiada presión", self.avisos((6, 4, 6))[0])
        self.assertIn("poca presión", self.avisos((4, 6, 4))[0])

    def test_medidas_distintas_en_el_eje(self):
        entrada = coche((7, 7, 7), (7, 7, 7))
        entrada["DD"]["flanco"] = flanco("225/45 R17 94W 3423")
        informe = generar(entrada)
        for n in informe["neumaticos"]:
            self.assertTrue(any("eje delantero" in a for a in n["avisos"]))


class TestDatosQueFaltan(unittest.TestCase):
    def test_neumatico_sin_datos(self):
        informe = generar(coche((7, 7, 7), (7, 7, 7), (7, 7, 7)) | {"TD": None})
        self.assertEqual(len(informe["neumaticos"]), 3)
        self.assertIn("TD: sin datos del neumático", informe["errores"])

    def test_flanco_ilegible_no_se_inventa(self):
        informe = generar({"DI": {"flanco": flanco("texto ilegible"), "banda": banda(7, 7, 7)}})
        di = informe["neumaticos"][0]
        self.assertIsNone(di["medida"])
        self.assertIsNone(di["antiguedad_anios"])
        self.assertEqual(di["minima_mm"], 7.0)
        self.assertIn("DI: medida del neumático no leída", informe["errores"])
        self.assertTrue(any(e.startswith("DI (flanco):") for e in informe["errores"]))

    def test_sin_banda(self):
        di = generar({"DI": {"flanco": flanco()}})["neumaticos"][0]
        self.assertIsNone(di["minima_mm"])
        self.assertIsNone(di["estado"])
        self.assertIsNone(di["profundidad_mm"])

    def test_banda_no_valida(self):
        informe = generar({"DI": {"flanco": flanco(), "banda": banda(40, 5, 5)}})
        self.assertTrue(any("DI (banda): datos no válidos" in e for e in informe["errores"]))
        self.assertIsNone(informe["neumaticos"][0]["minima_mm"])

    def test_errores_del_n3_se_conservan(self):
        b = banda(5, 5, 5) | {"errores": ["foto movida"]}
        informe = generar({"DI": {"flanco": flanco(), "banda": b}})
        self.assertIn("DI (banda): foto movida", informe["errores"])

    def test_posicion_desconocida(self):
        informe = generar({"XX": {"minima_mm": 5}})
        self.assertIn("Posición desconocida ignorada: XX", informe["errores"])


class TestCorreccionesManuales(unittest.TestCase):
    def test_minima_manual_manda(self):
        entrada = {"TI": {"flanco": flanco(), "banda": banda(2.7, 2.9, 2.8), "minima_mm": 4.5}}
        self.assertEqual(generar(entrada)["neumaticos"][0]["estado"], "correcto")

    def test_medida_y_antiguedad_manuales(self):
        entrada = {"DI": {"flanco": flanco(), "medida": "195/65 R15 91H", "antiguedad_anios": 1,
                          "minima_mm": 6}}
        n = generar(entrada)["neumaticos"][0]
        self.assertEqual((n["medida"], n["antiguedad_anios"]), ("195/65 R15 91H", 1))

    def test_zonas_manuales(self):
        n = generar({"DI": {"profundidad_mm": {"interior": 3, "centro": 4, "exterior": 5}}})["neumaticos"][0]
        self.assertEqual((n["minima_mm"], n["estado"]), (3.0, "planificar"))

    def test_zonas_manuales_mandan_sobre_el_n3(self):
        entrada = {"DI": {"banda": banda(1.5, 1.5, 1.5),
                          "profundidad_mm": {"interior": 5, "centro": 5, "exterior": 5}}}
        n = generar(entrada)["neumaticos"][0]
        self.assertEqual((n["minima_mm"], n["estado"]), (5.0, "correcto"))

    def test_confianza_baja_no_se_usa(self):
        informe = generar({"DI": {"flanco": flanco(), "banda": banda(1.5, 1.5, 1.5) | {"confianza": "baja"}}})
        di = informe["neumaticos"][0]
        self.assertEqual((di["minima_mm"], di["estado"], di["profundidad_mm"]), (None, None, None))
        self.assertTrue(any("poco fiable" in e for e in informe["errores"]))
        self.assertNotIn("ilegal", informe["recomendacion"] or "")

    def test_confianza_baja_corregida_a_mano(self):
        entrada = {"DI": {"banda": banda(1.5, 1.5, 1.5) | {"confianza": "baja"},
                          "profundidad_mm": {"interior": 1.5, "centro": 1.5, "exterior": 1.5}}}
        informe = generar(entrada)
        self.assertEqual(informe["neumaticos"][0]["estado"], "ilegal")
        self.assertFalse(any("poco fiable" in e for e in informe["errores"]))

    def test_confianza_media_si_se_usa(self):
        n = generar({"DI": {"banda": banda(2.5, 2.5, 2.5) | {"confianza": "media"}}})["neumaticos"][0]
        self.assertEqual((n["minima_mm"], n["estado"]), (2.5, "cambiar"))

    def test_zonas_manuales_no_validas(self):
        informe = generar({"DI": {"minima_mm": 5, "profundidad_mm": {"interior": 40}}})
        self.assertIsNone(informe["neumaticos"][0]["profundidad_mm"])
        self.assertTrue(any("profundidad por zonas no válida" in e for e in informe["errores"]))


class TestFormatosDeEntrada(unittest.TestCase):
    def test_lista_con_posicion_y_pydantic(self):
        entrada = [NeumaticoInforme(posicion="DI", minima_mm=5.0, medida="205/55 R16 91V"),
                   {"posicion": "dd", "minima_mm": 2.0}]
        informe = generar(entrada)
        self.assertEqual([n["posicion"] for n in informe["neumaticos"]], ["DI", "DD"])
        self.assertTrue(informe["recomendacion"].startswith("Cambiar el eje delantero."))

    def test_posiciones_en_minusculas(self):
        self.assertEqual(generar({"di": {"minima_mm": 5}})["neumaticos"][0]["posicion"], "DI")

    def test_none(self):
        self.assertEqual(generar(None)["neumaticos"], [])


# ---------------------------------------------------------------------------
# HTML y consola
# ---------------------------------------------------------------------------


class TestSalida(unittest.TestCase):
    def setUp(self):
        self.informe = generar(coche((4.8, 5.1, 4.9), (4.5, 4.7, 4.6), (2.7, 2.9, 2.8), (2.9, 3.1, 3.0)),
                               matricula="6494 MGP")

    def test_html(self):
        html = renderizar_html(self.informe, fecha="28/11/2026")
        for texto in ("6494 MGP", "28/11/2026", "Cambiar el eje trasero.", "4,8 mm", "Interior<b>4,8 mm</b>"):
            with self.subTest(texto=texto):
                self.assertIn(texto, html)

    def test_html_sin_errores_internos(self):
        """Los errores técnicos son para recepción (la app), no para el informe del cliente."""
        informe = generar({"DI": {"flanco": flanco("texto ilegible"), "banda": banda(7, 7, 7)}})
        self.assertIn("DI: medida del neumático no leída", informe["errores"])
        html = renderizar_html(informe, fecha="28/11/2026")
        self.assertNotIn("medida del neumático no leída", html)
        self.assertNotIn("Notas de la inspección", html)

    def test_guardar_html(self):
        with tempfile.TemporaryDirectory() as tmp:
            ruta = guardar_informe(self.informe, tmp, fecha="28/11/2026")
            self.assertEqual(ruta.name, "6494MGP.html")
            self.assertIn("Cambiar el eje trasero.", ruta.read_text(encoding="utf-8"))
        self.assertTrue(self.informe["informe_url"].endswith("/6494MGP.html"))

    def test_guardar_pdf(self):
        try:
            import playwright  # noqa: F401
        except ImportError:
            self.skipTest("Playwright no está instalado")
        with tempfile.TemporaryDirectory() as tmp:
            ruta = guardar_informe(self.informe, tmp, pdf=True, fecha="28/11/2026")
            self.assertEqual(ruta.name, "6494MGP.pdf")
            self.assertTrue(ruta.read_bytes().startswith(b"%PDF"))
            self.assertTrue((Path(tmp) / "6494MGP.html").exists())  # el HTML se guarda también
        self.assertTrue(self.informe["informe_url"].endswith("/6494MGP.pdf"))

    def test_guardar_sin_matricula(self):
        informe = generar({"DI": {"minima_mm": 5}})
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(guardar_informe(informe, tmp).name, "sin_matricula.html")

    def test_consola(self):
        with tempfile.TemporaryDirectory() as tmp:
            entrada = Path(tmp) / "entrada.json"
            entrada.write_text(json.dumps({"matricula": "6494 MGP",
                                           "neumaticos": {"DI": {"minima_mm": 2.0}}}), encoding="utf-8")
            salida = Path(tmp) / "out"
            with mock.patch("builtins.print"):
                _main([str(entrada), "--salida", str(salida)])
            self.assertTrue((salida / "6494MGP.html").exists())
            guardado = json.loads((salida / "6494MGP.json").read_text(encoding="utf-8"))
            self.assertEqual(guardado["neumaticos"][0]["estado"], "cambiar")


if __name__ == "__main__":
    unittest.main()
