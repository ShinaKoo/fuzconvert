# fuzconvert: Skyrim voice files to FLAC or WAV (1000% vibe coded for my needs so may not work for your specific setup) 

Turns a folder of Skyrim SE voice files (`.fuz`, or bare `.xwm`) into FLAC or
WAV and writes the words of each line into `metadata.csv` beside them, the form
[voicetrain](https://github.com/ShinaKoo/AudioUtilTTS-AMD/tree/main/tools/voicetrain) ([AMD AudioUtilTTS](https://github.com/ShinaKoo/AudioUtilTTS-AMD))'s `prepare` reads. A window lists every
line with its words and length, so clips can be heard and checked before
training.

Only train on a voice you have the right to use.

Linux-native: Python 3.10+ with tkinter, and ffmpeg. Nothing to install with
pip unless the game's string tables have to be read out of a compressed BSA
(then `pip install lz4`).

## AppImage: one file, nothing to install

`fuzconvert-<version>-x86_64.AppImage` holds its own Python (with tkinter),
ffmpeg and lz4, so it runs on most x86_64 Linux systems as it is, distrobox or
not. Download it from the newest of the [releases](https://github.com/ShinaKoo/fuzconvert/releases),
then (0.0.4 as an example):

```
chmod +x fuzconvert-0.0.4-x86_64.AppImage
./fuzconvert-0.0.4-x86_64.AppImage          # the window
./fuzconvert-0.0.4-x86_64.AppImage --help   # the terminal tool, same options
```

Every merge to `main` makes a release with the next version, adding 1 to the
last number (0.0.3 → 0.0.4). A pull request with the label `minor` adds 1 to
the middle number instead (0.0.4 → 0.1.0), and `major` to the first (0.4.2 →
1.0.0). A tag such as `0.2.0` pushed by hand (or a release created with it)
also gets its AppImage, and the merges after it count on from there.

If it says FUSE is missing, run it with `--appimage-extract-and-run` added, or
install `libfuse2` (`fuse2` on some systems). To build it yourself:
`packaging/build-appimage.sh` (writes `dist/`).

## Setup from the source

In an Ubuntu or Debian system, or an Ubuntu distrobox:

```
sudo apt install python3-tk ffmpeg
git clone https://github.com/ShinaKoo/fuzconvert.git
cd fuzconvert
```

To update later: `git pull` in that folder.

`vgmstream-cli` is used as a second decoder when it is on the `PATH`; ffmpeg
reads xWMA itself, so it is optional.

## The window

```
python3 fuzconvert.py
```

1. **.fuz folder**: the voice files, for example an extracted
   `Sound/Voice/Skyrim.esm/MaleNord`. Tick *Read sub-folders* for a whole
   `Sound/Voice` tree.
2. **Plugin folder** (optional): the words of each line are read from the
   plugins there (see below).
3. **Subtitles list** (optional): your own list instead.
4. **Scan** fills the list. Double-click (or Space) plays a line; Enter edits
   its words.
5. **Convert all** converts every listed line; **Convert selected** only the
   lines selected (Ctrl or Shift + click). With the **Output folder** left
   empty, each file goes beside its `.fuz`. In an output folder,
   *Maintain sub-folder structure from .fuz folder* keeps the subfolders;
   unticked, every file goes into that one folder with its subfolders in its
   name, which is what voicetrain wants. Red lines failed; brown
   ones are shorter than 1.5 s or longer than 12 s, which voicetrain leaves out.

The **Theme** drop-down on the right of the Scan row switches between *Dark Mode* (the
default), *Light Mode* and *OLED Mode* (a pure black background with dimmer
colours, for OLED screens).

**Group by**, beside it, sorts the list into groups you can open and close
(only the list changes, not the output):

- *Subtitle A-Z*: by the first letter of the subtitle, A-Z within each group;
  `#` for lines that start with no letter, and *No subtitles*
- *Plugin*: by the plugin folder above each clip
- *ID range*: by plugin and the first 4 digits of the form id in the name
  (`3dnpc.esp 0008xxxx`), which tends to keep a quest or part of a mod together
- *Full ID*: the `_1`, `_2`... parts of one NPC line together (a line with a
  single clip, like every DBReV line, stays a plain row)

Selecting a group header and pressing **Convert selected** converts every clip
in it; Play and Edit subtitles work on single clips.

voicetrain reads the words in either of two forms: `metadata.csv`, or a `.txt`
with the same name beside each clip. Either one is enough. The **Save dialogue
to** drop-down (*metadata.csv*, *.txt per clip* or *None*) picks which the
window writes, while converting and when a line's words are edited. Convert
all also writes them for clips converted earlier, without converting those
again (unless *Overwrite existing converted files* is ticked). In a terminal,
`metadata.csv` is always written and `--txt` adds the `.txt` files.

Settings are kept in `~/.config/fuzconvert.json`.

## A Dragonborn ReVoiced pack

A DBReV pack usually holds `Sound/DBReV/<pack>/<plugin>/dbrev_line_<form id>.fuz`
and comes with `dialogue_ref.txt`, one line per file: `plugin | form id | text`.
Folder names, file names and where `dialogue_ref.txt` sits may differ from one
voice pack to another; the paths below are an example. What fuzconvert needs is
the plugin as a folder name above each file and the form id at the end of the
file name.

1. **.fuz folder**: the pack's folder, e.g. `Sound/DBReV/<pack>`, with
   *Read sub-folders* ticked.
2. **Subtitles list**: the pack's `dialogue_ref.txt`.
3. **Output folder**: an empty folder, with *Maintain sub-folder structure
   from .fuz folder* unticked. Every clip lands there, named after its plugin and form id
   (`3dnpc-esp_dbrev_line_000884ad.flac`), with one `metadata.csv` for all.

Terminal equivalent:

```
python3 fuzconvert.py "Sound/DBReV/<pack>" --recursive --out ~/clips/<pack> --flat \
    --texts "<path to the pack's>/dialogue_ref.txt"
```

### Packed in a .bsa

Many packs ship their voice files inside a `.bsa` archive (with a small `.esp`
that only makes the game load it). Tick *Read .bsa files* beside *Read
sub-folders* and pick the folder that holds the `.bsa` as the **.fuz folder**:
the `.fuz` files inside each archive are listed along with any loose ones, and
can be played, edited and converted the same way, with nothing extracted by
hand. Skyrim SE/AE/VR archives and Oldrim ones are read.

With the **Output folder** left empty, the clips of an archive go into a new
folder named after it, beside it (`DBReV Elowen 1.1.5_3DNPC.bsa` →
`DBReV Elowen 1.1.5_3DNPC/`). With an output folder, they go into a folder
named after the archive inside it. In that folder, *Maintain sub-folder
structure from .fuz folder* keeps the paths inside the archive; unticked,
every clip lands in it named after its plugin and form id, with one
`metadata.csv`: the form voicetrain wants.

Terminal equivalent: add `--bsa` (and `--flat` for the one-folder form).

```
python3 fuzconvert.py "<folder with the .bsa>" --bsa --flat \
    --texts "<path to the pack's>/dialogue_ref.txt"
```

The words are written as they are spoken: stage directions in `(...)`,
`[...]` and `*...*` are left out.

Two checkboxes, both ticked by default, exclude lines from the list and the
conversion:

- *Exclude repeated lines* (`--keep-repeats` turns it off in a terminal): a
  line whose words repeat another's (case, spacing, quotes and end
  punctuation aside); the first one, in folder and file order, is kept
- *Exclude <tag> lines* (`--keep-tags`): a line with a tag the game fills
  in at run time (`<Alias=Player>`), as the recording says words the text
  does not, and a line that is only a stage direction (`*kiss Astrid*`)

`--keep-all` turns off both.

*Keep lip-sync (.lip)*, under them and off by default (`--lip` in a terminal),
also saves the lip-sync part of each `.fuz` as a `.lip` with the same name
beside its output: the game's own lip file. It matches the original recording
only; new audio needs lip-sync made from it. Ticking it later and converting
again adds the `.lip` files without converting the audio again.

The status line says how many were excluded and why. Lines for which no words
were found at all stay listed, so their words can be typed in.

## From a terminal

```
python3 fuzconvert.py <folder> [--wav] [--out DIR [--flat]] [--recursive] [--overwrite]
                      [--data GAME_DATA] [--texts LIST] [--jobs N]
                      [--keep-repeats] [--keep-tags] [--keep-all] [--txt]
```

`python3 fuzconvert.py --help` explains each option.

## Where the words come from

For each file, the first of these that has them:

1. a `.txt` file with the same name beside the `.fuz`
2. a `metadata.csv` already beside the output (so edits are kept)
3. the subtitles list: one line per clip, `name|text` (or tab- or comma-separated),
   where `name` is the file name or the line's form id (`000A1B2C_1` or
   `000A1B2C`); or `plugin | form id | text` (DBReV's `dialogue_ref.txt`),
   matched to the plugin folder and form id of each file
4. the plugin folder (Skyrim's Data folder). A voice file is named
   `<quest>_<topic>_<form id>_<response>.fuz` and lives in
   `Sound/Voice/<plugin>/<voice type>/`; the dialogue response with that form id
   and number is looked up in that plugin (and, for the base game, in the
   masters loaded after it, such as `Update.esm`). Localized plugins need their
   English string tables, loose in `Data/Strings` or in the plugin's BSA or
   `Skyrim - Interface.bsa`. A plugin is read once, then cached in
   `~/.cache/fuzconvert`. When the folder does not name the plugin, the five
   base game masters are searched.

## Then train

With voicetrain from [AMD AudioUtilTTS](https://github.com/ShinaKoo/AudioUtilTTS-AMD):

```
git clone https://github.com/ShinaKoo/AudioUtilTTS-AMD.git
bash AudioUtilTTS-AMD/tools/voicetrain/voice.sh make MyVoice /path/to/clips /path/to/out
```

## How a .fuz is read

`FUZE`, a version number and the size of the lip-sync block, the lip-sync block,
then the xWMA audio (`RIFF....XWMA`). The audio is cut out and decoded with
ffmpeg (`fuzcore.split_fuz`, `fuzcore.convert`). The sample rate and channels
are kept; voicetrain resamples to 24 kHz itself.

## Tests

```
python3 tests/test_fuzconvert.py
```

`tests/make_sample.py` builds the test material from nothing: tone-only `.fuz`
files and a tiny Data folder with one localized and one plain plugin. It is not
game audio: ffmpeg's WMA encoder is not the game's, so a real `.fuz` is still
the test that counts.

## Files

| File | Does |
|---|---|
| `fuzconvert.py` | Entry point: the window, or the terminal tool with arguments |
| `fuzgui.py` | The window (tkinter) |
| `fuzcore.py` | Reading `.fuz` (loose or in a `.bsa`), converting, finding the words, `metadata.csv` |
| `tests/` | Test material and checks |

## License

GPL-3.0, as AudioUtilTTS, whose plugin and BSA reading this started from.
