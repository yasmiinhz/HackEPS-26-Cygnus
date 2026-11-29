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
        self.assertEqual(corregir.main(["--nivel", "3", "--entrada", str(self.tmp),
                                        "--salida", str(self.salida)]), 2)


if __name__ == "__main__":
    unittest.main()
