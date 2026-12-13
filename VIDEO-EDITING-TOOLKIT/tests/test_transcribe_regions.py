"""Transcription region by region keeps identical retakes (a single Whisper pass dropped them)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import video_toolkit as vt  # noqa: E402


class W:
    def __init__(self, start, end, word):
        self.start, self.end, self.word, self.probability = start, end, word, 0.9


class S:
    def __init__(self, start, end, text):
        self.start, self.end, self.text = start, end, text
        self.words = [W(start, start + 0.4, " Морські"), W(start + 0.5, end, " крокодили")]


class Info:
    language, language_probability = "uk", 0.99


class FakeModel:
    """Says the same sentence for every region; records how it was called."""

    def __init__(self):
        self.calls = []

    def transcribe(self, audio, **opts):
        self.calls.append((len(audio), dict(opts)))
        return iter([S(0.1, 1.5, " Морські крокодили")]), Info()


class RegionTests(unittest.TestCase):
    def test_every_identical_take_is_kept_at_its_own_time(self):
        model = FakeModel()
        audio = [0.0] * (16000 * 30)
        regions = [{"start": 0, "end": 16000 * 2}, {"start": 16000 * 10, "end": 16000 * 12},
                   {"start": 16000 * 20, "end": 16000 * 22}]
        segments, info = vt.transcribe_regions(model, audio, regions, {"language": None, "vad_filter": True})
        self.assertEqual([round(s.start, 2) for s in segments], [0.1, 10.1, 20.1])
        self.assertEqual([round(s.words[0].start, 2) for s in segments], [0.1, 10.1, 20.1])
        self.assertEqual(info.language, "uk")
        self.assertEqual([n for n, _ in model.calls], [32000, 32000, 32000])   # only that region's samples
        for _, opts in model.calls:
            self.assertFalse(opts["vad_filter"])
            self.assertFalse(opts["condition_on_previous_text"])               # no earlier text as context
        self.assertIsNone(model.calls[0][1]["language"])
        self.assertEqual(model.calls[1][1]["language"], "uk")                  # first region's language kept

    def test_no_regions_gives_no_segments(self):
        segments, info = vt.transcribe_regions(FakeModel(), [], [], {"language": "uk"})
        self.assertEqual((segments, info), ([], None))


if __name__ == "__main__":
    unittest.main()
