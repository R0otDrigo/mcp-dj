# Laboratorio aislado

Mixxx real, mcp-dj y el análisis de dj-auto en un contenedor Podman sin root. Del sistema solo ve, en modo lectura, los dos repos y la carpeta de música. Los puertos quedan en 127.0.0.1. Con sonido también usa el audio y la pantalla del escritorio.

```sh
djlab up             # arranca en silencio, para probar
djlab up --sonido    # suena por los parlantes y evita que la laptop se suspenda
djlab analizar       # compás con dj-auto y energía con librosa, para la música nueva
djlab probar         # mezcla de verdad por MCP y mide compases y silencios
djlab bajar Salsa lista.txt   # audio de enlaces (uno por línea) a Music/DJ/Salsa, con yt-dlp; solo música que tengas derecho a usar
djlab escritorio     # lo normal: con sonido y en ventanas del escritorio; al cerrar las dos se apaga todo
djlab ventana        # la ventana de dj-auto en el navegador (puerto 6081); separa antes los instrumentos de lo nuevo
djlab grabar 60      # guarda un minuto de lo que suena
djlab test | logs | stop | borrar
```

La música va en `~/Music/DJ`, con una carpeta por género. Si está vacía usa pistas sintéticas. Después de agregar música: `djlab up` y `djlab analizar`. Otra carpeta: `DJLAB_MUSICA=/ruta djlab up`.

Conectar Claude Code: `claude mcp add -s user mcp-dj -- ~/.local/bin/djlab mcp`. La música corre en el contenedor, así que cerrar Claude no la detiene.

Los votos van en los dos sentidos: lo que votas en la ventana de dj-auto cambia lo que elige Mixxx, y al revés. Todo queda en el volumen del laboratorio; la carpeta de dj-auto no se toca. Los dos suenan por la misma salida: pausa uno para oír el otro.
