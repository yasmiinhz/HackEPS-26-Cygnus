# Rodi Vision

## Estructura

```
core/           # P1: modelos de datos, tablas, reglas, semáforo
  schemas.py    #     modelos pydantic de TODOS los contratos
  n1_parser.py
  n4_informe.py
vision/
  n2_flanco.py  # P2
  n3_dibujo.py  # P3
  n5_360.py     # P4
api/main.py     # FastAPI: endpoints de la app
web/            # P4: app móvil (HTML/JS)
templates/      # informe cliente (N4) y ficha de taller (N5)
corregir.py     # script de corrección (P1)
eval/           # scripts de evaluación con nuestros datos
data/           # datos de Rodi, NO se sube a GitHub (.gitignore)
```

`data/` no viene con el clon: cada uno tiene que copiarla en la raíz del repo.

## N3 · Profundidad del dibujo (P3)

`vision/n3_dibujo.py` → `analizar_n3(rutas_img, id_elemento=None, zonas=None) -> dict` (contrato `ResultadoN3`).

**Método (plan A, `moneda_1eur`).** La moneda de 1 € (23,25 mm) se mete de canto en la ranura. La goma
del taco de delante tapa la parte hundida, así que `profundidad = 23,25 − altura visible`. Se detecta la
moneda (Hough + manchas claras, borde fino con rayos radiales + RANSAC, elipse si la foto está algo
inclinada) y la línea de la goma sobre la moneda (columna a columna + RANSAC). Como
`profundidad = 11,625 · (1 − d/R)` (d = distancia centro→línea, R = radio en esa dirección), no hace falta
la escala en px/mm. Corrección de sesgo opcional en `vision/n3_calibracion.json` (`eval/n3.py --calibrar`).
Todo en CPU, sin servicios de IA externos.

### Protocolo de fotos N3

1. Mete una moneda de 1 € **de canto** hasta el fondo de la ranura, y haz la foto **de frente a la cara de la moneda**, con el móvil a la altura de la banda (ni desde arriba ni desde abajo) y recto.
2. Buena luz, sin sombras fuertes ni reflejos sobre la moneda, móvil quieto (toca la pantalla sobre la moneda para enfocar). La moneda debe ocupar al menos 1/5 del ancho de la foto.

```
        móvil a la altura de la banda, de frente
                       [ 📱 ]
                         │
                         ▼
              ╭───────────────╮
             ╱   cara de la    ╲     ← parte visible de la moneda
            │     moneda 1 €    │
   ═════════╪═══════════════════╪═════════  ← borde del taco (superficie de la goma)
   ▓▓▓▓▓▓▓▓▓│░░░░░░░░░░░░░░░░░░░│▓▓▓▓▓▓▓▓▓
   ▓ taco  ▓ ╲ parte hundida  ╱  ▓ taco  ▓     profundidad = 23,25 mm − altura visible
   ▓▓▓▓▓▓▓▓▓  ╰───────────────╯  ▓▓▓▓▓▓▓▓▓
   ▓▓▓▓▓▓▓▓▓▓▓▓ fondo de la ranura ▓▓▓▓▓▓▓
```

Cuántas fotos y qué zona es cada una:

| Fotos | Qué se mide |
|---|---|
| 3 | En orden: interior (hacia el centro del coche), centro, exterior. Una moneda por foto. |
| 2 | Foto 1 = interior, foto 2 = exterior. El centro queda `null` con su aviso. |
| 1 con 3 monedas | De **izquierda a derecha en la foto**: interior, centro, exterior. |
| 1 con 1 moneda | Se asigna a `centro`; interior y exterior quedan `null`. |
| 1 con 2 monedas | Error: no se sabe qué zona falta. |

Si la app sabe la zona de cada foto, puede pasarla: `analizar_n3(fotos, zonas=["exterior"])`.

**Moneda de 50 céntimos.** También vale una de 50 céntimos (24,25 mm, toda dorada), con el mismo protocolo:
`analizar_n3(fotos, moneda="50cent")` → `metodo: "moneda_50cent"`. Hay que indicar qué moneda se ha usado: si
se mide una de 50 céntimos como si fuera de 1 €, la profundidad sale un ~4 % más baja (−0,3 mm con 8 mm).
Todas las fotos de una misma llamada deben llevar la misma moneda.

**Control de calidad** (umbrales al principio del módulo): foto oscura/quemada, borrosa (anchura del borde
de la moneda en mm), moneda no encontrada, muy pequeña, muy inclinada, varias monedas ambiguas, moneda
entera (no metida en la ranura), línea de la goma ambigua o medida fuera de rango → la zona va a `null` y se
pide repetir la foto en `errores`. Las señales intermedias bajan la `confianza` (alta/media/baja).

**Uso por línea de comandos:**
`python -m vision.n3_dibujo foto_int.jpg foto_cen.jpg foto_ext.jpg --id neum_DI [--moneda 50cent] [--depurar carpeta/]`
(`--depurar` guarda las fotos con la moneda y la línea dibujadas).

**Evaluación:** fotos en `data/n3/` y medidas del profundímetro en `eval/n3_gt.csv` (`foto,zona,mm`), y
`python eval/n3.py` da MAE global y por zona, error máximo, sesgo, % ≤ 0,5 mm y ≤ 1 mm, rechazadas y las 5
peores. `python eval/n3_sintetico.py` crea fotos **SINTÉTICAS** en `data/n3_sintetico/`, solo para probar el
pipeline (no sirven para calibrar). Tests: `python -m pytest tests/test_n3.py`.
