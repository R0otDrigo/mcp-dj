"""Pasa la música por el oído de dj-auto (Beat This!) sin escribir nada en su carpeta."""
import sys
from pathlib import Path

from dj_auto import config
from dj_auto.proceso import analizar, reunir

cfg = config.cargar()
demo = Path("/data/demo")
fuentes = [] if any(Path("/musica").iterdir()) else [{"ruta": str(demo), "genero": None}]
r = analizar(cfg, perfil_pedido="medio" if "--completa" in sys.argv else "basico", repetir="--repetir" in sys.argv, archivos=reunir(cfg, fuentes),
             completa="--completa" in sys.argv)
raise SystemExit(1 if r["errores"] and not (r["analizadas"] or r["listas"]) else 0)
