"""job_memory.py: text files of a job survive between chats; media never does."""
import importlib.util
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "job_memory.py"
spec = importlib.util.spec_from_file_location("job_memory", SCRIPT)
jm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(jm)


class JobMemoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name)
        jm.STORE = t / "store"
        self.job = t / "job"
        (self.job / "qc").mkdir(parents=True)
        (self.job / "matte").mkdir()
        (self.job / "transcript.json").write_text('{"source_file": "IMG_1234.MOV", "segments": []}')
        (self.job / "subtitle-approval.json").write_text('{"approved": true}')
        (self.job / "qc" / "graphic-plan.md").write_text("| # | Час |")
        (self.job / "matte" / "mask.json").write_text("{}")
        (self.job / "source.mp4").write_bytes(b"video-bytes")
        (self.job / "frame.png").write_bytes(b"png")

    def tearDown(self):
        self.tmp.cleanup()

    def args(self, **kw):
        return type("A", (), {"job_dir": str(self.job), **kw})()

    def test_autosave_keeps_only_text_and_restore_checks_hashes(self):
        jm.command_autosave(self.args())
        manifest = jm.json.loads((jm.STORE / "IMG_1234" / "manifest.json").read_text())
        self.assertEqual(sorted(manifest["sha256"]), ["qc/graphic-plan.md", "subtitle-approval.json", "transcript.json"])
        self.assertEqual(manifest["source"]["sha256"], jm.sha256(self.job / "source.mp4"))
        other = Path(self.tmp.name) / "job2"
        jm.command_restore(type("A", (), {"job_dir": str(other), "name": "IMG_1234", "force": False})())
        self.assertEqual((other / "qc" / "graphic-plan.md").read_text(), "| # | Час |")
        (other / "source.mp4").write_bytes(b"another video")
        with self.assertRaises(SystemExit):
            jm.command_verify(type("A", (), {"job_dir": str(other), "name": "IMG_1234"})())
        (other / "source.mp4").write_bytes(b"video-bytes")
        jm.command_verify(type("A", (), {"job_dir": str(other), "name": "IMG_1234"})())

    def test_autosave_does_nothing_for_an_empty_job(self):
        empty = Path(self.tmp.name) / "empty"
        empty.mkdir()
        jm.command_autosave(type("A", (), {"job_dir": str(empty)})())
        self.assertFalse(jm.STORE.exists())


if __name__ == "__main__":
    unittest.main()
