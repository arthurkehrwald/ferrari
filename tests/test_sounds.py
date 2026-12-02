import random

from ferrari import config
from ferrari.drive import Stalled
from ferrari.sim import CarState
from ferrari.sounds import SKID_RAMP_S, Sounds

DT = 0.01


class FakeChannel:
    """Wie pygame.mixer.Channel: play() ersetzt, queue() stellt an (spielt sofort, wenn frei)."""

    def __init__(self):
        self.volume = 1.0
        self.current = None
        self.queued = None
        self.started = []           # (Sample, Lautstärke beim Start)

    def set_volume(self, v):
        self.volume = v

    def get_busy(self):
        return self.current is not None

    def get_queue(self):
        return self.queued

    def play(self, sound):
        self.current, self.queued = sound, None
        self.started.append((sound, self.volume))

    def queue(self, sound):
        if self.current is None:
            self.play(sound)
        else:
            self.queued = sound

    def finish(self):
        """Aktuelles Sample ist zu Ende, das angestellte beginnt."""
        self.current, self.queued = None, self.queued
        if self.queued:
            self.play(self.queued)

    def stop(self):
        self.current = self.queued = None


class FakeSound:
    def __init__(self, path):
        self.path = path
        self.plays = []
        self.volume = 1.0

    def play(self):
        self.plays.append(True)

    def set_volume(self, v):
        self.volume = v


class FakeMixer:
    Sound = FakeSound

    def __init__(self):
        self.reserved = 0
        self.channel = FakeChannel()

    def set_reserved(self, n):
        self.reserved = n

    def Channel(self, i):
        assert i < self.reserved
        return self.channel


def make():
    return Sounds(config.load().sounds, FakeMixer(), random.Random(1))


def test_skid_samples_from_folder():
    s = make()
    assert len(s.skids) > 5
    assert all(x.path.endswith(".wav") for x in s.skids)


def test_horn_only_on_milestone():
    s = make()
    s.handle(Stalled(9))
    assert s.horn.plays == []
    s.handle(Stalled(10))
    assert s.horn.plays == [True]


def test_skid_follows_skid_with_ramp():
    s = make()
    ch = s.skid_channel
    s.update(DT, CarState(skid=0.0))
    assert not ch.get_busy()                            # nichts zu hören, nichts läuft
    s.update(DT, CarState(skid=1.0))
    assert ch.get_busy() and ch.get_queue() is not None
    sound, vol = ch.started[0]
    assert 0 < vol < s.cfg.skid_volume                  # Lautstärke vor dem Start, Rampe
    for _ in range(round(SKID_RAMP_S / DT)):
        s.update(DT, CarState(skid=1.0))
    assert ch.volume == s.cfg.skid_volume
    for _ in range(round(SKID_RAMP_S / DT) + 1):
        s.update(DT, None)                              # Standby
    assert not ch.get_busy() and ch.get_queue() is None


def test_skid_random_samples_back_to_back():
    s = make()
    ch = s.skid_channel
    for _ in range(40):
        s.update(DT, CarState(skid=1.0))
        ch.finish()
    played = [snd for snd, _ in ch.started]
    assert len(played) > 30                             # ohne Lücke weiter
    assert all(a is not b for a, b in zip(played, played[1:]))
    assert len(set(map(id, played))) > 5                # zufällig verteilt


def test_without_mixer_nothing_happens():
    s = Sounds(config.load().sounds, None)
    s.handle(Stalled(10))
    s.update(DT, CarState(skid=1.0))
    s.close()


def test_missing_file_disables_sample(tmp_path):
    import dataclasses

    class Mixer:
        @staticmethod
        def Sound(path):
            raise FileNotFoundError(path)

    cfg = dataclasses.replace(config.load().sounds, skid=tmp_path / "fehlt.wav")
    s = Sounds(cfg, Mixer())
    assert s.skids == [] and s.skid_channel is None
    s.update(DT, CarState(skid=1.0))
