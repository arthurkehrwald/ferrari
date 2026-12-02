import array

from ferrari.engine import AudioPump


def test_fade_in_after_resume_ramps_up_once():
    pump = AudioPump(sim=None, sink=None, latency=0.03)
    pump.set_active(True)
    buf = bytearray(array.array("h", [10000] * pump.BLOCK).tobytes())
    pump._fade_in(buf)
    s = memoryview(buf).cast("h")
    assert s[0] == 0 and 0 < s[100] < s[200] < 10000      # steigt an
    for _ in range(3):
        buf = bytearray(array.array("h", [10000] * pump.BLOCK).tobytes())
        if pump._fade:
            pump._fade_in(buf)
    assert pump._fade == 0 and memoryview(buf).cast("h")[-1] == 10000
    pump.set_active(True)                                  # schon aktiv: kein neues Einblenden
    assert pump._fade == 0
