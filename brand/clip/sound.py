"""Makes a film's soundtrack: recorded weapon sounds on their cues, plus music and effects made here.
Usage: sound.py cues.json out.wav   (render.ts calls it; bed, music and foley levels are in styles/<film>.json -> sound)"""
import json, sys
from pathlib import Path
import numpy as np, soundfile as sf, pyloudnorm
from scipy.ndimage import minimum_filter1d, uniform_filter1d
from scipy.signal import butter, sosfilt, fftconvolve

R = 48000
LOUDNESS = -14.0  # LUFS, what social networks play at
BEAT = 0.5  # seconds; 120 beats a minute, the films cut on it
rng = np.random.default_rng(7)
job = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
N = int(job["duration"] * R)
here = Path(__file__).parent / "sounds"
borrowed = Path(__file__).parents[2] / "private" / "sound" / job.get("shot", {}).get("folder", "shot")  # pistol shots from our own game: fine in a film, not ours to hand out as files


def filt(x, kind, freq, order=2):
    return sosfilt(butter(order, freq, kind, fs=R, output="sos"), x, axis=0)


def time(seconds):
    return np.arange(int(seconds * R)) / R


def wide(x, delay=0.011):
    d = int(delay * R)
    return np.stack([x, np.concatenate([np.zeros(d), x[:-d]])], 1)


def put(track, x, at, gain=1.0):
    if x.ndim == 1:
        x = np.stack([x, x], 1)
    i = int(round(at * R))
    if i < 0:
        x, i = x[-i:], 0
    n = min(len(x), len(track) - i)
    if n > 0:
        track[i:i + n] += x[:n] * gain


def room(x, seconds, tone=5000):
    n = int(seconds * R)
    ir = rng.normal(size=(n, 2)) * np.exp(-6.9 * np.arange(n) / n)[:, None]
    ir = filt(filt(ir, "low", tone), "high", 180)
    ir /= np.sqrt((ir ** 2).sum(0))
    return np.stack([fftconvolve(x[:, c], ir[:, c])[:len(x)] for c in (0, 1)], 1)


# ---------- effects ----------
def hit():  # deep impact: falling sine, a click and a dark noise tail
    t = time(2.6)
    low = np.sin(2 * np.pi * (36 * t + 75 * 0.07 * (1 - np.exp(-t / 0.07)))) * np.exp(-t / 0.42)
    noise = filt(rng.normal(size=len(t)), "low", 900) * np.exp(-t / 0.22) * 1.4
    click = filt(rng.normal(size=len(t)), "high", 2500) * np.exp(-t / 0.012) * 0.35
    return np.tanh((low * 1.2 + noise + click) * 1.3)


def scan():  # the x-ray edge passing: noise and a thin tone sweeping up
    t = time(0.75)
    k = t / t[-1]
    shape = np.sin(np.pi * k) ** 2
    air = sum(filt(rng.normal(size=len(t)), "band", [f, f * 1.5]) * np.exp(-((k - c) / 0.22) ** 2) for f, c in ((700, .2), (1500, .45), (3200, .7), (6000, .9)))
    tone = np.sin(2 * np.pi * np.cumsum(420 * 2 ** (2.2 * k)) / R) * 0.12
    left, right = np.cos(k * np.pi / 2), np.sin(k * np.pi / 2)
    x = (air * 0.5 + tone) * shape
    return np.stack([x * left, x * right], 1) * 1.2


def tick():
    t = time(0.09)
    return (filt(rng.normal(size=len(t)), "band", [2600, 7000]) * np.exp(-t / 0.008) + 0.5 * np.sin(2 * np.pi * 1150 * t) * np.exp(-t / 0.018)) * 0.8


def cut():
    t = time(0.35)
    return filt(rng.normal(size=len(t)), "low", 500) * np.exp(-t / 0.08) + np.sin(2 * np.pi * 55 * t) * np.exp(-t / 0.12)


def riser(seconds):
    t = time(seconds)
    k = t / t[-1]
    noise = rng.normal(size=len(t))
    x = filt(noise, "high", 3000) * k ** 3 * 0.35 + filt(noise, "band", [500, 1400]) * k ** 2 * 0.25
    saw = sum(((np.cumsum(f * 2 ** k) / R) % 1) * 2 - 1 for f in (73.4, 73.9, 110.3))
    return wide(x + filt(saw, "low", 900) * k ** 2 * 0.12)


def key():  # one typed letter
    t = time(0.05)
    return (filt(rng.normal(size=len(t)), "band", [1800, 5200]) * np.exp(-t / 0.005) + 0.35 * np.sin(2 * np.pi * 310 * t) * np.exp(-t / 0.012)) * 0.7


def blip(n):  # something appears on screen: a short glassy note, so the picture plays the melody
    t = time(0.32)
    f = 440 * 2 ** ((n - 12 - 69) / 12)  # an octave down, high ones would beep
    turn = 2 * np.pi * (f * t - 0.02 * f * 0.012 * np.exp(-t / 0.012))
    x = np.sin(turn + 1.6 * np.exp(-t / 0.03) * np.sin(2 * turn)) * np.exp(-t / 0.075) + 0.35 * np.sin(2 * turn) * np.exp(-t / 0.03)
    return x * np.minimum(1, t / 0.0015) + filt(rng.normal(size=len(t)), "high", 5000) * np.exp(-t / 0.002) * 0.25


def pop():  # a card or button jumps in
    t = time(0.12)
    return np.sin(2 * np.pi * (240 * t + 2600 * t ** 2)) * np.exp(-t / 0.03) + filt(rng.normal(size=len(t)), "band", [1500, 7000]) * np.exp(-t / 0.004) * 0.5


def flip():  # a picture snaps to the next one
    t = time(0.18)
    return filt(rng.normal(size=len(t)), "band", [900, 6000]) * (np.exp(-t / 0.012) + 0.4 * np.exp(-((t - 0.045) / 0.012) ** 2)) + 0.8 * np.sin(2 * np.pi * (70 * t + 4 * (1 - np.exp(-t / 0.02)))) * np.exp(-t / 0.05)


def whoosh():  # ends on its cue, see LEAD
    t = time(0.42)
    k = t / t[-1]
    x = filt(rng.normal(size=len(t)), "band", [500, 4500]) * np.where(k < 0.72, (k / 0.72) ** 3, ((1 - k) / 0.28) ** 2)
    return np.stack([x * (1 - 0.7 * k), x * (0.3 + 0.7 * k)], 1)


def glitch():
    t = time(0.22)
    step = np.floor(t * 55)
    tone = np.sign(np.sin(2 * np.pi * (180 + 1500 * ((step * 0.618) % 1)) * t)) * ((step * 0.37) % 1 > 0.35)
    return filt(tone + rng.normal(size=len(t)) * 0.5, "band", [300, 6000]) * (1 - t / t[-1]) * 0.5


def swarm():  # many small tiles landing, thickest near the end
    n = int(1.5 * R)
    x = np.zeros((n, 2))
    grain = tick()
    for _ in range(150):
        at, side = int(n * 0.92 * rng.random() ** 0.6), rng.random()
        m = min(len(grain), n - at)
        x[at:at + m] += grain[:m, None] * [1 - side, side] * (0.12 + 0.25 * rng.random())
    return x


RECORDED = {"magOut": ("mag-out", 0.55), "magIn": ("mag-in", 0.9), "slideBack": ("slide-back", 0.7), "slideHome": ("slide-home", 1.0)}
LEAD = {"magIn": 0.03, "slideHome": 0.02, "whoosh": 0.3}  # the click starts this much before its peak
MADE = {"hit": (hit, 0.9), "scan": (scan, 0.5), "tick": (tick, 0.5), "cut": (cut, 0.5), "key": (key, 0.5), "flip": (flip, 0.6), "whoosh": (whoosh, 0.7), "glitch": (glitch, 0.5), "swarm": (swarm, 0.9), "pop": (pop, 0.6)}


def shots():
    """Every shot is a different take with its room tail. style.sound.shot sets the level, the bass in dB and the amount of room."""
    want = {"gain": 0.6, "bass": 4, "room": 1.0, **job.get("shot", {})}
    takes, tails = sorted(borrowed.glob("*Shot*.wav")), sorted(borrowed.glob("*Tail*.wav"))
    if not takes:
        print("sound: private/sound/shot is missing, using the free recording")
        return [sf.read(here / "shot.flac", always_2d=True)[0] * 1.5]
    made = []
    for i, take in enumerate(takes):
        x = np.zeros((int(1.6 * R), 2))
        put(x, sf.read(take)[0], 0)  # one channel or two
        if tails:
            put(x, sf.read(tails[i % len(tails)], always_2d=True)[0], 0, want["room"])
        made.append((x + filt(x, "low", 130) * (10 ** (want["bass"] / 20) - 1)) * want["gain"])
    return made


def foley(bed):
    dry, sends = np.zeros((N, 2)), np.zeros((N, 2))
    cache, fired = {}, 0
    for c in job["cues"]:
        name = c["sound"]
        if name == "blip":
            x = blip(c["note"])
            x = np.stack([x, x], 1) * 0.24 * [min(1, 1 - c.get("pan", 0)), min(1, 1 + c.get("pan", 0))]
            put(dry, x, c["t"], c["gain"])
            put(sends, x, c["t"], c["gain"] * 0.5)
            continue
        if name == "shot":
            takes = cache[name] = cache.get(name) or shots()
            take, i = takes[fired % len(takes)], int(round(c["t"] * R))
            n = min(int(0.3 * R), N - i)
            # A kick drum under the shot would cancel its bass, so the shot is flipped to push the same way.
            same = (filt(bed[i:i + n].mean(1), "low", 130) * filt(take[:n].mean(1), "low", 130)).sum()
            put(dry, take, c["t"], c["gain"] * (1 if same >= 0 else -1))
            fired += 1
            continue
        if name not in cache:
            if name in RECORDED:
                x = sf.read(here / f"{RECORDED[name][0]}.flac", always_2d=True)[0]
                body = filt(x, "low", 160) * (1.2 if name in ("magIn", "slideHome") else 0.4)
                cache[name] = (x + body) * RECORDED[name][1]
            else:
                x = MADE[name][0]() * MADE[name][1]
                cache[name] = x if x.ndim == 2 else np.stack([x, x], 1)
        pan = c.get("pan", 0)
        x = cache[name] * [min(1, 1 - pan), min(1, 1 + pan)]
        put(dry, x, c["t"] - LEAD.get(name, 0), c["gain"])
        put(sends, x, c["t"] - LEAD.get(name, 0), c["gain"] * 0.22)
    return dry + room(sends, 1.6)


# ---------- music ----------
def voice(freq, seconds, bright, attack=0.02, release=0.25):
    t = time(seconds)
    x = sum(((freq * d * t + p) % 1) * 2 - 1 for d, p in ((1, 0), (1.004, .3), (0.996, .6)))
    env = np.minimum(1, t / attack) * np.minimum(1, (seconds - t) / release)
    return filt(x, "low", bright) * env / 3


def note(n):
    return 440 * 2 ** ((n - 69) / 12)


def kick():
    t = time(0.42)
    return np.sin(2 * np.pi * (46 * t + 130 * 0.028 * (1 - np.exp(-t / 0.028)))) * np.exp(-t / 0.13) + filt(rng.normal(size=len(t)), "high", 3000) * np.exp(-t / 0.003) * 0.25


def hat(length=0.03):
    t = time(0.1)
    return filt(rng.normal(size=len(t)), "high", 7500) * np.exp(-t / length)


def clap():
    t = time(0.25)
    env = sum(np.where(t >= d, np.exp(-np.maximum(0, t - d) / (0.09 if d > .02 else 0.006)), 0) for d in (0, .011, .023))
    return filt(rng.normal(size=len(t)), "band", [1100, 4200]) * env * 0.6


def drone(level=1.0):
    t = np.arange(N) / R
    x = sum(np.sin(2 * np.pi * f * t + p) * a for f, p, a in ((36.7, 0, 1), (73.4, 1, .5), (73.9, 2, .4), (110.1, 3, .18)))
    air = filt(rng.normal(size=N), "band", [200, 700]) * (0.10 + 0.05 * np.sin(2 * np.pi * t / 5))
    fade = np.minimum(1, t / 0.4) * np.minimum(1, (t[-1] - t) / 1.0)
    return wide((x * (0.8 + 0.2 * np.sin(2 * np.pi * t / 4)) + air) * fade * 0.22 * level)


def score():
    """Follows styles/intro.json -> at: tension, logo, build, five tasks on the beat, half time for the x-ray, last chord."""
    music, drums = np.zeros((N, 2)), np.zeros((N, 2))
    k, c = kick(), clap()
    d, bb, f, g, a = 38, 34, 41, 43, 45  # D minor
    # 0-3.5: a heartbeat and a riser that stops dead before the logo
    put(music, drone()[:int(3.5 * R)], 0, 1.0)
    for i in range(4):
        put(drums, k, i, 0.55), put(drums, k, i + 0.25, 0.3)
    for i in range(14):
        put(drums, hat(0.012), i * 0.25, 0.10 + 0.012 * i)
    put(music, riser(3.5), 0, 0.8)
    # 4-6: logo chord
    for n in (d - 12, d, d + 12, d + 19, d + 24, d + 28 - 1):
        put(music, wide(voice(note(n), 2.2, 2600, 0.01, 1.2)), 4, 0.30)
    # 6-9: pulse builds under the code, 9-14: full beat
    line = [d, d, d + 12, d, d, d + 10, d, d + 7]
    roots = {6: d, 8: bb, 9: d, 10: d, 11: bb, 12: f, 13: a}
    for i in range(int((14 - 6) / 0.125)):
        at = 6 + i * 0.125
        root = [r for s, r in sorted(roots.items()) if s <= at][-1]
        full = at >= 9
        put(music, wide(voice(note(line[i % 8] - d + root), 0.13, (900 if full else 350 + 200 * (at - 6)), 0.004, 0.05), 0.004), at, 0.55 if full else 0.42)
        put(drums, hat(0.03 if i % 4 == 2 else 0.014), at, (0.30 if i % 4 == 2 else 0.16) * (1 if full else 0.4 + 0.15 * (at - 6)))
    for i in range(6, 9):
        put(drums, k, i, 0.8)
    for i in range(10):
        put(drums, k, 9 + i * BEAT, 1.0)
        if i % 2:
            put(drums, c, 9 + i * BEAT, 0.6)
    for s, r in ((9, d), (11, bb), (12, f), (13, a)):
        long = 2 if s == 9 else 1
        for n in (r + 12, r + 19, r + 24, r + (27 if r == d else 28)):
            put(music, wide(voice(note(n), long, 1500, 0.02, 0.2), 0.017), s, 0.15)
    put(music, riser(1.0), 8, 0.6)
    # 14-18: half time, dark, room for the measurement
    put(music, drone(1.2)[:4 * R], 14, 1.0)
    for at in (14, 15.5, 16):
        put(drums, k, at, 0.9)
    for i in range(16):
        put(drums, hat(0.01), 14 + i * 0.25, 0.10)
    put(music, wide(voice(note(d - 12), 4, 260, 0.05, 0.4)), 14, 0.8)
    put(music, riser(1.5), 16.5, 0.7)
    # 18-end: last chord, opens up and rings out
    for n in (bb - 12, bb, bb + 12, bb + 19, bb + 24, bb + 28):
        put(music, wide(voice(note(n), 2.0, 1800, 0.01, 0.4), 0.015), 18, 0.22)
    for n in (d - 12, d, d + 12, d + 19, d + 24, d + 31):
        put(music, wide(voice(note(n), 2.0, 2200, 0.02, 1.7), 0.015), 20, 0.22)
    for i in range(16):
        put(drums, hat(0.014), 18 + i * 0.125, 0.12 * (1 - i / 18))
    # the kick pushes the music down for a moment, which makes it breathe
    duck = np.ones(N)
    for i in range(10):
        s = int((9 + i * BEAT) * R)
        m = min(int(0.28 * R), N - s)
        duck[s:s + m] = np.minimum(duck[s:s + m], 0.35 + 0.65 * np.linspace(0, 1, m))
    music *= duck[:, None]
    return music + room(music, 2.2, 4000) * 0.28 + drums + room(drums, 0.7) * 0.10


def half():
    """Follows styles/half.json -> at: a beat under the runs, only ticks while people guess, full beat from the prices on. blind.json has no prices: the last chord comes right after the guess."""
    at, music, drums = job["at"], np.zeros((N, 2)), np.zeros((N, 2))
    reveal = at.get("price", at["end"])
    k, cl, d, bb, f, a = kick(), clap(), 38, 34, 41, 45  # D minor
    line = [0, 0, 12, 0, 0, 10, 0, 7]
    def pulse(t0, t1, root, low, high, gain):
        for i in range(int(round((t1 - t0) / 0.125))):
            put(music, wide(voice(note(root + line[i % 8]), 0.13, low + (high - low) * i * 0.125 / (t1 - t0), 0.004, 0.05), 0.004), t0 + i * 0.125, gain)
            put(drums, hat(0.03 if i % 4 == 2 else 0.014), t0 + i * 0.125, 0.28 if i % 4 == 2 else 0.14)
    def beat(t0, t1, full):
        for i in range(int(round((t1 - t0) / BEAT))):
            put(drums, k, t0 + i * BEAT, 0.95 if full else 0.7)
            if full and i % 2:
                put(drums, cl, t0 + i * BEAT, 0.6)
    pulse(at["play"], at["close"], d, 400, 900, 0.5), beat(at["play"], at["close"], True)
    pulse(at["close"], at["guess"], bb, 900, 350, 0.45), beat(at["close"], at["guess"], False)
    put(music, drone(1.3)[:int((reveal - at["guess"]) * R)], at["guess"], 1.0)
    put(music, riser(reveal - at["guess"]), at["guess"], 0.9)
    for t0, t1, root in ((at["price"], at["grader"], d), (at["grader"], at["end"], f)) if "price" in at else ():
        pulse(t0, t1, root, 1100, 1700, 0.55), beat(t0, t1, True)
        for n in (root + 12, root + 19, root + 24, root + (27 if root == d else 28)):
            put(music, wide(voice(note(n), t1 - t0, 1600, 0.02, 0.2), 0.017), t0, 0.16)
    for n in (d - 12, d, d + 12, d + 19, d + 24, d + 27, d + 31):
        put(music, wide(voice(note(n), at["stop"] - at["end"], 2200, 0.01, 1.6), 0.015), at["end"], 0.2)
    put(drums, k, at["end"], 1.0), put(drums, k, at["end"] + 1.2, 0.8)
    return music * 1.2 + room(music, 2.2, 4000) * 0.28 + drums * 0.8 + room(drums, 0.7) * 0.10


def limit(x, ceiling=0.72):
    """Turns loud peaks down for a moment instead of bending them, so nothing distorts."""
    ahead = int(0.004 * R)
    need = np.minimum(1, ceiling / np.maximum(1e-9, np.abs(x).max(1)))
    held = minimum_filter1d(need, 2 * ahead + 1)
    slow = np.empty_like(held)
    back, now = 1 - np.exp(-1 / (0.09 * R)), 1.0
    for i, v in enumerate(held):
        now = v if v < now else now + (v - now) * back
        slow[i] = now
    return x * np.minimum(uniform_filter1d(slow, ahead), 1)[:, None]


def hype():
    """The instruments, bass line and chords of score(), faster and cut to styles/hype.json -> at (in beats). The melody on top is made by the picture: see "blip" cues."""
    b, at = job["beat"], job["at"]
    music, drums = np.zeros((N, 2)), np.zeros((N, 2))
    k, c = kick(), clap()
    d, bb, f, g, a = 38, 34, 41, 43, 45  # D minor
    line = [d, d, d + 12, d, d, d + 10, d, d + 7]
    third = lambda r: 27 if r in (d, g, a) else 28
    kicks = []

    def kick_at(x, gain=1.0):
        put(drums, k, x * b, gain)
        kicks.append(x * b)

    def pulse(x0, x1, low, high, roots, gain=0.55):
        for i in range(int(round((x1 - x0) * 4))):
            x = x0 + i / 4
            root = [r for s, r in sorted(roots.items()) if s <= x + 1e-6][-1]
            put(music, wide(voice(note(line[i % 8] - d + root), 0.24 * b, low + (high - low) * i / 4 / (x1 - x0), 0.004, 0.04), 0.004), x * b, gain)

    def hats(x0, x1, g0, g1, loud=1.8):
        n = int(round((x1 - x0) * 4))
        for i in range(n):
            put(drums, hat(0.03 if i % 4 == 2 else 0.014), (x0 + i / 4) * b, (g0 + (g1 - g0) * i / n) * (loud if i % 4 == 2 else 1))

    def stab(r, x, beats=0.5, bright=2200, gain=0.17):
        for n in (r + 12, r + 19, r + 24, r + third(r)):
            put(music, wide(voice(note(n), beats * b, bright, 0.006, min(0.15, beats * b / 2)), 0.017), x * b, gain)

    # opening: heartbeat and a riser that end on the shot
    put(music, drone()[:int(at["say"] * b * R)], 0, 1.0)
    put(music, riser(at["say"] * b), 0, 1.0)
    for x in (0, 0.25, 1, 1.25, 1.5, 1.75):
        kick_at(x, 0.7)
    # sentences: the big chord of the first film, then the running bass
    for n in (d - 12, d, d + 12, d + 19, d + 24, d + 27):
        put(music, wide(voice(note(n), 5 * b, 2600, 0.01, 1.0)), at["say"] * b, 0.24)
    words = [at["say"] + w for w in job["words"]]
    pulse(at["say"] + 1, at["ask"], 350, 1000, {0: d, words[1]: bb, words[2]: d}, 0.5)
    hats(at["say"] + 1, at["ask"], 0.08, 0.18)
    for x in words[1:]:
        kick_at(x, 1.0), stab(d if x == words[-1] else bb, x, 1.2, 2400, 0.18)
    for x in np.arange(words[-1] + 1, at["ask"]):
        kick_at(x, 0.8)
    # question: the ground drops away, a step on every beat
    pulse(at["ask"], at["word"], 420, 1100, {0: bb, at["ask"] + 3: f, at["ask"] + 5: a}, 0.5)
    hats(at["ask"], at["word"], 0.1, 0.2)
    for i in range(at["word"] - at["ask"]):
        kick_at(at["ask"] + i, 0.75 + 0.05 * i)
    stab(bb, at["ask"], 2.5, 1500, 0.15)
    stab(a, at["word"], 1.6, 3000, 0.2), kick_at(at["word"], 1.1), kick_at(at["word"] + 1, 1.0)
    for i in range(6):
        put(drums, c, (at["prompt"] - 0.75 + i / 8) * b, 0.25 + 0.06 * i)
    # prompt: full beat, a chord for every model
    chain = {at["prompt"] + i: r for i, r in enumerate((d, f, g, a))}
    pulse(at["prompt"], at["code"], 900, 1300, chain)
    hats(at["prompt"], at["code"], 0.16, 0.18)
    for x, r in chain.items():
        kick_at(x, 1.0), stab(r, x), put(drums, c, (x + 0.5) * b, 0.4)
    # code: build up, then a hole just before the drop
    hole = at["drop"] - 0.5
    pulse(at["code"], hole, 700, 2600, {0: d, at["code"] + 2: bb, at["code"] + 4: a})
    hats(at["code"], hole, 0.12, 0.24)
    put(music, riser((hole - at["code"]) * b), at["code"] * b, 1.0)
    for x in np.arange(at["code"], at["drop"] - 2):
        kick_at(x, 0.95)
    x = at["code"] + 2.0
    while x < hole - 0.01:
        left = at["drop"] - x
        put(drums, c, x * b, 0.2 + 0.45 * (1 - left / 6))
        x += 0.5 if left > 2.6 else 0.25 if left > 1.3 else 0.125
    for track in (music, drums):  # silence, with a soft edge so it does not click
        i, j, e = int(hole * b * R), int(at["drop"] * b * R), int(0.012 * R)
        track[i:i + e] *= np.linspace(1, 0, e)[:, None]
        track[i + e:j] = 0
    # drop: kick on every beat, clap on every second, a new chord for every task
    chain = {at["drop"] + 2 * i: r for i, r in enumerate((d, bb, f, g, a))}
    pulse(at["drop"], at["check"], 1300, 1700, chain, 0.62)
    hats(at["drop"], at["check"], 0.19, 0.19)
    for i in range(at["check"] - at["drop"]):
        x = at["drop"] + i
        kick_at(x, 1.15)
        put(drums, hat(0.06), (x + 0.5) * b, 0.3)
        if i % 2:
            put(drums, c, x * b, 0.75)
    for x, r in chain.items():
        for n in (r + 12, r + 19, r + 24, r + third(r)):
            put(music, wide(voice(note(n), 1.9 * b, 2000, 0.02, 0.15), 0.017), x * b, 0.16)
        stab(r + 12, x + 0.75, 0.25, 3200, 0.12), stab(r + 12, x + 1.5, 0.25, 3200, 0.12)
    # measuring: half time, dark
    long = at["feel"] - at["check"]
    put(music, drone(1.2)[:int(long * b * R)], at["check"] * b, 1.0)
    put(music, wide(voice(note(d - 12), long * b, 260, 0.05, 0.2)), at["check"] * b, 0.8)
    for x, v in ((0, 1.1), (2.5, 0.8), (4, 1.0), (5.5, 0.8)):
        kick_at(at["check"] + x, v)
    put(drums, c, (at["check"] + 2) * b, 0.7), put(drums, c, (at["check"] + 4 + 1) * b, 0.5)
    hats(at["check"], at["feel"], 0.09, 0.14)
    put(music, riser(2 * b), (at["feel"] - 2) * b, 0.7)
    # feel: the number breaks, then the steps of the first question again, brighter
    q, vote = at["feel"] + job["ask"], at["duel"] + job["click"]
    kick_at(at["feel"], 1.0), kick_at(at["feel"] + job["crack"], 1.1)
    pulse(q, at["felt"], 420, 1200, {0: bb, q + 2: f, q + 4: a}, 0.5)
    hats(q, at["felt"], 0.1, 0.2)
    stab(bb, q, 2.5, 1600, 0.15), stab(f, q + 2, 1.5, 2000, 0.14)
    for i in range(int(at["felt"] - q)):
        kick_at(q + i, 0.8 + 0.05 * i)
    stab(a, at["felt"], 1.6, 3000, 0.2), kick_at(at["felt"], 1.1), kick_at(at["felt"] + 1, 1.0)
    for i in range(6):
        put(drums, c, (at["duel"] - 0.75 + i / 8) * b, 0.25 + 0.06 * i)
    # duel: builds while the first voter looks, holds its breath, and the click is the second drop
    hush = vote - 0.5
    pulse(at["duel"], hush, 800, 2600, {0: d, at["duel"] + 2: g}, 0.55)
    hats(at["duel"], hush, 0.14, 0.24)
    stab(d, at["duel"], 1.2, 2400, 0.16), stab(g, at["duel"] + 2, 1.0, 2600, 0.16)
    put(music, riser((hush - at["duel"]) * b), at["duel"] * b, 0.8)
    for i in range(int(job["click"]) - 1):
        kick_at(at["duel"] + i, 1.0), put(drums, c, (at["duel"] + i + 0.5) * b, 0.35)
    for i in range(6):
        put(drums, c, (hush - 0.75 + i / 8) * b, 0.25 + 0.06 * i)
    for track in (music, drums):
        i, j, e = int(hush * b * R), int(vote * b * R), int(0.012 * R)
        track[i:i + e] *= np.linspace(1, 0, e)[:, None]
        track[i + e:j] = 0
    chain = {vote: bb, vote + 1: f, vote + 2: g, vote + 3: a, at["share"]: d, at["share"] + 2: f}
    pulse(vote, at["bento"], 1400, 2000, chain, 0.62)
    hats(vote, at["bento"], 0.19, 0.22)
    for x in np.arange(vote, at["bento"]):
        kick_at(x, 1.15), put(drums, hat(0.06), (x + 0.5) * b, 0.3)
        if (x - vote) % 2:
            put(drums, c, x * b, 0.75)
    ends = list(chain) + [at["bento"]]
    for x, y in zip(ends, ends[1:]):
        stab(chain[x], x, (y - x) * 0.95, 2400, 0.17), stab(chain[x] + 12, x + 0.75, 0.25, 3200, 0.12)
    put(music, wide(voice(note(d - 12), 2 * b, 500, 0.01, 0.3)), at["share"] * b, 0.6)
    put(music, riser(2 * b), (at["bento"] - 2) * b, 0.6)
    # mosaic: everything back at once, then the logo
    chain = {0: bb, at["bento"] + 1: g, at["bento"] + 2: a}
    pulse(at["bento"], at["logo"], 1300, 2200, chain, 0.62)
    hats(at["bento"], at["logo"], 0.19, 0.22)
    for x, r in ((at["bento"], bb), (at["bento"] + 1, g), (at["bento"] + 2, a)):
        kick_at(x, 1.15), stab(r, x, 0.9, 2600, 0.18)
        put(drums, c, (x + 0.5) * b, 0.6)
    turn = at["logo"] + job["turn"]
    for n in (bb - 12, bb, bb + 12, bb + 19, bb + 24, bb + 28):
        put(music, wide(voice(note(n), job["turn"] * b, 1800, 0.01, 0.1), 0.015), at["logo"] * b, 0.2)
    kick_at(at["logo"], 1.0)
    put(music, riser(job["turn"] * b), at["logo"] * b, 0.7)
    hats(at["logo"], turn, 0.1, 0.2)
    kick_at(turn, 1.2)
    ring = at["stop"] - turn
    for n in (d - 12, d, d + 12, d + 19, d + 24, d + 27, d + 31):
        put(music, wide(voice(note(n), ring * b, 2400, 0.01, 1.4), 0.015), turn * b, 0.24)
    pulse(turn, turn + 4, 1400, 500, {0: d}, 0.4)
    # the kick pushes the music down for a moment, which makes it breathe
    duck = np.ones(N)
    for s in kicks:
        i, m = int(s * R), int(0.2 * R)
        part = duck[i:i + m]
        part[:] = np.minimum(part, (0.45 + 0.55 * np.linspace(0, 1, m))[:len(part)])
    music *= duck[:, None]
    when = np.array([0, at["drop"] - 0.01, at["drop"], at["check"], at["check"] + 0.05, at["feel"], hush, vote - 0.01, vote, at["bento"], at["stop"]]) * b
    level = np.interp(np.arange(N) / R, when, [0.85, 0.85, 1.25, 1.25, 0.95, 0.95, 1.05, 1.05, 1.25, 1.2, 1.0])[:, None]
    return (music + room(music, 1.8, 4000) * 0.22 + drums + room(drums, 0.6) * 0.10) * level


def inspect():
    """Held breath: styles/inspect.json -> at. Heartbeat and a low pulse that grows with the ticking frames, silence before the mistake, the beat of score() only after it."""
    at = job["at"]
    music, drums = np.zeros((N, 2)), np.zeros((N, 2))
    k, c = kick(), clap()
    d, bb, f, g, a = 38, 34, 41, 43, 45  # D minor
    line = [d, d, d + 12, d, d, d + 10, d, d + 7]
    kicks = []

    def kick_at(t, gain):
        put(drums, k, t, gain)
        kicks.append((t, gain))

    def pulse(t0, t1, low, high, roots, g0, g1):
        for i in range(int(round((t1 - t0) / 0.125))):
            t, far = t0 + i * 0.125, i * 0.125 / (t1 - t0)
            root = [r for s, r in sorted(roots.items()) if s <= t + 1e-6][-1]
            put(music, wide(voice(note(line[i % 8] - d + root), 0.13, low + (high - low) * far, 0.004, 0.05), 0.004), t, g0 + (g1 - g0) * far)

    def chord(t, seconds, notes, bright, gain, attack=0.02, release=0.2):
        for n in notes:
            put(music, wide(voice(note(n), seconds, bright, attack, release), 0.017), t, gain)

    def swell(t0, seconds, gain):
        put(music, riser(seconds), t0, gain)

    # full speed: almost nothing, the reload itself is the sound
    put(music, drone(0.9)[:int(at["again"] * R)], 0, 1.0)
    chord(0, 2.6, (d - 12, d, d + 7), 420, 0.3, 0.3, 1.2)
    for t in (0, 0.5, 1.0):
        kick_at(t, 0.45), kick_at(t + 0.2, 0.25)
    # look again: one low chord, then everything is pulled backwards
    chord(at["again"], 1.4, (d - 12, d, d + 12, d + 15), 900, 0.24, 0.01, 0.6)
    kick_at(at["again"], 0.9)
    swell(at["rewind"], at["grip"] - at["rewind"], 1.0)
    # slow part: a heartbeat every second, a pulse that opens up, a darker chord with every question
    put(music, drone(1.1)[:int((at["hush"] - at["grip"]) * R)], at["grip"], 0.9)
    pulse(at["grip"], at["hush"], 260, 1000, {at["grip"]: d, at["wrist"]: bb, at["slide"]: g, at["slide"] + 1.5: a}, 0.42, 0.62)
    t = at["grip"]
    while t < at["hush"] - 0.1:
        near = (t - at["grip"]) / (at["hush"] - at["grip"])
        kick_at(t, 0.65 + 0.35 * near), kick_at(t + 0.25, 0.3 + 0.2 * near)
        t += 1.0 if t < at["slide"] + 0.4 else 0.5
    for t0, r, third in ((at["grip"], d, 15), (at["wrist"], bb, 16), (at["slide"], g, 15), (at["slide"] + 1.5, a, 16)):
        chord(t0, 2.4 if t0 < at["slide"] else 1.5, (r + 12, r + 19, r + 12 + third), 800, 0.1, 0.25, 0.6)
    for i in range(int((at["hush"] - at["wrist"]) / 0.125)):
        put(drums, hat(0.012), at["wrist"] + i * 0.125, 0.05 + 0.13 * i * 0.125 / (at["hush"] - at["wrist"]))
    swell(at["slide"] + 0.25, at["hush"] - at["slide"] - 0.25, 1.1)
    for track in (music, drums):  # breath held, with a soft edge so it does not click
        i, j, e = int(at["hush"] * R), int(at["found"] * R), int(0.02 * R)
        track[i:i + e] *= np.linspace(1, 0, e)[:, None]
        track[i + e:j] = 0
    kick_at(at["hush"] + 0.25, 0.6), kick_at(at["hush"] + 0.45, 0.35)
    # found: a deep chord with a half tone rubbing in it, left to ring
    hold = at["grid"] - at["found"]
    put(music, drone(1.3)[:int(hold * R)], at["found"], 1.0)
    chord(at["found"], hold, (d - 12, d - 5, d, d + 3, d + 12, d + 13), 700, 0.2, 0.01, 1.5)
    for t in np.arange(at["found"] + 1, at["grid"] - 0.4, 1.0):
        kick_at(t, 0.6), kick_at(t + 0.25, 0.35)
    swell(at["grid"] - 1.5, 1.5, 0.9)
    # all frames, then the vote: the full beat of the first film
    chain = {at["grid"]: d, at["grid"] + 2: bb, at["vote"]: f, at["vote"] + 1.5: a}
    pulse(at["grid"], at["logo"], 1000, 1700, chain, 0.58, 0.58)
    for i in range(int(round((at["logo"] - at["grid"]) / 0.5))):
        t = at["grid"] + i * 0.5
        kick_at(t, 1.0)
        if i % 2:
            put(drums, c, t, 0.6)
    for i in range(int(round((at["logo"] - at["grid"]) / 0.125))):
        put(drums, hat(0.03 if i % 4 == 2 else 0.014), at["grid"] + i * 0.125, 0.3 if i % 4 == 2 else 0.16)
    ends = sorted(chain) + [at["logo"]]
    for t0, t1 in zip(ends, ends[1:]):
        r = chain[t0]
        chord(t0, t1 - t0, (r + 12, r + 19, r + 24, r + (27 if r == d else 28)), 1500, 0.15)
    # last chord rings out
    ring = at["stop"] - at["logo"]
    chord(at["logo"], ring, (d - 12, d, d + 12, d + 19, d + 24, d + 27, d + 31), 2200, 0.2, 0.01, 2.0)
    pulse(at["logo"], at["logo"] + 2, 1200, 400, {at["logo"]: d}, 0.45, 0.2)
    # the kick pushes the music down for a moment, which makes it breathe
    duck = np.ones(N)
    for t, gain in kicks:
        i, m = int(t * R), int(0.26 * R)
        part = duck[i:i + m]
        part[:] = np.minimum(part, (1 - 0.6 * min(1, gain) * np.linspace(1, 0, m))[:len(part)])
    music *= duck[:, None]
    music = music * 1.35 - filt(music, "low", 110) * 0.9  # small speakers cannot play the bottom, so the weight sits higher
    return music + room(music, 2.4, 3800) * 0.3 + drums * 0.72 + room(drums, 0.7) * 0.10


def game():
    """The film of the blind game: a beat that the shots play along with. It jams together with the pistol (at["stuck"]) and starts again with the slide (at["freed"])."""
    at, music, drums = job["at"], np.zeros((N, 2)), np.zeros((N, 2))
    k, cl, d, bb, f, g, a = kick(), clap(), 38, 34, 41, 43, 45  # D minor
    line, kicks = [0, 0, 12, 0, 0, 10, 0, 7], []

    def kick_at(t, gain=1.0):
        put(drums, k, t, gain)
        kicks.append((t, gain))

    def pulse(t0, t1, root, low, high, gain=0.55):
        for i in range(int(round((t1 - t0) / 0.125))):
            put(music, wide(voice(note(root + line[i % 8]), 0.13, low + (high - low) * i * 0.125 / (t1 - t0), 0.004, 0.05), 0.004), t0 + i * 0.125, gain)

    def beat(t0, t1, gain=1.0, claps=True, hats=1.0):
        for i in range(int(round((t1 - t0) / BEAT))):
            kick_at(t0 + i * BEAT, gain)
            put(drums, hat(0.06), t0 + (i + 0.5) * BEAT, 0.28 * hats)
            if claps and i % 2:
                put(drums, cl, t0 + i * BEAT, 0.6 * gain)
        for i in range(int(round((t1 - t0) / 0.125))):
            put(drums, hat(0.014), t0 + i * 0.125, 0.15 * hats)

    def chord(t, seconds, root, bright=1800, gain=0.16, release=0.2):
        for n in (root + 12, root + 19, root + 24, root + (28 if root in (bb, f) else 27)):
            put(music, wide(voice(note(n), seconds, bright, 0.008, min(release, seconds / 2)), 0.017), t, gain)

    def fill(t, steps=6):
        for i in range(steps):
            put(drums, cl, t - (steps - i) * 0.0625 * 2, 0.22 + 0.06 * i)

    def silence(t0, t1):  # with a soft edge so it does not click
        for track in (music, drums):
            i, j, e = int(t0 * R), int(t1 * R), int(0.015 * R)
            track[i:i + e] *= np.linspace(1, 0, e)[:, None]
            track[i + e:j] = 0

    # the words: a chord for each, tiles climbing under them
    put(music, drone(1.2)[:int(at["word"] * R)], 0, 1.0)
    chord(0, 1.0, bb, 2200, 0.18), chord(at["name"], 1.0, d, 3000, 0.2), chord(at["line"], at["word"] - at["line"], a, 2400, 0.17)
    for t in np.arange(0, at["word"], BEAT):
        kick_at(t, 1.0 if t in (0, at["name"], at["line"]) else 0.7)
    pulse(0, at["word"], d, 350, 1100, 0.42), put(music, riser(at["word"]), 0, 0.8), fill(at["word"])
    chord(at["word"], 0.9, d, 3000, 0.2), kick_at(at["word"], 1.1), kick_at(at["word"] + 0.5, 0.9), pulse(at["word"], at["game"], d, 900, 1400), fill(at["game"], 4)
    # the game: the full beat, the shots play over it
    for t0, t1, root in ((at["game"], at["a"], d), (at["second"], at["b"], f)):
        pulse(t0, t1, root, 1400, 1900), beat(t0, t1, 1.1), chord(t0, t1 - t0 - 0.1, root, 2200)
    # a slide for each AI: half time, a chord on every cut, room for the magazine and the slide
    for t0, roots in ((at["a"], (bb, f, a)), (at["b"], (g, bb, a))):
        for (x, long), root in zip(((0, 0.7), (0.75, 0.7), (1.5, 0.95)), roots):
            kick_at(t0 + x, 1.15), chord(t0 + x, long, root, 2600, 0.19), put(music, wide(voice(note(root - 12), long, 420, 0.01, 0.15)), t0 + x, 0.6)
        put(drums, cl, t0 + 1, 0.6), put(drums, cl, t0 + 2, 0.6), fill(t0 + 2.5, 3)
        for i in range(20):
            put(drums, hat(0.03 if i % 4 == 2 else 0.014), t0 + i * 0.125, 0.26 if i % 4 == 2 else 0.13)
    # the jam: everything stops with the pistol
    pulse(at["jam"], at["vote"], d, 1700, 1900), beat(at["jam"], at["vote"], 1.1), chord(at["jam"], 0.74, d, 2600, 0.18)
    silence(at["stuck"], at["freed"])
    put(music, drone(0.9)[int(4 * R):int((4 + at["freed"] - at["stuck"]) * R)], at["stuck"], 1.0)  # only the hands and a low hum
    for i in range(int((at["freed"] - at["stuck"]) / 0.25)):
        put(drums, hat(0.01), at["stuck"] + (i + 1) * 0.25, 0.10)
    kicks[:] = [x for x in kicks if not at["stuck"] <= x[0] < at["freed"]]
    chord(at["freed"], at["vote"] - at["freed"], a, 2800, 0.19), kick_at(at["freed"], 1.1), fill(at["vote"], 3)
    # the vote: builds while the pointer looks, holds its breath, the click is the drop
    hush = at["click"] - 0.5
    pulse(at["vote"], hush, d, 700, 2600, 0.5), beat(at["vote"], hush, 0.9, False, 0.8), chord(at["vote"], 1.4, d, 1500, 0.13), chord(at["vote"] + 1.5, 1.4, g, 2000, 0.14)
    put(music, riser(hush - at["vote"]), at["vote"], 0.9), fill(hush, 8), silence(hush, at["click"])
    pulse(at["click"], at["end"], bb, 1600, 2200, 0.6), beat(at["click"], at["end"], 1.15), chord(at["click"], 0.95, bb, 2600, 0.19), chord(at["who"], 0.95, a, 3000, 0.2)
    # last chord rings out
    for n in (d - 12, d, d + 12, d + 19, d + 24, d + 27, d + 31):
        put(music, wide(voice(note(n), at["stop"] - at["end"], 2300, 0.01, 1.8), 0.015), at["end"], 0.2)
    kick_at(at["end"], 1.15), kick_at(at["end"] + 0.5, 0.9), kick_at(at["end"] + 1, 0.9), pulse(at["end"], at["end"] + 2, d, 1500, 400, 0.42)
    # the kick pushes the music down for a moment, which makes it breathe
    duck = np.ones(N)
    for t, gain in kicks:
        i, m = int(t * R), int(0.24 * R)
        part = duck[i:i + m]
        part[:] = np.minimum(part, (1 - 0.58 * min(1, gain) * np.linspace(1, 0, m))[:len(part)])
    music *= duck[:, None]
    music = music * 1.3 - filt(music, "low", 110) * 0.85  # small speakers cannot play the bottom, so the weight sits higher
    dry = music + drums * 0.8
    return dry + room(music, 2.0, 4000) * 0.24 + room(drums, 0.6) * 0.10


bed = {"score": score, "game": game, "hype": hype, "inspect": inspect, "half": half}.get(job["bed"], drone)()
weapon = foley(bed)
# Weapon sounds stay in front: the music steps back while they play.
level = np.sqrt(filt((weapon ** 2).mean(1), "low", 12, 1).clip(0))
step = 1 - job.get("duck", 0.55) * np.clip(level / 0.12, 0, 1)
mix = bed * job["music"] * step[:, None] + weapon * job["foley"]
mix = filt(mix, "high", 28)
end = int(0.6 * R)
mix[-end:] *= (np.cos(np.linspace(0, np.pi / 2, end)) ** 2)[:, None]
meter = pyloudnorm.Meter(R)
for _ in range(3):  # louder, softly limited, and measured again
    mix = mix * 10 ** ((LOUDNESS - meter.integrated_loudness(mix)) / 20)
    mix = limit(mix) if job["bed"] in ("hype", "inspect", "half", "game") else np.tanh(mix / 0.86) * 0.86
sf.write(sys.argv[2], mix, R, subtype="PCM_24")
print(f"sound: {len(job['cues'])} cues, {meter.integrated_loudness(mix):.1f} LUFS, peak {20 * np.log10(abs(mix).max()):.1f} dB")
