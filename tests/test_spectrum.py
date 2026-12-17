import math
import array
import time
import unittest
from types import SimpleNamespace

from trp_strata.components import Spectrum, resolve
from trp_strata.spectrum import BAR_COUNT, FRAME_SIZE, PulseMonitor, SpectrumModel, analyze


class SpectrumTests(unittest.TestCase):
    def test_silence_and_tone_analysis(self):
        self.assertEqual(analyze([0.0] * FRAME_SIZE), (0.0,) * BAR_COUNT)
        tone = [0.4 * math.sin(2 * math.pi * 440 * index / 22050)
                for index in range(FRAME_SIZE)]
        levels = analyze(tone)
        self.assertEqual(len(levels), BAR_COUNT)
        peak = max(range(BAR_COUNT), key=levels.__getitem__)
        self.assertGreater(levels[peak], .8)
        self.assertTrue(8 <= peak <= 16)

    def test_component_validates_and_preserves_bar_values(self):
        tree = resolve(Spectrum([0, .25, 1], class_name="nook-visualizer-spectrum"))
        self.assertEqual(tree.kind, "spectrum")
        self.assertEqual(tree.props["values"], (0.0, .25, 1.0))
        for values in ([], [float("nan")], [-.1], [1.1], [0] * 65):
            with self.subTest(values=values), self.assertRaises(ValueError):
                Spectrum(values)

    def test_monitor_accumulates_partial_pipe_reads_into_a_full_frame(self):
        payload = array.array("f", [.25] * FRAME_SIZE).tobytes()

        class Stream:
            def __init__(self):
                self.chunks = [payload[:100], payload[100:1700], payload[1700:]]

            def read(self, _size):
                return self.chunks.pop(0) if self.chunks else b""

        monitor = PulseMonitor.__new__(PulseMonitor)
        monitor.process = SimpleNamespace(stdout=Stream())
        samples = monitor.read()
        self.assertEqual(len(samples), FRAME_SIZE)
        self.assertAlmostEqual(samples[0], .25)
        self.assertAlmostEqual(samples[-1], .25)

    def test_model_reads_off_thread_and_closes_its_backend(self):
        tone = [0.4 * math.sin(2 * math.pi * 440 * index / 22050)
                for index in range(FRAME_SIZE)]

        class Backend:
            def __init__(self):
                self.stopped = False

            def read(self):
                time.sleep(.01)
                return tone

            def close(self):
                self.stopped = True

        backend = Backend()
        model = SpectrumModel(lambda: backend)
        self.addCleanup(model.close)
        deadline = time.monotonic() + 2
        bars, error = model.view()
        while not max(bars) and time.monotonic() < deadline:
            time.sleep(.01)
            bars, error = model.view()
        self.assertFalse(error)
        self.assertGreater(max(bars), .8)
        model.close()
        self.assertTrue(backend.stopped)
        self.assertFalse(model._thread.is_alive())


if __name__ == "__main__":
    unittest.main()
