// Test host: loads MCPBridgeVDJ.dll like VirtualDJ would (DllGetClassObject -> OnLoad) with fake
// callbacks, so the plugin's HTTP server can be exercised under Wine. Not part of the plugin.
#include "../vdj_abi.h"
#include <cstdio>
#include <cstring>
#include <string>

struct FakeCallbacks : IVdjCallbacks8 {
    HRESULT VDJ_API SendCommand(const char *c) override {
        std::printf("CMD %s\n", c); std::fflush(stdout);
        return std::strstr(c, "fail") ? E_FAIL : S_OK;
    }
    HRESULT VDJ_API GetInfo(const char *c, double *r) override {
        std::printf("INFO %s\n", c); std::fflush(stdout);
        if (std::strstr(c, "get_bpm")) { *r = 128.5; return S_OK; }
        return E_FAIL;
    }
    HRESULT VDJ_API GetStringInfo(const char *c, void *r, int size) override {
        std::printf("STR %s\n", c); std::fflush(stdout);
        if (std::strstr(c, "get_loaded_song")) { std::snprintf((char *)r, size, "C:\\Música\\canción ñ.mp3"); return S_OK; }
        return E_NOTIMPL;
    }
    HRESULT VDJ_API DeclareParameter(void *, int, int, const char *, const char *, float) override { return S_OK; }
    HRESULT VDJ_API GetSongBuffer(int, int, short **) override { return E_NOTIMPL; }
};

#ifndef _WIN32
#include <dlfcn.h>
#include <unistd.h>
#define LoadLibraryA(p) dlopen(p, RTLD_NOW)
#define GetProcAddress dlsym
#define GetLastError() 0UL
#define Sleep(ms) usleep((ms) * 1000)
typedef void *HMODULE;
#endif
#include <cstdlib>
typedef HRESULT(VDJ_API *GetClassObject)(const VdjGuid &, const VdjGuid &, void **);

int main(int argc, char **argv) {
    HMODULE dll = LoadLibraryA(argc > 1 ? argv[1] : "MCPBridgeVDJ.dll");
    if (!dll) { std::printf("LoadLibrary failed %lu\n", GetLastError()); return 1; }
    auto get = (GetClassObject)GetProcAddress(dll, "DllGetClassObject");
    if (!get) { std::printf("no DllGetClassObject\n"); return 1; }
    const VdjGuid &iid = (argc > 2 && std::string(argv[2]) == "dsp") ? IID_IVdjPluginDsp8 : IID_IVdjPluginBasic8;
    IVdjPlugin8 *p = nullptr;
    if (get(CLSID_VdjPlugin8, iid, (void **)&p) != S_OK || !p) { std::printf("create failed\n"); return 1; }
    FakeCallbacks cb;
    p->cb = &cb;
    p->hInstance = (HINSTANCE)dll;
    TVdjPluginInfo8 info{};
    p->OnGetPluginInfo(&info);
    std::printf("PLUGIN %s %s\n", info.PluginName, info.Version);
    p->OnLoad();
    if (argc > 2 && std::string(argv[2]) == "dsp") {
        float buf[8] = {1, 2, 3, 4, 5, 6, 7, 8};
        ((IVdjPluginDsp8 *)p)->OnProcessSamples(buf, 4);
        std::printf("DSP passthrough %s\n", buf[7] == 8 ? "ok" : "changed");
    }
    std::printf("READY\n"); std::fflush(stdout);
    Sleep(argc > 3 ? atoi(argv[3]) * 1000 : 15000);
    p->Release();
    std::printf("RELEASED\n"); std::fflush(stdout);
    return 0;
}
