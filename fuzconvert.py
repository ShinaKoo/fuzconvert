#!/usr/bin/env python3
"""Skyrim voice files (.fuz) to FLAC or WAV, with the words of each line, ready
for voicetrain.

With no arguments the window opens. From a terminal:

  fuzconvert.py <folder> [--wav] [--out DIR] [--flat] [--recursive] [--bsa] [--overwrite]
                [--data GAME_DATA] [--texts LIST] [--jobs N]
                [--keep-repeats] [--keep-tags] [--keep-all] [--txt] [--lip]

  <folder>      the .fuz files (Sound/Voice/<plugin>/<voice type>/ or a copy of it)
  --wav         16-bit WAV instead of FLAC
  --out DIR     write there (same subfolders) instead of beside each .fuz
  --flat        with --out (or --bsa): everything in one folder, the subfolders
                put in the file name (3dnpc-esp_dbrev_line_000884ad.flac), with
                one metadata.csv: the clips folder voicetrain wants
  --recursive   take the subfolders too
  --bsa         also the .fuz files inside the .bsa archives there. Those go in
                a folder named after the archive: beside it, or in --out
  --overwrite   convert again when the output is already there
  --data DIR    the game's Data folder: the words of each line are read from
                its plugins and string tables
  --texts LIST  your own list of words: "name|text" lines (or tab or CSV),
                name being the file name or the line's form id; or
                "plugin | form id | text" lines, as in Dragonborn ReVoiced's
                dialogue_ref.txt
  --jobs N      conversions at once (default: number of CPUs)
  --keep-repeats  also convert lines whose words repeat another line's
                (excluded by default; the first one is kept)
  --keep-tags   also convert lines with a <tag> such as <Alias=Player>, or
                that are only a stage direction (excluded by default)
  --keep-all    both of the above
  --txt         also write a .txt with the same name beside each output,
                holding its words (voicetrain reads either form)
  --lip         also save each clip's lip-sync as a .lip with the same name
                beside its output (the game's own lip file)

The words go into metadata.csv beside the outputs ("file name|text"), which is
what voicetrain's prepare.py reads.
"""
import argparse
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fuzcore  # noqa: E402


def convert_all(clips, fmt, overwrite, jobs, tool, on_done=None, should_stop=lambda: False, lip=False):
    """Convert the clips on a thread pool; sets clip.status and clip.seconds.
    lip: also save each clip's lip-sync as a .lip beside its output."""

    def one(c):
        if should_stop():
            c.status = "stopped"
        elif c.out.is_file() and not overwrite and (not lip or c.out.with_suffix(".lip").is_file()):
            c.status = "kept"
        else:
            try:
                src = fuzcore.source(c)
                if c.out.is_file() and not overwrite:
                    c.status = "kept"   # only the .lip is missing
                else:
                    used = fuzcore.convert(src, c.out, fmt, tool)
                    c.status = "converted" if used == "ffmpeg" else "converted (vgmstream)"
                if lip and not fuzcore.write_lip(src, c.out):
                    c.status += ", no lip-sync in it"
            except (fuzcore.FuzError, OSError) as e:
                c.status = f"failed: {e}"
        if c.out.is_file() and tool.get("ffprobe"):
            c.seconds = fuzcore.duration(c.out, tool["ffprobe"])
        if on_done:
            on_done(c)
        return c

    with ThreadPoolExecutor(max(1, jobs)) as pool:
        return list(pool.map(one, clips))


def main(argv):
    ap = argparse.ArgumentParser(description="Skyrim .fuz voice files to FLAC or WAV, with their words.")
    ap.add_argument("folder")
    ap.add_argument("--wav", action="store_true")
    ap.add_argument("--out")
    ap.add_argument("--flat", action="store_true")
    ap.add_argument("--recursive", action="store_true")
    ap.add_argument("--bsa", action="store_true")
    ap.add_argument("--overwrite", action="store_true")
    ap.add_argument("--data")
    ap.add_argument("--texts")
    ap.add_argument("--jobs", type=int, default=os.cpu_count() or 4)
    ap.add_argument("--keep-all", action="store_true")
    ap.add_argument("--txt", action="store_true")
    ap.add_argument("--lip", action="store_true")
    ap.add_argument("--keep-repeats", action="store_true")
    ap.add_argument("--keep-tags", action="store_true")
    a = ap.parse_args(argv)

    tool = fuzcore.tools()
    if not tool["ffmpeg"]:
        sys.exit("ffmpeg is not installed (sudo apt install ffmpeg)")
    fmt = "wav" if a.wav else "flac"
    if a.flat and not (a.out or a.bsa):
        sys.exit("--flat needs --out (or --bsa)")
    clips = fuzcore.find_clips(a.folder, a.recursive, fmt, a.out, a.flat, a.bsa)
    if not clips:
        sys.exit(f"no .fuz or .xwm files in {a.folder}" + ("" if a.recursive else " (try --recursive)"))
    print(f"{len(clips)} files")
    fuzcore.fill_texts(clips, a.data, a.texts)
    repeats, tags = not (a.keep_all or a.keep_repeats), not (a.keep_all or a.keep_tags)
    if repeats or tags:
        clips, dropped = fuzcore.leave_out(clips, repeats, tags)
        if dropped:
            print(f"excluded: {dropped} (--keep-repeats, --keep-tags or --keep-all convert them too); {len(clips)} to convert")

    done = [0]

    def progress(c):
        done[0] += 1
        if c.status.startswith("failed"):
            print(f"  {c.src.name}: {c.status}")
        if done[0] % 50 == 0 or done[0] == len(clips):
            print(f"  {done[0]}/{len(clips)}", flush=True)

    convert_all(clips, fmt, a.overwrite, a.jobs, tool, progress, lip=a.lip)
    written = fuzcore.write_metadata(clips)
    if a.txt:
        print(f"wrote {fuzcore.write_txt_files(clips)} .txt files")

    counts = {}
    for c in clips:
        k = c.status.split(":")[0]
        counts[k] = counts.get(k, 0) + 1
    with_text = sum(1 for c in clips if c.text)
    in_range = sum(1 for c in clips if c.seconds and fuzcore.MIN_SECONDS <= c.seconds <= fuzcore.MAX_SECONDS)
    print(f"done: {counts}")
    why = {}
    for c in clips:
        if not c.text:
            k = c.text_from.split(": ", 1)[1] if ": " in c.text_from else "no words found"
            why[k] = why.get(k, 0) + 1
    print(f"with words: {with_text} of {len(clips)}{' (without: ' + str(why) + ')' if why else ''}; {in_range} are {fuzcore.MIN_SECONDS:g} to {fuzcore.MAX_SECONDS:g} s long (what voicetrain keeps)")
    for m in written:
        print(f"wrote {m}")
    return 0 if not any(c.status.startswith("failed") for c in clips) else 1


if __name__ == "__main__":
    if len(sys.argv) > 1:
        sys.exit(main(sys.argv[1:]))
    try:
        import fuzgui
    except ImportError as e:
        sys.exit(f"The window needs tkinter ({e}). On Ubuntu: sudo apt install python3-tk\n"
                 f"Or use it from a terminal: {Path(sys.argv[0]).name} --help")
    fuzgui.run()
