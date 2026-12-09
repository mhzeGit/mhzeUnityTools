"""python -B -m unittest discover -s "<package>/Tools~" -p test_audacity_project.py -v   (needs ffmpeg on PATH)"""
import array, json, math, os, shutil, sqlite3, struct, sys, tempfile, unittest, wave
from contextlib import closing
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "Exporters~"))
import audacity_project as ap


def write_wav(path, channels, rate=22050, frames=70000, width=2):
    samples = array.array("h", [int(20000 * math.sin(i * 0.05 * (1 + i % channels))) for i in range(frames * channels)])
    with wave.open(path, "wb") as w:
        w.setnchannels(channels), w.setsampwidth(width), w.setframerate(rate)
        w.writeframes(samples.tobytes())


@unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg is required")
class AudacityProjectTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_document_encoding_is_lossless(self):
        self.assertEqual(ap.emit(ap.tokens(ap.HEAD)), ap.HEAD)
        doc = ap._doc("x", 44100.0, 2, 1000, [[1], [2]], ap.I16)
        self.assertEqual(ap.emit(ap.tokens(doc)), doc)

    def test_audacity4_thumbnail_does_not_change_audio(self):
        wav, project = (os.path.join(self.dir, name) for name in ("source.wav", "source.aup4"))
        write_wav(wav, 1, frames=1024)
        ap.create(wav, project)
        with closing(sqlite3.connect(project)) as db:
            dictionary, doc = db.execute("select dict, doc from project").fetchone()
            thumbnail_id = max(ap.NAMES) + 1
            data_id = thumbnail_id + 1
            for name, field in (("thumbnail", thumbnail_id), ("data", data_id)):
                encoded = name.encode("utf-16le")
                dictionary += struct.pack("<BHH", 15, field, len(encoded)) + encoded
            payload = b"\x89PNG\x00\x10\xff"
            thumbnail = (struct.pack("<BH", 1, thumbnail_id)
                         + struct.pack("<BHi", 16, data_id, len(payload)) + payload
                         + struct.pack("<BH", 2, thumbnail_id))
            end_project = struct.pack("<BH", 2, ap.IDS["project"])
            saved = doc[:-len(end_project)] + thumbnail + end_project
            self.assertEqual(ap.emit(ap.tokens(saved)), saved)
            db.execute("update project set dict = ?, doc = ?", (dictionary, saved))
            db.commit()
        self.assertTrue(ap.verify(project, wav)["identical"])

    def test_mono_and_stereo_round_trip_exactly(self):
        for channels in (1, 2):
            wav, project = (os.path.join(self.dir, n) for n in ("a%d.wav" % channels, "a%d.aup3" % channels))
            write_wav(wav, channels)
            info = ap.create(wav, project)
            self.assertEqual((info["channels"], info["rate"], info["format"]), (channels, 22050, "int16"))
            self.assertTrue(ap.verify(project, wav)["identical"])
            out = os.path.join(self.dir, "out%d.wav" % channels)
            ap.export(project, out, like=wav)
            self.assertEqual(ap.decode(out)[0], ap.decode(wav)[0])
            self.assertEqual([os.path.basename(f) for f in os.listdir(self.dir) if "-wal" in f or "-shm" in f], [])

    def test_blocks_split_past_the_block_size(self):
        wav, project = os.path.join(self.dir, "long.wav"), os.path.join(self.dir, "long.aup3")
        write_wav(wav, 2, frames=ap.BLOCK + 123)
        ap.create(wav, project)
        self.assertEqual(len(ap.read_project(project)["tracks"][0]["clips"][0]["blocks"]), 2)
        self.assertTrue(ap.verify(project, wav)["identical"])

    def test_never_overwrites_a_project(self):
        wav, project = os.path.join(self.dir, "a.wav"), os.path.join(self.dir, "a.aup3")
        write_wav(wav, 1, frames=100)
        ap.create(wav, project)
        with self.assertRaises(FileExistsError):
            ap.create(wav, project)

    def test_recipe_uses_saved_region_and_refuses_invalid_output(self):
        folder = Path(self.dir)
        wav, project = folder / "source.wav", folder / "source.aup3"
        write_wav(str(wav), 2, rate=22050)
        ap.create(str(wav), str(project))
        recipe = project.with_suffix(".assetsources.json")
        recipe.write_text(json.dumps({"source.wav": {"region": "Step"}}), encoding="utf-8")
        out = folder / "out.wav"
        with closing(sqlite3.connect(project, timeout=2)) as writer:
            writer.execute("PRAGMA wal_autocheckpoint=0")
            dictionary, doc = writer.execute("select dict, doc from project").fetchone()
            ids = {}
            for index, name in enumerate(("labeltrack", "label", "t", "t1", "title"), max(ap.NAMES) + 1):
                entry = name.encode("utf-16le")
                dictionary += struct.pack("<BHH", 15, index, len(entry)) + entry
                ids[name] = index
            closing_tag = ap.emit([(2, ap.IDS["project"])])
            for start, end in ((0.25, 0.75), (1.0, 1.3)):
                labels = ap.emit([(1, ids["labeltrack"]), (1, ids["label"]), (10, ids["t"], start, 10),
                                  (10, ids["t1"], end, 10), (3, ids["title"], "Step"),
                                  (2, ids["label"]), (2, ids["labeltrack"])])
                writer.execute("update project set dict = ?, doc = ?", (dictionary, doc[:-len(closing_tag)] + labels + closing_tag))
                writer.commit()
                ap.export(str(project), str(out), like=str(wav))
                with wave.open(str(out), "rb") as rendered, wave.open(str(wav), "rb") as original:
                    first, last = round(start * 22050), round(end * 22050)
                    original.setpos(first)
                    self.assertEqual(rendered.getnframes(), last - first)
                    self.assertEqual(rendered.readframes(last - first), original.readframes(last - first))
        unchanged = out.read_bytes()
        for label in ("Missing", ""):
            recipe.write_text(json.dumps({"source.wav": {"region": label}}), encoding="utf-8")
            with self.assertRaises(ap.Unsupported):
                ap.export(str(project), str(out), like=str(wav))
            self.assertEqual(out.read_bytes(), unchanged)

    def test_lossy_target_keeps_codec(self):
        wav, project, ogg = (os.path.join(self.dir, n) for n in ("a.wav", "a.aup3", "a.ogg"))
        write_wav(wav, 2, rate=44100, frames=44100)
        ap.create(wav, project)
        ap.export(project, ogg)
        self.assertEqual(ap.probe(ogg)["codec_name"], "vorbis")
        self.assertEqual(ap.probe(ogg)["channels"], 2)


if __name__ == "__main__":
    unittest.main()
