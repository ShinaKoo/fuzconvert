#!/usr/bin/env python3
"""Builds test material with no game files: a few .fuz voice files and a small
Data folder (one plain plugin, one localized plugin with loose string tables)
holding their words.

Usage: make_sample.py <out dir>
Writes <out>/Data/Skyrim.esm, <out>/Data/Strings/..., <out>/Data/TestMod.esp,
       <out>/Data/Sound/Voice/<plugin>/MaleNord/*.fuz, <out>/expected.tsv

The audio is a tone encoded as WMA v2 by ffmpeg and packed as xWMA, the way the
game's files are (44.1 kHz mono 48 kbit/s). The lip block is filler bytes.
"""
import struct
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path


def chunks(data):
    p = 12
    while p + 8 <= len(data):
        tag, size = struct.unpack_from("<4sI", data, p)
        yield tag, data[p + 8: p + 8 + size]
        p += 8 + size + (size & 1)


def xwma(seconds, freq):
    with tempfile.TemporaryDirectory() as tmp:
        wav = Path(tmp) / "a.wav"
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi",
                        "-i", f"sine=frequency={freq}:duration={seconds},aformat=sample_rates=44100:channel_layouts=mono",
                        "-c:a", "wmav2", "-b:a", "48k", "-f", "wav", str(wav)], check=True)
        data = wav.read_bytes()
    fmt = audio = None
    for tag, body in chunks(data):
        if tag == b"fmt ":
            fmt = body
        elif tag == b"data":
            audio = body
    # The game's files carry no codec extra bytes: ffmpeg then assumes the
    # settings xWMAEncode uses. ffmpeg's own WMA encoder uses others, so its
    # extra bytes are kept here or the tone would not decode.
    tag, channels, rate, avg, align, bits = struct.unpack_from("<HHIIHH", fmt)
    packets = len(audio) // align
    per_packet = len(audio) and int(seconds * rate * 2 * channels / max(packets, 1))
    dpds = struct.pack(f"<{packets}I", *[(i + 1) * per_packet for i in range(packets)])
    body = b"XWMA"
    for t, b in ((b"fmt ", fmt), (b"dpds", dpds), (b"data", audio)):
        body += t + struct.pack("<I", len(b)) + b + (b"\x00" if len(b) & 1 else b"")
    return b"RIFF" + struct.pack("<I", len(body)) + body


def fuz(audio):
    lip = b"\x01\x00\x00\x00" + bytes(range(60))
    return b"FUZE" + struct.pack("<II", 1, len(lip)) + lip + audio


def sub(tag, body):
    return tag + struct.pack("<H", len(body)) + body


def record(tag, form_id, body, flags=0):
    return tag + struct.pack("<IIIII", len(body), flags, form_id, 0, 0) + body


def group(label, contents, kind=0):
    return b"GRUP" + struct.pack("<I", 24 + len(contents)) + label + struct.pack("<IIII", kind, 0, 0, 0)[:12] + contents


def trdt(number):
    return sub(b"TRDT", struct.pack("<IiI", 0, 50, 0) + bytes([number, 0, 0, 0]) + struct.pack("<I", 0) + bytes(4))


def plugin(masters, localized, infos):
    """infos: [(form id, [(response number, NAM1 body bytes)])] in one topic."""
    head = sub(b"HEDR", struct.pack("<fII", 1.7, len(infos) + 1, 0x800))
    for m in masters:
        head += sub(b"MAST", m.encode() + b"\x00") + sub(b"DATA", bytes(8))
    tes4 = record(b"TES4", 0, head, 0x81 if localized else 0x1)
    topic_id = 0x00010000 | (len(masters) << 24)
    dial = record(b"DIAL", topic_id, sub(b"EDID", b"TestTopic\x00") + sub(b"DATA", bytes([0, 0, 0, 0])))
    kids = b""
    for form, responses in infos:
        body = b""
        for number, nam1 in responses:
            body += trdt(number) + sub(b"NAM1", nam1)
        kids += record(b"INFO", form, body)
    return tes4 + group(b"DIAL", dial + group(struct.pack("<I", topic_id), kids, 7))


def strings_file(entries):
    """An .ilstrings table (length-prefixed)."""
    directory, blob = b"", b""
    for sid, text in entries.items():
        directory += struct.pack("<II", sid, len(blob))
        raw = text.encode("utf-8") + b"\x00"
        blob += struct.pack("<I", len(raw)) + raw
    return struct.pack("<II", len(entries), len(blob)) + directory + blob


def bsa(path, files, version=105, compress=False):
    """A Skyrim archive holding files {"folder\\name": bytes}; version 105 (SE)
    or 104 (Oldrim, zlib). Only what fuzcore reads is filled in (no hashes)."""
    folders = {}
    for name, data in files.items():
        folder, _, base = name.lower().rpartition("\\")
        folders.setdefault(folder, []).append((base, data))
    flags = 0x3 | (0x4 if compress else 0)
    names = b"".join(base.encode() + b"\0" for f in folders.values() for base, _d in f)
    rec = 24 if version == 105 else 16
    head = 36 + rec * len(folders) + sum(len(f) + 2 + 16 * len(v) for f, v in folders.items()) + len(names)
    blobs, offset, entries = [], head, b""
    for folder, items in folders.items():
        entries += bytes([len(folder) + 1]) + folder.encode() + b"\0"
        for _base, data in items:
            blob = struct.pack("<I", len(data)) + zlib.compress(data) if compress else data
            entries += struct.pack("<QII", 0, len(blob), offset)
            blobs.append(blob)
            offset += len(blob)
    records = b"".join(struct.pack("<QIIQ", 0, len(v), 0, 0) if version == 105 else struct.pack("<QII", 0, len(v), 0)
                       for v in folders.values())
    header = struct.pack("<4sIIIIIIII", b"BSA\0", version, 36, flags, len(folders), len(files),
                         sum(len(f) + 1 for f in folders), len(names), 0)
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_bytes(header + records + entries + names + b"".join(blobs))


def main(out):
    out = Path(out)
    data = out / "Data"
    (data / "Strings").mkdir(parents=True, exist_ok=True)
    lines = {   # (plugin, form id, response): text
        ("skyrim.esm", 0x000A1B2C, 1): "I used to be an adventurer like you, before the roads got so dangerous.",
        ("skyrim.esm", 0x000A1B2C, 2): "Now I mostly keep watch here and count the carts going by.",
        ("skyrim.esm", 0x000A1B2D, 1): "Hm?",
        ("testmod.esp", 0x0100ABCD, 1): "The ferry leaves at dawn, so be at the dock before the bells.",
    }
    # Skyrim.esm: localized, words in Skyrim_english.ILSTRINGS
    ids = {k: 1000 + i for i, k in enumerate(lines) if k[0] == "skyrim.esm"}
    by_form = {}
    for (p, form, n), sid in ids.items():
        by_form.setdefault(form, []).append((n, struct.pack("<I", sid)))
    (data / "Skyrim.esm").write_bytes(plugin([], True, sorted(by_form.items())))
    (data / "Strings" / "Skyrim_english.ILSTRINGS").write_bytes(strings_file({sid: lines[k] for k, sid in ids.items()}))
    # TestMod.esp: plain text in the plugin
    mod = [(form, [(n, t.encode("cp1252") + b"\x00")]) for (p, form, n), t in lines.items() if p == "testmod.esp"]
    (data / "TestMod.esp").write_bytes(plugin(["Skyrim.esm"], False, mod))

    expected = []
    for i, ((p, form, n), text) in enumerate(lines.items()):
        folder = data / "Sound" / "Voice" / ("Skyrim.esm" if p == "skyrim.esm" else "TestMod.esp") / "MaleNord"
        folder.mkdir(parents=True, exist_ok=True)
        name = f"TestQuest_TestTopic_{form:08X}_{n}"
        seconds = [3.2, 2.5, 0.6, 4.0][i]
        (folder / f"{name}.fuz").write_bytes(fuz(xwma(seconds, 220 + 60 * i)))
        expected.append(f"{name}\t{seconds}\t{text}")
    # a Dragonborn ReVoiced pack: <pack>/<plugin>/dbrev_line_<form id>.fuz, and its dialogue_ref.txt
    dbrev = out / "DBReV" / "DbRev Test"
    ref = [("Skyrim.esm", 0x000AC985, '"A mace." It\'s rusted. (Persuade)', '"A mace." It\'s rusted.'),
           ("3DNPC.esp", 0x0024D48C, '"<Alias=Player> and the Amazing Argonians" has a nice ring to it.', ""),
           ("3DNPC.esp", 0x000884AD, '*Lie* "Aav Dilon!" is a phrase often repeated by Draugr.', '"Aav Dilon!" is a phrase often repeated by Draugr.'),
           ("3DNPC Text Fixes.esp", 0x000884AD, '"Aav Dilon!" is a phrase often repeated.', '"Aav Dilon!" is a phrase often repeated.'),
           # the same words as the Skyrim.esm line: left out as a repeat (the first by path is kept)
           ("Zz Repeats.esp", 0x00000801, '"A mace." it\'s rusted', "")]
    for i, (p, form, _raw, _said) in enumerate(ref):
        folder = dbrev / p.lower()
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"dbrev_line_{form:08x}.fuz").write_bytes(fuz(xwma(2.0, 400 + 50 * i)))
    (out / "dialogue_ref.txt").write_text("".join(f"{p} | {form:08X} | {raw}\n" for p, form, raw, _s in ref), encoding="utf-8")
    (out / "dbrev_expected.tsv").write_text("".join(f"{p.lower()}|{form:08x}\t{s}\n" for p, form, _r, s in ref), encoding="utf-8")
    # the same pack in a .bsa (SE), and an Oldrim one (104, zlib) with one NPC line
    packed = {}
    for i, (p, form, _raw, _said) in enumerate(ref):
        packed[f"sound\\dbrev\\dbrev test\\{p.lower()}\\dbrev_line_{form:08x}.fuz"] = fuz(xwma(2.0, 400 + 50 * i))
    bsa(out / "Archives" / "DbRev Packed.bsa", packed)
    bsa(out / "Archives" / "Old Pack.bsa",
        {"sound\\voice\\skyrim.esm\\malenord\\TestQuest_TestTopic_000A1B2C_1.fuz": fuz(xwma(1.8, 300))},
        version=104, compress=True)
    (out / "Archives" / "not an archive.bsa").write_bytes(b"nonsense")
    # one broken file, to see it reported rather than stop the run
    (data / "Sound" / "Voice" / "Skyrim.esm" / "MaleNord" / "Broken_File_000A1B2E_1.fuz").write_bytes(b"FUZE" + bytes(20))
    (out / "expected.tsv").write_text("\n".join(expected) + "\n", encoding="utf-8")
    print(f"wrote {len(expected)} voice files and a Data folder in {out}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(sys.argv[1])
