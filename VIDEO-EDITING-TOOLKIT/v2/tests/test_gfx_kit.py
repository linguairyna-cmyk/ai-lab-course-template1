"""gfx_kit: every scheme draws a frame for any moment, escapes text and is deterministic."""
import json
import shutil
import subprocess
import unittest
from pathlib import Path

KIT = Path(__file__).resolve().parents[1] / "gfx_kit" / "gfx_kit.js"
JS = r"""
const GK = require(process.argv[1]);
const P = {
  objections: { items: ["a<b>", "c"] }, windows: { items: ["Zoom", "Notion"] },
  notify: { items: [{ app: "A", title: "T<i>", text: "x", time: "1" }] },
  files: { folder: "F", count: 5, done: "ok" },
  rings: { rows: [{ label: "A", value: 100 }, { label: "B", value: 30 }] },
  compare: { rows: [{ label: "A", value: 180, text: "180 d" }, { label: "B", value: 40 }], conclusion: "c" },
  process: { steps: [{ name: "one" }, { name: "two", sub: "s" }] },
  prompt: { text: "hello <script>" }, proof: { value: 1990, label: "words" } };
const out = {};
for (const type of GK.TYPES) {
  const spec = { type, duration: 3.5, params: P[type] };
  const frames = [0, 1.2, 3.5, 99, -1].map(t => GK.html(spec, t));
  out[type] = { ok: frames.every(f => f.length > 100), same: GK.html(spec, 1.2) === frames[1],
                raw: frames.some(f => /<script>|<b>|<i>T/.test(f)), end0: /opacity:0[;"]/.test(frames[2].slice(0, 400)) };
}
out._unknown = GK.html({ type: "nope" }, 1);
console.log(JSON.stringify(out));
"""


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class GfxKitTests(unittest.TestCase):
    def test_all_schemes(self):
        res = json.loads(subprocess.run(["node", "-e", JS, str(KIT)], capture_output=True, text=True, check=True).stdout)
        self.assertEqual(res.pop("_unknown"), "")
        self.assertEqual(len(res), 9)
        for name, r in res.items():
            self.assertTrue(r["ok"], name)
            self.assertTrue(r["same"], name)
            self.assertFalse(r["raw"], name + ": text is not escaped")
            self.assertTrue(r["end0"], name + ": last frame must be faded out")


if __name__ == "__main__":
    unittest.main()
