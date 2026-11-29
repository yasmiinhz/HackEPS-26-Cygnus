"""Tests de corregir.py. Ejecutar desde la raíz:  python -m unittest eval.test_corregir -v"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import corregir


class TestCorregirN1(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.salida = self.tmp / "resultados"

    def tearDown(self):
        self._tmp.cleanup()

    def leer(self, nombre):
        return json.loads((self.salida / f"{nombre}.json").read_text(encoding="utf-8"))

    def test_carpeta_de_txt(self):
        carpeta = self.tmp / "entrada"
        carpeta.mkdir()
        (carpeta / "img_001.txt").write_text("205/55 R16 91V 3423", encoding="utf-8")
        (carpeta / "img_002.txt").write_text("﻿225/45 ZR17 94W DOT 4B2X 0522\n", encoding="utf-8")  # con BOM
        (carpeta / "notas.md").write_text("no es entrada", encoding="utf-8")

        self.assertEqual(corregir.main(["--nivel", "1", "--entrada", str(carpeta), "--salida", str(self.salida)]), 0)
        self.assertEqual(sorted(p.name for p in self.salida.iterdir()), ["img_001.json", "img_002.json"])
        r1, r2 = self.leer("img_001"), self.leer("img_002")
        self.assertEqual((r1["id"], r1["nivel"], r1["ancho_mm"], r1["dot"]), ("img_001", 1, 205, "3423"))
        self.assertEqual((r2["ancho_mm"], r2["velocidad_max_kmh"], r2["dot"]), (225, 270, "0522"))

    def test_txt_con_una_linea_por_codigo(self):
        f = self.tmp / "codigos.txt"
        f.write_text("205/55 R16 91V 3423\n\n195/65 R15 91H 1219\n", encoding="utf-8")
        corregir.main(["--nivel", "1", "--entrada", str(f), "--salida", str(self.salida)])
        self.assertEqual(self.leer("linea_001")["ancho_mm"], 205)
        self.assertEqual(self.leer("linea_002")["codigo_velocidad"], "H")

    def test_csv(self):
        f = self.tmp / "codigos.csv"
        f.write_text("id,texto\nrodi_1,205/55 R16 91V 3423\nrodi_2,texto ilegible\n", encoding="utf-8")
        corregir.main(["--nivel", "1", "--entrada", str(f), "--salida", str(self.salida)])
        self.assertEqual(self.leer("rodi_1")["indice_carga"], 91)
        self.assertIsNone(self.leer("rodi_2")["ancho_mm"])
        self.assertTrue(self.leer("rodi_2")["errores"])

    def test_json_dict_y_lista(self):
        f = self.tmp / "a.json"
        f.write_text(json.dumps({"x1": "205/55 R16 91V 3423"}), encoding="utf-8")
        corregir.main(["--nivel", "1", "--entrada", str(f), "--salida", str(self.salida)])
        self.assertEqual(self.leer("x1")["ancho_mm"], 205)

        f.write_text(json.dumps([{"id": "x2", "texto": "195/65 R15 91H 1219"}]), encoding="utf-8")
        corregir.main(["--nivel", "1", "--entrada", str(f), "--salida", str(self.salida)])
        self.assertEqual(self.leer("x2")["ancho_mm"], 195)

    def test_un_fallo_no_para_al_resto(self):
        carpeta = self.tmp / "entrada"
        carpeta.mkdir()
        for nombre in ("a", "b", "c"):
            (carpeta / f"{nombre}.txt").write_text("205/55 R16 91V 3423", encoding="utf-8")

        real = corregir.analizar_n1

        def falla_en_b(texto, id):
            if id == "b":
                raise ValueError("boom")
            return real(texto, id=id)

        with mock.patch.object(corregir, "analizar_n1", falla_en_b):
            total, limpios = corregir.corregir(1, carpeta, self.salida)

        self.assertEqual((total, limpios), (3, 2))
        b = self.leer("b")
        self.assertIsNone(b["ancho_mm"])
        self.assertEqual(b["errores"], ["error interno: ValueError: boom"])
        self.assertEqual(self.leer("c")["ancho_mm"], 205)

    def test_ids_raros_dan_nombres_de_fichero_validos(self):
        f = self.tmp / "a.json"
        f.write_text(json.dumps({"foto 1/DI?": "205/55 R16 91V 3423"}), encoding="utf-8")
        corregir.main(["--nivel", "1", "--entrada", str(f), "--salida", str(self.salida)])
        self.assertEqual(self.leer("foto_1_DI")["id"], "foto 1/DI?")

    def test_errores_de_uso(self):
        self.assertEqual(corregir.main(["--nivel", "1", "--entrada", str(self.tmp / "no_existe"),
                                        "--salida", str(self.salida)]), 1)
        foto = self.tmp / "suelta.jpg"
        foto.write_bytes(b"x")
        self.assertEqual(corregir.main(["--nivel", "completo", "--entrada", str(foto),
                                        "--salida", str(self.salida)]), 2)


def _n3_falso(rutas, id_elemento=None, zonas=None, moneda="1eur"):
    """Sustituye a vision.n3_dibujo.analizar_n3: apunta lo que recibe y da 5 mm por zona."""
    from core.schemas import ResultadoN3
    zonas_usadas = zonas or ["interior", "centro", "exterior"][:len(rutas)]
    prof = {z: 5.0 for z in zonas_usadas}
    r = ResultadoN3(id=id_elemento, profundidad_mm=prof, confianza="alta", metodo=f"moneda_{moneda}").model_dump(mode="json")
    r["_rutas"] = [Path(x).name for x in rutas]
    r["_zonas"] = zonas
    return r


class _ConCarpeta(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.entrada = self.tmp / "entrada"
        self.entrada.mkdir()
        self.salida = self.tmp / "resultados"
        self._p = mock.patch("vision.n3_dibujo.analizar_n3", _n3_falso)
        self._p.start()

    def tearDown(self):
        self._p.stop()
        self._tmp.cleanup()

    def foto(self, *partes):
        ruta = self.entrada.joinpath(*partes)
        ruta.parent.mkdir(parents=True, exist_ok=True)
        ruta.write_bytes(b"x")
        return ruta

    def leer(self, nombre):
        return json.loads((self.salida / f"{nombre}.json").read_text(encoding="utf-8"))


class TestCorregirN3(_ConCarpeta):
    def test_fotos_sueltas_y_agrupadas_por_zona(self):
        self.foto("tres_monedas.jpg")
        for z in ("exterior", "interior", "centro"):
            self.foto(f"neum1_{z}.jpg")
        self.foto("notas.txt")
        total, _ = corregir.corregir(3, self.entrada, self.salida)
        self.assertEqual(total, 2)
        self.assertEqual(sorted(p.name for p in self.salida.iterdir()), ["neum1.json", "tres_monedas.json"])
        n1 = self.leer("neum1")
        self.assertEqual(n1["_rutas"], ["neum1_interior.jpg", "neum1_centro.jpg", "neum1_exterior.jpg"])
        self.assertEqual(n1["_zonas"], ["interior", "centro", "exterior"])
        self.assertEqual((n1["nivel"], n1["minima_mm"], n1["estado"]), (3, 5.0, "correcto"))
        self.assertIsNone(self.leer("tres_monedas")["_zonas"])  # sin zona: decide el N3

    def test_subcarpeta_por_neumatico_y_moneda(self):
        self.foto("DI", "a.jpg")
        self.foto("DI", "b.jpg")
        corregir.main(["--nivel", "3", "--entrada", str(self.entrada), "--salida", str(self.salida),
                       "--moneda", "50cent"])
        r = self.leer("DI")
        self.assertEqual((r["id"], r["_rutas"], r["_zonas"]), ("DI", ["a.jpg", "b.jpg"], None))
        self.assertEqual(r["metodo"], "moneda_50cent")

    def test_una_foto(self):
        foto = self.foto("x_centro.png")
        corregir.corregir(3, foto, self.salida)
        self.assertEqual(self.leer("x_centro")["_rutas"], ["x_centro.png"])

    def test_un_fallo_no_para_al_resto(self):
        self.foto("a.jpg")
        self.foto("b.jpg")

        def falla_en_a(rutas, id_elemento=None, **kw):
            if id_elemento == "a":
                raise RuntimeError("boom")
            return _n3_falso(rutas, id_elemento, **kw)

        with mock.patch("vision.n3_dibujo.analizar_n3", falla_en_a):
            self.assertEqual(corregir.corregir(3, self.entrada, self.salida), (2, 1))
        a = self.leer("a")
        self.assertIsNone(a["minima_mm"])
        self.assertEqual(a["errores"], ["error interno: RuntimeError: boom"])


def _n2_falso(ruta, id):
    return corregir.combinar_n2_n1({"ancho_mm": 205, "perfil_pct": 55, "llanta_pulgadas": 16,
                                    "indice_carga": 91, "codigo_velocidad": "V", "dot": {"codigo": "3423"},
                                    "texto_leido": Path(ruta).name, "confianza": {"medida": "alta"}}, id)


class TestCorregirCompleto(_ConCarpeta):
    def setUp(self):
        super().setUp()
        self._p2 = mock.patch.object(corregir, "analizar_foto_n2", _n2_falso)
        self._p2.start()

    def tearDown(self):
        self._p2.stop()
        super().tearDown()

    def test_cuatro_neumaticos(self):
        for pos in ("DI", "DD"):
            self.foto(pos, "flanco.jpg")
            for z in ("interior", "centro", "exterior"):
                self.foto(pos, f"{z}.jpg")
        self.foto("TI", "IMG_1.jpg")  # sin "flanco": es la única sin zona
        self.foto("TI", "banda_centro.jpg")
        self.foto("TD", "flanco.jpg")  # sin banda

        total, limpios = corregir.corregir("completo", self.entrada, self.salida)
        self.assertEqual((total, limpios), (4, 3))

        di = self.leer("DI")
        self.assertEqual(di["nivel"], "completo")
        self.assertEqual((di["flanco"]["nivel"], di["flanco"]["ancho_mm"], di["flanco"]["dot"]), (2, 205, "3423"))
        self.assertEqual(di["flanco"]["texto_leido"], "flanco.jpg")
        self.assertEqual(di["banda"]["_rutas"], ["interior.jpg", "centro.jpg", "exterior.jpg"])
        self.assertEqual((di["minima_mm"], di["estado"], di["errores"]), (5.0, "correcto", []))

        ti = self.leer("TI")
        self.assertEqual(ti["flanco"]["texto_leido"], "IMG_1.jpg")
        self.assertEqual((ti["banda"]["_rutas"], ti["banda"]["_zonas"]), (["banda_centro.jpg"], ["centro"]))

        td = self.leer("TD")
        self.assertEqual(td["flanco"]["ancho_mm"], 205)  # el flanco se lee aunque falte la banda
        self.assertIsNone(td["minima_mm"])
        self.assertIn("Faltan las fotos de la banda (interior, centro, exterior).", td["errores"])

    def test_flanco_ambiguo(self):
        self.foto("DI", "a.jpg")
        self.foto("DI", "b.jpg")
        self.foto("DI", "interior.jpg")
        corregir.corregir("completo", self.entrada, self.salida)
        r = self.leer("DI")
        self.assertIsNone(r["flanco"]["ancho_mm"])
        self.assertEqual(r["banda"]["_rutas"], ["interior.jpg"])
        self.assertTrue(any("flanco" in e for e in r["errores"]))

    def test_carpeta_de_un_solo_neumatico_y_fallo_del_n2(self):
        self.foto("flanco_DI.jpg")
        self.foto("DI_exterior.jpg")

        def revienta(ruta, id):
            raise ValueError("sin Gemini")

        with mock.patch.object(corregir, "analizar_foto_n2", revienta):
            corregir.corregir("completo", self.entrada, self.salida)
        r = self.leer("entrada")
        self.assertEqual(r["flanco"]["errores"], ["error interno: ValueError: sin Gemini"])
        self.assertEqual(r["banda"]["minima_mm"], 5.0)  # la banda sigue aunque falle el flanco


if __name__ == "__main__":
    unittest.main()
