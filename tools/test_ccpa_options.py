"""Host checks for the CIC option files: plugin writes them, ccpa_core reads them.

Extracts the real helpers from AAPlugin.cpp and ccpa_core.c, builds them on the
PC (no QNX headers) and exercises the defaults, toggles and round-trips.
"""
from pathlib import Path
import re
import subprocess
import tempfile

root = Path(__file__).resolve().parents[1]
plugin = root / "src/plugin"
p_src = (plugin / "AAPlugin.cpp").read_text(encoding="utf-8")
c_src = (root / "src/libcicaa/ccpa_core.c").read_text(encoding="utf-8")

# i18n table: 7 non-empty columns per row, unique keys, option labels present.
i18n = (plugin / "aap_i18n.h").read_text(encoding="utf-8")
rows = re.findall(r'^\s*\{\{([^\n]+)\}\},', i18n, re.M)
keys = []
for r in rows:
    vals = re.findall(r'"((?:[^"\\]|\\.)*)"', r)
    assert len(vals) == 7 and all(vals), vals
    keys.append(vals[0])
assert len(keys) == len(set(keys))
for k in ("Night mode: On", "Night mode: Off", "Driver side: Right", "Driver side: Left",
          "Mode: Auto", "Mode: CarPlay", "Mode: Android Auto",
          "Resolution: 1280x480", "Resolution: 800x480",
          "Delay: 150 ms", "Delay: 300 ms", "Delay: custom", "CarPlay dongle not found"):
    assert k in keys, k

plugin_helpers = (
    p_src[p_src.index("static unsigned int put_int("):p_src.index("static long mono_ms() {")] +
    p_src[p_src.index("static int file_exists"):p_src.index("/* ---------------- logging")] +
    p_src[p_src.index("static bool status_prefix"):p_src.index("static void aa_poll_body();")]
)
core_helpers = c_src[c_src.index("/* nightmode.txt:"):c_src.index("static int cc_start(cc_t *c)")]

code = r"""
#ifdef _WIN32
#define _CRT_NONSTDC_NO_DEPRECATE
#define _CRT_SECURE_NO_WARNINGS
#endif
#include <cassert>
#include <cstdio>
#include <cstring>
#include <cstdlib>
#include <fcntl.h>
#ifndef F_OK
#define F_OK 0
#endif
#ifdef _WIN32
#include <io.h>
#include <direct.h>
#define mkdir1(d) _mkdir(d)
#define O_BINARY _O_BINARY
#else
#include <unistd.h>
#include <sys/stat.h>
#define mkdir1(d) mkdir(d, 0755)
#define O_BINARY 0
#endif
#include "aap_paths.h"
#include "aap_i18n.h"

#undef AAP_DIR
#define AAP_DIR "aap"
#undef AAP_NIGHTMODE_TXT
#define AAP_NIGHTMODE_TXT AAP_DIR "/nightmode.txt"
#undef AAP_DRIVER_TXT
#define AAP_DRIVER_TXT AAP_DIR "/driver.txt"
#undef AAP_CCPA_TXT
#define AAP_CCPA_TXT AAP_DIR "/ccpa.txt"
#undef AAP_CCPA_ONLY
#define AAP_CCPA_ONLY AAP_DIR "/ccpa.only"
#undef AAP_CCPA_OFF
#define AAP_CCPA_OFF AAP_DIR "/ccpa.off"
#undef AAP_AAUDIO_ON
#define AAP_AAUDIO_ON AAP_DIR "/aaaudio.on"
#undef AAP_CCPA_USBAUDIO_ON
#define AAP_CCPA_USBAUDIO_ON AAP_DIR "/ccpa_usbaudio.on"

""" + plugin_helpers + r"""
typedef struct {
    unsigned w, h, fps, dpi, mediadelay;
    int usbaudio, night;
} cc_t;
""" + core_helpers + r"""
static void put_file(const char *p, const char *s) {
    int f = open(p, O_WRONLY | O_CREAT | O_TRUNC | O_BINARY, 0644);
    assert(f >= 0);
    assert(write(f, s, (unsigned)strlen(s)) == (int)strlen(s));
    close(f);
}
static int cicaa_ccpa(void) {   /* mirror of the cicaa.c backend selection */
    return access(AAP_CCPA_OFF, F_OK) != 0 ? (access(AAP_CCPA_ONLY, F_OK) == 0 ? 2 : 1) : 0;
}

int main(void) {
    mkdir1("aap");
    unlink(AAP_NIGHTMODE_TXT); unlink(AAP_DRIVER_TXT); unlink(AAP_CCPA_TXT);
    unlink(AAP_CCPA_ONLY); unlink(AAP_CCPA_OFF); unlink(AAP_CCPA_USBAUDIO_ON);

    /* defaults: day, RHD/right, Auto, 800x480@30 dpi 140 delay 300, BT audio */
    assert(night_mode_on() == 0 && cc_night_mode() == 0);
    assert(driver_is_right() == 1 && cc_driver_right() == 1);
    assert(backend_mode() == 0 && cicaa_ccpa() == 1);
    unsigned w, h, fps, dpi, delay;
    ccpa_cfg_get(&w, &h, &fps, &dpi, &delay);
    assert(w == 800 && h == 480 && fps == 30 && dpi == 140 && delay == 300);
    cc_t c; memset(&c, 0, sizeof c);
    cc_config(&c);
    assert(c.w == 800 && c.h == 480 && c.fps == 30 && c.dpi == 140 && c.mediadelay == 300);
    assert(c.night == 0 && c.usbaudio == 0);

    /* night mode: plugin write <-> core read; day/whitespace/missing */
    night_write(1);
    assert(night_mode_on() == 1 && cc_night_mode() == 1);
    night_write(0);
    assert(night_mode_on() == 0 && cc_night_mode() == 0);
    put_file(AAP_NIGHTMODE_TXT, "  \nnight\n");
    assert(night_mode_on() == 1 && cc_night_mode() == 1);
    put_file(AAP_NIGHTMODE_TXT, "day\n");
    assert(night_mode_on() == 0 && cc_night_mode() == 0);
    unlink(AAP_NIGHTMODE_TXT);

    /* driver side toggle */
    driver_write(0);
    assert(driver_is_right() == 0 && cc_driver_right() == 0);
    driver_write(1);
    assert(driver_is_right() == 1 && cc_driver_right() == 1);
    put_file(AAP_DRIVER_TXT, "LEFT\n");
    assert(driver_is_right() == 0 && cc_driver_right() == 0);
    put_file(AAP_DRIVER_TXT, "right\n");
    assert(driver_is_right() == 1 && cc_driver_right() == 1);
    unlink(AAP_DRIVER_TXT);
    assert(driver_is_right() == 1 && cc_driver_right() == 1);

    /* backend cycle: plugin 0 Auto, 1 CarPlay only, 2 AA only <-> cicaa 1, 2, 0 */
    for (int step = 0; step < 6; ++step) {
        int m = backend_mode();
        if (m == 0) assert(cicaa_ccpa() == 1);
        else if (m == 1) { assert(cicaa_ccpa() == 2); assert(access(AAP_CCPA_ONLY, F_OK) == 0 && access(AAP_CCPA_OFF, F_OK) != 0); }
        else { assert(cicaa_ccpa() == 0); assert(access(AAP_CCPA_ONLY, F_OK) != 0 && access(AAP_CCPA_OFF, F_OK) == 0); }
        backend_write((m + 1) % 3);
    }
    assert(backend_mode() == 0 && access(AAP_CCPA_ONLY, F_OK) != 0 && access(AAP_CCPA_OFF, F_OK) != 0);
    backend_write(1); put_file(AAP_CCPA_OFF, "");     /* both flags: plugin shows ONLY, cicaa uses OFF */
    assert(backend_mode() == 1 && cicaa_ccpa() == 0);
    backend_write(0);

    /* ccpa.txt round-trip and toggles */
    ccpa_cfg_write(1280, 480, 30, 140, 150);
    ccpa_cfg_get(&w, &h, &fps, &dpi, &delay);
    assert(w == 1280 && h == 480 && fps == 30 && dpi == 140 && delay == 150);
    memset(&c, 0, sizeof c); cc_config(&c);
    assert(c.w == 1280 && c.h == 480 && c.fps == 30 && c.dpi == 140 && c.mediadelay == 150);
    ccpa_cfg_get(&w, &h, &fps, &dpi, &delay);
    if (w >= 1280) { w = 800; h = 480; } else { w = 1280; h = 480; }
    ccpa_cfg_write(w, h, fps, dpi, delay);
    memset(&c, 0, sizeof c); cc_config(&c);
    assert(c.w == 800 && c.h == 480 && c.fps == 30 && c.dpi == 140 && c.mediadelay == 150);
    ccpa_cfg_get(&w, &h, &fps, &dpi, &delay);
    delay = delay >= 300 ? 150 : 300;
    ccpa_cfg_write(w, h, fps, dpi, delay);
    memset(&c, 0, sizeof c); cc_config(&c);
    assert(c.mediadelay == 300);
    ccpa_cfg_get(&w, &h, &fps, &dpi, &delay);
    assert(delay == 300);
    ccpa_cfg_write(1280, 480, 30, 140, 200);       /* custom delay -> label */
    memset(&c, 0, sizeof c); cc_config(&c);
    assert(c.mediadelay == 200 && !(200 <= 150) && !(200 >= 300));

    /* night mode and USB audio flags read by ccpa_core */
    night_write(1);
    put_file(AAP_CCPA_USBAUDIO_ON, "");
    memset(&c, 0, sizeof c); cc_config(&c);
    assert(c.night == 1 && c.usbaudio == 1);
    night_write(0);
    unlink(AAP_CCPA_USBAUDIO_ON);

    /* neutral progress keys for CCPA/AA statuses */
    assert(str_eq(startup_step("starting...", 0, 0, 0), "Starting 10%"));
    assert(str_eq(startup_step("Waiting for phone on USB...", 0, 0, 0), "Waiting for phone 20%"));
    assert(str_eq(startup_step("AA: connect the phone (9 s)", 0, 0, 0), "Waiting for phone 20%"));
    assert(str_eq(startup_step("Waiting for phone or CarPlay dongle on USB...", 0, 0, 0), "Waiting for phone 20%"));
    assert(str_eq(startup_step("Waiting for CarPlay dongle on USB...", 0, 0, 0), "Waiting for phone 20%"));
    assert(str_eq(startup_step("CarPlay dongle: connect (20 s)", 0, 0, 0), "Waiting for phone 20%"));
    assert(str_eq(startup_step("CarPlay dongle: waiting for phone", 0, 0, 0), "Waiting for phone 20%"));
    assert(str_eq(startup_step("CarPlay dongle detected", 0, 0, 0), "Connecting phone 30%"));
    assert(str_eq(startup_step("AA: TLS handshake", 0, 0, 0), "Connecting phone 30%"));
    assert(str_eq(startup_step("AA: session active", 0, 0, 0), "Preparing video 50%"));
    assert(str_eq(startup_step("AA: video 60 frames 0 KB", 0, 0, 0), "Preparing video 50%"));
    assert(str_eq(startup_step("CarPlay: phone connected", 0, 0, 0), "Preparing video 50%"));
    assert(str_eq(startup_step("Android Auto (dongle): phone connected", 0, 0, 0), "Preparing video 50%"));
    assert(str_eq(startup_step("Dongle: phone connected", 0, 0, 0), "Preparing video 50%"));
    assert(str_eq(startup_step("CarPlay running", 0, 0, 0), "Preparing video 50%"));
    assert(str_eq(startup_step("Android Auto (dongle) running", 0, 0, 0), "Preparing video 50%"));
    assert(str_eq(startup_step("AA: video x", 0, 1, 0), "Preparing music 70%"));
    assert(str_eq(startup_step("AA: video x", 0, 0, 1), "Opening 90%"));
    assert(str_eq(startup_step("AA: video x", 1, 1, 1), "Connected 100%"));
    assert(str_eq(startup_step("AA: resetting the phone's USB", 1, 1, 1), "Reconnecting phone"));

    /* every option label has a translation in every language */
    const char *labels[] = {
        "Night mode: On", "Night mode: Off", "Driver side: Right", "Driver side: Left",
        "Mode: Auto", "Mode: CarPlay", "Mode: Android Auto",
        "Resolution: 1280x480", "Resolution: 800x480",
        "Delay: 150 ms", "Delay: 300 ms", "Delay: custom", "CarPlay dongle not found"
    };
    for (int l = 1; l < AAP_LANGS; ++l) {
        g_lang = l;
        for (unsigned i = 0; i < sizeof labels / sizeof labels[0]; ++i)
            assert(strlen(tr(labels[i])) > 0 && !aap_streq(tr(labels[i]), labels[i]));
    }
    puts("PASS option files/toggles, ccpa_core config readback, CCPA progress mapping, i18n");
    return 0;
}
"""

with tempfile.TemporaryDirectory() as tmp:
    exe = Path(tmp) / "options.exe"
    subprocess.run(["g++", "-std=c++14", "-I", plugin, "-I", root / "src/common",
                    "-x", "c++", "-", "-o", exe], input=code.encode(), check=True)
    subprocess.run([exe], cwd=tmp, check=True)
print("PASS option files, backend mapping, ccpa.txt round-trip, CCPA progress, i18n")
