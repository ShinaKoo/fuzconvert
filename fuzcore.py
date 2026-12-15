"""The work behind fuzconvert: .fuz files to FLAC or WAV, and the words of each.

A Skyrim voice file (.fuz) is a "FUZE" header, the lip-sync block and the
audio, which is xWMA:

    b"FUZE"  u32 version (1)  u32 lip size  <lip bytes>  <xWMA: RIFF....XWMA...>

The audio is cut out and decoded with ffmpeg, which reads xWMA itself;
vgmstream-cli is tried when ffmpeg cannot. No Python package is needed beyond
the standard library (lz4 only to read string tables packed in a BSA).
"""
import csv
import json
import os
import re
import shutil
import struct
import subprocess
import tempfile
import threading
import zlib
from dataclasses import dataclass, field
from pathlib import Path

AUDIO_IN = {".fuz", ".xwm"}
ARCHIVE = ".bsa"
# Where voicetrain's prepare.py looks for the words of each clip
METADATA = "metadata.csv"
# voicetrain keeps clips of 1.5 to 12 seconds
MIN_SECONDS, MAX_SECONDS = 1.5, 12.0
VANILLA = ["skyrim.esm", "update.esm", "dawnguard.esm", "hearthfires.esm", "dragonborn.esm"]
# NPC voice files: <quest>_<topic>_<INFO form id>_<response number>.fuz
# Dragonborn ReVoiced (player lines): <plugin>/dbrev_line_<form id>.fuz
VOICE_NAME = re.compile(r"_([0-9A-Fa-f]{8})(?:_(\d+))?$")
# "plugin | form id | text", as in a Dragonborn ReVoiced dialogue_ref.txt
PLUGIN_LIST_LINE = re.compile(r"^\s*(.+?\.es[mpl])\s*\|\s*([0-9A-Fa-f]{8})\s*\|(.*)$", re.IGNORECASE)


# ------------------------------------------------------------------ the audio
class FuzError(Exception):
    pass


def split_fuz(data):
    """(lip bytes, audio bytes) of a .fuz. A bare xWMA or WAV is returned as is."""
    if data[:4] == b"RIFF":
        return b"", data
    if data[:4] != b"FUZE" or len(data) < 12:
        raise FuzError("not a .fuz file (no FUZE header)")
    _version, lip_size = struct.unpack_from("<II", data, 4)
    start = 12 + lip_size
    audio = data[start:]
    if audio[:4] != b"RIFF":
        # some tools write the header differently: look for the audio itself
        at = data.find(b"RIFF", 12)
        if at < 0:
            raise FuzError("no audio found after the lip block")
        audio = data[at:]
    return data[12:start], audio


def tools():
    """Paths of the programs the conversion can use (None when missing)."""
    return {name: shutil.which(name) for name in ("ffmpeg", "ffprobe", "vgmstream-cli", "ffplay", "paplay", "aplay")}


def _run(cmd):
    return subprocess.run(cmd, capture_output=True, text=True, errors="replace")


def duration(path, ffprobe="ffprobe"):
    r = _run([ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)])
    try:
        return float(r.stdout.strip())
    except ValueError:
        return None


def convert(src, dst, fmt="flac", tool=None):
    """Convert one .fuz (or .xwm) to dst. Returns the decoder used.

    src: a file, or the file's bytes (a clip inside a .bsa, see source()).

    fmt: "flac" or "wav" (16-bit PCM). The sample rate and channels are kept;
    voicetrain resamples to 24 kHz itself.
    """
    tool = tool or tools()
    if not tool["ffmpeg"]:
        raise FuzError("ffmpeg is not installed")
    _lip, audio = split_fuz(src if isinstance(src, (bytes, bytearray)) else Path(src).read_bytes())
    codec = ["-c:a", "flac"] if fmt == "flac" else ["-c:a", "pcm_s16le"]
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    part = dst.with_name(dst.stem + ".part" + dst.suffix)
    with tempfile.TemporaryDirectory(prefix="fuz_") as tmp:
        xwm = Path(tmp) / "audio.xwm"
        xwm.write_bytes(audio)
        r = _run([tool["ffmpeg"], "-nostdin", "-v", "error", "-y", "-i", str(xwm), "-map", "0:a:0", *codec, str(part)])
        used = "ffmpeg"
        if r.returncode != 0 or not part.is_file() or part.stat().st_size == 0:
            first_error = r.stderr.strip().splitlines()[-1:] or ["ffmpeg failed"]
            if not tool["vgmstream-cli"]:
                part.unlink(missing_ok=True)
                raise FuzError(f"ffmpeg could not decode it ({first_error[0]}); vgmstream-cli is not installed")
            wav = Path(tmp) / "audio.wav"
            r = _run([tool["vgmstream-cli"], "-o", str(wav), str(xwm)])
            if r.returncode != 0 or not wav.is_file():
                part.unlink(missing_ok=True)
                raise FuzError(f"neither ffmpeg nor vgmstream-cli could decode it ({first_error[0]})")
            r = _run([tool["ffmpeg"], "-nostdin", "-v", "error", "-y", "-i", str(wav), *codec, str(part)])
            if r.returncode != 0:
                part.unlink(missing_ok=True)
                raise FuzError("ffmpeg could not write the output: " + (r.stderr.strip().splitlines() or ["?"])[-1])
            used = "vgmstream"
    part.replace(dst)
    return used


def write_lip(src, dst):
    """Save the lip-sync block of a .fuz (src: file or bytes) as dst with a .lip
    suffix: the game's own lip file. Returns the path, or None when it has none."""
    lip, _audio = split_fuz(src if isinstance(src, (bytes, bytearray)) else Path(src).read_bytes())
    if not lip:
        return None
    out = Path(dst).with_suffix(".lip")
    out.parent.mkdir(parents=True, exist_ok=True)
    part = out.with_name(out.name + ".part")
    part.write_bytes(lip)
    part.replace(out)
    return out


def decode_to_wav(src, dst, tool=None):
    """A WAV of a .fuz, for listening before converting."""
    convert(src, dst, "wav", tool)


# ------------------------------------------------------------------ the files
@dataclass
class Clip:
    src: Path
    out: Path
    text: str = ""
    text_from: str = ""
    seconds: float | None = None
    status: str = ""
    info: tuple | None = None   # (plugin or None, INFO form id, response number)
    extra: dict = field(default_factory=dict)

    @property
    def key(self):
        return str(self.src)

    @property
    def archive(self):
        """(the .bsa, the path inside it) for a clip inside an archive, else None.
        Such a clip's src is <the .bsa>/<path inside>, which exists nowhere on disk."""
        return self.extra.get("bsa")


def source(clip):
    """What convert() takes for a clip: its file, or for one inside a .bsa its bytes."""
    if clip.archive:
        bsa, inner = clip.archive
        return open_bsa(bsa).read(inner)
    return clip.src


def voice_info(path):
    """(plugin, form id, response number) from a voice file's name and folder.

    Base game voice files live in Sound/Voice/<plugin>/<voice type>/ and are
    named <quest>_<topic>_<form id>_<response>.fuz. Dragonborn ReVoiced packs
    are Sound/DBReV/<pack>/<plugin>/dbrev_line_<form id>.fuz, with no response
    number (None). plugin is None when the folders do not say.
    """
    m = VOICE_NAME.search(Path(path).stem)
    if not m:
        return None
    plugin = None
    for part in reversed(Path(path).parts[:-1]):
        if part.lower().endswith((".esm", ".esp", ".esl")):
            plugin = part.lower()
            break
    return plugin, int(m.group(1), 16), (int(m.group(2)) if m.group(2) else None)


def flat_name(rel):
    """One file name for a file in a subfolder: the folders, then the name,
    joined by "_" (3dnpc.esp/dbrev_line_000884ad -> 3dnpc-esp_dbrev_line_000884ad)."""
    parts = [x.replace(".", "-").replace(" ", "_") for x in rel.parts[:-1]] + [rel.stem]
    return "_".join(parts)


def find_clips(folder, recursive=False, fmt="flac", out_dir=None, flat=False, archives=False, log=print):
    """The .fuz/.xwm files in folder, and with archives also those inside the
    .bsa files there. Output: see out_path."""
    folder = Path(folder)
    pattern = folder.rglob("*") if recursive else folder.glob("*")
    clips = []
    for p in sorted(pattern):
        if not p.is_file():
            continue
        if p.suffix.lower() in AUDIO_IN:
            clips.append(Clip(p, Path(), info=voice_info(p)))
        elif archives and p.suffix.lower() == ARCHIVE:
            try:
                bsa = open_bsa(p)
            except (OSError, ValueError, struct.error, IndexError) as e:
                log(f"Skipped {p.name}: {e}")
                continue
            for inner in sorted(n for n in bsa.files if Path(n.replace("\\", "/")).suffix in AUDIO_IN):
                src = p / inner.replace("\\", "/")
                clips.append(Clip(src, Path(), info=voice_info(src), extra={"bsa": (str(p), inner)}))
    retarget(clips, folder, fmt, out_dir, flat)
    return clips


def from_plugin_folder(rel):
    """rel from the plugin folder on (sound/voice/skyrim.esm/malenord/x.fuz ->
    skyrim.esm/malenord/x.fuz), or all of it when no folder is a plugin."""
    parts = rel.parts
    for i, part in enumerate(parts[:-1]):
        if part.lower().endswith((".esm", ".esp", ".esl")):
            return Path(*parts[i:])
    return rel


def out_path(clip, folder, fmt="flac", out_dir=None, flat=False):
    """Where the converted copy of a clip goes.

    A loose file: beside it (no out_dir), or under out_dir in the same
    subfolders, or (flat) all in out_dir with the subfolders in the name,
    which is what voicetrain wants: one folder.

    A clip inside a .bsa goes in a folder named after the archive: beside the
    .bsa (no out_dir) or in out_dir. In it, the paths inside the archive, or
    (flat) one folder with the path from the plugin folder in each name.
    """
    if clip.archive:
        bsa, inner = Path(clip.archive[0]), Path(clip.archive[1].replace("\\", "/"))
        if not out_dir:
            base = bsa.parent / bsa.stem
        elif flat:
            base = Path(out_dir) / bsa.stem
        else:
            base = Path(out_dir) / bsa.parent.relative_to(folder) / bsa.stem
        if flat:
            return base / (flat_name(from_plugin_folder(inner)) + "." + fmt)
        return base / inner.with_suffix("." + fmt)
    src = Path(clip.src)
    if not out_dir:
        return src.with_suffix("." + fmt)
    rel = src.relative_to(folder)
    if flat:
        return Path(out_dir) / (flat_name(rel) + "." + fmt)
    return Path(out_dir) / rel.with_suffix("." + fmt)


def retarget(clips, folder, fmt="flac", out_dir=None, flat=False):
    """Point clips at the output paths for the current settings."""
    for c in clips:
        c.out = out_path(c, folder, fmt, out_dir, flat)


def read_text_file(path):
    data = Path(path).read_bytes()
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def one_line(text):
    return " ".join(text.replace("|", " ").split())


def spoken(text):
    """The words of a game line as they are said: stage directions in
    (parentheses), [brackets] and *asterisks* are left out, and quotes around
    the whole line. Returns (words, why not) with words "" when the line cannot
    be used: a <tag> the game fills in at run time (<Alias=Player>) means the
    recording holds words the text does not."""
    if re.search(r"<[^<>]+>", text):
        return "", "has a <tag>"
    t = re.sub(r"\([^()]*\)|\[[^\[\]]*\]|\*[^*]*\*", " ", text)
    t = t.replace("\u2026", "...").strip()
    if len(t) >= 2 and t[0] in "\"\u201c" and t[-1] in "\"\u201d" and t.count('"') <= 2:
        t = t[1:-1]
    t = one_line(t)
    if sum(ch.isalpha() for ch in t) < 2:
        return "", "only a direction"
    return t, ""


def read_mapping(path):
    """Words from a list the user has: lines of "name|text", "name<TAB>text" or
    CSV "name,text". name is a file name (with or without extension) or an
    INFO form id (8 hex digits, optionally with _<response>).

    Also "plugin | form id | text" lines (a Dragonborn ReVoiced
    dialogue_ref.txt), keyed "plugin|local form id". The text is kept as
    written; spoken() cleans it."""
    table = {}
    text = read_text_file(path)
    for raw in text.splitlines():
        m = PLUGIN_LIST_LINE.match(raw)
        if m:
            words = " ".join(m.group(3).split())
            if words:
                table[f"{m.group(1).strip().lower()}|{int(m.group(2), 16) & 0xFFFFFF:06x}"] = words
            continue
        for sep in ("|", "\t"):
            if sep in raw:
                name, words = raw.split(sep, 1)
                break
        else:
            try:
                row = next(csv.reader([raw]))
            except (csv.Error, StopIteration):
                continue
            if len(row) < 2:
                continue
            name, words = row[0], ",".join(row[1:])
        name, words = name.strip().strip('"'), one_line(words.strip().strip('"'))
        if name and words:
            table[Path(name).stem.lower() if "." in name else name.lower()] = words
    return table


def text_from_mapping(clip, table):
    stem = clip.src.stem.lower()
    if stem in table:
        return table[stem]
    if clip.info:
        plugin, form, resp = clip.info
        keys = [f"{form:08x}", f"{form & 0xFFFFFF:06x}"]
        if resp is not None:
            keys = [f"{form:08x}_{resp}", f"{form & 0xFFFFFF:06x}_{resp}"] + keys
        if plugin:
            keys.insert(0, f"{plugin}|{form & 0xFFFFFF:06x}")
        for k in keys:
            if k in table:
                return table[k]
    return None


def existing_metadata(folder):
    """{stem: text} from a metadata.csv already in folder."""
    meta = Path(folder) / METADATA
    out = {}
    if meta.is_file():
        for raw in read_text_file(meta).splitlines():
            if "|" in raw:
                name, words = raw.split("|", 1)
                if one_line(words):
                    out[Path(name.strip()).stem.lower()] = one_line(words)
    return out


def write_txt_files(clips, only_existing=False):
    """The other form voicetrain reads: a .txt with the same name beside each
    converted file, holding its words. Returns how many were written.
    only_existing: rewrite only .txt files already there (after an edit)."""
    n = 0
    for c in clips:
        if c.text and c.out.is_file():
            txt = c.out.with_suffix(".txt")
            if only_existing and not txt.is_file():
                continue
            part = txt.with_name(txt.name + ".part")
            part.write_text(one_line(c.text) + "\n", encoding="utf-8")
            part.replace(txt)
            n += 1
    return n


def write_metadata(clips):
    """Add or replace the lines of these clips in metadata.csv beside each output,
    keeping the lines already there for other files. Returns the files written."""
    by_folder = {}
    for c in clips:
        if c.text and c.out.is_file():
            by_folder.setdefault(c.out.parent, []).append(c)
    written = []
    for folder, group in by_folder.items():
        meta = folder / METADATA
        rows = {}
        if meta.is_file():
            for raw in read_text_file(meta).splitlines():
                if "|" in raw:
                    name, words = raw.split("|", 1)
                    rows[Path(name.strip()).stem.lower()] = (name.strip(), words.strip())
        for c in group:
            rows[c.out.stem.lower()] = (c.out.name, one_line(c.text))
        tmp = meta.with_suffix(".csv.part")
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            for _k, (name, words) in sorted(rows.items()):
                f.write(f"{name}|{words}\n")
        tmp.replace(meta)
        written.append(meta)
    return written


# -------------------------------------------------------- dialogue from plugins
_bsas = {}
_bsas_lock = threading.Lock()


def open_bsa(path):
    """One Bsa per archive, kept open (reading it is safe from several threads)."""
    key = str(Path(path).resolve())
    with _bsas_lock:
        if key not in _bsas:
            _bsas[key] = Bsa(key)
        return _bsas[key]


class Bsa:
    """Read-only Skyrim archive: SE/AE/VR (version 105) and Oldrim (104).
    Its file names are lower case, with backslashes."""

    def __init__(self, path):
        self.f = open(path, "rb")
        self.lock = threading.Lock()
        magic, self.version, _off, self.flags, folders, files, _fnl, filenl, _ff = struct.unpack("<4sIIIIIIII", self.f.read(36))
        if magic != b"BSA\x00" or self.version not in (104, 105):
            self.f.close()
            raise ValueError("not a Skyrim archive (BSA version 104 or 105)")
        if self.version == 105:
            records = [struct.unpack("<QIIQ", self.f.read(24)) for _ in range(folders)]
        else:
            records = [struct.unpack("<QII", self.f.read(16)) + (0,) for _ in range(folders)]
        entries = []
        for _hash, count, _pad, _offset in records:
            n = self.f.read(1)[0]
            folder = self.f.read(n)[:-1].decode("cp1252").lower()
            for _ in range(count):
                _fh, size, offset = struct.unpack("<QII", self.f.read(16))
                entries.append((folder, size, offset))
        names = self.f.read(filenl).split(b"\x00")[:files]
        self.files = {folder + "\\" + name.decode("cp1252").lower(): (size, offset)
                      for (folder, size, offset), name in zip(entries, names)}

    def read(self, path):
        size, offset = self.files[path]
        compressed = bool(self.flags & 0x4) != bool(size & 0x40000000)
        size &= 0x3FFFFFFF
        with self.lock:
            self.f.seek(offset)
            data = self.f.read(size)
        if self.flags & 0x100:
            data = data[1 + data[0]:]
        if not compressed:
            return data
        if self.version == 104:
            return zlib.decompress(data[4:])
        try:
            import lz4.frame
        except ImportError:
            raise RuntimeError("the string tables are compressed in a BSA: install lz4 "
                               "(pip install lz4) or extract the Strings folder") from None
        return lz4.frame.decompress(data[4:])


def _string_table(blob, prefixed):
    count, _size = struct.unpack_from("<II", blob, 0)
    base = 8 + count * 8
    table = {}
    for i in range(count):
        sid, off = struct.unpack_from("<II", blob, 8 + i * 8)
        start = base + off + (4 if prefixed else 0)
        end = blob.find(b"\x00", start)
        raw = blob[start:end if end >= 0 else len(blob)]
        try:
            table[sid] = raw.decode("utf-8")
        except UnicodeDecodeError:
            table[sid] = raw.decode("cp1252", errors="replace")
    return table


def _subrecords(data):
    p, big = 0, None
    while p + 6 <= len(data):
        tag, size = struct.unpack_from("<4sH", data, p)
        p += 6
        if tag == b"XXXX":
            big = struct.unpack_from("<I", data, p)[0]
            p += size
            continue
        if big is not None:
            size, big = big, None
        yield tag, data[p: p + size]
        p += size


def _dial_group(path):
    """(localized, masters, raw DIAL top group or b'')."""
    with open(path, "rb") as f:
        head = f.read(24)
        if len(head) < 24 or head[:4] != b"TES4":
            return False, [], b""
        size, flags = struct.unpack_from("<II", head, 4)
        masters = [body.split(b"\x00")[0].decode("cp1252").lower() for tag, body in _subrecords(f.read(size)) if tag == b"MAST"]
        while True:
            head = f.read(24)
            if len(head) < 24:
                return bool(flags & 0x80), masters, b""
            tag, gsize, label = struct.unpack("<4sI4s", head[:12])
            if tag != b"GRUP":
                return bool(flags & 0x80), masters, b""
            if label == b"DIAL":
                return bool(flags & 0x80), masters, f.read(gsize - 24)
            f.seek(gsize - 24, 1)


class Dialogue:
    """The spoken words of each dialogue response, read from a game Data folder.

    lookup(plugin, form id, response) -> text. Plugins are read on first use and
    cached in ~/.cache/fuzconvert so the next run is quick.
    """

    def __init__(self, data_dir, language="english", log=print):
        self.data = Path(data_dir)
        self.language = language
        self.log = log
        self.files = {p.name.lower(): p for p in self.data.iterdir()} if self.data.is_dir() else {}
        strings_dir = self.files.get("strings")
        self.loose_strings = {p.name.lower(): p for p in strings_dir.iterdir()} if strings_dir and strings_dir.is_dir() else {}
        self.loaded = {}     # plugin -> {(origin, local id): {response: text}}
        self.failed = {}
        self._bsas = {}

    def _strings(self, plugin):
        stem = plugin.rsplit(".", 1)[0]
        tables = []
        for ext, prefixed in ((".ilstrings", True), (".dlstrings", True), (".strings", False)):
            name = f"{stem}_{self.language}{ext}"
            blob = None
            if name in self.loose_strings:
                blob = self.loose_strings[name].read_bytes()
            else:
                for bsa_name in (f"{stem}.bsa", "skyrim - interface.bsa", "skyrim - patch.bsa"):
                    if bsa_name not in self.files:
                        continue
                    if bsa_name not in self._bsas:
                        self._bsas[bsa_name] = open_bsa(self.files[bsa_name])
                    bsa = self._bsas[bsa_name]
                    if f"strings\\{name}" in bsa.files:
                        blob = bsa.read(f"strings\\{name}")
                        break
            if blob:
                tables.append(_string_table(blob, prefixed))
        return tables

    def _cache_path(self, plugin):
        path = self.files[plugin]
        st = path.stat()
        base = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "fuzconvert"
        return base / f"{plugin}-{self.language}-{st.st_size}-{int(st.st_mtime)}.json"

    def load(self, plugin):
        plugin = plugin.lower()
        if plugin in self.loaded or plugin in self.failed:
            return
        if plugin not in self.files:
            self.failed[plugin] = "not in the Data folder"
            return
        cache = self._cache_path(plugin)
        if cache.is_file():
            try:
                raw = json.loads(cache.read_text(encoding="utf-8"))
                self.loaded[plugin] = {(o, int(l)): {int(r): t for r, t in resp.items()}
                                       for o, ls in raw.items() for l, resp in ls.items()}
                return
            except (OSError, ValueError):
                pass
        self.log(f"Reading the dialogue of {plugin} (once; it is cached after)...")
        try:
            self.loaded[plugin] = self._read(plugin)
        except Exception as e:  # noqa: BLE001  a broken plugin must not stop the conversion
            self.failed[plugin] = str(e)
            self.log(f"Could not read {plugin}: {e}")
            return
        try:
            cache.parent.mkdir(parents=True, exist_ok=True)
            raw = {}
            for (o, l), resp in self.loaded[plugin].items():
                raw.setdefault(o, {})[str(l)] = resp
            cache.write_text(json.dumps(raw), encoding="utf-8")
        except OSError:
            pass

    def _read(self, plugin):
        localized, masters, group = _dial_group(self.files[plugin])
        tables = self._strings(plugin) if localized else []
        if localized and not tables:
            raise RuntimeError(f"no {self.language} string table found for it")
        order = masters + [plugin]

        def text(body):
            if localized:
                if len(body) != 4:
                    return ""
                sid = struct.unpack("<I", body)[0]
                for t in tables:
                    if sid in t:
                        return t[sid]
                return ""
            return body.split(b"\x00")[0].decode("cp1252", errors="replace")

        found = {}
        stack = [group]
        while stack:
            buf = stack.pop()
            pos = 0
            while pos + 24 <= len(buf):
                tag, size = struct.unpack_from("<4sI", buf, pos)
                if tag == b"GRUP":
                    stack.append(buf[pos + 24: pos + size])
                    pos += size
                    continue
                flags, form_id = struct.unpack_from("<II", buf, pos + 8)
                body_start, pos = pos + 24, pos + 24 + size
                if tag != b"INFO" or flags & 0x20:
                    continue
                data = buf[body_start: pos]
                if flags & 0x00040000:
                    try:
                        data = zlib.decompress(data[4:])
                    except zlib.error:
                        continue
                responses, number = {}, None
                for sub, body in _subrecords(data):
                    if sub == b"TRDT" and len(body) >= 13:
                        number = body[12]
                    elif sub == b"NAM1" and number is not None:
                        words = text(body)
                        if words:
                            responses[number] = words
                        number = None
                if responses:
                    index = form_id >> 24
                    origin = order[index] if index < len(order) else plugin
                    found[(origin, form_id & 0xFFFFFF)] = responses
        return found

    def lookup(self, plugin, form_id, response, search=()):
        """The words of one response. plugin is where the voice file says the
        line comes from; when it is None, the plugins in search are tried."""
        local = form_id & 0xFFFFFF
        if plugin:
            # the line's own plugin, then the vanilla masters loaded after it may edit the words
            candidates = [plugin] + [p for p in VANILLA if p != plugin and plugin in VANILLA and VANILLA.index(p) > VANILLA.index(plugin)]
            hit = None
            for p in candidates:
                self.load(p)
                resp = self.loaded.get(p, {}).get((plugin, local))
                if resp and response in resp:
                    hit = resp[response]
            return hit
        for p in search:
            self.load(p)
            for (origin, l), resp in self.loaded.get(p, {}).items():
                if l == local and response in resp:
                    return resp[response]
        return None


# ------------------------------------------------------------------ the texts
def repeat_key(text):
    """Words compared for repeats: case, spacing, quotes and end punctuation aside."""
    t = re.sub(r"[\"\u201c\u201d]", "", text.lower())
    return " ".join(t.split()).rstrip(" .!?,;:")


def leave_out(clips, repeats=True, tags=True):
    """The clips worth listing, and {reason: count} of the rest.

    tags: leave out lines whose words (cleaned by spoken()) can't be used,
    that is a <tag> the game fills in or only a stage direction.
    repeats: leave out lines whose words repeat an earlier line's (the first
    one, by path, is kept). Clips for which no words were found at all stay,
    so they can be filled in by hand."""
    kept, dropped, seen = [], {}, set()
    for c in clips:
        why = None
        if tags and not c.text and c.text_from.endswith(("has a <tag>", "only a direction")):
            why = "has a <tag>" if c.text_from.endswith("has a <tag>") else "only a direction"
        elif repeats and c.text:
            k = repeat_key(c.text)
            if k in seen:
                why = "repeats another line"
            seen.add(k)
        if why:
            dropped[why] = dropped.get(why, 0) + 1
        else:
            kept.append(c)
    return kept, dropped


GROUPINGS = ("subtitle", "plugin", "range", "id")


def group_of(clip, how):
    """(sort key, label) of the group a clip is listed under.

    subtitle: the first letter of its subtitle (A-Z), "#" when it starts with
    no letter, or "No subtitles". plugin: the plugin folder it is under.
    range: plugin and the first 4 digits of the form id in its name (one group
    per 65,536 ids, which tends to keep a quest or part of a mod together).
    id: plugin and the whole form id: the _1, _2... parts of an NPC line.
    """
    if how == "subtitle":
        letter = next((ch for ch in clip.text if ch.isalpha()), None)
        if letter:
            return (0, letter.upper()), letter.upper()
        return ((1, ""), "#") if clip.text else ((2, ""), "No subtitles")
    plugin = clip.info[0] if clip.info else None
    if how == "plugin":
        return ((0, plugin), plugin) if plugin else ((1, ""), "Unknown plugin")
    if not clip.info:
        return (1, "", 0), "No form id in the name"
    form = clip.info[1]
    where = f"{plugin} " if plugin else ""
    if how == "range":
        return (0, plugin or "", form >> 16), f"{where}{form >> 16:04X}xxxx"
    return (0, plugin or "", form), f"{where}{form:08X}"


def grouped(clips, how):
    """[(label, [clips])] in group order; by subtitle the clips are A-Z too."""
    groups = {}
    for c in clips:
        key, label = group_of(c, how)
        groups.setdefault((key, label), []).append(c)
    out = []
    for (key, label), members in sorted(groups.items(), key=lambda kv: kv[0][0]):
        if how == "subtitle":
            members = sorted(members, key=lambda c: (c.text.lstrip("\"'*.( ").casefold(), c.key))
        out.append((label, members))
    return out


def fill_texts(clips, data_dir=None, mapping=None, search=None, log=print):
    """Give each clip its words, from the first source that has them:
    a .txt beside the .fuz, a metadata.csv already beside the output, the
    user's list (mapping), then the game's plugins (data_dir)."""
    table = read_mapping(mapping) if mapping else {}
    dialogue = Dialogue(data_dir, log=log) if data_dir else None
    metas = {}
    for c in clips:
        side = c.src.with_suffix(".txt")
        if side.is_file():
            words = one_line(read_text_file(side))
            if words:
                c.text, c.text_from = words, ".txt"
                continue
        folder = c.out.parent
        if folder not in metas:
            metas[folder] = existing_metadata(folder)
        if c.out.stem.lower() in metas[folder]:
            c.text, c.text_from = metas[folder][c.out.stem.lower()], METADATA
            continue
        if table:
            words = text_from_mapping(c, table)
            if words:
                c.extra["raw"] = words
                c.text, why = spoken(words)
                c.text_from = "list" if c.text else f"list: {why}"
                continue
        if dialogue and c.info and c.info[2] is not None:
            plugin, form, resp = c.info
            words = dialogue.lookup(plugin, form, resp, search=search or VANILLA)
            if words:
                c.extra["raw"] = words
                c.text, why = spoken(words)
                c.text_from = (plugin or "plugins") + (f": {why}" if why else "")
    return dialogue
