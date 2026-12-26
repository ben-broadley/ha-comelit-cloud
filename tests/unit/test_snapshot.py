import asyncio
import importlib.util
import json
import sys

import aiohttp
import pytest
from aiohttp import web

sp = importlib.util.spec_from_file_location("snap", "custom_components/comelit_cloud/snapshot.py")
snap = importlib.util.module_from_spec(sp)
sys.modules["snap"] = snap
sp.loader.exec_module(snap)


def test_image_url_from_push():
    push = {"data": json.dumps({"extra": {"image-url": "https://h.example/x.jpg"}})}
    assert snap.image_url_from_push(push) == "https://h.example/x.jpg"
    assert (
        snap.image_url_from_push({"data": json.dumps({"extra": {"image-url": "http://x"}})}) is None
    )
    assert snap.image_url_from_push({}) is None


def test_comelit_host_check():
    assert snap._is_comelit_host("https://api.comelitgroup.com/a")
    assert not snap._is_comelit_host("https://evil.example/comelitgroup.com")
    assert not snap._is_comelit_host("https://notcomelitgroup.com/a")


def test_fetch_without_auth_and_never_leaks_token():
    async def run():
        seen = []

        async def h(req):
            seen.append(req.headers.get("Authorization"))
            return web.Response(body=b"\xff\xd8jpeg", content_type="image/jpeg")

        app = web.Application()
        app.router.add_get("/i", h)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        async with aiohttp.ClientSession() as s:
            # http://127.0.0.1 is not a Comelit host: even if it asked for auth we must not send it
            body, ctype, info = await snap.async_fetch_snapshot(
                s, f"http://127.0.0.1:{port}/i", "SECRET"
            )
        await runner.cleanup()
        return body, ctype, seen

    body, ctype, seen = asyncio.run(run())
    assert body.startswith(b"\xff\xd8") and ctype == "image/jpeg"
    assert seen == [None]


def test_image_size_png_and_jpeg():
    import struct

    png = (
        b"\x89PNG\r\n\x1a\n"
        + struct.pack(">I", 13)
        + b"IHDR"
        + struct.pack(">II", 640, 360)
        + b"\x08\x02\x00\x00\x00"
    )
    assert snap.image_size(png) == (640, 360)
    # minimal JPEG: SOI, APP0 (len 4), SOF0 (height 360, width 640)
    jpg = (
        b"\xff\xd8"
        + b"\xff\xe0\x00\x04\x00\x00"
        + b"\xff\xc0\x00\x0b\x08"
        + struct.pack(">HH", 360, 640)
        + b"\x01\x01\x11\x00"
    )
    assert snap.image_size(jpg) == (640, 360)
    assert snap.image_size(b"nope") is None


def test_fetch_reads_whole_body_even_when_it_arrives_in_pieces():
    async def run():
        payload = b"\xff\xd8" + b"x" * 200_000

        async def h(req):
            resp = web.StreamResponse(
                headers={"Content-Type": "image/jpeg", "Content-Length": str(len(payload))}
            )
            await resp.prepare(req)
            for i in range(0, len(payload), 20_000):
                await resp.write(payload[i : i + 20_000])
                await asyncio.sleep(0.02)
            return resp

        app = web.Application()
        app.router.add_get("/i", h)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        async with aiohttp.ClientSession() as s:
            body, _, _ = await snap.async_fetch_snapshot(s, f"http://127.0.0.1:{port}/i", None)
        await runner.cleanup()
        return body, payload

    body, payload = asyncio.run(run())
    assert body == payload


def test_url_shape_hides_ids_and_values():
    shape = snap.url_shape(
        "https://eps.cloud.comelitgroup.com/servicerest/media/snapshot/"
        "0123456789abcdef0123456789abcdef/img.jpg?sig=SECRET&exp=123"
    )
    assert (
        shape
        == "eps.cloud.comelitgroup.com/servicerest/media/snapshot/<id>/img.jpg?exp=<v>&sig=<v>"
    )
    assert "SECRET" not in shape


def test_snapshot_from_push_and_b64():
    push = {
        "data": json.dumps({"callId": 7, "extra": {"image-url": "https://h/x", "image-index": 0}})
    }
    assert snap.snapshot_from_push(push) == {
        "snapshot_url": "https://h/x",
        "call_id": "7",
        "image_index": 0,
    }
    assert snap.snapshot_from_push({"data": "{}"}) is None
    import base64

    jpg = b"\xff\xd8\xff\xe0abc"
    enc = base64.b64encode(jpg).decode()
    assert snap.decode_b64_image(enc) == jpg
    assert snap.decode_b64_image("data:image/jpeg;base64," + enc.rstrip("=")) == jpg
    assert snap.decode_b64_image("not an image") is None


def test_placeholder_is_a_valid_640x480_image():
    body, ctype = snap.placeholder_image()
    assert ctype in ("image/jpeg", "image/png")
    assert snap.image_size(body) == (640, 480)
    assert snap.placeholder_image() is snap.placeholder_image()  # cached


def test_stored_snapshot_roundtrip(tmp_path):
    body, ctype = snap.placeholder_image()
    p = str(tmp_path / "s")
    snap._write(p, ctype, body)
    got = snap._read(p)
    assert got[0] == body and got[1] == ctype
    assert snap._read(str(tmp_path / "missing")) is None


async def serve(body, content_type):
    async def h(req):
        return web.Response(body=body, content_type=content_type)

    app = web.Application()
    app.router.add_get("/i", h)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    return runner, site._server.sockets[0].getsockname()[1]


async def test_only_jpeg_and_png_get_through_with_a_type_from_the_bytes():
    for body, expected in (
        (b'<svg xmlns="http://www.w3.org/2000/svg"><script/></svg>', None),
        (b"\x89PNG\r\n\x1a\nrest", "image/png"),
        (b"\xff\xd8rest", "image/jpeg"),
    ):
        runner, port = await serve(body, "image/svg+xml")
        async with aiohttp.ClientSession() as s:
            fetch = snap.async_fetch_snapshot(s, f"http://127.0.0.1:{port}/i", None)
            if expected:
                assert (await fetch)[1] == expected
            else:
                with pytest.raises(snap.SnapshotError):
                    await fetch
        await runner.cleanup()


class Names(aiohttp.abc.AbstractResolver):
    def __init__(self, *addresses):
        self.addresses = addresses

    async def resolve(self, host, port=0, family=0):
        return [
            {"hostname": host, "host": a, "port": port, "family": family, "proto": 0, "flags": 0}
            for a in self.addresses
        ]

    async def close(self):
        pass


PRIVATE = [
    "127.0.0.1",
    "10.0.0.5",
    "192.168.1.1",
    "172.16.0.1",
    "169.254.169.254",
    "100.64.0.1",
    "100.127.255.254",
    "0.0.0.0",
    "224.0.0.1",
    "::1",
    "fe80::1",
    "fd7a:115c:a1e0::1",
    "::ffff:192.168.1.1",
]


@pytest.mark.parametrize("address", PRIVATE)
async def test_private_addresses_are_refused_by_name_and_as_literals(address):
    async with snap.PublicOnlyConnector(resolver=Names(address)) as connector:
        for host in ("storage.example", address):
            with pytest.raises(OSError):
                await connector._resolve_host(host, 443)


async def test_public_addresses_pass_and_private_ones_are_dropped():
    async with snap.PublicOnlyConnector(resolver=Names("10.0.0.1", "8.8.8.8")) as connector:
        assert [r["host"] for r in await connector._resolve_host("s.example", 443)] == ["8.8.8.8"]
        assert (await connector._resolve_host("1.1.1.1", 443))[0]["host"] == "1.1.1.1"


async def test_the_connector_guards_real_requests(monkeypatch):
    runner, port = await serve(b"\xff\xd8ok", "image/jpeg")
    url = f"http://127.0.0.1:{port}/i"
    async with aiohttp.ClientSession(connector=snap.PublicOnlyConnector()) as s:
        with pytest.raises(snap.SnapshotError):
            await snap.async_fetch_snapshot(s, url, None)
        monkeypatch.setattr(snap, "_is_public", lambda address: True)
        assert (await snap.async_fetch_snapshot(s, url, None))[0] == b"\xff\xd8ok"
    await runner.cleanup()
