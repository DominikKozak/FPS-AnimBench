"""Makes the sounds of "Try it yourself" from the recordings in this folder. Run in the project folder:
    uv run --no-project --with numpy --with scipy --with soundfile python brand/game-sounds/build.py
Loudness in the game and which file plays when: demo_viewer/data/report_config.json -> try_it.sounds."""
from pathlib import Path
import numpy as np, soundfile as sf
from scipy.ndimage import maximum_filter1d, uniform_filter1d
from scipy.signal import butter, sosfilt

HERE = Path(__file__).parent
CLIP, OUT, R = HERE.parent / "clip/sounds", HERE.parents[1] / "demo_viewer/sounds", 48000
SHOTS = [0.140, 0.595, 0.955, 1.390, 1.745]  # where the five shots start in the recording


def read(path):
    x, rate = sf.read(path, always_2d=True)
    assert rate == R, path
    return x.mean(1)


def filt(x, kind, freq, order=2):
    return sosfilt(butter(order, freq, kind, fs=R, output="sos"), x)


def fade(x, seconds):
    n = int(seconds * R)
    x[-n:] *= np.cos(np.linspace(0, np.pi / 2, n)) ** 2
    return x


def even(x, amount):
    """Brings quiet parts up to the loud ones. amount: 0 = as recorded, 1 = all equally loud."""
    n = int(0.003 * R)
    level = uniform_filter1d(maximum_filter1d(np.abs(x), n), n)
    return x / (level + 0.004) ** amount


def add(x, part, at, gain):
    i = int(at * R)
    n = min(len(part), len(x) - i)
    x[i:i + n] += part[:n] * gain


def save(name, x, peak=0.9):
    x = x / np.abs(x).max() * peak
    sf.write(OUT / f"{name}.wav", x, R, subtype="PCM_16")
    loud = 20 * np.log10(np.sqrt((x[: int(0.12 * R)] ** 2).mean()))
    print(f"{name:10} {len(x) / R:.2f} s  first 120 ms {loud:.1f} dB")


def shots():
    """A small sport pistol. The recording does the work: its crack is tamed and the room behind it lifted. A little warmth and the click of the slide are added, no long boom."""
    tape, slide = read(HERE / "22-pistol.flac"), read(CLIP / "slide-home.flac")
    slide = slide[np.argmax(np.abs(slide) > 0.1 * np.abs(slide).max()):]
    t = np.arange(int(0.42 * R)) / R
    body = np.sin(2 * np.pi * (62 * t + 95 * 0.022 * (1 - np.exp(-t / 0.022)))) * np.exp(-t / 0.022) * np.minimum(1, t / 0.0015)
    for i, start in enumerate(SHOTS):
        a = int((start - 0.012) * R)
        x = tape[a:a + int(0.34 * R)].copy()
        x = x[max(0, np.argmax(np.abs(x) > 0.08 * np.abs(x).max()) - 20):]
        x = np.pad(x, (0, len(t) - len(x)))
        x /= np.abs(x).max()
        x = even(filt(filt(x, "low", 6500), "high", 90), 0.62)  # less hiss, less rumble, a fuller sound
        x *= np.exp(-t / 0.06) / np.abs(x).max()
        y = x + body * 0.35
        add(y, filt(slide, "high", 500), 0.055, 0.12 / np.abs(slide).max())
        y = np.tanh(y / np.abs(y).max() * 3.2)  # rounds the first spike, so the rest can be louder
        save(f"shot-{i + 1}", fade(y, 0.12))


def pops():
    """The balloon itself; three versions, each a little smaller than the one before."""
    x = read(HERE / "balloon-pop.flac")
    x = x[np.argmax(np.abs(x) > 0.05):]
    for i, speed in enumerate((1.0, 1.09, 1.18)):
        y = np.interp(np.arange(0, len(x) - 1, speed), np.arange(len(x)), x)
        t = np.arange(len(y)) / R
        y = y * (0.16 + 0.84 * np.exp(-t / 0.045))   # a dry snap first, the room stays quiet behind it
        y = filt(y, "high", 180)
        save(f"balloon-{i + 1}", fade(y[: int(0.34 * R)].copy(), 0.15))
    y = read(HERE / "pop.flac")
    save("pop", fade(y[np.argmax(np.abs(y) > 0.02):].copy(), 0.01))  # rises with the streak, see gun-sounds.js


def handling():
    for name in ("mag-out", "mag-in", "slide-home"):
        x = read(CLIP / f"{name}.flac")
        first = 0.5 if name == "mag-in" else 0.04  # the magazine clicks at once, without the scraping before it
        save(name, fade(x[max(0, np.argmax(np.abs(x) > first * np.abs(x).max()) - 200):].copy(), 0.03))


OUT.mkdir(exist_ok=True)
shots(), pops(), handling()
