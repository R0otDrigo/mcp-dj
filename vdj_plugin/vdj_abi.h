/*
 * vdj_abi.h - minimal declarations of the VirtualDJ 8 plugin interface, written from the
 * public SDK documentation (https://virtualdj.com/wiki/Plugins_SDKv8.html) so this project
 * builds with MinGW as well as MSVC. Only what mcp_bridge_vdj.cpp needs is declared.
 *
 * ABI notes (Windows x64):
 *  - VirtualDJ is built with MSVC. In the MSVC ABI a virtual destructor takes ONE vtable slot
 *    (the "scalar deleting destructor"); in the GCC/MinGW ABI it takes two. To keep the slot
 *    numbers identical, MinGW builds put one plain virtual function in that position.
 *  - On x64 there is a single calling convention, so __stdcall/__thiscall don't matter.
 *  - Data members after the vtable pointer (hInstance, cb, then the Dsp fields) are written by
 *    VirtualDJ directly, so their order must not change.
 */
#pragma once
#include <stdint.h>

#if !defined(_WIN32) && !defined(VDJ_ABI_NO_WINDOWS_H)
#define VDJ_ABI_NO_WINDOWS_H   /* POSIX test build */
#endif
#ifdef VDJ_ABI_NO_WINDOWS_H   /* layout check and the POSIX test build have no Windows headers */
typedef long HRESULT;
typedef unsigned long ULONG;
typedef unsigned long DWORD;
typedef void *HINSTANCE, *HWND, *HBITMAP;
#define S_OK ((HRESULT)0)
#define E_NOTIMPL ((HRESULT)0x80004001L)
#define E_FAIL ((HRESULT)0x80004005L)
#define CLASS_E_CLASSNOTAVAILABLE ((HRESULT)0x80040111L)
#else
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN   /* keeps objbase.h's own DllGetClassObject declaration out */
#endif
#include <winsock2.h>
#include <windows.h>
#endif

#ifdef _WIN32
#define VDJ_API __stdcall
#else
#define VDJ_API
#endif

struct VdjGuid { uint32_t Data1; uint16_t Data2; uint16_t Data3; uint8_t Data4[8]; };

static const VdjGuid CLSID_VdjPlugin8   = {0xED8A8D87, 0xF4F9, 0x4DCD, {0xBD, 0x24, 0x29, 0x14, 0x12, 0xE9, 0x3B, 0x60}};
static const VdjGuid IID_IVdjPluginBasic8 = {0xa1d90ea1, 0x4d0d, 0x42dd, {0xa4, 0xd0, 0xb8, 0xf3, 0x37, 0xb3, 0x21, 0xf1}};
static const VdjGuid IID_IVdjPluginDsp8 = {0x7cfcf3f5, 0x6fb9, 0x434c, {0xb6, 0x03, 0xd7, 0x3a, 0x88, 0xf6, 0x72, 0x26}};

struct TVdjPluginInfo8 {
    const char *PluginName;
    const char *Author;
    const char *Description;
    const char *Version;
    HBITMAP Bitmap;
    DWORD Flags;
};

struct TVdjPluginInterface8 {
    DWORD Type;
    const char *Xml;
    void *ImageBuffer;
    int ImageSize;
    HWND hWnd;
};

/* implemented by VirtualDJ */
struct IVdjCallbacks8 {
    virtual HRESULT VDJ_API SendCommand(const char *command) = 0;
    virtual HRESULT VDJ_API GetInfo(const char *command, double *result) = 0;
    virtual HRESULT VDJ_API GetStringInfo(const char *command, void *result, int size) = 0;
    virtual HRESULT VDJ_API DeclareParameter(void *parameter, int type, int id, const char *name,
                                             const char *shortName, float defaultvalue) = 0;
    virtual HRESULT VDJ_API GetSongBuffer(int pos, int nb, short **buffer) = 0;
};

class IVdjPlugin8 {
public:
    virtual HRESULT VDJ_API OnLoad() { return S_OK; }
    virtual HRESULT VDJ_API OnGetPluginInfo(TVdjPluginInfo8 *) { return E_NOTIMPL; }
    virtual ULONG VDJ_API Release() = 0;
#if defined(_MSC_VER) || defined(VDJ_ABI_REFERENCE)
    virtual ~IVdjPlugin8() {}
#else
    /* stands in for MSVC's scalar deleting destructor (one slot) */
    virtual void *VDJ_API MsvcDeletingDestructor(unsigned int flags) = 0;
#endif
    virtual HRESULT VDJ_API OnParameter(int) { return S_OK; }
    virtual HRESULT VDJ_API OnGetParameterString(int, char *, int) { return E_NOTIMPL; }
    virtual HRESULT VDJ_API OnGetUserInterface(TVdjPluginInterface8 *) { return E_NOTIMPL; }

    HINSTANCE hInstance;
    IVdjCallbacks8 *cb;

    HRESULT SendCommand(const char *command) { return cb->SendCommand(command); }
    HRESULT GetInfo(const char *command, double *result) { return cb->GetInfo(command, result); }
    HRESULT GetStringInfo(const char *command, char *result, int size) { return cb->GetStringInfo(command, result, size); }
};

class IVdjPluginDsp8 : public IVdjPlugin8 {
public:
    virtual HRESULT VDJ_API OnStart() { return 0; }
    virtual HRESULT VDJ_API OnStop() { return 0; }
    virtual HRESULT VDJ_API OnProcessSamples(float *buffer, int nb) = 0;

    int SampleRate;
    int SongBpm;
    double SongPosBeats;
};
