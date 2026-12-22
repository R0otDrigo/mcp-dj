# VirtualDJ con mcp-dj

## Por qué un plugin propio

VirtualDJ no tiene una API abierta, pero tiene **VDJScript** (un lenguaje con el que se controla todo: decks, efectos, stems, sampler) y un **SDK público de plugins**. Su plugin oficial para controlarlo por red, *Network Control*, necesita licencia Pro ([wiki](https://virtualdj.com/wiki/NetworkControlPlugin), [foro: "Needs a full pro licence"](https://virtualdj.com/forums/270813/VirtualDJ_Technical_Support/VirtualDJ_through_the_Network_Control_plugin.html)).

Por eso este repo trae **MCP Bridge**, un plugin escrito con el SDK (`vdj_plugin/`). Dentro de VirtualDJ:

- abre `http://127.0.0.1:8090` (solo en tu PC),
- recibe VDJScript en `/execute` (hacer algo) y `/query` (leer un valor), igual que Network Control,
- pide una contraseña (`token`) que el asistente genera y guarda en `mcp_bridge_vdj.ini` y en la configuración de mcp-dj,
- deja pasar el sonido sin tocarlo.

Así el backend de VirtualDJ funciona igual con cualquiera de los dos plugins.

## Instalar

`mcp-dj setup` (elige VirtualDJ) copia `MCPBridgeVDJ.dll` y `mcp_bridge_vdj.ini` en `Documentos\VirtualDJ\Plugins64\SoundEffect\` (también busca en OneDrive y en `%LOCALAPPDATA%\VirtualDJ`). Luego:

1. Abre VirtualDJ.
2. En el panel **Master**, en el menú de efecto master, elige **MCP Bridge** y actívalo.
3. Ejecuta `mcp-dj doctor`.

Si tienes licencia Pro y prefieres el plugin oficial: instala *Network Control* (Config > Extensions > Effects > Other), ponle el puerto `8090` y la misma contraseña que `token` en `config.toml`.

## ¿Funciona en la edición gratis?

Lo que encontré:

- El SDK es público y gratuito ([Developers](https://www.virtualdj.com/wiki/Developers), [vdjPlugin8.h](https://virtualdj.com/wiki/Plugins_SDKv8.html)).
- En un hilo del foro un usuario sin licencia hizo cargar su propio efecto de sonido en `Plugins64\SoundEffect` siguiendo al moderador ([foro](https://virtualdj.com/forums/266856/VirtualDJ_Plugins/On_Trial_Version_Attempting_to_Make_Plugin.html)).
- Los plugins de la carpeta `AutoStart` solo se muestran con licencia Pro, según otro hilo de 2020 ([foro](https://virtualdj.com/forums/236017/VirtualDJ_Plugins/How_do_i_create_a_simple_VDJ_plugin%3F.html)). Por eso MCP Bridge se instala como efecto de sonido y no como auto-start.

Ninguna página oficial lo confirma, y no lo pude probar dentro de VirtualDJ. Si VirtualDJ gratis no muestra el plugin, la alternativa es el plugin oficial con licencia Pro.

## Qué está probado

- La DLL se compila con MinGW-w64 para Windows x64, exporta `DllGetClassObject` y solo depende de `KERNEL32`, `msvcrt` y `WS2_32`.
- El orden interno de la clase (tabla de funciones virtuales y campos) es el mismo que genera MSVC con el encabezado del SDK. Lo comparé con clang en modo MSVC, porque MinGW y MSVC ordenan distinto los destructores virtuales.
- El mismo código compilado para Linux, cargado por un host falso que imita a VirtualDJ, responde bien: consultas, órdenes, contraseña incorrecta (401), rutas con tildes y apagado limpio.

No probado: dentro de VirtualDJ real. Un punto a vigilar: el plugin llama a VirtualDJ desde su propio hilo de red; si VirtualDJ exigiera hacerlo desde su hilo principal, habría que encolar las órdenes.

## Compilar

```sh
sh vdj_plugin/build.sh            # MinGW-w64 en Linux, WSL o MSYS2
```

Con Visual Studio: `cl /LD /O2 /EHsc mcp_bridge_vdj.cpp ws2_32.lib /Fe:MCPBridgeVDJ.dll` dentro de `vdj_plugin/`.
