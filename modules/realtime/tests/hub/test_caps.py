import pytest
from sm_realtime.core.settings import RealtimeSettings
from sm_realtime.hub.caps import StreamCaps


@pytest.mark.parametrize(
    ("limited_index", "limit", "capacity"),
    [
        (0, "user", 5),
        (1, "tenant", 500),
        (2, "ip", 20),
    ],
)
def test_caps_use_independent_keys_and_reject_atomically(limited_index, limit, capacity):
    caps = StreamCaps()
    settings = RealtimeSettings()
    assert getattr(settings, f"max_streams_per_{limit}") == capacity
    originals = [
        tuple("shared" if index == limited_index else str(i) for index in range(3))
        for i in range(capacity)
    ]
    for original in originals:
        assert caps.try_acquire(*original, settings) is None

    rejected = tuple("shared" if index == limited_index else "probe" for index in range(3))
    assert caps.try_acquire(*rejected, settings) == limit

    # At a limit of one, even one leaked count would block this acquisition.
    probe_settings = RealtimeSettings(
        max_streams_per_user=1, max_streams_per_tenant=1, max_streams_per_ip=1
    )
    probe = tuple("fresh" if index == limited_index else "probe" for index in range(3))
    assert caps.try_acquire(*probe, probe_settings) is None
    caps.release(*probe)

    caps.release(*originals[0])
    assert caps.try_acquire(*rejected, settings) is None
    caps.release(*rejected)
    assert caps.try_acquire(*originals[0], settings) is None
