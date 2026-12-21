// Runs MCP_Bridge.js against a fake Mixxx `engine` and `midi`, prints replies as JSON lines.
const fs = require("fs"); const vm = require("vm");
const src = fs.readFileSync(process.argv[2], "utf8");
const values = {}; const out = []; const timers = {}; let tid = 0;
const key = (g, k) => g + "," + k;
const engine = {
  getValue: (g, k) => values[key(g, k)] ?? 0, setValue: (g, k, v) => { values[key(g, k)] = v; },
  getParameter: (g, k) => values[key(g, k) + "#p"] ?? 0.5, setParameter: (g, k, v) => { values[key(g, k) + "#p"] = v; },
  beginTimer: (ms, fn, one) => { const id = ++tid; timers[id] = (one ? setTimeout : setInterval)(fn, ms); return id; },
  stopTimer: id => { clearInterval(timers[id]); clearTimeout(timers[id]); },
  brake: (d, on) => { values["brake" + d] = on; }, spinback: () => {}, softStart: () => {},
};
const midi = { sendSysexMsg: (arr, n) => out.push(String.fromCharCode(...arr.slice(3, n - 1))) };
const ctx = { engine, midi, print: console.log, console }; vm.createContext(ctx);
vm.runInContext(src + "\nthis.MCPBridge = MCPBridge;", ctx);
const B = ctx.MCPBridge; B.init("MCP Bridge", false);
const send = t => B.incomingData(new Uint8Array([0xF0, 0x7D, 0x01, ...Buffer.from(t), 0xF7]).buffer, t.length + 4);
values[key("[Channel1]", "track_loaded")] = 1; values[key("[Channel1]", "duration")] = 200;
values[key("[Channel1]", "bpm")] = 95; values[key("[Channel1]", "key")] = 22; values[key("[Channel1]", "track_samplerate")] = 44100;
values[key("[Channel1]", "intro_start_position")] = 88200;
send("1|ping"); send("2|s|[Channel1]|play|1"); send("3|g|[Channel1]|play|[Channel1]|bpm");
send("4|st|2"); send("5|nope"); send("6|t|[Channel1]|play");
send("7|r|[Master]|crossfader|1|100|0");
// a message from Mixxx itself (direction 02) must be ignored
B.incomingData(new Uint8Array([0xF0, 0x7D, 0x02, 0x31, 0xF7]).buffer, 5);
send("8|seq|50|s|[Channel2]|play|1");
setTimeout(() => { send("9|g|[Master]|crossfader|[Channel2]|play"); console.log(JSON.stringify(out)); process.exit(0); }, 300);
