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
