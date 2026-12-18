"""Host checks for the CIC controls and user-facing progress text."""
from pathlib import Path
import subprocess
import tempfile
import xml.etree.ElementTree as ET

plugin = Path(__file__).resolve().parents[1] / "src/plugin"
xml = ET.parse(plugin / "AAPlugin.xml")
controls = xml.findall(".//radiobutton")
assert [(c.get("action"), c.get("model"), c.get("textModel")) for c in controls] == [
    ("189", "246", "243"), ("204", "247", "244")]
for c in controls:
    assert xml.find(f".//raBoolModel[@id='{c.get('model')}']") is not None
    assert xml.find(f".//raDataModel[@id='{c.get('textModel')}']") is not None
assert xml.find(".//label").get("model") == "186"
buttons = xml.findall(".//hmiState[@id='10']/components/button")
assert [(b.get("action"), b.get("model")) for b in buttons] == [
    ("181", "240"), ("187", "241"), ("191", "245"), ("205", "248"),
    ("212", "249"), ("213", "250"), ("214", "251"), ("215", "252")]
for b in buttons:
    assert xml.find(f".//raAction[@id='{b.get('action')}']") is not None
    assert xml.find(f".//raDataModel[@id='{b.get('model')}']") is not None
src = (plugin / "AAPlugin.cpp").read_text(encoding="utf-8")
code = """#include <cassert>
#include "aap_i18n.h"
""" + src[src.index("static unsigned int str_eq"):src.index("static void copy_str")] + src[
    src.index("static bool status_prefix"):src.index("static void aa_poll_body();")
] + """
int main() {
    g_lang = aap_lang_from_cic(4);
    assert(str_eq(tr("USB Audio"), "Audio USB"));
    assert(str_eq(tr("Logging"), "Registro"));
    assert(str_eq(tr(startup_step("starting...",0,0,0)), "Arrancando 10%"));
    assert(str_eq(tr(startup_step("AA: connect the phone (9 s)",0,0,0)), "Esperando m\u00f3vil 20%"));
    assert(str_eq(tr(startup_step("AA: TLS handshake",0,0,0)), "Conectando m\u00f3vil 30%"));
    const char *video = "AA: video 60 frames 0 KB";
    assert(str_eq(tr(startup_step(video,0,0,0)), "Preparando v\u00eddeo 50%"));
    assert(str_eq(tr(startup_step(video,0,1,0)), "Preparando m\u00fasica 70%"));
    assert(str_eq(tr(startup_step(video,0,0,1)), "Abriendo 90%"));
    assert(str_eq(tr(startup_step(video,1,1,1)), "Conectado 100%"));
    assert(str_eq(tr(startup_step("AA: resetting the phone's USB",1,1,1)), "Reconectando m\u00f3vil"));
    assert(str_eq(tr("Disconnected"), "Desconectado"));
    assert(str_eq(tr("Unable to start"), "No se pudo iniciar"));
    assert(str_eq(tr("Unable to show"), "No se pudo mostrar"));
    assert(str_eq(tr("Error starting"), "Error al iniciar"));
    /* CarPlay dongle statuses map to the same neutral milestones */
    assert(str_eq(startup_step("Waiting for phone or CarPlay dongle on USB...",0,0,0), "Waiting for phone 20%"));
    assert(str_eq(startup_step("Waiting for CarPlay dongle on USB...",0,0,0), "Waiting for phone 20%"));
    assert(str_eq(startup_step("CarPlay dongle: connect (20 s)",0,0,0), "Waiting for phone 20%"));
    assert(str_eq(startup_step("CarPlay dongle: waiting for phone",0,0,0), "Waiting for phone 20%"));
    assert(str_eq(startup_step("CarPlay dongle detected",0,0,0), "Connecting phone 30%"));
    assert(str_eq(startup_step("CarPlay: phone connected",0,0,0), "Preparing video 50%"));
    assert(str_eq(startup_step("CarPlay running",0,0,0), "Preparing video 50%"));
    assert(str_eq(startup_step("Android Auto (dongle): phone connected",0,0,0), "Preparing video 50%"));
    assert(str_eq(startup_step("Android Auto (dongle) running",0,0,0), "Preparing video 50%"));
    /* option labels translated (Spanish) */
    assert(str_eq(tr("Night mode: On"), "Modo noche: S\u00ed"));
    assert(str_eq(tr("Driver side: Left"), "Conductor: Izquierda"));
    assert(str_eq(tr("Mode: Android Auto"), "Modo: Android Auto"));
    assert(str_eq(tr("Resolution: 1280x480"), "Resoluci\u00f3n: 1280x480"));
    assert(str_eq(tr("Delay: 150 ms"), "Retardo: 150 ms"));
    assert(str_eq(tr("CarPlay dongle not found"), "No se encontr\u00f3 el dongle CarPlay"));
}
"""
with tempfile.TemporaryDirectory() as tmp:
    exe = Path(tmp) / "progress.exe"
    subprocess.run(["g++", "-std=c++98", "-I", plugin, "-x", "c++", "-", "-o", exe],
                   input=code.encode(), check=True)
    subprocess.run([exe], check=True)
print("PASS CIC indicators, menu buttons, Spanish progress and CCPA milestones")
