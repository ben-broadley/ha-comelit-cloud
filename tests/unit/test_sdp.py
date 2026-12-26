"""The offer sent to Comelit is complete, ordered and free of private names."""

import pytest

from custom_components.comelit_cloud.sdp import MAX_CANDIDATES, OfferBuilder, media_directions

OFFER = "\r\n".join(
    [
        "v=0",
        "a=group:BUNDLE 0 1 2",
        "m=audio 9 UDP/TLS/RTP/SAVPF 111 8",
        "a=mid:0",
        "a=sendrecv",
        "m=video 9 UDP/TLS/RTP/SAVPF 96",
        "a=mid:1",
        "a=recvonly",
        "m=application 9 UDP/DTLS/SCTP webrtc-datachannel",
        "a=mid:2",
        "",
    ]
)
MDNS = "candidate:1 1 udp 2113937151 0a1b.local 50000 typ host generation 0"
HOST = "candidate:2 1 udp 2113937151 192.0.2.10 50001 typ host generation 0"
PUBLIC = "candidate:3 1 udp 1677729535 203.0.113.5 50002 typ srflx raddr 0.0.0.0 rport 0"


def test_candidates_go_into_the_first_section_without_mdns_names():
    builder = OfferBuilder(OFFER + f"a={HOST}\r\n")  # the frontend appends early ones
    builder.add(MDNS, 0.1)
    builder.add(PUBLIC, 0.2)
    builder.add(PUBLIC, 0.3)  # duplicates count once
    lines = builder.build().split("\r\n")
    video = lines.index("m=video 9 UDP/TLS/RTP/SAVPF 96")
    assert lines[video - 2 : video] == [f"a={HOST}", f"a={PUBLIC}"]
    assert sum("candidate" in line for line in lines) == 2
    assert ".local" not in builder.build()
    assert [x[:7] for x in lines if x.startswith("m=")] == ["m=audio", "m=video", "m=appli"]
    assert lines[-1] == "" and lines[-2] == "a=mid:2"


def test_waits_for_a_public_address_then_for_quiet():
    builder = OfferBuilder(OFFER)
    builder.add(HOST, 0.1)
    assert not builder.ready(3)
    assert builder.ready(6)  # no public address will come
    builder.add(PUBLIC, 3.0)
    assert not builder.ready(3.3)
    assert builder.ready(3.6)
    builder.add(PUBLIC.replace("50002", "50003"), 3.9)
    assert builder.ready(4.0)  # never waits for ever


def test_rubbish_candidates_are_ignored():
    builder = OfferBuilder(OFFER)
    for value in ("", "candidate:", "end-of-candidates", "candidate:1 1 udp 1 1.2.3.4 5 x host"):
        builder.add(value, 0)
    assert builder.candidates == []


def test_media_directions():
    assert media_directions(OFFER) == {
        "audio": "sendrecv",
        "video": "recvonly",
        "application": "sendrecv",
    }


def test_offer_size_and_candidate_count_are_limited():
    with pytest.raises(ValueError, match="too large"):
        OfferBuilder(OFFER + "a=x\r\n" * 20_000)
    builder = OfferBuilder(OFFER)
    for port in range(500):
        builder.add(HOST.replace("50001", str(port)), 0)
    assert len(builder.candidates) == MAX_CANDIDATES
