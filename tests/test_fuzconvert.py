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
        r = self.run_tool(folder, "--wav", "--out", out, "--texts", lst)
        self.assertIn("'converted': 3", r.stdout, r.stdout + r.stderr)
        words = self.meta(out)
        self.assertEqual(words[names[0]], "First line")
        self.assertEqual(words[names[1]], "By form id")
        self.assertEqual(len(words), 2)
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
