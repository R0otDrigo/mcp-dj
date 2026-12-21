/*
 * pmshim.c - fake PortMidi library for TESTING ONLY.
 *
 * Exposes one virtual MIDI device pair named "MCP Bridge" to an app that
 * links libportmidi dynamically (Mixxx on Linux). Raw MIDI bytes are
 * carried over TCP to 127.0.0.1:$MCPDJ_SHIM_PORT (default 7777), where the
 * MCP server's TcpShimTransport listens. Used because the CI container has
 * no ALSA sequencer. On real PCs use loopMIDI (Windows) or snd-virmidi.
 *
 * Build: gcc -shared -fPIC -O2 -o libportmidi.so.0 pmshim.c
 * Run:   LD_LIBRARY_PATH=<dir> mixxx ...
 */
#include <portmidi.h>
#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>

static PmDeviceInfo g_in = {1, "ALSA", "MCP Bridge", 1, 0, 0};
static PmDeviceInfo g_out = {1, "ALSA", "MCP Bridge", 0, 1, 0};
static int g_fd = -1;
static pthread_mutex_t g_mu = PTHREAD_MUTEX_INITIALIZER;

/* input parse state */
static unsigned char g_buf[65536];
static size_t g_len = 0;

static int shim_port(void) {
    const char *p = getenv("MCPDJ_SHIM_PORT");
    return p ? atoi(p) : 7777;
}

static void ensure_conn(void) {
    if (g_fd >= 0) return;
    int fd = socket(AF_INET, SOCK_STREAM, 0);
    if (fd < 0) return;
    struct sockaddr_in a;
    memset(&a, 0, sizeof a);
    a.sin_family = AF_INET;
    a.sin_port = htons((unsigned short)shim_port());
    a.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    if (connect(fd, (struct sockaddr *)&a, sizeof a) != 0) { close(fd); return; }
    int one = 1;
    setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &one, sizeof one);
    fcntl(fd, F_SETFL, fcntl(fd, F_GETFL) | O_NONBLOCK);
    g_fd = fd;
    g_len = 0;
}

static void drop_conn(void) { if (g_fd >= 0) close(g_fd); g_fd = -1; g_len = 0; }

static void pump(void) {
    ensure_conn();
    if (g_fd < 0) return;
    for (;;) {
        if (g_len >= sizeof g_buf) { g_len = 0; }
        ssize_t n = recv(g_fd, g_buf + g_len, sizeof g_buf - g_len, 0);
        if (n > 0) { g_len += (size_t)n; continue; }
        if (n == 0) { drop_conn(); return; }
        if (errno == EAGAIN || errno == EWOULDBLOCK) return;
        drop_conn();
        return;
    }
}

static void send_all(const unsigned char *b, size_t n) {
    ensure_conn();
    if (g_fd < 0) return;
    while (n > 0) {
        ssize_t w = send(g_fd, b, n, MSG_NOSIGNAL);
        if (w > 0) { b += w; n -= (size_t)w; continue; }
        if (w < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) { usleep(200); continue; }
        drop_conn();
        return;
    }
}

PmError Pm_Initialize(void) { return pmNoError; }
PmError Pm_Terminate(void) { pthread_mutex_lock(&g_mu); drop_conn(); pthread_mutex_unlock(&g_mu); return pmNoError; }
int Pm_CountDevices(void) { return 2; }
const PmDeviceInfo *Pm_GetDeviceInfo(PmDeviceID id) {
    if (id == 0) return &g_in;
    if (id == 1) return &g_out;
    return NULL;
}
const char *Pm_GetErrorText(PmError e) { (void)e; return "pmshim error"; }

PmError Pm_OpenInput(PortMidiStream **s, PmDeviceID id, void *di, int32_t bs, PmTimeProcPtr tp, void *ti) {
    (void)di; (void)bs; (void)tp; (void)ti;
    if (id != 0) return pmInvalidDeviceId;
    *s = (PortMidiStream *)&g_in; g_in.opened = 1;
    pthread_mutex_lock(&g_mu); ensure_conn(); pthread_mutex_unlock(&g_mu);
    return pmNoError;
}
PmError Pm_OpenOutput(PortMidiStream **s, PmDeviceID id, void *di, int32_t bs, PmTimeProcPtr tp, void *ti, int32_t lat) {
    (void)di; (void)bs; (void)tp; (void)ti; (void)lat;
    if (id != 1) return pmInvalidDeviceId;
    *s = (PortMidiStream *)&g_out; g_out.opened = 1;
    return pmNoError;
}
PmError Pm_Close(PortMidiStream *s) {
    if (s == (PortMidiStream *)&g_in) g_in.opened = 0;
    if (s == (PortMidiStream *)&g_out) g_out.opened = 0;
    return pmNoError;
}

/* number of whole messages ready at the start of g_buf (in bytes) */
static size_t complete_prefix(void) {
    size_t i = 0;
    while (i < g_len) {
        unsigned char st = g_buf[i];
        if (st == 0xF0) {
            size_t j = i + 1;
            while (j < g_len && g_buf[j] != 0xF7) j++;
            if (j >= g_len) break;
            i = j + 1;
        } else if (st & 0x80) {
            size_t need = ((st & 0xF0) == 0xC0 || (st & 0xF0) == 0xD0) ? 2 : 3;
            if (st >= 0xF8) need = 1;
            if (i + need > g_len) break;
            i += need;
        } else {
            i++; /* stray data byte, skip */
        }
    }
    return i;
}

PmError Pm_Poll(PortMidiStream *s) {
    (void)s;
    pthread_mutex_lock(&g_mu);
    pump();
    int r = complete_prefix() > 0;
    pthread_mutex_unlock(&g_mu);
    return (PmError)r;
}

int Pm_Read(PortMidiStream *s, PmEvent *buf, int32_t len) {
    (void)s;
    pthread_mutex_lock(&g_mu);
    pump();
    size_t avail = complete_prefix();
    size_t i = 0;
    int n = 0;
    while (i < avail && n < len) {
        unsigned char st = g_buf[i];
        if (st == 0xF0) {
            /* need ceil(sysexlen/4) events; stop if not enough room */
            size_t j = i; while (g_buf[j] != 0xF7) j++;
            size_t sl = j - i + 1;
            if ((int32_t)(n + (sl + 3) / 4) > len) break;
            for (size_t k = 0; k < sl; k += 4) {
                uint32_t m = 0;
                for (size_t b = 0; b < 4 && k + b < sl; b++) m |= ((uint32_t)g_buf[i + k + b]) << (8 * b);
                buf[n].message = (PmMessage)m; buf[n].timestamp = 0; n++;
            }
            i = j + 1;
        } else if (st & 0x80) {
            size_t need = ((st & 0xF0) == 0xC0 || (st & 0xF0) == 0xD0) ? 2 : 3;
            if (st >= 0xF8) need = 1;
            uint32_t m = st;
            if (need > 1) m |= ((uint32_t)g_buf[i + 1]) << 8;
            if (need > 2) m |= ((uint32_t)g_buf[i + 2]) << 16;
            buf[n].message = (PmMessage)m; buf[n].timestamp = 0; n++;
            i += need;
        } else {
            i++;
        }
    }
    memmove(g_buf, g_buf + i, g_len - i);
    g_len -= i;
    pthread_mutex_unlock(&g_mu);
    return n;
}

PmError Pm_WriteShort(PortMidiStream *s, PmTimestamp when, PmMessage msg) {
    (void)s; (void)when;
    unsigned char b[3] = {(unsigned char)(msg & 0xFF), (unsigned char)((msg >> 8) & 0xFF), (unsigned char)((msg >> 16) & 0xFF)};
    pthread_mutex_lock(&g_mu); send_all(b, 3); pthread_mutex_unlock(&g_mu);
    return pmNoError;
}

PmError Pm_WriteSysEx(PortMidiStream *s, PmTimestamp when, unsigned char *msg) {
    (void)s; (void)when;
    size_t n = 0; while (msg[n] != 0xF7) n++;
    pthread_mutex_lock(&g_mu); send_all(msg, n + 1); pthread_mutex_unlock(&g_mu);
    return pmNoError;
}

PmError Pm_Write(PortMidiStream *s, PmEvent *buffer, int32_t length) {
    for (int32_t i = 0; i < length; i++) Pm_WriteShort(s, 0, buffer[i].message);
    return pmNoError;
}
int Pm_HasHostError(PortMidiStream *s) { (void)s; return 0; }
void Pm_GetHostErrorText(char *msg, unsigned int len) { if (len) msg[0] = 0; }
