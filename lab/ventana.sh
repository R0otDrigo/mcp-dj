#!/bin/bash
# La ventana de dj-auto en su propia pantalla (:2), dentro del laboratorio. Se ve en el puerto 6081.
export HOME=/data/home LANG=en_US.UTF-8 XDG_RUNTIME_DIR=/tmp/run DISPLAY=:2 QT_QPA_PLATFORM=xcb
export PULSE_SERVER=unix:/tmp/run/pulse-lab DJ_AUTO_DATOS=/data/djauto PYTHONPATH=/djauto/src PYTHONDONTWRITEBYTECODE=1 HWLOC_HIDE_ERRORS=2 NUMBA_CACHE_DIR=/tmp/numba-dj
L=/data/logs
if [ "${1:-}" = --escritorio ]; then
  export WAYLAND_DISPLAY=/tmp/wayland-anfitrion QT_QPA_PLATFORM=wayland
elif ! xdpyinfo >/dev/null 2>&1; then
  Xvfb :2 -screen 0 1440x900x24 -nolisten tcp >$L/xvfb2.log 2>&1 &
  for _ in $(seq 50); do xdpyinfo >/dev/null 2>&1 && break; sleep 0.1; done
  sed 's#</applications>#<application type="normal" title="DJ AUTO*"><maximized>yes</maximized></application></applications>#' /etc/xdg/openbox/rc.xml > /tmp/rc2.xml
  openbox --config-file /tmp/rc2.xml >$L/openbox2.log 2>&1 &
  x11vnc -display :2 -forever -shared -localhost -rfbport 5901 -passwdfile /data/clave-vnc -noxdamage -quiet >$L/vnc2.log 2>&1 &
  websockify --web /usr/share/novnc 6081 127.0.0.1:5901 >$L/novnc2.log 2>&1 &
fi
if ! pgrep -f 'dj_auto.cli import main' >/dev/null; then
  rm -f /data/djauto/registros/ventana.lock   # quedó de un laboratorio cerrado de golpe
  /opt/djauto/bin/python -c 'import sys;sys.argv=["dj-auto","app"];from dj_auto.cli import main;main()' >$L/ventana.log 2>&1
  if [ "${1:-}" = --escritorio ] && ! pgrep -x remote-viewer >/dev/null; then kill 1; fi   # cerradas las dos, se apaga todo
fi
wait
