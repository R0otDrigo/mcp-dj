# mcp-dj

Servidor [MCP](https://modelcontextprotocol.io) para manejar Mixxx y VirtualDJ con una IA. Trae un DJ automático que elige la siguiente canción por BPM, tonalidad y energía y la mezcla con distintas transiciones, y un panel web con chat.

Funciona con la IA que prefieras. Cualquier app compatible con MCP (Claude, Cursor, VS Code, Gemini CLI, LM Studio y otras) ve las herramientas `dj_*`. El chat del panel habla con Claude, OpenAI, Gemini, OpenRouter, Groq, DeepSeek, Mistral, xAI, modelos locales con Ollama o LM Studio, o cualquier servidor compatible con la API de OpenAI. También tiene un modo sin IA.

![Mixxx en plena mezcla: el automix sube la canción de la derecha y le cambia el bajo](docs/img/mixxx.png)

![El panel web: qué suena, automix, momento del evento y votos](docs/img/panel.png)

<sub>Las dos fotos son del [laboratorio](lab/README.md), con las canciones sintéticas que trae el repo.</sub>

## Instalación rápida (Windows)

Abre PowerShell y pega:

```powershell
irm https://raw.githubusercontent.com/R0otDrigo/mcp-dj/main/install.ps1 | iex
```

El script instala [uv](https://docs.astral.sh/uv/) si no lo tienes, instala mcp-dj con su propio Python y abre el asistente `mcp-dj setup`. El asistente pregunta antes de cada cambio: qué programa usas (Mixxx, VirtualDJ o el simulador), copia el mapeo de Mixxx o el plugin gratuito de VirtualDJ, y registra mcp-dj en las apps de IA que encuentre en tu PC.

En Linux o macOS:

```sh
curl -LsSf https://raw.githubusercontent.com/R0otDrigo/mcp-dj/main/install.sh | sh
```

Después:

```powershell
mcp-dj doctor     # comprueba la conexión con Mixxx / VirtualDJ
mcp-dj web        # panel con chat en http://127.0.0.1:8765
mcp-dj analyze    # (opcional) energía, primer beat, intro y outro con librosa
```

Para Mixxx también necesitas [loopMIDI](https://www.tobias-erichsen.de/software/loopmidi.html) con un puerto llamado `MCP Bridge`. La guía paso a paso está en [docs/INSTALACION-WINDOWS.md](docs/INSTALACION-WINDOWS.md).

<details>
<summary>Sin instalar nada (uvx) o con pip</summary>

En la configuración MCP de tu app (por ejemplo `claude_desktop_config.json` o `~/.cursor/mcp.json`):

```json
{ "mcpServers": { "mcp-dj": { "command": "uvx",
  "args": ["--from", "mcp-dj[all] @ https://github.com/R0otDrigo/mcp-dj/archive/refs/heads/main.zip", "mcp-dj", "serve", "--web"] } } }
```

Con pip, dentro de la carpeta del repo: `pip install -e ".[all]"` y luego `mcp-dj setup`.
</details>

## Conectarlo a tu app de IA

mcp-dj es un servidor MCP por stdio. El comando es `mcp-dj serve --web` y sirve para cualquier app que hable MCP. `mcp-dj setup` lo agrega solo a Claude Desktop, Cursor, Windsurf, Gemini CLI, LM Studio, Claude Code y Codex CLI si están instalados.

| App | Dónde va |
|---|---|
| Claude Desktop | `claude_desktop_config.json`, clave `mcpServers` |
| Cursor | `~/.cursor/mcp.json`, clave `mcpServers` |
| Windsurf | `~/.codeium/windsurf/mcp_config.json`, clave `mcpServers` |
| Gemini CLI | `~/.gemini/settings.json`, clave `mcpServers` |
| LM Studio | `~/.lmstudio/mcp.json`, clave `mcpServers` |
| VS Code (Copilot, modo agente) | `.vscode/mcp.json`, clave `servers` con `"type": "stdio"` |
| Claude Code | `claude mcp add mcp-dj -- mcp-dj serve --web` |
| Codex CLI | `codex mcp add mcp-dj -- mcp-dj serve --web` |

Con `--web` el panel arranca en el mismo proceso, así la app de IA y el panel controlan el mismo automix.

Para un evento, deja `mcp-dj web` encendido y conecta la IA con `mcp-dj serve --attach`: así cerrar la app de IA no detiene la música.

## Qué hace

- Lee tu librería desde la base de Mixxx (`mixxxdb.sqlite`), la de VirtualDJ (`database.xml`) o carpetas con tags: BPM, tonalidad en notación Camelot, duración, género, rating, cue points, intro y outro.
- Completa los datos con librosa: energía de 1 a 10, loudness, primer beat, fin de la intro e inicio del outro.
- Controla decks, mixer, EQ, filtro, loops, hot cues, efectos, sync, freno, spinback y, en VirtualDJ, stems.
- Recomienda la siguiente canción según el tempo (también a medio o doble tempo), una tonalidad compatible, la curva de energía (`warmup`, `peak`, `cooldown`, `wave`, `steady`) y el género.
- Tiene momentos para eventos: `recepcion`, `cena`, `vals`, `fiesta`, `hora_loca` y `cierre`.
- Aprende de tus votos con `dj_vote`. Si también usas dj-auto, reutiliza sus votos y su análisis de compases (`[djauto] folder` en `config.toml`). Con `teach = true`, tus votos también se suman a la memoria de dj-auto.
- Mezcla solo con 11 estilos de transición que va alternando.
- Gasta pocos tokens: cada herramienta responde con unas pocas líneas de texto en vez de volcar JSON.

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
| `dj_library` | Buscar por texto y filtros como `bpm:90-100 key:8A genre:salsa energy:6-9` |
| `dj_track` | Todos los datos de una canción |
| `dj_load` | Cargar una canción en un deck |
| `dj_suggest` | Las mejores siguientes canciones, con la razón |
| `dj_transition` | Mezclar ahora con un estilo |
| `dj_autopilot` | DJ automático: encender o apagar, mezclar ya, cola, flujo, géneros, estilos, momento del evento |
| `dj_vote` | Votar el último cambio (`good`, `bad`, `bad_pair`) o vetar una canción (`never`) |
| `dj_analyze` | Analizar la librería con librosa |
| `dj_raw` | Avanzado: cualquier control de Mixxx o VDJScript |

### Estilos de transición

`blend` (EQ larga con cambio de bajos) · `bass_swap` · `filter` (pasa-altos o pasa-bajos) · `echo_out` · `loop_roll` (de 1 a 1/8 de beat) · `brake` · `spinback` · `cut` (corte en la frase) · `drop_swap` · `fade` (fundido sin sincronizar, para cenas y valses) · `stem_swap` (la voz de una sobre la instrumental de otra, solo VirtualDJ).

Entre géneros latinos usa más cambios de bajos, ecos y mezclas largas. Si el tempo cambia más de un 8 %, elige estilos que no necesitan sync. Nunca repite ninguno de los dos últimos estilos.

## Cómo se conecta con cada programa

```
tu IA ──MCP──► mcp-dj ──► Mixxx      : SysEx por loopMIDI ↔ script MCP_Bridge.js (mapeo de controlador)
                 │   └──► VirtualDJ  : HTTP local ↔ plugin "MCP Bridge" (gratis, de este repo)
                 │                     o el plugin oficial "Network Control" (licencia Pro)
                 └── panel web + chat (127.0.0.1:8765)
```

Mixxx no tiene API externa, pero sus mapeos de controlador son JavaScript y pueden tocar todos los controles. `MCP_Bridge.js` hace de controladora virtual y convive con tu controladora física. Mixxx no deja cargar una canción por ruta desde un script, así que mcp-dj escribe en su buscador (`location:"archivo"`).

VirtualDJ se maneja con VDJScript. Su plugin oficial Network Control pide licencia Pro, por eso este repo trae su propio plugin (`vdj_plugin/`, en C++ con el SDK público de VirtualDJ), que abre el mismo tipo de servidor HTTP local. Se carga como efecto master. Los detalles están en [docs/VIRTUALDJ.md](docs/VIRTUALDJ.md).

## El chat del panel

Abre `mcp-dj web` (o `mcp-dj serve --web` si lo usas junto a una app de IA) y elige el proveedor en Ajustes de la IA. La API key que pegues ahí se guarda solo en tu navegador.

| Proveedor | Qué necesitas |
|---|---|
| Sin IA | Nada. Entiende órdenes cortas como `estado`, `sugiere`, `pon dembow en B`, `mezcla eco`, `automix on`, `flujo peak` o `solo cumbia`. |
| Claude | El SDK oficial `anthropic` (incluido en `[all]`). Usa `claude-opus-5-6` por defecto, con el respaldo automático del servidor activado (`fallbacks="default"`); ese modelo requiere retención de datos de 30 días. Credenciales: `ant auth login` ([CLI `ant`](https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart)), la variable `ANTHROPIC_API_KEY` o la key pegada en el panel. |
| OpenAI, Gemini, OpenRouter, Groq, DeepSeek, Mistral, xAI | El nombre de un modelo que use herramientas (function calling) y tu API key, en el panel o en `OPENAI_API_KEY`, `GEMINI_API_KEY`, `OPENROUTER_API_KEY`, `GROQ_API_KEY`, `DEEPSEEK_API_KEY`, `MISTRAL_API_KEY` o `XAI_API_KEY`. |
| Ollama, LM Studio | El servidor local encendido. En Ollama, si no escribes modelo, usa `qwen2.5:7b`. |
| Otro | Cualquier servidor compatible con la API de OpenAI (vLLM, llama.cpp, un proxy propio): pon su URL y el modelo. Este modo nunca lee las variables de entorno de otros proveedores. |

Estos proveedores, menos Claude, usan la API de chat de OpenAI con la librería estándar de Python, así que no hace falta instalar ningún paquete extra. También puedes dejarlo fijo en `config.toml`:

```toml
[chat]
provider = "gemini"        # anthropic | openai | gemini | openrouter | groq | deepseek | mistral | xai | ollama | lmstudio | custom | none
model = "nombre-del-modelo"
base_url = ""              # vacío = la URL del proveedor
api_key_env = ""           # vacío = la variable habitual del proveedor
```

## Qué está probado

| Parte | Estado |
|---|---|
| Mixxx 2.5 real en un contenedor ([lab/](lab/README.md)): carga con música sonando, compases alineados, eco, vuelta tras una caída | Probado con pistas sintéticas |
| Mixxx 2.4 real (Linux, sin pantalla ni tarjeta de sonido): mapeo, carga, transiciones, automix | Probado |
| Servidor MCP por stdio con el cliente oficial `mcp` | Probado |
| Análisis con librosa (BPM, tonalidad, primer beat) en pistas sintéticas | Probado |
| Plugin de VirtualDJ: servidor HTTP (compilado para Linux con un host falso) y orden interno de la DLL comparado con el de MSVC | Probado |
| Backend de VirtualDJ contra un simulador del protocolo | Probado |
| Chat con proveedores compatibles con OpenAI contra un servidor falso: herramientas, errores de clave, variables de entorno | Probado |
| Instalador `uv tool install` y asistente `mcp-dj setup` (en Linux), registro en Claude Desktop, Cursor y Gemini CLI con carpetas de prueba | Probado |
| Windows: loopMIDI, envío de teclas a Mixxx, Mixxx 2.6, `install.ps1` | Sin probar |
| El plugin dentro de VirtualDJ real, y si la edición gratis lo carga | Sin probar |
| Llamadas reales a Claude, OpenAI, Gemini u otro proveedor, o a un modelo local, desde el chat | Sin probar |

Si lo pruebas en Windows, en VirtualDJ o con algún proveedor, abre un issue contando qué pasó.

## Desarrollo

```bash
pip install -e ".[all,dev]"
pytest
sh vdj_plugin/build.sh       # recompila MCPBridgeVDJ.dll (MinGW-w64)
```

Para probar con Mixxx en Linux sin MIDI, como en los tests de integración, compila `tools/portmidi_shim/pmshim.c` como `libportmidi.so.0`, abre Mixxx con `LD_LIBRARY_PATH` apuntando ahí y usa `[mixxx] transport = "shim"`.

Estructura: `mcpdj/backends/` (mixxx, virtualdj, sim) · `mcpdj/mixxx_bridge/` (mapeo de Mixxx) · `vdj_plugin/` (plugin de VirtualDJ) · `mcpdj/automix/` (selector, transiciones, motor) · `mcpdj/tools.py` (herramientas) · `mcpdj/chat.py` y `mcpdj/chat_openai.py` (chat y proveedores) · `mcpdj/web.py` (panel) · `mcpdj/analysis.py` (librosa) · `mcpdj/setup_wizard.py` (asistente).

## Licencia

[MIT](LICENSE). Mixxx y VirtualDJ son marcas de sus dueños; este proyecto no está afiliado a ellos.
