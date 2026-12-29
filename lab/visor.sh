#!/bin/bash
# Mixxx como ventana del escritorio. Al cerrarla se detiene la música.
export HOME=/tmp/visor XDG_RUNTIME_DIR=/tmp/run WAYLAND_DISPLAY=/tmp/wayland-anfitrion GDK_BACKEND=wayland
unset DISPLAY
pgrep -x remote-viewer >/dev/null && exit 0
mkdir -p "$HOME/.config/virt-viewer"
printf "[virt-viewer]\nask-quit=false\n" > "$HOME/.config/virt-viewer/settings"   # sin "¿seguro?" al cerrar
(umask 077; printf '[virt-viewer]\ntype=vnc\nhost=127.0.0.1\nport=5900\npassword=%s\ntitle=Mixxx\n' "$(cat /data/clave-vnc)" > "$HOME/mixxx.vv")
remote-viewer "$HOME/mixxx.vv" >/data/logs/visor.log 2>&1 || exit 1   # si falla el visor, la música sigue
pide() { curl -s -m 5 127.0.0.1:8765/api/tool -d "$1" >/dev/null; }
pide '{"name":"dj_autopilot","args":{"action":"off"}}'
for d in 1 2; do pide "{\"name\":\"dj_deck\",\"args\":{\"deck\":$d,\"do\":\"pause\"}}"; done
pgrep -f 'dj_auto.cli import main' >/dev/null || kill 1   # cerradas las dos ventanas, se apaga todo
