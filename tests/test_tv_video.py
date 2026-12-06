import os
import shutil
import subprocess
import time

import pytest

os.environ["SDL_VIDEODRIVER"] = "dummy"
av = pytest.importorskip("av")
np = pytest.importorskip("numpy")

from ferrari.tv.video import VideoPlayer, fit_size  # noqa: E402
from tools import tv_video  # noqa: E402

FPS = 25
N = 20


@pytest.fixture(scope="module")
def clip(tmp_path_factory):
    """20 Bilder, 64x48, Bild i hat den Grauwert 10*i (verlustfrei)."""
    path = tmp_path_factory.mktemp("video") / "clip.mkv"
    with av.open(str(path), "w") as c:
        s = c.add_stream("ffv1", rate=FPS)
        s.width, s.height, s.pix_fmt = 64, 48, "gray"
        for i in range(N):
            f = av.VideoFrame.from_ndarray(np.full((48, 64), i * 10, np.uint8), format="gray")
            for p in s.encode(f):
                c.mux(p)
        for p in s.encode():
            c.mux(p)
    return path


def wait(cond, timeout=5.0):
    end = time.monotonic() + timeout
    while not cond():
        assert time.monotonic() < end, "Zeitüberschreitung"
        time.sleep(0.005)


def value(p):
    return int(p._cur[1][0, 0]) if p._cur is not None else None


def play(p, seconds, dt=0.02):
    """Spielt in Echtzeitschritten, wartet bei Bedarf auf den Decoder."""
    for _ in range(round(seconds / dt)):
        p.update(dt)
        time.sleep(0.003)


def test_fit_size():
    assert fit_size(672, 536, 1.0, (672, 536), (120, 100)) == (672, 536)
    w, h = fit_size(1920, 1080, 1.0, (672, 536), (120, 100))       # breiter: Balken oben/unten
    assert w == 672 and h < 536
    assert (w / 120) / (h / (120 * 9 / 16)) == pytest.approx(672 / 120 / (536 / 100), rel=0.02)
    w, h = fit_size(480, 640, 1.0, (672, 536), (120, 100))         # hochkant
    assert h == 536 and w < 672


def test_plays_in_order_and_finishes(clip):
    p = VideoPlayer(clip, (64, 48), (64, 48))
    wait(lambda: not p._q.empty())
    p.update(0.5)
    assert value(p) is None                 # vor start() läuft nichts
    p.start()
    p.update(0.0)
    assert value(p) == 0
    seen = []
    for _ in range(200):
        p.update(0.02)
        time.sleep(0.002)
        if value(p) is not None and (not seen or seen[-1] != value(p)):
            seen.append(value(p))
        if p.finished:
            break
    assert p.finished and not p.failed
    assert seen == [i * 10 for i in range(N)]
    assert p.position == pytest.approx(N / FPS, abs=0.05)
    surf = p.frame()
    assert surf.get_size() == (64, 48) and surf.get_at((0, 0))[:3] == (190, 190, 190)
    p.close()


def test_resume_at_position(clip):
    p = VideoPlayer(clip, (64, 48), (64, 48), start_s=0.4)      # Bild 10
    p.start()
    wait(lambda: not p._q.empty())
    p.update(0.0)
    assert value(p) == 100
    p.close()


def test_underrun_holds_clock(clip):
    p = VideoPlayer(clip, (64, 48), (64, 48))
    p.start()
    p.update(5.0)                            # Decoder noch nicht so weit
    assert p.position <= 0.1 + 1e-9 or value(p) is not None
    p.close()


def test_scales_other_sizes(clip):
    p = VideoPlayer(clip, (128, 128), (128, 128))
    p.start()
    wait(lambda: p.size is not None and not p._q.empty())
    p.update(0.0)
    assert p.frame().get_size() == (128, 96)
    p.close()


def test_broken_file(tmp_path):
    bad = tmp_path / "bad.mp4"
    bad.write_bytes(b"kein video")
    p = VideoPlayer(bad, (64, 48), (64, 48))
    wait(lambda: p.failed)
    assert not p.finished
    p.close()


def test_close_stops_thread(clip):
    p = VideoPlayer(clip, (64, 48), (64, 48))
    time.sleep(0.05)
    p.close()
    assert not p._thread.is_alive()


# --- tools/tv_video.py ----------------------------------------------------------------------

def test_filters_crop_wide_source():
    vf = tv_video.filters(1920, 1080, 1.0, 672, 536, 1.2, "crop", 25)
    assert vf.startswith("crop=1296:1080,scale=672:536")
    assert "format=gray,format=yuv420p" in vf and "fps=25" in vf
    assert "setsar=67/70" in vf                  # 1,2 * 536 / 672


def test_filters_crop_tall_and_pad():
    assert tv_video.filters(480, 640, 1.0, 672, 536, 1.2).startswith("crop=480:400,")
    vf = tv_video.filters(1920, 1080, 1.0, 672, 536, 1.2, "pad")
    assert vf.startswith("scale=672:") and "pad=672:536" in vf
    # anamorphe Quelle (DVD 16:9: 720x576, SAR 64:45)
    vf = tv_video.filters(720, 576, 64 / 45, 672, 536, 1.2)
    assert vf.startswith("crop=") and int(vf[5:].split(":")[0]) < 720


def test_cut():
    assert tv_video.cut(60, 5, 10) == 45
    assert tv_video.cut(None, 5, 0) is None
    with pytest.raises(ValueError):
        tv_video.cut(10, 6, 5)
    with pytest.raises(ValueError):
        tv_video.cut(None, 0, 3)


def test_yaml_entry_is_valid_yaml():
    import yaml
    e = tv_video.yaml_entry("a.mp4", 'Titel: mit "Zeichen"', "Ö", ["x", "y"], "a", None)
    d = yaml.safe_load("videos:\n" + e)["videos"][0]
    assert d == {"id": "a", "file": "a.mp4", "title": 'Titel: mit "Zeichen"', "author": "Ö",
                 "tags": ["x", "y"]}


@pytest.mark.skipif(not shutil.which("ffmpeg") or subprocess.run(
    ["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True).stdout.find(
    "libx265") < 0, reason="ffmpeg mit libx265 fehlt")
def test_convert_end_to_end(tmp_path):
    src = tmp_path / "Quelle Ä.mp4"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i",
                    "testsrc2=size=320x180:rate=30", "-f", "lavfi", "-i", "sine", "-t", "4",
                    "-shortest", str(src)], check=True)
    out = tmp_path / "out"
    assert tv_video.main([str(src), "-o", str(out), "--cut-start", "1", "--cut-end", "1",
                          "--size", "96x80", "--aspect", "1.2", "--preset", "ultrafast"]) == 0
    dst = out / "quelle-ae.mp4"
    with av.open(str(dst)) as c:
        v = c.streams.video[0]
        assert (v.codec_context.width, v.codec_context.height) == (96, 80)
        assert v.codec_context.name == "hevc" and not c.streams.audio
        assert v.codec_context.profile == "Main"
        assert float(c.duration / av.time_base) == pytest.approx(2.0, abs=0.1)


@pytest.mark.skipif(not shutil.which("ffmpeg") or subprocess.run(
    ["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True).stdout.find(
    "libx265") < 0, reason="ffmpeg mit libx265 fehlt")
def test_repeat_end_to_end(tmp_path):
    src = tmp_path / "it's.mp4"                       # Apostroph in der concat-Liste
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i",
                    "testsrc2=size=320x180:rate=25", "-t", "2", str(src)], check=True)
    out = tmp_path / "out"
    assert tv_video.main([str(src), "-o", str(out), "--cut-start", "0.5", "--repeat", "3",
                          "--size", "96x80", "--aspect", "1.2", "--preset", "ultrafast"]) == 0
    assert [p.name for p in out.iterdir()] == ["it-s.mp4"]        # Zwischendatei weg
    with av.open(str(out / "it-s.mp4")) as c:
        assert float(c.duration / av.time_base) == pytest.approx(4.5, abs=0.15)
        assert sum(1 for _ in c.decode(video=0)) == pytest.approx(3 * 1.5 * 25, abs=3)


def test_repeat_rejects_zero(tmp_path):
    assert tv_video.main(["x.mp4", "--repeat", "0", "-n", "--size", "96x80",
                          "--aspect", "1.2"]) == 2
