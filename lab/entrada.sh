#!/bin/bash
# Arranca todo dentro del contenedor: pantalla virtual, sonido, Mixxx y mcp-dj.
set -u
export HOME=/data/home DISPLAY=:1 LANG=en_US.UTF-8 XDG_RUNTIME_DIR=/tmp/run XDG_DATA_HOME=/data/share
export PYTHONPATH=/mcp-dj PYTHONDONTWRITEBYTECODE=1 NUMBA_CACHE_DIR=/tmp/numba HWLOC_HIDE_ERRORS=2
SHIM=/data/shim; LOGS=/data/logs; CFG=/data/mcpdj.toml; MIXXX=$HOME/.mixxx
mkdir -p "$HOME" "$XDG_RUNTIME_DIR" "$XDG_DATA_HOME" "$SHIM" "$LOGS" "$MIXXX/controllers" /data/demo /data/djauto /data/grabaciones
chmod 700 "$XDG_RUNTIME_DIR"
PY=/opt/mcpdj/bin/python

# --- música: la de dj-auto (solo lectura) o pistas sintéticas de demostración
ln -sfn /musica /data/djauto/musica
if [ -z "$(find /musica -type f \( -iname '*.mp3' -o -iname '*.flac' -o -iname '*.m4a' -o -iname '*.wav' -o -iname '*.ogg' -o -iname '*.opus' \) -print -quit 2>/dev/null)" ]; then
  CARPETA=/data/demo
  [ -n "$(ls -A /data/demo)" ] || $PY /mcp-dj/tools/make_test_tracks.py /data/demo 75 >"$LOGS/demo.log" 2>&1
else
  CARPETA=/musica
fi

# --- sonido: propio y mudo, o el del anfitrión si djlab montó su zócalo
export PULSE_SERVER=unix:/tmp/run/pulse-lab
rm -f /tmp/run/pulse-lab
if [ -S /tmp/pulse-anfitrion ]; then
  # Directo a la laptop. Con un pulseaudio propio en medio (module-tunnel-sink) se oía entrecortado.
  ln -s /tmp/pulse-anfitrion /tmp/run/pulse-lab
else
  pulseaudio -n --daemonize=yes --exit-idle-time=-1 \
    -L "module-native-protocol-unix socket=/tmp/run/pulse-lab auth-anonymous=1" \
    -L "module-null-sink sink_name=mezcla rate=44100" 2>"$LOGS/pulse.log"
  pactl set-default-sink mezcla
fi
printf 'pcm.!default { type pulse }\nctl.!default { type pulse }\n' > "$HOME/.asoundrc"

# --- pantalla (se ve en el navegador)
Xvfb :1 -screen 0 1600x900x24 -nolisten tcp >"$LOGS/xvfb.log" 2>&1 &
for _ in $(seq 50); do xdpyinfo >/dev/null 2>&1 && break; sleep 0.1; done
mkdir -p "$HOME/.config/openbox"
sed 's#</applications>#<application name="mixxx" type="normal"><maximized>yes</maximized></application></applications>#' \
  /etc/xdg/openbox/rc.xml > "$HOME/.config/openbox/rc.xml"
openbox >"$LOGS/openbox.log" 2>&1 &
[ -s /data/clave-vnc ] || (umask 077; tr -dc 'a-z0-9' </dev/urandom | head -c 8 > /data/clave-vnc)
x11vnc -display :1 -forever -shared -localhost -rfbport 5900 -passwdfile /data/clave-vnc -noxdamage -quiet >"$LOGS/vnc.log" 2>&1 &
websockify --web /usr/share/novnc 6080 127.0.0.1:5900 >"$LOGS/novnc.log" 2>&1 &

# --- puente MIDI falso y mapeo de Mixxx
gcc -shared -fPIC -O2 -o "$SHIM/libportmidi.so.0" /mcp-dj/tools/portmidi_shim/pmshim.c || exit 1
cp /mcp-dj/mcpdj/mixxx_bridge/MCP_Bridge.* "$MIXXX/controllers/"

cat > "$CFG" <<T
program = "mixxx"
[mixxx]
transport = "shim"
db = "$MIXXX/mixxxdb.sqlite"
decks = 2
fx_echo_unit = 1
[library]
folders = ["$CARPETA"]
[djauto]
folder = "/djauto"
data = "/data/djauto"
teach = true
[web]
host = "0.0.0.0"
port = 8765
T

mixxx_corre() { LD_LIBRARY_PATH="$SHIM" mixxx --settingsPath "$MIXXX/" "$@" >>"$LOGS/mixxx.log" 2>&1; }

# --- primera vez: Mixxx crea su base; después se le dice qué carpeta usar
if [ ! -e "$MIXXX/listo" ]; then
  mixxx_corre & p=$!
  for _ in $(seq 120); do
    sqlite3 "$MIXXX/mixxxdb.sqlite" 'select 1 from directories limit 1' >/dev/null 2>&1 && sleep 2 && break; sleep 0.25
  done
  pkill -x mixxx; wait $p 2>/dev/null
  touch "$MIXXX/listo"
fi
sqlite3 "$MIXXX/mixxxdb.sqlite" "delete from directories; insert into directories(directory) values('$CARPETA');"
# las pistas sintéticas se esconden en cuanto hay música de verdad
[ "$CARPETA" = /data/demo ] && OCULTA=0 || OCULTA=1
sqlite3 "$MIXXX/mixxxdb.sqlite" "update library set mixxx_deleted=$OCULTA where location in (select id from track_locations where location like '/data/demo/%');"
$PY /mcp-dj/lab/configurar_mixxx.py "$MIXXX"

# --- mcp-dj permanente: la música sigue aunque se cierre Claude
( while :; do $PY -m mcpdj --config "$CFG" web >>"$LOGS/mcpdj.log" 2>&1; sleep 1; done ) &
# --- Mixxx: si se cae, vuelve solo
( while :; do mixxx_corre; sleep 2; done ) &
trap 'pkill -x mixxx; exit 0' TERM INT
sleep infinity & wait $!
