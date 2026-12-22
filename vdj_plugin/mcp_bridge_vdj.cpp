/*
 * MCP Bridge for VirtualDJ - a free replacement for the "Network Control" plugin.
 *
 * Opens http://127.0.0.1:<port> (default 8090) with the same two endpoints that
 * mcp-dj's VirtualDJ backend already speaks:
 *     /execute?script=<VDJScript>   -> "true" / "false"
 *     /query?script=<VDJScript>     -> the value as text
 * GET with ?script=..., or POST with a form body (script=...) or a plain-text body.
 * Optional password: "token=..." in mcp_bridge_vdj.ini next to the DLL, sent by the
 * client as "Authorization: Bearer <token>".
 *
 * Loads as a General (auto-start) plugin and also as a master Dsp effect that passes
 * the sound through untouched, so it works from either plugin folder.
 *
 * Build (MinGW, from Linux or MSYS2):
 *   x86_64-w64-mingw32-g++ -std=c++17 -O2 -shared -static -o MCPBridgeVDJ.dll \
 *       mcp_bridge_vdj.cpp -lws2_32 -Wl,--kill-at
 * Build (Visual Studio): cl /LD /O2 /EHsc mcp_bridge_vdj.cpp ws2_32.lib /Fe:MCPBridgeVDJ.dll
 */
#include "vdj_abi.h"

#ifdef _WIN32
#include <ws2tcpip.h>
#else  /* POSIX build, only used to test the HTTP side on Linux */
#include <arpa/inet.h>
#include <dlfcn.h>
#include <netinet/in.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <unistd.h>
typedef int SOCKET;
#define INVALID_SOCKET (-1)
#define SD_BOTH SHUT_RDWR
#define closesocket close
#define MAX_PATH 4096
#endif

#include <atomic>
#include <cstdio>
#include <cstdlib>
#include <cctype>
#include <cstring>
#include <mutex>
#include <string>
#include <thread>

namespace {

struct Config {
    int port = 8090;
    std::string token;
};

std::string ModuleDir() {
    char path[MAX_PATH] = {0};
#ifdef _WIN32
    HMODULE mod = nullptr;
    GetModuleHandleExA(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
                       reinterpret_cast<LPCSTR>(&ModuleDir), &mod);
    GetModuleFileNameA(mod, path, MAX_PATH);
#else
    Dl_info info;
    if (dladdr(reinterpret_cast<void *>(&ModuleDir), &info) && info.dli_fname)
        std::snprintf(path, sizeof path, "%s", info.dli_fname);
#endif
    std::string p(path);
    size_t slash = p.find_last_of("\\/");
    return slash == std::string::npos ? std::string(".") : p.substr(0, slash);
}

std::string Trim(std::string s) {
    while (!s.empty() && (s.back() == '\r' || s.back() == '\n' || s.back() == ' ' || s.back() == '\t')) s.pop_back();
    size_t i = 0;
    while (i < s.size() && (s[i] == ' ' || s[i] == '\t')) i++;
    return s.substr(i);
}

Config LoadConfig() {
    Config c;
    std::string file = ModuleDir() + "/mcp_bridge_vdj.ini";  // '/' works on Windows too
    FILE *f = std::fopen(file.c_str(), "r");
    if (!f) return c;
    char line[512];
    while (std::fgets(line, sizeof line, f)) {
        std::string l = Trim(line);
        if (l.empty() || l[0] == '#' || l[0] == ';' || l[0] == '[') continue;
        size_t eq = l.find('=');
        if (eq == std::string::npos) continue;
        std::string k = Trim(l.substr(0, eq)), v = Trim(l.substr(eq + 1));
        if (k == "port") c.port = std::atoi(v.c_str());
        if (k == "token") c.token = v;
    }
    std::fclose(f);
    return c;
}

int Hex(char ch) {
    if (ch >= '0' && ch <= '9') return ch - '0';
    if (ch >= 'a' && ch <= 'f') return ch - 'a' + 10;
    if (ch >= 'A' && ch <= 'F') return ch - 'A' + 10;
    return -1;
}

std::string UrlDecode(const std::string &s) {
    std::string out;
    for (size_t i = 0; i < s.size(); i++) {
        if (s[i] == '+') {
            out += ' ';
        } else if (s[i] == '%' && i + 2 < s.size() && Hex(s[i + 1]) >= 0 && Hex(s[i + 2]) >= 0) {
            out += static_cast<char>(Hex(s[i + 1]) * 16 + Hex(s[i + 2]));
            i += 2;
        } else {
            out += s[i];
        }
    }
    return out;
}

/* value of key in "a=1&script=..." */
bool FormValue(const std::string &form, const char *key, std::string *out) {
    std::string k = std::string(key) + "=";
    size_t pos = 0;
    while (pos <= form.size()) {
        size_t amp = form.find('&', pos);
        std::string part = form.substr(pos, amp == std::string::npos ? std::string::npos : amp - pos);
        if (part.compare(0, k.size(), k) == 0) {
            *out = UrlDecode(part.substr(k.size()));
            return true;
        }
        if (amp == std::string::npos) break;
        pos = amp + 1;
    }
    return false;
}

bool ConstantTimeEquals(const std::string &a, const std::string &b) {
    if (a.size() != b.size()) return false;
    unsigned char d = 0;
    for (size_t i = 0; i < a.size(); i++) d |= static_cast<unsigned char>(a[i] ^ b[i]);
    return d == 0;
}

}  // namespace

/* ------------------------------------------------------------------ server */

class BridgeServer {
public:
    explicit BridgeServer(IVdjPlugin8 *owner) : owner_(owner) {}
    ~BridgeServer() { Stop(); }

    void Start() {
        if (running_.exchange(true)) return;
        cfg_ = LoadConfig();
        thread_ = std::thread([this] { Loop(); });
    }

    void Stop() {
        if (!running_.exchange(false)) return;
        SOCKET s = listen_.exchange(INVALID_SOCKET);
        if (s != INVALID_SOCKET) {
            shutdown(s, SD_BOTH);  // wakes accept() on Linux; closing is enough on Windows
            closesocket(s);
        }
        if (thread_.joinable()) thread_.join();
    }

private:
    IVdjPlugin8 *owner_;
    Config cfg_;
    std::atomic<bool> running_{false};
    std::thread thread_;
    std::atomic<SOCKET> listen_{INVALID_SOCKET};
    std::mutex vdj_mutex_;

    std::string Execute(const std::string &script) {
        std::lock_guard<std::mutex> lock(vdj_mutex_);
        HRESULT hr = owner_->SendCommand(script.c_str());
        return hr == S_OK ? "true" : "false";
    }

    std::string Query(const std::string &script) {
        std::lock_guard<std::mutex> lock(vdj_mutex_);
        char buf[4096] = {0};
        if (owner_->GetStringInfo(script.c_str(), buf, sizeof buf) == S_OK) return std::string(buf);
        double v = 0;
        if (owner_->GetInfo(script.c_str(), &v) == S_OK) {
            char num[64];
            std::snprintf(num, sizeof num, "%.10g", v);
            return num;
        }
        return "";
    }

    static void Send(SOCKET c, int code, const char *reason, const std::string &body) {
        std::string head = "HTTP/1.1 " + std::to_string(code) + " " + reason +
                           "\r\nContent-Type: text/plain; charset=utf-8\r\nContent-Length: " +
                           std::to_string(body.size()) + "\r\nConnection: close\r\n\r\n";
        std::string all = head + body;
        const char *p = all.data();
        int left = static_cast<int>(all.size());
        while (left > 0) {
            int n = send(c, p, left, 0);
            if (n <= 0) break;
            p += n;
            left -= n;
        }
    }

    void Handle(SOCKET c) {
#ifdef _WIN32
        DWORD timeout = 3000;
        setsockopt(c, SOL_SOCKET, SO_RCVTIMEO, reinterpret_cast<const char *>(&timeout), sizeof timeout);
#else
        timeval timeout{3, 0};
        setsockopt(c, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof timeout);
#endif
        std::string req;
        char buf[8192];
        size_t header_end = std::string::npos;
        while (header_end == std::string::npos && req.size() < 65536) {
            int n = recv(c, buf, sizeof buf, 0);
            if (n <= 0) return;
            req.append(buf, n);
            header_end = req.find("\r\n\r\n");
        }
        if (header_end == std::string::npos) return Send(c, 400, "Bad Request", "bad request");
        std::string head = req.substr(0, header_end);
        std::string body = req.substr(header_end + 4);
        size_t content_length = 0;
        std::string auth, ctype;
        size_t line_start = head.find("\r\n");
        std::string request_line = head.substr(0, line_start);
        while (line_start != std::string::npos) {
            size_t next = head.find("\r\n", line_start + 2);
            std::string line = head.substr(line_start + 2, next == std::string::npos ? std::string::npos : next - line_start - 2);
            size_t colon = line.find(':');
            if (colon != std::string::npos) {
                std::string name = line.substr(0, colon), value = Trim(line.substr(colon + 1));
                for (auto &ch : name) ch = static_cast<char>(std::tolower(static_cast<unsigned char>(ch)));
                if (name == "content-length") content_length = static_cast<size_t>(std::atoll(value.c_str()));
                if (name == "authorization") auth = value;
                if (name == "content-type") ctype = value;
            }
            line_start = next;
        }
        if (content_length > 1 << 20) return Send(c, 413, "Too Large", "too large");
        while (body.size() < content_length) {
            int n = recv(c, buf, sizeof buf, 0);
            if (n <= 0) break;
            body.append(buf, n);
        }
        // request line: METHOD /path?query HTTP/1.1
        size_t sp1 = request_line.find(' ');
        size_t sp2 = request_line.find(' ', sp1 + 1);
        if (sp1 == std::string::npos || sp2 == std::string::npos) return Send(c, 400, "Bad Request", "bad request");
        std::string target = request_line.substr(sp1 + 1, sp2 - sp1 - 1);
        size_t q = target.find('?');
        std::string path = target.substr(0, q);
        std::string query = q == std::string::npos ? "" : target.substr(q + 1);

        std::string bearer;
        if (auth.compare(0, 7, "Bearer ") == 0) bearer = auth.substr(7);
        else FormValue(query, "bearer", &bearer) || FormValue(body, "bearer", &bearer);
        if (!cfg_.token.empty() && !ConstantTimeEquals(bearer, cfg_.token))
            return Send(c, 401, "Unauthorized", "unauthorized");

        std::string script;
        if (!FormValue(query, "script", &script)) {
            if (ctype.find("application/x-www-form-urlencoded") != std::string::npos) FormValue(body, "script", &script);
            else script = body;
        }
        script = Trim(script);
        if (path == "/execute") {
            if (script.empty()) return Send(c, 400, "Bad Request", "missing script");
            return Send(c, 200, "OK", Execute(script));
        }
        if (path == "/query") {
            if (script.empty()) return Send(c, 400, "Bad Request", "missing script");
            return Send(c, 200, "OK", Query(script));
        }
        if (path == "/" || path == "/ping") return Send(c, 200, "OK", "mcp-bridge-vdj 1.0");
        return Send(c, 404, "Not Found", "not found");
    }

    void Loop() {
#ifdef _WIN32
        WSADATA wsa;
        if (WSAStartup(MAKEWORD(2, 2), &wsa) != 0) return;
#endif
        SOCKET s = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
        if (s == INVALID_SOCKET) { Cleanup(); return; }
#ifdef _WIN32
        BOOL excl = TRUE;  // nobody else may share the port
        setsockopt(s, SOL_SOCKET, SO_EXCLUSIVEADDRUSE, reinterpret_cast<const char *>(&excl), sizeof excl);
#else
        int one = 1;
        setsockopt(s, SOL_SOCKET, SO_REUSEADDR, &one, sizeof one);
#endif
        sockaddr_in addr{};
        addr.sin_family = AF_INET;
        addr.sin_port = htons(static_cast<u_short>(cfg_.port));
        addr.sin_addr.s_addr = htonl(INADDR_LOOPBACK);  // local machine only
        if (bind(s, reinterpret_cast<sockaddr *>(&addr), sizeof addr) != 0 || listen(s, 8) != 0) {
            closesocket(s);  // port busy, e.g. the plugin is loaded twice
            Cleanup();
            return;
        }
        listen_ = s;
        while (running_) {
            SOCKET c = accept(s, nullptr, nullptr);
            if (c == INVALID_SOCKET) break;
            Handle(c);
            shutdown(c, SD_BOTH);
            closesocket(c);
        }
        Cleanup();
    }

    static void Cleanup() {
#ifdef _WIN32
        WSACleanup();
#endif
    }
};

/* ------------------------------------------------------------------ plugins */

static void FillInfo(TVdjPluginInfo8 *info) {
    info->PluginName = "MCP Bridge";
    info->Author = "mcp-dj";
    info->Description = "Lets an AI control VirtualDJ through mcp-dj (local HTTP on 127.0.0.1)";
    info->Version = "1.0";
    info->Bitmap = nullptr;
    info->Flags = 0;
}

class BasicPlugin : public IVdjPlugin8 {
public:
    BasicPlugin() : server_(this) {}
    HRESULT VDJ_API OnLoad() override { server_.Start(); return S_OK; }
    HRESULT VDJ_API OnGetPluginInfo(TVdjPluginInfo8 *info) override { FillInfo(info); return S_OK; }
    ULONG VDJ_API Release() override { delete this; return 0; }
#if !defined(_MSC_VER)
    void *VDJ_API MsvcDeletingDestructor(unsigned int flags) override {
        this->~BasicPlugin();
        if (flags & 1) ::operator delete(this);
        return this;
    }
#endif
private:
    BridgeServer server_;
};

class DspPlugin : public IVdjPluginDsp8 {
public:
    DspPlugin() : server_(this) {}
    HRESULT VDJ_API OnLoad() override { server_.Start(); return S_OK; }
    HRESULT VDJ_API OnGetPluginInfo(TVdjPluginInfo8 *info) override { FillInfo(info); return S_OK; }
    ULONG VDJ_API Release() override { delete this; return 0; }
#if !defined(_MSC_VER)
    void *VDJ_API MsvcDeletingDestructor(unsigned int flags) override {
        this->~DspPlugin();
        if (flags & 1) ::operator delete(this);
        return this;
    }
#endif
    HRESULT VDJ_API OnProcessSamples(float *, int) override { return S_OK; }  // sound passes through
private:
    BridgeServer server_;
};

static bool SameGuid(const VdjGuid &a, const VdjGuid &b) { return std::memcmp(&a, &b, sizeof(VdjGuid)) == 0; }

#ifdef _WIN32
#define VDJ_EXPORT __declspec(dllexport)
#else
#define VDJ_EXPORT __attribute__((visibility("default")))
#endif

extern "C" VDJ_EXPORT HRESULT VDJ_API DllGetClassObject(const VdjGuid &rclsid, const VdjGuid &riid, void **ppObject) {
    if (!ppObject) return E_FAIL;
    *ppObject = nullptr;
    if (!SameGuid(rclsid, CLSID_VdjPlugin8)) return CLASS_E_CLASSNOTAVAILABLE;
    if (SameGuid(riid, IID_IVdjPluginBasic8)) {
        *ppObject = static_cast<IVdjPlugin8 *>(new BasicPlugin());
        return S_OK;
    }
    if (SameGuid(riid, IID_IVdjPluginDsp8)) {
        *ppObject = static_cast<IVdjPlugin8 *>(new DspPlugin());
        return S_OK;
    }
    return CLASS_E_CLASSNOTAVAILABLE;
}
