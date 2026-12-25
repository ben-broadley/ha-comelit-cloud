"""Which call a viewer joins."""

from custom_components.comelit_cloud.call import CallTracker
from custom_components.comelit_cloud.const import CALL_MAX


def ring(call_id="7", endpoint="panel"):
    return {"event_type": "ring", "call_id": call_id, "endpoint_id": endpoint}


def test_call_ends_when_missed_or_answered_elsewhere():
    for kind in ("missed_call", "answered"):
        tracker = CallTracker()
        tracker.handle(ring())
        tracker.handle({"event_type": kind, "call_id": "other"})
        assert tracker.current.endpoint_id == "panel"
        tracker.handle({"event_type": kind, "call_id": "7"})
        assert tracker.current is None


def test_a_call_answered_here_stays_until_it_ends():
    tracker = CallTracker()
    tracker.handle(ring())
    tracker.current.ours = True
    tracker.handle({"event_type": "answered", "call_id": "7"})
    assert tracker.current
    tracker.handle({"event_type": "missed_call", "call_id": "7"})
    assert tracker.current is None


def test_a_call_expires_and_a_new_ring_replaces_it():
    now = [0.0]
    tracker = CallTracker(lambda: now[0])
    tracker.handle(ring())
    tracker.handle(ring("8", "gate"))
    assert (tracker.current.call_id, tracker.current.endpoint_id) == ("8", "gate")
    now[0] = CALL_MAX + 1
    assert tracker.current is None
