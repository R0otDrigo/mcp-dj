// MCP_Bridge.js - Mixxx controller script that lets the mcp-dj server drive Mixxx.
//
// Transport: MIDI SysEx on a virtual port (loopMIDI on Windows, snd-virmidi on
// Linux). Messages are 7-bit ASCII:
//
//   F0 7D 01 <text> F7     host  -> Mixxx   (commands)
//   F0 7D 02 <text> F7     Mixxx -> host    (replies / events)
//
// The direction byte lets both sides share ONE loopMIDI port: each side ignores
// the messages it sent itself.
//
// Command text:  <id>|<op>|<arg>|<arg>...
// Reply text:    <id>|<seq>/<total>|<chunk>      (chunk of "ok|<data>" or "err|<msg>")
//
// Ops:
//   ping                          -> "pong|<bridge version>|<decks>"
//   g|grp|key[|grp|key...]        -> values joined by ","
//   s|grp|key|val[|grp|key|val..] -> setValue for each, "ok"
//   p|grp|key|val[...]            -> setParameter (0..1) for each
//   t|grp|key                     -> toggle boolean control
//   r|grp|key|target|ms[|param]   -> smooth ramp done inside Mixxx (20 ms ticks)
//   rx|grp|key                    -> cancel a ramp
//   st[|n]                        -> compact JSON status of n decks (default 4)
//   brake|deck|0/1  spin|deck|0/1  soft|deck|0/1    -> engine.brake/spinback/softStart
//   seq|<ms>|<op...>              -> run another op after <ms> milliseconds
//
// This file has no dependencies on any other mapping, so it can run next to a
// physical controller's mapping.

var MCPBridge = {};

MCPBridge.VERSION = "1.0.0";
MCPBridge.MAX_CHUNK = 900;
MCPBridge.ramps = {};
MCPBridge.timers = [];
MCPBridge.mixerGroup = "[Master]";

MCPBridge.init = function(id, debugging) {
    MCPBridge.debug = !!debugging;
    MCPBridge.send("0|1/1|ev|hello|" + MCPBridge.VERSION);
};

MCPBridge.shutdown = function() {
    var k;
    for (k in MCPBridge.ramps) {
        if (Object.prototype.hasOwnProperty.call(MCPBridge.ramps, k)) {
            engine.stopTimer(MCPBridge.ramps[k].timer);
        }
    }
    MCPBridge.ramps = {};
};

// ---------- encoding ----------

MCPBridge.send = function(text) {
    var out = [0xF0, 0x7D, 0x02];
    for (var i = 0; i < text.length; i++) {
        var c = text.charCodeAt(i);
        out.push(c > 0x7E || c < 0x20 ? 0x3F : c); // keep 7-bit printable
    }
    out.push(0xF7);
    midi.sendSysexMsg(out, out.length);
};

MCPBridge.reply = function(id, ok, data) {
    var body = (ok ? "ok|" : "err|") + (data === undefined ? "" : String(data));
    var total = Math.max(1, Math.ceil(body.length / MCPBridge.MAX_CHUNK));
    for (var i = 0; i < total; i++) {
        var chunk = body.substr(i * MCPBridge.MAX_CHUNK, MCPBridge.MAX_CHUNK);
        MCPBridge.send(id + "|" + (i + 1) + "/" + total + "|" + chunk);
    }
};

MCPBridge.incomingData = function(data, length) {
    var bytes = new Uint8Array(data);
    var n = length || bytes.length;
    if (n < 4 || bytes[0] !== 0xF0 || bytes[1] !== 0x7D || bytes[2] !== 0x01) {
        return; // not for us (or our own reply echoed back by loopMIDI)
    }
    var text = "";
    for (var i = 3; i < n && bytes[i] !== 0xF7; i++) {
        text += String.fromCharCode(bytes[i]);
    }
    var parts = text.split("|");
    var id = parts.shift();
    try {
        var res = MCPBridge.exec(parts);
        if (res !== null) {
            MCPBridge.reply(id, true, res);
        }
    } catch (e) {
        MCPBridge.reply(id, false, String(e));
    }
};

// ---------- helpers ----------

MCPBridge.num = function(v) {
    var x = parseFloat(v);
    if (isNaN(x)) {
        throw "bad number: " + v;
    }
    return x;
};

MCPBridge.r3 = function(x) {
    return Math.round(x * 1000) / 1000;
};

// Positions are a fraction of the song: 3 decimals would be 0.14 s off in a 4:38 track.
MCPBridge.r7 = function(x) {
    return Math.round(x * 1e7) / 1e7;
};

MCPBridge.deckGroup = function(d) {
    return "[Channel" + d + "]";
};

MCPBridge.startRamp = function(group, key, target, ms, useParam) {
    var id = group + key;
    if (MCPBridge.ramps[id]) {
        engine.stopTimer(MCPBridge.ramps[id].timer);
        delete MCPBridge.ramps[id];
    }
    var get = useParam ? engine.getParameter : engine.getValue;
    var set = useParam ? engine.setParameter : engine.setValue;
    var start = get(group, key);
    var steps = Math.max(1, Math.round(ms / 20));
    var i = 0;
    var ramp = {};
    ramp.timer = engine.beginTimer(20, function() {
        i++;
        var t = i / steps;
        // smoothstep curve sounds less abrupt than linear
        var s = t * t * (3 - 2 * t);
        set(group, key, start + (target - start) * s);
        if (i >= steps) {
            engine.stopTimer(ramp.timer);
            delete MCPBridge.ramps[id];
        }
    }, false);
    MCPBridge.ramps[id] = ramp;
};

MCPBridge.deckStatus = function(d) {
    var g = MCPBridge.deckGroup(d);
    var gv = function(k) {
        return engine.getValue(g, k);
    };
    var loaded = gv("track_loaded");
    var s = {d: d, ld: loaded};
    if (!loaded) {
        return s;
    }
    var rate = gv("track_samplerate") || 44100;
    var toSec = function(samples) {
        return samples > 0 ? MCPBridge.r3(samples / (rate * 2)) : -1;
    };
    var eqGroup = "[EqualizerRack1_" + g + "_Effect1]";
    s.pl = gv("play");
    s.pos = MCPBridge.r7(gv("playposition"));
    s.dur = MCPBridge.r3(gv("duration"));
    s.bpm = MCPBridge.r3(gv("bpm"));
    s.fbpm = MCPBridge.r3(gv("file_bpm"));
    s.rate = MCPBridge.r3(gv("rate"));
    s.key = gv("key");
    s.fkey = gv("file_key");
    s.sync = gv("sync_enabled");
    s.lead = gv("sync_leader");
    s.vol = MCPBridge.r3(gv("volume"));
    s.gain = MCPBridge.r3(gv("pregain"));
    s.bd = MCPBridge.r3(gv("beat_distance"));
    s.loop = gv("loop_enabled");
    s.lsz = gv("beatloop_size");
    s.eq = [
        MCPBridge.r3(engine.getParameter(eqGroup, "parameter1")),
        MCPBridge.r3(engine.getParameter(eqGroup, "parameter2")),
        MCPBridge.r3(engine.getParameter(eqGroup, "parameter3"))
    ];
    s.flt = MCPBridge.r3(engine.getParameter("[QuickEffectRack1_" + g + "]", "super1"));
    s.vu = MCPBridge.r3(gv("vu_meter"));
    s.orient = gv("orientation");
    s.pfl = gv("pfl");
    s.intro = [toSec(gv("intro_start_position")), toSec(gv("intro_end_position"))];
    s.outro = [toSec(gv("outro_start_position")), toSec(gv("outro_end_position"))];
    s.eot = gv("end_of_track");
    s.tsr = rate;
    s.smp = gv("track_samples");
    return s;
};

MCPBridge.status = function(n) {
    var decks = [];
    for (var d = 1; d <= n; d++) {
        decks.push(MCPBridge.deckStatus(d));
    }
    var m = MCPBridge.mixerGroup;
    return JSON.stringify({
        v: MCPBridge.VERSION,
        xf: MCPBridge.r3(engine.getValue(m, "crossfader")),
        mg: MCPBridge.r3(engine.getParameter(m, "gain")),
        decks: decks
    });
};

// ---------- dispatcher ----------

MCPBridge.exec = function(parts) {
    var op = parts[0];
    var i, out, grp, key;
    switch (op) {
    case "ping":
        return "pong|" + MCPBridge.VERSION + "|" + engine.getValue("[App]", "num_decks");
    case "g":
        out = [];
        for (i = 1; i + 1 < parts.length; i += 2) {
            out.push(MCPBridge.r7(engine.getValue(parts[i], parts[i + 1])));
        }
        return out.join(",");
    case "gp":
        out = [];
        for (i = 1; i + 1 < parts.length; i += 2) {
            out.push(MCPBridge.r3(engine.getParameter(parts[i], parts[i + 1])));
        }
        return out.join(",");
    case "s":
        for (i = 1; i + 2 < parts.length; i += 3) {
            engine.setValue(parts[i], parts[i + 1], MCPBridge.num(parts[i + 2]));
        }
        return "ok";
    case "p":
        for (i = 1; i + 2 < parts.length; i += 3) {
            engine.setParameter(parts[i], parts[i + 1], MCPBridge.num(parts[i + 2]));
        }
        return "ok";
    case "t":
        grp = parts[1];
        key = parts[2];
        engine.setValue(grp, key, engine.getValue(grp, key) ? 0 : 1);
        return String(engine.getValue(grp, key));
    case "r":
        MCPBridge.startRamp(parts[1], parts[2], MCPBridge.num(parts[3]), MCPBridge.num(parts[4]), parts[5] === "1");
        return "ok";
    case "rx":
        key = parts[1] + parts[2];
        if (MCPBridge.ramps[key]) {
            engine.stopTimer(MCPBridge.ramps[key].timer);
            delete MCPBridge.ramps[key];
        }
        return "ok";
    case "st":
        return MCPBridge.status(parts.length > 1 ? parseInt(parts[1], 10) : 4);
    case "brake":
        engine.brake(parseInt(parts[1], 10), parts[2] === "1", parts.length > 3 ? MCPBridge.num(parts[3]) : 1.0);
        return "ok";
    case "spin":
        engine.spinback(parseInt(parts[1], 10), parts[2] === "1");
        return "ok";
    case "soft":
        engine.softStart(parseInt(parts[1], 10), parts[2] === "1");
        return "ok";
    case "seq":
        var delay = MCPBridge.num(parts[1]);
        var rest = parts.slice(2);
        engine.beginTimer(Math.max(20, delay), function() {
            try {
                MCPBridge.exec(rest);
            } catch (e) {
                MCPBridge.send("0|1/1|ev|seqerr|" + e);
            }
        }, true);
        return "ok";
    default:
        throw "unknown op: " + op;
    }
};
