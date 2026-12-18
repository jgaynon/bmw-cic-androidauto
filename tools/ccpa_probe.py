#!/usr/bin/env python3
"""Talk to a Carlinkit CPC200-CCPA dongle from a PC, before trying it in the car.

Sends the same start sequence as libcicaa (src/libcicaa/ccpa_core.c), logs every
message and saves the H.264 stream to a file you can play with ffplay.

    pip install pyusb            (Windows: also install the WinUSB driver for the
                                   dongle's "Auto Box Interface", 1314:1520/1521
                                   interface 0, with Zadig)
    python tools/ccpa_probe.py --seconds 60 --out ccpa.h264
    ffplay -f h264 ccpa.h264
"""
import argparse
import json
import os
import struct
import sys
import time

import usb.core
import usb.util

MAGIC = 0x55AA55AA
IDS = [(0x1314, 0x1520), (0x1314, 0x1521)]
NAMES = {0x01: 'Open', 0x02: 'Plugged', 0x03: 'Phase', 0x04: 'Unplugged', 0x06: 'Video',
         0x07: 'Audio', 0x08: 'Command', 0x0a: 'BtAddress', 0x0c: 'BtPIN', 0x0d: 'BtName',
         0x0e: 'WifiName', 0x12: 'BtPaired', 0x14: 'Manufacturer', 0x19: 'BoxSettings',
         0x2a: 'Media', 0xcc: 'SoftwareVersion'}

# Same command values as src/libcicaa/ccpa_core.c (node-CarPlay CommandMapping).
INPUT_CMDS = {
    'left': 100, 'right': 101, 'select_down': 104, 'select_up': 105, 'back': 106,
    'up': 113, 'down': 114, 'home': 200, 'playpause': 203, 'next': 204, 'prev': 205,
}
# iDrive actions in ccpa_core.c: press = 23 down (104) then up (105); directions/back/home on down.


def frame(msg_type, payload=b''):
    return struct.pack('<IIII', MAGIC, len(payload), msg_type, msg_type ^ 0xFFFFFFFF) + payload


def send_file(name, content):
    n = name.encode('ascii') + b'\0'
    return frame(0x99, struct.pack('<I', len(n)) + n + struct.pack('<I', len(content)) + content)


def u32(v):
    return struct.pack('<I', v)


def cmd(v):
    return frame(0x08, u32(v))


def parse_script(s):
    out = []
    for tok in s.split(','):
        tok = tok.strip().lower()
        if not tok:
            continue
        if tok in INPUT_CMDS:
            out.append(INPUT_CMDS[tok])
        elif tok == 'press':
            out.extend([104, 105])
        else:
            out.append(int(tok, 0))
    return out


class KeyReader:
    """Non-blocking single-key reader (msvcrt on Windows, termios on Unix)."""
    def __init__(self):
        self.win = os.name == 'nt'
        self.saved = None
        if self.win:
            import msvcrt
            self.msvcrt = msvcrt
        else:
            import termios, tty, select
            self.termios, self.tty, self.select = termios, tty, select
            if sys.stdin.isatty():
                self.saved = termios.tcgetattr(sys.stdin)
                tty.setcbreak(sys.stdin)

    def close(self):
        if self.saved is not None:
            self.termios.tcsetattr(sys.stdin, self.termios.TCSADRAIN, self.saved)
            self.saved = None

    def read(self):
        if self.win:
            if not self.msvcrt.kbhit():
                return None
            c = self.msvcrt.getwch()
            if c in ('\x00', '\xe0'):
                c2 = self.msvcrt.getwch()
                return {'H': 'up', 'P': 'down', 'K': 'left', 'M': 'right'}.get(c2)
            return {'\r': 'press', '\n': 'press', ' ': 'select_down', '\x08': 'back',
                    '\x1b': 'back', 'h': 'home', 'p': 'playpause', 'n': 'next', 'b': 'prev'}.get(c.lower())
        if not sys.stdin.isatty():
            return None
        r, _, _ = self.select.select([sys.stdin], [], [], 0)
        if not r:
            return None
        c = sys.stdin.read(1)
        if c == '\x1b':
            rest = sys.stdin.read(2) if self.select.select([sys.stdin], [], [], 0.02)[0] else ''
            return {'[A': 'up', '[B': 'down', '[D': 'left', '[C': 'right'}.get(rest, 'back')
        return {'\n': 'press', ' ': 'select_down', '\x7f': 'back', 'h': 'home',
                'p': 'playpause', 'n': 'next', 'b': 'prev'}.get(c.lower())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--width', type=int, default=800)
    ap.add_argument('--height', type=int, default=480)
    ap.add_argument('--fps', type=int, default=30)
    ap.add_argument('--dpi', type=int, default=140)
    ap.add_argument('--seconds', type=int, default=60)
    ap.add_argument('--out', default='ccpa.h264')
    ap.add_argument('--usb-audio', action='store_true', help='audio over USB instead of phone Bluetooth')
    ap.add_argument('--input', action='store_true',
                    help='send CarPlay input commands from the keyboard (arrows, Enter=press, Backspace=back, '
                         'H=home, P=play/pause, N=next, B=previous)')
    ap.add_argument('--script', default='',
                    help='comma-separated commands sent after video starts, e.g. "right,right,press,down,back" '
                         '(names from ' + ', '.join(sorted(INPUT_CMDS)) + ', press, or raw Command numbers '
                         'such as 5=Siri, 16/17=night mode on/off)')
    ap.add_argument('--script-delay', type=float, default=1.5, help='seconds between script commands')
    ap.add_argument('--lhd', action='store_true', help='send hand_drive_mode=0 (left-hand drive); default is RHD=1')
    ap.add_argument('--night', action='store_true', help='start with night mode on (/tmp/night_mode = 1)')
    ap.add_argument('--delay', type=int, default=300, help='BoxSettings mediaDelay in ms (default 300)')
    ap.add_argument('--mic', action='store_true',
                    help='answer dongle car-microphone requests (Audio cmd 4/8 -> 5/9) with silent '
                         '16 kHz mono S16LE SendAudio packets, like ccpa_core cc_mic_send')
    ap.add_argument('--android-work-mode', type=int, default=1, choices=(0, 1),
                    help='value sent to /etc/android_work_mode (persistent on the dongle; 1 = Android Auto via dongle, '
                         '0 may restore the composite USB mode)')
    a = ap.parse_args()

    last_err = ''
    def try_open():
        nonlocal last_err
        dev = None
        for vid, pid in IDS:
            dev = usb.core.find(idVendor=vid, idProduct=pid)
            if dev:
                break
        if dev is None:
            return None
        try:
            try:
                prod = usb.util.get_string(dev, dev.iProduct)
            except Exception:
                prod = ''
            try:
                cfg = dev.get_active_configuration()
            except usb.core.USBError:
                dev.set_configuration(1)
                cfg = dev.get_active_configuration()
            intf = None
            for inum in sorted({i.bInterfaceNumber for i in cfg}):   # vendor-specific interface (not the dongle's mass storage)
                cand = cfg[(inum, 0)]
                if cand.bInterfaceClass == 0xFF:
                    intf = cand
                    break
            if intf is None:
                intf = cfg[(0, 0)]
            ep_in = usb.util.find_descriptor(intf, custom_match=lambda e: usb.util.endpoint_direction(e.bEndpointAddress) == usb.util.ENDPOINT_IN)
            ep_out = usb.util.find_descriptor(intf, custom_match=lambda e: usb.util.endpoint_direction(e.bEndpointAddress) == usb.util.ENDPOINT_OUT)
            if ep_in is None or ep_out is None:
                raise usb.core.USBError('no bulk endpoints')
            usb.util.claim_interface(dev, intf.bInterfaceNumber)
            print(f'found {dev.idVendor:04x}:{dev.idProduct:04x} {prod!r} iface={intf.bInterfaceNumber}')
            return dev, intf, ep_in, ep_out
        except Exception as e:
            last_err = str(e)
            try:
                usb.util.dispose_resources(dev)
            except Exception:
                pass
            return None

    # The dongle can re-enumerate while it boots: wait for a present window.
    deadline = time.time() + 25
    opened = None
    while time.time() < deadline and opened is None:
        opened = try_open()
        if opened is None:
            time.sleep(0.15)
    if opened is None:
        sys.exit(f'No/openable CCPA dongle (1314:1520/1521) found. Wrong model, or no WinUSB/libusbK driver? '
                 f'On Windows install the driver with Zadig for "Auto Box" / interface 0. {last_err}')
    dev, intf, ep_in, ep_out = opened

    def tx(b):
        ep_out.write(b, timeout=2000)

    t0 = time.time()
    last_hb = t0
    wifi_sent = False
    frames = 0
    buf = b''
    mic_on = False
    mic_pcm = b'\0' * 1000          # 500 samples = 31.25 ms at 16 kHz mono S16LE
    next_mic = 0.0
    audio_seen = set()
    audio_counts = {}
    last_frame_req = 0.0
    def send_mic():
        # AudioData: decodeType 5 (16 kHz mono) | volume 0.0f | audioType 3 (mic) | PCM
        tx(frame(0x07, struct.pack('<IfI', 5, 0.0, 3) + mic_pcm))
    script = parse_script(a.script)
    script_i = 0
    script_at = None
    if a.input:
        print('input: arrows=knob/back? (Left/Right/Up/Down), Enter=press, Backspace=back, H=home, '
              'P=play/pause, N=next, B=prev; Ctrl+C to stop')
        keys = KeyReader()
    else:
        keys = None
    try:
        tx(send_file('/tmp/screen_dpi', u32(a.dpi)))
        tx(frame(0x01, struct.pack('<7I', a.width, a.height, a.fps, 5, 49152, 2, 2)))
        tx(send_file('/tmp/night_mode', u32(1 if a.night else 0)))
        tx(send_file('/tmp/hand_drive_mode', u32(0 if a.lhd else 1)))
        tx(send_file('/tmp/charge_mode', u32(1)))
        tx(send_file('/etc/box_name', b'BMW CIC'))
        tx(frame(0x19, json.dumps({'mediaDelay': a.delay, 'syncTime': int(time.time()),
                                   'androidAutoSizeW': a.width, 'androidAutoSizeH': a.height}).encode()))
        for c in (1000, 25, 7, 23 if a.usb_audio else 22):
            tx(cmd(c))
        tx(send_file('/etc/android_work_mode', u32(a.android_work_mode)))
        with open(a.out, 'wb') as out:
            while time.time() - t0 < a.seconds:
                now = time.time()
                if now - last_hb >= 2:
                    tx(frame(0xAA))
                    last_hb = now
                if not wifi_sent and now - t0 >= 1:
                    tx(cmd(1002))
                    wifi_sent = True
                if keys is not None:
                    k = keys.read()
                    if k in INPUT_CMDS:
                        v = INPUT_CMDS[k]
                        tx(cmd(v))
                        print(f'[{now - t0:6.1f}] input {k} -> Command {v}')
                    elif k == 'press':
                        tx(cmd(INPUT_CMDS['select_down'])); time.sleep(0.12); tx(cmd(INPUT_CMDS['select_up']))
                        print(f'[{now - t0:6.1f}] input press -> Command 104 then 105')
                if script and frames and script_i < len(script):
                    if script_at is None:
                        script_at = now + a.script_delay
                    if now >= script_at:
                        v = script[script_i]; script_i += 1; script_at = now + a.script_delay
                        tx(cmd(v))
                        names = {val: name for name, val in INPUT_CMDS.items()}
                        print(f'[{now - t0:6.1f}] script -> Command {v} ({names.get(v, "?")})')
                if mic_on:
                    if now >= next_mic:
                        send_mic()
                        next_mic = max(now, next_mic) + 0.03125
                if frames and now - last_frame_req >= 5:      # CarPlay: keyframe request every 5 s
                    tx(cmd(12))
                    last_frame_req = now
                try:
                    buf += bytes(ep_in.read(65536, timeout=10 if mic_on else 100))
                except usb.core.USBTimeoutError:
                    continue
                while len(buf) >= 16:
                    magic, ln, typ, chk = struct.unpack('<IIII', buf[:16])
                    if magic != MAGIC or chk != typ ^ 0xFFFFFFFF:
                        print('bad header', buf[:16].hex())
                        buf = buf[1:]
                        continue
                    if len(buf) < 16 + ln:
                        break
                    p = buf[16:16 + ln]
                    buf = buf[16 + ln:]
                    name = NAMES.get(typ, f'0x{typ:02x}')
                    if typ == 0x06:
                        w, h, flags = struct.unpack('<III', p[:12])
                        out.write(p[20:])
                        frames += 1
                        if frames == 1:
                            last_frame_req = now
                        if frames == 1 or frames % 100 == 0:
                            print(f'[{now - t0:6.1f}] Video {w}x{h} flags={flags:#x} frames={frames}')
                        if frames % 150 == 0:
                            tx(cmd(12))
                    elif typ == 0x07:
                        dt, vol, at = struct.unpack('<IfI', p[:12])
                        if len(p) == 13:
                            acmd = struct.unpack('<b', p[12:13])[0]
                            print(f'[{now - t0:6.1f}] Audio decode={dt} type={at} cmd={acmd}')
                            if a.mic:
                                if acmd in (4, 8):
                                    mic_on = True; next_mic = 0.0
                                    print(f'[{now - t0:6.1f}] mic requested (cmd={acmd}) -> SendAudio silent 16k mono')
                                elif acmd in (5, 9):
                                    mic_on = False
                        elif len(p) <= 16:
                            print(f'[{now - t0:6.1f}] Audio decode={dt} type={at} len={len(p)}')
                        else:
                            key = (dt, at)
                            audio_counts[key] = audio_counts.get(key, 0) + 1
                            if key not in audio_seen:
                                audio_seen.add(key)
                                print(f'[{now - t0:6.1f}] Audio PCM decode={dt} type={at} first={len(p) - 12}B')
                    elif typ in (0x0d, 0x0e, 0x19, 0xcc, 0x0a, 0x12):
                        print(f'[{now - t0:6.1f}] {name}: {p.decode("ascii", "replace")}')
                    else:
                        vals = [struct.unpack_from('<I', p, i)[0] for i in range(0, min(len(p), 32) - 3, 4)]
                        print(f'[{now - t0:6.1f}] {name} len={ln} {vals}')
    except usb.core.USBError as e:
        print(f'USB error after {time.time() - t0:.1f}s: {e}')
    finally:
        if keys is not None:
            keys.close()
        try:
            usb.util.release_interface(dev, intf.bInterfaceNumber)
        except Exception:
            pass
        try:
            usb.util.dispose_resources(dev)
        except Exception:
            pass
    if audio_counts:
        print('audio PCM frames by (decodeType, audioType): ' +
              ', '.join(f'{dt}/{at}: {n}' for (dt, at), n in sorted(audio_counts.items())))
    print(f'done: {frames} video frames -> {a.out}')


if __name__ == '__main__':
    main()
