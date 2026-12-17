"""PulseAudio-compatible output capture and a small, dependency-free spectrum analyser."""
import math
import os
import shutil
import subprocess
import threading

SAMPLE_RATE = 22050
FRAME_SIZE = 1024
BAR_COUNT = 24
_WINDOW = tuple(.5 - .5 * math.cos(2 * math.pi * index / (FRAME_SIZE - 1))
                for index in range(FRAME_SIZE))
_WINDOW_SUM = sum(_WINDOW)
_FREQUENCIES = tuple(70 * (8000 / 70) ** (index / (BAR_COUNT - 1))
                     for index in range(BAR_COUNT))


def analyze(samples, frequencies=_FREQUENCIES, sample_rate=SAMPLE_RATE):
    """Return log-spaced, smoothed-ready band magnitudes for one audio frame."""
    if len(samples) != FRAME_SIZE:
        raise ValueError(f"Expected {FRAME_SIZE} audio samples")
    windowed = [float(sample) * weight for sample, weight in zip(samples, _WINDOW)]
    result = []
    for frequency in frequencies:
        omega = 2 * math.pi * frequency / sample_rate
        coefficient = 2 * math.cos(omega)
        previous = previous2 = 0.0
        for sample in windowed:
            current = sample + coefficient * previous - previous2
            previous2, previous = previous, current
        power = max(0.0, previous * previous + previous2 * previous2
                    - coefficient * previous * previous2)
        amplitude = 2 * math.sqrt(power) / _WINDOW_SUM
        level = min(1.0, max(0.0, (amplitude - .002) * 6)) ** .65
        result.append(level)
    return tuple(result)


class PulseMonitor:
    """Capture the current default output's monitor source via parec."""
    def __init__(self):
        self.parec = shutil.which("parec")
        self.pactl = shutil.which("pactl")
        if not self.parec:
            raise RuntimeError("Install pulseaudio-utils to capture audio")
        if not self.pactl:
            raise RuntimeError("PulseAudio-compatible audio service unavailable")
        environment = {**os.environ, "LC_ALL": "C"}
        try:
            result = subprocess.run([self.pactl, "get-default-sink"], capture_output=True,
                                    text=True, timeout=2, env=environment)
            sink = result.stdout.strip() if result.returncode == 0 else ""
            if not sink:
                result = subprocess.run([self.pactl, "info"], capture_output=True, text=True,
                                        timeout=2, env=environment, check=True)
                sink = next((line.split(":", 1)[1].strip() for line in result.stdout.splitlines()
                             if line.startswith("Default Sink:")), "")
            if not sink:
                raise RuntimeError("No default audio output is available")
            self.process = subprocess.Popen(
                [self.parec, "--device", sink + ".monitor", "--format=float32le",
                 f"--rate={SAMPLE_RATE}", "--channels=1", "--latency-msec=50"],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0,
                env=environment,
            )
            self._stderr_lines = []
            self._stderr_lock = threading.Lock()
            self._close_lock = threading.Lock()
            self._closed = False
            self._stderr_thread = threading.Thread(target=self._drain_stderr, daemon=True,
                                                   name="audio-spectrum-errors")
            self._stderr_thread.start()
        except (OSError, subprocess.SubprocessError) as error:
            raise RuntimeError("Could not open the audio output monitor") from error

    def _drain_stderr(self):
        try:
            for line in iter(self.process.stderr.readline, b""):
                message = line.decode("utf-8", errors="replace").strip()
                if message:
                    with self._stderr_lock:
                        self._stderr_lines.append(message)
                        del self._stderr_lines[:-8]
        except (OSError, ValueError):
            pass

    def _stream_error(self):
        try:
            self.process.wait(timeout=.4)
        except subprocess.TimeoutExpired:
            pass
        self._stderr_thread.join(timeout=.2)
        with self._stderr_lock:
            details = " ".join(" ".join(line.split()) for line in self._stderr_lines)
        return f"Audio capture failed: {details[-200:]}" if details else "Audio output stream ended"

    def read(self):
        # A pipe read may return any available bytes, not necessarily a whole frame.
        raw = bytearray()
        while len(raw) < FRAME_SIZE * 4:
            chunk = self.process.stdout.read(FRAME_SIZE * 4 - len(raw))
            if not chunk:
                raise RuntimeError(self._stream_error())
            raw.extend(chunk)
        # array('f') uses native endianness; byteswap only on a big-endian host.
        import array
        samples = array.array("f")
        samples.frombytes(raw)
        if os.sys.byteorder != "little":
            samples.byteswap()
        return samples

    def close(self):
        process = getattr(self, "process", None)
        if process is None or not hasattr(self, "_close_lock"):
            return
        with self._close_lock:
            if self._closed:
                return
            self._closed = True
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=.3)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            self._stderr_thread.join(timeout=.3)
            for stream in (process.stdout, process.stderr):
                if stream is not None:
                    stream.close()


class SpectrumModel:
    """Keep audio reads off the GTK thread and publish the latest bar levels."""
    def __init__(self, backend_factory=PulseMonitor):
        self._factory = backend_factory
        self._lock = threading.Lock()
        self._closed = threading.Event()
        self._backend = None
        self._thread = None
        self._bars = (0.0,) * BAR_COUNT
        self._error = ""

    def view(self):
        if self._thread is None and not self._closed.is_set():
            self._thread = threading.Thread(target=self._run, daemon=True, name="audio-spectrum")
            self._thread.start()
        with self._lock:
            return self._bars, self._error

    def _run(self):
        retry_delay = 1.0
        while not self._closed.is_set():
            backend = None
            try:
                backend = self._factory()
                with self._lock:
                    if self._closed.is_set():
                        backend.close()
                        return
                    self._backend = backend
                levels = self._bars
                while not self._closed.is_set():
                    frame = analyze(backend.read())
                    retry_delay = 1.0
                    levels = tuple(max(current, previous * .68) if current > previous
                                   else previous * .68 + current * .32
                                   for previous, current in zip(levels, frame))
                    with self._lock:
                        self._bars = levels
                        self._error = ""
            except Exception as error:
                with self._lock:
                    if not self._closed.is_set():
                        self._error = str(error) or "Audio monitor unavailable"
                        self._bars = tuple(value * .5 for value in self._bars)
            finally:
                if backend is not None:
                    with self._lock:
                        if self._backend is backend:
                            self._backend = None
                    try:
                        backend.close()
                    except Exception:
                        pass
            if not self._closed.is_set():
                self._closed.wait(retry_delay)
                retry_delay = min(30.0, retry_delay * 2)

    def close(self):
        self._closed.set()
        with self._lock:
            backend = self._backend
        if backend is not None:
            try:
                backend.close()
            except Exception:
                pass
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout=.5)
