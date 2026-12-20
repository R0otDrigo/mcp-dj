"""SysEx text protocol with the Mixxx bridge script, over a virtual MIDI port.

Transports:
  * MidoTransport    real virtual MIDI port (loopMIDI on Windows, snd-virmidi on Linux)
  * TcpShimTransport test-only, pairs with tools/portmidi_shim (no MIDI hardware needed)
"""
from __future__ import annotations

import itertools
import queue
import socket
import threading
import time
from typing import Callable

HOST_TO_MIXXX = 0x01
MIXXX_TO_HOST = 0x02
MANUFACTURER = 0x7D  # "non-commercial / educational" SysEx ID


def encode(text: str) -> bytes:
    data = bytes(c if 0x20 <= c <= 0x7E else 0x3F for c in text.encode("ascii", "replace"))
    return bytes([0xF0, MANUFACTURER, HOST_TO_MIXXX]) + data + bytes([0xF7])


def decode(msg: bytes) -> str | None:
    """Return the text of a Mixxx->host message, or None for anything else."""
    if len(msg) < 4 or msg[0] != 0xF0 or msg[1] != MANUFACTURER or msg[2] != MIXXX_TO_HOST:
        return None
    end = msg.find(0xF7)
    return msg[3:end if end > 0 else len(msg)].decode("ascii", "replace")


class Transport:
    on_message: Callable[[bytes], None] | None = None

    def send(self, data: bytes) -> None:  # pragma: no cover - interface
        raise NotImplementedError

    def close(self) -> None:
        pass

    @property
    def connected(self) -> bool:
        return True


class MidoTransport(Transport):
    """Open a virtual MIDI port by (partial) name, e.g. 'MCP Bridge' from loopMIDI."""

    def __init__(self, port_name: str = "MCP Bridge"):
        import mido  # needs python-rtmidi

        ins = [n for n in mido.get_input_names() if port_name.lower() in n.lower()]
        outs = [n for n in mido.get_output_names() if port_name.lower() in n.lower()]
        if not ins or not outs:
            raise RuntimeError(
                f"MIDI port '{port_name}' not found. Inputs: {mido.get_input_names()} "
                f"Outputs: {mido.get_output_names()}. Create it in loopMIDI first."
            )
        self._out = mido.open_output(outs[0])
        self._in = mido.open_input(ins[0], callback=self._cb)

    def _cb(self, msg) -> None:
        if msg.type == "sysex" and self.on_message:
            self.on_message(bytes([0xF0]) + bytes(msg.data) + bytes([0xF7]))

    def send(self, data: bytes) -> None:
        import mido

        self._out.send(mido.Message("sysex", data=list(data[1:-1])))

    def close(self) -> None:
        self._in.close()
        self._out.close()


class TcpShimTransport(Transport):
    """Listens on 127.0.0.1:port; the PortMidi shim inside Mixxx connects to it."""

    def __init__(self, port: int = 7777, host: str = "127.0.0.1"):
        self._srv = socket.socket()
        self._srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._srv.bind((host, port))
        self._srv.listen(1)
        self._conn: socket.socket | None = None
        self._lock = threading.Lock()
        self._alive = True
        threading.Thread(target=self._accept_loop, daemon=True, name="shim-accept").start()

    @property
    def connected(self) -> bool:
        return self._conn is not None

    def _accept_loop(self) -> None:
        while self._alive:
            try:
                c, _ = self._srv.accept()
            except OSError:
                return
            c.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            with self._lock:
                if self._conn:
                    self._conn.close()
                self._conn = c
            threading.Thread(target=self._read_loop, args=(c,), daemon=True).start()

    def _read_loop(self, c: socket.socket) -> None:
        buf = b""
        while self._alive:
            try:
                d = c.recv(65536)
            except OSError:
                break
            if not d:
                break
            buf += d
            while True:
                s = buf.find(0xF0)
                if s < 0:
                    buf = b""
                    break
                e = buf.find(0xF7, s)
                if e < 0:
                    buf = buf[s:]
                    break
                msg, buf = buf[s:e + 1], buf[e + 1:]
                if self.on_message:
                    self.on_message(msg)
        with self._lock:
            if self._conn is c:
                self._conn = None

    def send(self, data: bytes) -> None:
        with self._lock:
            c = self._conn
        if not c:
            raise ConnectionError("Mixxx is not connected to the shim yet")
        c.sendall(data)

    def close(self) -> None:
        self._alive = False
        try:
            self._srv.close()
        finally:
            if self._conn:
                self._conn.close()


class BridgeClient:
    """Request/response over the SysEx protocol, with chunk reassembly."""

    def __init__(self, transport: Transport, timeout: float = 2.0):
        self.t = transport
        self.timeout = timeout
        self._ids = itertools.count(1)
        self._pending: dict[str, queue.Queue] = {}
        self._chunks: dict[str, list[str | None]] = {}
        self._lock = threading.Lock()
        self.events: queue.Queue[str] = queue.Queue(maxsize=200)
        self.t.on_message = self._on_message

    def _on_message(self, msg: bytes) -> None:
        text = decode(msg)
        if text is None:
            return
        rid, _, rest = text.partition("|")
        seq, _, chunk = rest.partition("|")
        if rid == "0":
            try:
                self.events.put_nowait(chunk)
            except queue.Full:
                pass
            return
        try:
            i, n = (int(x) for x in seq.split("/"))
        except ValueError:
            return
        with self._lock:
            parts = self._chunks.setdefault(rid, [None] * n)
            if len(parts) != n:
                parts = self._chunks[rid] = [None] * n
            parts[i - 1] = chunk
            if all(p is not None for p in parts):
                body = "".join(parts)  # type: ignore[arg-type]
                del self._chunks[rid]
                q = self._pending.pop(rid, None)
                if q:
                    q.put(body)

    def call(self, *args: object, timeout: float | None = None) -> str:
        rid = str(next(self._ids) % 100000 + 1)
        q: queue.Queue = queue.Queue(maxsize=1)
        with self._lock:
            self._pending[rid] = q
        text = "|".join([rid, *(str(a) for a in args)])
        if len(text) > 1000:
            raise ValueError("command too long for one SysEx message")
        self.t.send(encode(text))
        try:
            body = q.get(timeout=timeout or self.timeout)
        except queue.Empty:
            with self._lock:
                self._pending.pop(rid, None)
            raise TimeoutError(f"no answer from Mixxx for {args[0]!r} (is the MCP Bridge mapping enabled?)")
        status, _, data = body.partition("|")
        if status != "ok":
            raise RuntimeError(f"Mixxx bridge error: {data}")
        return data

    def wait_connected(self, seconds: float = 10.0) -> bool:
        end = time.time() + seconds
        while time.time() < end:
            if self.t.connected:
                try:
                    self.call("ping", timeout=1.0)
                    return True
                except Exception:  # noqa: BLE001
                    pass
            time.sleep(0.25)
        return False
