"""Tests del N1. Ejecutar desde la raíz:  python -m unittest core.test.test_n1_parser -v"""

import unittest
from datetime import date

from core.n1_parser import analizar_n1
from core.schemas import ResultadoN1

HOY = date(2026, 11, 28)


def n1(texto):
    return analizar_n1(texto, id="t", hoy=HOY)


class TestMedida(unittest.TestCase):
    def test_ejemplo_de_rodi_completo(self):
        r = n1("205/55 R16 91V 3423")
        self.assertEqual(r, ResultadoN1(
            id="t", ancho_mm=205, perfil_pct=55, construccion="R", construccion_texto="radial",
            llanta_pulgadas=16, indice_carga=91, carga_max_kg=615, codigo_velocidad="V",
            velocidad_max_kmh=240, dot="3423", errores=[]).model_dump())
        self.assertEqual(r["nivel"], 1)

    def test_variantes_de_espacios_y_mayusculas(self):
        for texto in ("205/55R16 91V 3423", "205 / 55 R 16 91 V 3423", "205/55r16 91v 3423",
                      "  205/55  R16   91V\n3423 "):
            with self.subTest(texto=texto):
                r = n1(texto)
                self.assertEqual((r["ancho_mm"], r["perfil_pct"], r["llanta_pulgadas"]), (205, 55, 16))
                self.assertEqual((r["indice_carga"], r["codigo_velocidad"], r["dot"]), (91, "V", "3423"))
                self.assertEqual(r["errores"], [])

    def test_prefijo_p(self):
        r = n1("P205/55R16 91V 3423")
        self.assertEqual(r["ancho_mm"], 205)
        self.assertEqual(r["errores"], [])

    def test_zr_con_codigo(self):
        r = n1("225/40 ZR18 92Y 1222")
        self.assertEqual(r["construccion"], "R")
        self.assertEqual(r["velocidad_max_kmh"], 300)
        self.assertEqual(r["errores"], [])

    def test_zr_sin_codigo(self):
        r = n1("225/40 ZR18 3423")
        self.assertIsNone(r["codigo_velocidad"])
        self.assertTrue(any("más de 240" in e for e in r["errores"]))

    def test_carga_doble_guarda_las_dos(self):
        r = n1("225/45 R17 94/91V 3423")
        self.assertEqual((r["indice_carga"], r["carga_max_kg"]), (94, 670))
        self.assertEqual((r["indice_carga_2"], r["carga_max_kg_2"]), (91, 615))
        self.assertEqual(r["codigo_velocidad"], "V")

    def test_carga_simple_deja_la_segunda_a_none(self):
        r = n1("205/55 R16 91V 3423")
        self.assertIsNone(r["indice_carga_2"])
        self.assertIsNone(r["carga_max_kg_2"])

    def test_carga_y_velocidad_entre_parentesis(self):
        r = n1("245/40 ZR19 (98Y) XL 0522")
        self.assertEqual((r["indice_carga"], r["codigo_velocidad"]), (98, "Y"))

    def test_carga_de_tres_cifras(self):
        r = n1("LT215/85R16 115Q 3423")
        self.assertEqual((r["indice_carga"], r["carga_max_kg"], r["velocidad_max_kmh"]), (115, 1215, 160))

    def test_velocidad_h(self):
        self.assertEqual(n1("195/65 R15 91H 3423")["velocidad_max_kmh"], 210)


class TestValidaciones(unittest.TestCase):
    def test_fuera_de_rango_va_a_none(self):
        r = n1("999/99 R30 91V 3423")
        self.assertIsNone(r["ancho_mm"])
        self.assertIsNone(r["perfil_pct"])
        self.assertIsNone(r["llanta_pulgadas"])
        self.assertEqual(len([e for e in r["errores"] if "fuera de rango" in e]), 3)
        self.assertEqual(r["indice_carga"], 91)  # el resto se sigue leyendo

    def test_codigos_desconocidos(self):
        r = n1("205/55 R16 20X 3423")
        self.assertIsNone(r["indice_carga"])
        self.assertIsNone(r["codigo_velocidad"])
        self.assertEqual(len(r["errores"]), 2)

    def test_texto_sin_medida_da_json_parcial(self):
        r = n1("MICHELIN PRIMACY 4 M+S DOT 4B2X 3423")
        self.assertIsNone(r["ancho_mm"])
        self.assertEqual(r["dot"], "3423")
        self.assertTrue(r["errores"][0].startswith("medida no reconocida"))

    def test_vacio(self):
        for texto in ("", None):
            r = n1(texto)
            self.assertIsNone(r["ancho_mm"])
            self.assertIsNone(r["dot"])
            ResultadoN1(**r)  # sigue cumpliendo el contrato


class TestDot(unittest.TestCase):
    def test_sin_dot_el_resto_sale_igual(self):
        r = n1("205/55 R16 91V")
        self.assertEqual(r["ancho_mm"], 205)
        self.assertEqual(r["codigo_velocidad"], "V")
        self.assertIsNone(r["dot"])
        self.assertEqual(r["errores"], ["DOT no encontrado"])

    def test_dot_completo_como_en_la_diapositiva(self):
        self.assertEqual(n1("205/55 R16 91V DOT 4B2X 3423")["dot"], "3423")

    def test_dot_todo_junto(self):
        self.assertEqual(n1("205/55 R16 91V DOT4B2X3423")["dot"], "3423")

    def test_dot_antes_de_la_medida(self):
        r = n1("DOT 4B2X 3423 205/55 R16 91V")
        self.assertEqual((r["dot"], r["ancho_mm"]), ("3423", 205))

    def test_conserva_el_cero(self):
        self.assertEqual(n1("205/55 R16 91V 0423")["dot"], "0423")

    def test_tres_cifras_anterior_a_2000(self):
        r = n1("205/55 R16 91V DOT ABC 239")
        self.assertEqual(r["dot"], "239")
        self.assertTrue(any("antes del año 2000" in e for e in r["errores"]))

    def test_semana_imposible(self):
        r = n1("205/55 R16 91V 6023")
        self.assertIsNone(r["dot"])
        self.assertTrue(any("semana imposible" in e for e in r["errores"]))

    def test_fecha_futura(self):
        r = n1("205/55 R16 91V 0128")
        self.assertIsNone(r["dot"])
        self.assertTrue(any("fecha futura" in e for e in r["errores"]))

    def test_semana_53(self):
        self.assertEqual(n1("205/55 R16 91V 5320")["dot"], "5320")


class TestTextoExtra(unittest.TestCase):
    def test_ignora_lo_que_no_es_medida_carga_velocidad_ni_dot(self):
        r = n1("MICHELIN 205/55 R16 94V XL M+S 3PMSF RUN FLAT DOT 4B2X 3423")
        self.assertEqual((r["ancho_mm"], r["indice_carga"], r["codigo_velocidad"], r["dot"]),
                         (205, 94, "V", "3423"))
        self.assertEqual(r["errores"], [])
        self.assertNotIn("marcas", r)


if __name__ == "__main__":
    unittest.main()
