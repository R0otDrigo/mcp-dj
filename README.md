# mcp-dj

**Controla tu software de DJ con IA.** Servidor [MCP](https://modelcontextprotocol.io) para **Mixxx** y **VirtualDJ**, con un DJ automático que elige la siguiente canción por BPM, tonalidad y energía, y la mezcla con transiciones variadas. Incluye un panel web con chat para hablar con la IA que mezcla (Claude, un modelo local o sin IA).

## Instalación rápida (Windows)

Abre **PowerShell** y pega:

```powershell
irm https://raw.githubusercontent.com/TU_USUARIO/mcp-dj/main/install.ps1 | iex
```

Instala [uv](https://docs.astral.sh/uv/) si falta, instala mcp-dj con su propio Python y abre el asistente `mcp-dj setup`, que te pregunta antes de cada cambio:

1. qué programa usas (Mixxx, VirtualDJ o el simulador),
2. copia el mapeo de Mixxx o el plugin gratuito de VirtualDJ,
3. agrega mcp-dj a Claude Desktop y a Claude Code.

Linux / macOS:

```sh
curl -LsSf https://raw.githubusercontent.com/TU_USUARIO/mcp-dj/main/install.sh | sh
```

Después:

```powershell
mcp-dj doctor     # comprueba la conexión con Mixxx / VirtualDJ
mcp-dj web        # panel con chat en http://127.0.0.1:8765
mcp-dj analyze    # (opcional) energía, primer beat, intro y outro con librosa
```

Para Mixxx también necesitas [loopMIDI](https://www.tobias-erichsen.de/software/loopmidi.html) con un puerto llamado `MCP Bridge`. Guía completa paso a paso: [docs/INSTALACION-WINDOWS.md](docs/INSTALACION-WINDOWS.md).

<details>
<summary>Sin instalar nada (uvx) o con pip</summary>

En `claude_desktop_config.json`:

```json
{ "mcpServers": { "mcp-dj": { "command": "uvx",
  "args": ["--from", "mcp-dj[all] @ https://github.com/TU_USUARIO/mcp-dj/archive/refs/heads/main.zip", "mcp-dj", "serve", "--web"] } } }
```

Con pip, dentro de la carpeta del repo: `pip install -e ".[all]"` y luego `mcp-dj setup`.
</details>

## Qué hace

- **Lee toda tu librería**: BPM, tonalidad (en Camelot), duración, género, rating, cue points, intro y outro, desde la base de Mixxx (`mixxxdb.sqlite`), la de VirtualDJ (`database.xml`) o carpetas con tags.
- **Mejora los datos** con análisis open source (librosa): energía 1-10, loudness, primer beat, fin de intro e inicio de outro.
- **Controla todo**: decks, mixer, EQ, filtro, loops, hot cues, efectos, sync, freno, spinback y stems (VirtualDJ).
- **Recomienda** la siguiente canción: tempo (también a medio o doble tempo), tonalidad compatible, curva de energía (`warmup`, `peak`, `cooldown`, `wave`, `steady`) y género.
- **Mezcla solo** con 10 estilos de transición que se alternan para no sonar monótono.
- **Pocas fichas (tokens)**: cada herramienta responde con unas líneas de texto, no con volcados JSON.

```
Mixxx xf+0.00
A: PLAY Demo Perreo - Noche de Calor | 95.0bpm 8A | 0:19/1:15 (-0:56)
B: stop Demo Perreo - Dembow Arequipa | 96.0bpm 9A | -:--/1:15 (-1:15)
autopilot ON (ready) flow=peak | next: ... via bass_swap at 64s
```

### Herramientas MCP

| Herramienta | Para qué |
|---|---|
| `dj_status` | Decks, mixer y automix en pocas líneas |
| `dj_deck` | Un deck: volumen, EQ, filtro, bpm, play, sync, loops, hot cues, freno, stems (con fundido opcional) |
| `dj_mixer` | Crossfader y volumen master |
| `dj_fx` | Unidades de efectos |
| `dj_library` | Buscar: texto y filtros `bpm:90-100 key:8A genre:salsa energy:6-9` |
| `dj_track` | Todos los datos de una canción |
| `dj_load` | Cargar una canción en un deck |
| `dj_suggest` | Mejores siguientes canciones, con la razón |
| `dj_transition` | Mezclar ahora con un estilo |
| `dj_autopilot` | DJ automático: on/off, mezclar ya, cola, flujo, géneros, estilos |
| `dj_analyze` | Analizar la librería con librosa |
| `dj_raw` | Avanzado: cualquier control de Mixxx o VDJScript |

### Estilos de transición

`blend` (EQ larga con cambio de bajos) · `bass_swap` · `filter` (pasa-altos / pasa-bajos) · `echo_out` · `loop_roll` (1 → 1/8 de beat) · `brake` · `spinback` · `cut` (corte en la frase) · `drop_swap` · `stem_swap` (voz de una sobre la instrumental de otra; solo VirtualDJ). Entre géneros latinos se usan más cortes, ecos y cambios de bajos; si el tempo cambia más de 8 % se usan estilos que no necesitan sync. Nunca repite los dos últimos.

## Cómo se conecta con cada programa

```
Claude / tu IA ──MCP──► mcp-dj ──► Mixxx      : SysEx por loopMIDI ↔ script MCP_Bridge.js (mapeo de controlador)
                          │   └──► VirtualDJ  : HTTP local ↔ plugin "MCP Bridge" (gratis, de este repo)
                          │                     o el plugin oficial "Network Control" (licencia Pro)
                          └── panel web + chat (127.0.0.1:8765)
```

- **Mixxx** no tiene API externa, pero sus mapeos de controlador son JavaScript con acceso a todos los controles. `MCP_Bridge.js` actúa como una controladora virtual y convive con tu controladora física. Para cargar una canción, mcp-dj escribe en el buscador de Mixxx (`location:"archivo"`), porque Mixxx no deja cargar por ruta desde un script.
- **VirtualDJ** se maneja con VDJScript. Su plugin oficial *Network Control* pide licencia Pro, así que este repo trae **su propio plugin** (`vdj_plugin/`, C++ con el SDK público de VirtualDJ) que abre el mismo tipo de servidor HTTP local. Se carga como efecto master. Detalles: [docs/VIRTUALDJ.md](docs/VIRTUALDJ.md).

## El chat

En `mcp-dj web` (o `mcp-dj serve --web` junto a Claude) eliges en **Ajustes de la IA**:

- **Sin IA**: órdenes cortas (`estado`, `sugiere`, `pon dembow en B`, `mezcla eco`, `automix on`, `flujo peak`, `solo cumbia`). Gratis.
- **Claude**: SDK oficial `anthropic`, modelo `claude-opus-5-6` por defecto, con el respaldo automático del servidor activado (`fallbacks="default"`). Claude Opus 5.6 requiere retención de datos de 30 días. Credenciales: `ant auth login   # o define ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart`, o pega una API key en el panel (se guarda solo en tu navegador).
- **Modelo local**: Ollama o LM Studio (endpoint compatible con OpenAI), por ejemplo `qwen2.5:7b`.

## Estado: qué está probado

| Parte | Estado |
|---|---|
| Mixxx 2.4 real (Linux, sin pantalla ni tarjeta de sonido): mapeo, carga, transiciones, automix | Probado |
| Servidor MCP por stdio con el cliente oficial `mcp` | Probado |
| Análisis librosa (BPM, tonalidad, primer beat) en pistas sintéticas | Probado |
| Plugin de VirtualDJ: servidor HTTP (compilado para Linux con un host falso) y orden interno de la DLL comparado con el de MSVC | Probado |
| Backend de VirtualDJ contra un simulador del protocolo | Probado |
| Instalador `uv tool install` y asistente `mcp-dj setup` (en Linux) | Probado |
| Windows: loopMIDI, envío de teclas a Mixxx, Mixxx 2.6, `install.ps1` | **Sin probar** |
| El plugin dentro de VirtualDJ real (y si la edición gratis lo carga) | **Sin probar** |
| Llamadas reales a Claude o a un modelo local desde el chat | **Sin probar** |

Si lo pruebas en Windows o VirtualDJ, abre un issue con lo que pasó.

## Desarrollo

```bash
pip install -e ".[all,dev]"
pytest                       # 22 tests
sh vdj_plugin/build.sh       # recompila MCPBridgeVDJ.dll (MinGW-w64)
```

Probar con Mixxx en Linux sin MIDI (como en los tests de integración): compila `tools/portmidi_shim/pmshim.c` como `libportmidi.so.0`, abre Mixxx con `LD_LIBRARY_PATH` apuntando ahí y usa `[mixxx] transport = "shim"`.

Estructura: `mcpdj/backends/` (mixxx, virtualdj, sim) · `mcpdj/mixxx_bridge/` (mapeo de Mixxx) · `vdj_plugin/` (plugin de VirtualDJ) · `mcpdj/automix/` (selector, transiciones, motor) · `mcpdj/tools.py` (herramientas) · `mcpdj/web.py` (panel) · `mcpdj/analysis.py` (librosa) · `mcpdj/setup_wizard.py` (asistente).

## Licencia

[MIT](LICENSE). Mixxx y VirtualDJ son marcas de sus dueños; este proyecto no está afiliado a ellos.
