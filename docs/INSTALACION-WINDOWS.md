# Instalación en Windows, paso a paso

**Atajo:** en PowerShell, `irm https://raw.githubusercontent.com/R0otDrigo/mcp-dj/main/install.ps1 | iex` hace los pasos 3 a 7 por ti (con `mcp-dj setup`, que pregunta antes de cada cambio). Esta guía explica lo mismo a mano.

Probado en Linux con Mixxx real; en Windows los pasos siguen la documentación de cada programa pero no los pude ejecutar. Si algo falla, `mcp-dj doctor` dice en qué parte está el problema.

## 1. Programas que necesitas

1. **Python 3.12** (o 3.11 / 3.13) desde https://www.python.org/downloads/windows/. En el instalador marca **"Add python.exe to PATH"**.
2. **Mixxx 2.6** desde https://mixxx.org/download/ (gratis).
3. **loopMIDI** desde https://www.tobias-erichsen.de/software/loopmidi.html (gratis). Crea el cable MIDI virtual entre mcp-dj y Mixxx.
4. Opcional: **VirtualDJ** si también lo vas a usar (ver la sección 9).

## 2. Crear el puerto MIDI virtual

1. Abre loopMIDI.
2. En "New port-name" escribe exactamente `MCP Bridge` y pulsa **+**.
3. Déjalo abierto (o márcalo para que arranque con Windows desde el icono de la bandeja).

## 3. Instalar mcp-dj

Lo más fácil es el atajo de arriba, o dentro de la carpeta del repo: `.\install.ps1`. A mano, abre **PowerShell** en la carpeta `mcp-dj` (la que tiene `pyproject.toml`):

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -e ".[all]"
```

`[all]` instala también el análisis (librosa) y el SDK de Claude. Las demás IAs no necesitan paquetes extra. Si solo quieres lo básico: `pip install -e .`

Si PowerShell no deja activar el entorno: `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`.

## 4. Instalar el mapeo en Mixxx

```powershell
mcp-dj install-mapping
```

Copia `MCP_Bridge.midi.xml` y `MCP_Bridge.js` a `%LOCALAPPDATA%\Mixxx\controllers`.

Luego en Mixxx:

1. **Opciones > Preferencias > Controladores**.
2. Elige **MCP Bridge** en la lista de la izquierda (aparece porque loopMIDI está abierto).
3. En "Cargar mapeo" elige **MCP Bridge**, marca **Habilitado** y pulsa **Aplicar**.
4. Tu controladora física sigue funcionando con su propio mapeo al mismo tiempo.

Recomendado en Mixxx:

- Carga **Echo** en la unidad de efectos 1 (para el estilo `echo_out`). Si usas otra unidad, cámbiala en `fx_echo_unit`.
- Ten tu música agregada a la biblioteca de Mixxx y analizada (Mixxx calcula BPM y tonalidad al cargar o desde la vista "Analizar").

## 5. Configuración

```powershell
mcp-dj config
```

Muestra dónde está `config.toml` (normalmente `%APPDATA%\mcp-dj\config.toml`). Lo normal es no tocar nada: `program = "mixxx"`, `midi_port = "MCP Bridge"` y la base de Mixxx se busca sola en `%LOCALAPPDATA%\Mixxx\mixxxdb.sqlite`.

## 6. Comprobar que todo conecta

Con Mixxx abierto:

```powershell
mcp-dj doctor
```

Debe decir `program connection: OK` y mostrar tus decks. Si dice `MIDI port 'MCP Bridge' not found`, revisa loopMIDI. Si dice `NOT CONNECTED`, revisa que el mapeo esté habilitado en Mixxx.

Análisis extra de la librería (energía, primer beat, intro y outro). Tarda unos segundos por canción y corre en todos tus núcleos:

```powershell
mcp-dj analyze
```

## 7. Conectar con tu app de IA

`mcp-dj setup` ya registra el servidor en las apps que encuentre: Claude Desktop, Cursor, Windsurf, Gemini CLI, LM Studio, Claude Code y Codex CLI. Si prefieres hacerlo a mano, o usas otra app con MCP, estos son los pasos.

### Claude Desktop, Cursor, Windsurf, Gemini CLI o LM Studio

Todas usan el mismo bloque JSON; solo cambia el archivo:

| App | Archivo |
|---|---|
| Claude Desktop | `%APPDATA%\Claude\claude_desktop_config.json` (Configuración > Desarrollador > Editar configuración) |
| Cursor | `%USERPROFILE%\.cursor\mcp.json` |
| Windsurf | `%USERPROFILE%\.codeium\windsurf\mcp_config.json` |
| Gemini CLI | `%USERPROFILE%\.gemini\settings.json` |
| LM Studio | `%USERPROFILE%\.lmstudio\mcp.json` |

Agrega esto con tu ruta real (si el archivo ya tiene otros servidores, añade solo la entrada `mcp-dj`):

```json
{
  "mcpServers": {
    "mcp-dj": {
      "command": "C:\\Users\\TU_USUARIO\\mcp-dj\\.venv\\Scripts\\mcp-dj.exe",
      "args": ["serve", "--web"]
    }
  }
}
```

Reinicia la app. Verás las herramientas `dj_*`. Prueba: "mira qué está sonando y recomiéndame la siguiente".

### Claude Code y Codex CLI

```powershell
claude mcp add mcp-dj -- C:\Users\TU_USUARIO\mcp-dj\.venv\Scripts\mcp-dj.exe serve --web
```

```powershell
codex mcp add mcp-dj -- C:\Users\TU_USUARIO\mcp-dj\.venv\Scripts\mcp-dj.exe serve --web
```

### VS Code (modo agente de Copilot) y otras

En VS Code, crea `.vscode\mcp.json` en tu carpeta de trabajo (o usa *MCP: Add Server*):

```json
{ "servers": { "mcp-dj": { "type": "stdio",
  "command": "C:\\Users\\TU_USUARIO\\mcp-dj\\.venv\\Scripts\\mcp-dj.exe", "args": ["serve", "--web"] } } }
```

Cualquier otra app con MCP (Zed, Continue, ...) sirve igual: es un servidor stdio con ese comando y los argumentos `serve --web`.

`--web` abre además el panel en http://127.0.0.1:8765 dentro del mismo proceso, así la IA y el panel ven el mismo automix.

## 8. El panel con chat (sin otra app)

```powershell
mcp-dj web
```

Abre http://127.0.0.1:8765. En **Ajustes de la IA**:

- **Sin IA**: órdenes cortas, escribe `ayuda`.
- **OpenAI, Gemini, OpenRouter, Groq, DeepSeek, Mistral o xAI**: elige el proveedor, escribe el nombre de un modelo que use herramientas y pega tu API key (o define `OPENAI_API_KEY`, `GEMINI_API_KEY`, `OPENROUTER_API_KEY`, etc.).
- **Otro servidor compatible con OpenAI**: elige "Otro" y pon su URL, por ejemplo `http://127.0.0.1:8000/v1` para vLLM o llama.cpp.
- **Claude**: ejecuta `ant auth login` una vez (o define `ANTHROPIC_API_KEY`), o pega tu API key en el panel. CLI `ant`: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
- **Ollama o LM Studio**: instala Ollama (https://ollama.com), ejecuta `ollama pull qwen2.5:7b` y elige Ollama en el panel; si no escribes modelo usa `qwen2.5:7b`. Con LM Studio, arranca su servidor local y escribe el nombre del modelo cargado. Con tu RTX 5070 corre bien un modelo de 7-14B.

Mientras mcp-dj carga una canción en Mixxx, la ventana de Mixxx toma el foco un momento para escribir en su buscador: no escribas en otra ventana en ese segundo.

## 9. VirtualDJ (opcional)

1. Ejecuta `mcp-dj setup` y elige **VirtualDJ**. Copia el plugin gratuito **MCP Bridge** en `Documentos\VirtualDJ\Plugins64\SoundEffect` y le pone una contraseña.
2. Abre VirtualDJ. En el panel **Master**, elige **MCP Bridge** como efecto master y actívalo.
3. `mcp-dj doctor`. La librería se lee de `Documentos\VirtualDJ\database.xml`.

Con licencia Pro también sirve el plugin oficial *Network Control* en el puerto `8090` con la misma contraseña. Más detalles y qué está probado: [VIRTUALDJ.md](VIRTUALDJ.md).

Con VirtualDJ funcionan los stems (`dj_deck` con `stem_vocal`, `stem_instru`… y el estilo `stem_swap`) y los efectos por nombre (`dj_fx effect="echo"`).

## 10. Probar sin ningún programa

```toml
program = "sim"
[library]
folders = ["C:\\Users\\TU_USUARIO\\Music"]
```

El simulador avanza los decks en tiempo real sin sonido: sirve para probar el chat, las recomendaciones y el automix.

## Problemas comunes

| Mensaje | Qué hacer |
|---|---|
| `MIDI port 'MCP Bridge' not found` | Abre loopMIDI y crea el puerto con ese nombre exacto |
| `no answer from Mixxx` | En Mixxx > Preferencias > Controladores, habilita "MCP Bridge" con el mapeo "MCP Bridge" |
| `deck N is playing` | Mixxx no reemplaza una canción que suena: pausa ese deck o usa el otro |
| `Mixxx loaded a different track` | La búsqueda encontró otro archivo con nombre parecido; renombra uno o carga a mano |
| `Mixxx window not found` | Mixxx tiene que estar abierto (no minimizado a la bandeja) |
| VirtualDJ `password` | La contraseña de `mcp_bridge_vdj.ini` (o de Network Control) no coincide con `token` en `config.toml` |
| VirtualDJ no conecta | Revisa que "MCP Bridge" esté activo como efecto master y que nada más use el puerto 8090 |
