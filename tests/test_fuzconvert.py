#!/usr/bin/env python3
"""End-to-end checks on generated material (needs ffmpeg).

    python3 tests/test_fuzconvert.py
"""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOOL = HERE.parent / "fuzconvert.py"
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
import fuzcore  # noqa: E402
import make_sample  # noqa: E402


class FuzConvert(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        make_sample.main(cls.root / "s")
        cls.voice = cls.root / "s" / "Data" / "Sound" / "Voice"
        cls.expected = {}
        for line in (cls.root / "s" / "expected.tsv").read_text(encoding="utf-8").splitlines():
            name, seconds, text = line.split("\t")
            cls.expected[name] = (float(seconds), text)
        os.environ["XDG_CACHE_HOME"] = str(cls.root / "cache")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def run_tool(self, *args):
        return subprocess.run([sys.executable, str(TOOL), *map(str, args)], capture_output=True, text=True,
                              env={**os.environ})

    def meta(self, folder):
        return {Path(n).stem: t for n, t in (l.split("|", 1) for l in
                (folder / "metadata.csv").read_text(encoding="utf-8").splitlines())}

    def test_split(self):
        f = next(self.voice.rglob("*_1.fuz"))
        lip, audio = fuzcore.split_fuz(f.read_bytes())
        self.assertEqual(len(lip), 64)
        self.assertEqual(audio[8:12], b"XWMA")

    def test_flac_with_words_from_plugins(self):
        out = self.root / "flac"
        r = self.run_tool(self.voice, "--recursive", "--out", out, "--data", self.root / "s" / "Data")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)   # the broken file
        self.assertIn("Broken_File", r.stdout)
        words = {}
        for m in out.rglob("metadata.csv"):
            words.update(self.meta(m.parent))
        for name, (seconds, text) in self.expected.items():
            flac = next(out.rglob(name + ".flac"))
            self.assertAlmostEqual(fuzcore.duration(flac), seconds, delta=0.15)
            self.assertEqual(words[name], text)
        # second run: everything kept, cache used
        r = self.run_tool(self.voice, "--recursive", "--out", out, "--data", self.root / "s" / "Data")
        self.assertIn("'kept': 4", r.stdout)
        self.assertNotIn("Reading the dialogue", r.stdout)

    def test_wav_with_own_list(self):
        out = self.root / "wav"
        folder = self.voice / "Skyrim.esm" / "MaleNord"
        names = [n for n in self.expected if n.startswith("TestQuest") and "0100" not in n]
        lst = self.root / "list.tsv"
        lst.write_text(f"{names[0]}.fuz\tFirst line\n{names[1][-10:]}|By form id\n", encoding="utf-8")
        r = self.run_tool(folder, "--wav", "--out", out, "--texts", lst, "--txt")
        self.assertIn("'converted': 3", r.stdout, r.stdout + r.stderr)
        words = self.meta(out)
        self.assertEqual(words[names[0]], "First line")
        self.assertEqual(words[names[1]], "By form id")
        self.assertEqual(len(words), 2)
        self.assertEqual((out / (names[0] + ".txt")).read_text(encoding="utf-8"), "First line\n")
        self.assertEqual((out / (names[1] + ".txt")).read_text(encoding="utf-8"), "By form id\n")
        self.assertEqual(len(list(out.glob("*.txt"))), 2)   # none for the clip without words
        wav = out / (names[0] + ".wav")
        self.assertEqual(wav.read_bytes()[:4], b"RIFF")

    def test_metadata_merge_keeps_other_lines(self):
        out = self.root / "merge"
        out.mkdir()
        (out / "metadata.csv").write_text("other.wav|kept line\n", encoding="utf-8")
        r = self.run_tool(self.voice / "TestMod.esp" / "MaleNord", "--out", out, "--data", self.root / "s" / "Data")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        words = self.meta(out)
        self.assertEqual(words["other"], "kept line")
        self.assertEqual(len(words), 2)


    def test_dbrev_pack_with_dialogue_ref(self):
        out = self.root / "dbrev"
        r = self.run_tool(self.root / "s" / "DBReV" / "DbRev Test", "--recursive", "--out", out, "--flat",
                          "--texts", self.root / "s" / "dialogue_ref.txt")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("'has a <tag>': 1", r.stdout)
        self.assertIn("'repeats another line': 1", r.stdout)
        words = self.meta(out)
        # the <Alias> line and the repeat are left out: not converted, not listed
        self.assertEqual(sorted(p.name for p in out.glob("*.flac")), [
            "3dnpc-esp_dbrev_line_000884ad.flac",
            "3dnpc_text_fixes-esp_dbrev_line_000884ad.flac", "skyrim-esm_dbrev_line_000ac985.flac"])
        for line in (self.root / "s" / "dbrev_expected.tsv").read_text(encoding="utf-8").splitlines():
            key, said = line.split("\t")
            plugin, form = key.split("|")
            name = f"{plugin.replace('.', '-').replace(' ', '_')}_dbrev_line_{form}"
            if said:
                self.assertEqual(words[name], said)
            else:
                self.assertNotIn(name, words)
        # --keep-all converts them too, still without words for the <Alias> line
        r = self.run_tool(self.root / "s" / "DBReV" / "DbRev Test", "--recursive", "--out", out, "--flat",
                          "--texts", self.root / "s" / "dialogue_ref.txt", "--keep-all")
        self.assertEqual(len(list(out.glob("*.flac"))), 5, r.stdout)
        self.assertNotIn("3dnpc-esp_dbrev_line_0024d48c", self.meta(out))
        # each half on its own
        for flag, count in (("--keep-repeats", 4), ("--keep-tags", 4)):
            sub = self.root / f"dbrev{flag}"
            r = self.run_tool(self.root / "s" / "DBReV" / "DbRev Test", "--recursive", "--out", sub, "--flat",
                              "--texts", self.root / "s" / "dialogue_ref.txt", flag)
            self.assertEqual(len(list(sub.glob("*.flac"))), count, r.stdout)
        self.assertTrue((self.root / "dbrev--keep-repeats" / "zz_repeats-esp_dbrev_line_00000801.flac").is_file())
        self.assertTrue((self.root / "dbrev--keep-tags" / "3dnpc-esp_dbrev_line_0024d48c.flac").is_file())

    def test_bsa(self):
        arch = self.root / "s" / "Archives"
        ref = self.root / "s" / "dialogue_ref.txt"
        # without --bsa the archives are not read
        r = self.run_tool(arch, "--texts", ref)
        self.assertNotEqual(r.returncode, 0)
        # default: a folder named after each archive, beside it; --flat: one folder
        r = self.run_tool(arch, "--bsa", "--flat", "--texts", ref)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("Skipped not an archive.bsa", r.stdout + r.stderr)
        packed = arch / "DbRev Packed"
        self.assertEqual(sorted(p.name for p in packed.glob("*.flac")), [
            "3dnpc-esp_dbrev_line_000884ad.flac",
            "3dnpc_text_fixes-esp_dbrev_line_000884ad.flac", "skyrim-esm_dbrev_line_000ac985.flac"])
        words = self.meta(packed)
        self.assertEqual(words["skyrim-esm_dbrev_line_000ac985"], '"A mace." It\'s rusted.')
        # the Oldrim archive (zlib): the audio decodes
        old = arch / "Old Pack" / "skyrim-esm_malenord_testquest_testtopic_000a1b2c_1.flac"
        self.assertTrue(old.is_file())
        self.assertAlmostEqual(fuzcore.duration(old), 1.8, delta=0.15)
        # --out without --flat: <out>/<archive name>/<the paths inside it>
        out = self.root / "bsa-tree"
        r = self.run_tool(arch, "--bsa", "--out", out, "--texts", ref)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue((out / "DbRev Packed" / "sound" / "dbrev" / "dbrev test" / "3dnpc.esp"
                         / "dbrev_line_000884ad.flac").is_file())

    def test_groups(self):
        def clip(path, text):
            return fuzcore.Clip(Path(path), Path(), text=text, info=fuzcore.voice_info(Path(path)))
        clips = [clip("/v/3dnpc.esp/dbrev_line_000884ad.fuz", '"Aav Dilon!" is a phrase'),
                 clip("/v/skyrim.esm/dbrev_line_000ac985.fuz", '"A mace." It\'s rusted.'),
                 clip("/v/Skyrim.esm/MaleNord/Q_T_000A1B2C_1.fuz", "..."),
                 clip("/v/Skyrim.esm/MaleNord/Q_T_000A1B2C_2.fuz", ""),
                 clip("/v/loose/nameless.fuz", "beta")]

        def names(how):
            return [(label, [c.src.name for c in members]) for label, members in fuzcore.grouped(clips, how)]
        self.assertEqual(names("subtitle"), [
            ("A", ["dbrev_line_000ac985.fuz", "dbrev_line_000884ad.fuz"]), ("B", ["nameless.fuz"]),
            ("#", ["Q_T_000A1B2C_1.fuz"]), ("No subtitles", ["Q_T_000A1B2C_2.fuz"])])
        self.assertEqual([label for label, _m in names("plugin")], ["3dnpc.esp", "skyrim.esm", "Unknown plugin"])
        self.assertEqual([label for label, _m in names("range")],
                         ["3dnpc.esp 0008xxxx", "skyrim.esm 000Axxxx", "No form id in the name"])
        self.assertIn(("skyrim.esm 000A1B2C", ["Q_T_000A1B2C_1.fuz", "Q_T_000A1B2C_2.fuz"]), names("id"))

    def test_lip(self):
        src = self.root / "s" / "Archives"
        out = self.root / "lip"
        r = self.run_tool(src, "--bsa", "--out", out, "--flat")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(list(out.rglob("*.lip")), [])   # off by default
        # turned on later: the .lip files are added without converting again
        r = self.run_tool(src, "--bsa", "--out", out, "--flat", "--lip")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        lips = sorted(out.rglob("*.lip"))
        self.assertEqual(len(lips), len(list(out.rglob("*.flac"))))
        name = "3dnpc-esp_dbrev_line_000884ad"
        fuz = fuzcore.open_bsa(src / "DbRev Packed.bsa").read("sound\\dbrev\\dbrev test\\3dnpc.esp\\dbrev_line_000884ad.fuz")
        self.assertEqual((out / "DbRev Packed" / f"{name}.lip").read_bytes(), fuzcore.split_fuz(fuz)[0])
        self.assertNotIn("converted", r.stdout.split("done:")[-1].split("\n")[0])

if __name__ == "__main__":
    unittest.main(verbosity=2)
