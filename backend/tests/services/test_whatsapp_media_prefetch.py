# ruff: noqa: F811 -- the B3b fixtures are imported from the router tests and requested by name
"""WAHA bandeja B3c: the media of new messages is brought into the disk cache by the worker before WhatsApp drops it
(images, documents and audio; never the test session or groups), rate-limited and bounded; a one-time backfill script
reuses it. Files WhatsApp no longer has, or too large, are marked and not asked again."""

from __future__ import annotations

import contextlib
from datetime import timedelta
from pathlib import Path

from app.models.whatsapp import WhatsappChat, WhatsappMessage, WhatsappPhone
from tests.routers.test_whatsapp_bandeja import AHORA, MEDIA, _png, bandeja, solo_ver, waha  # noqa: F401 (fixtures)


def _factory(db):
    return lambda: contextlib.nullcontext(db)


def _msg(db, chat, key, hace, kind, **extra):
    m = WhatsappMessage(
        waha_id=key,
        phone_id=chat.phone_id,
        chat_id=chat.id,
        ts=AHORA - hace,
        from_me=False,
        has_media=True,
        kind=kind,
        **extra,
    )
    db.add(m)
    db.flush()
    return m


def _cache():
    from app.core.config import settings

    return sorted(p.name for p in Path(settings.WHATSAPP_MEDIA_DIR).iterdir() if not p.name.startswith("."))


def test_prefetch_brings_recent_images_documents_and_audio_of_usable_lines_newest_first(db, bandeja, waha):
    from app.services.whatsapp_media import prefetch

    h = timedelta(hours=1)
    prueba = WhatsappPhone(session="test", label="Prueba", active=True)
    db.add(prueba)
    db.flush()
    chat_prueba = WhatsappChat(
        phone_id=prueba.id, chat_key="549119", jid="549119@c.us", peer_phone="549119", is_group=False
    )
    db.add(chat_prueba)
    db.flush()
    suelto = bandeja["suelto"]
    _msg(db, suelto, "foto", h, "image", media_mimetype="image/png")
    _msg(db, suelto, "pdf", 2 * h, "document", media_mimetype="application/pdf")
    _msg(db, suelto, "nota", 3 * h, "ptt", media_mimetype="audio/ogg")
    _msg(db, suelto, "video", h, "video", media_mimetype="video/mp4")  # not prefetched: only when asked
    _msg(db, suelto, "vieja", 30 * h, "image", media_mimetype="image/png")  # before `desde`
    _msg(db, suelto, "borrada", h, "image", media_mimetype="image/png", revoked_at=AHORA)
    _msg(db, chat_prueba, "de_prueba", h, "image", media_mimetype="image/png")  # never the test session
    for clave, tipo in (("foto", "image/png"), ("pdf", "application/pdf"), ("nota", "audio/ogg")):
        waha["archivos"][clave] = (tipo, b"x" * 10)
    pausas = []

    r = prefetch(_factory(db), AHORA - 24 * h, limite=10, pausa=1.5, dormir=pausas.append)

    archivos = [p for p in waha["pedidos"] if p.startswith("/api/files/")]
    assert archivos == ["/api/files/foto", "/api/files/pdf", "/api/files/nota"]
    # m4 (the fixture's image, 3.5 h ago) has no file on WAHA: gone.
    assert r["traidos"] == 3 and r["vencidos"] == 1 and r["errores"] == 0
    assert pausas == [1.5, 1.5, 1.5]  # rate limit: a pause between WAHA requests, none before the first
    assert len(_cache()) == 3 * 2 + 1  # data + meta per file, one gone marker

    waha["pedidos"].clear()
    r = prefetch(_factory(db), AHORA - 24 * h, limite=10, pausa=0, dormir=pausas.append)
    assert waha["pedidos"] == []  # cached or marked gone: nothing asked again
    assert r["ya_estaban"] == 3 and r["vencidos"] == 1


def test_prefetch_stops_at_its_limit_and_when_asked_to(db, bandeja, waha):
    from app.services.whatsapp_media import prefetch

    for i in range(5):
        _msg(db, bandeja["suelto"], f"f{i}", timedelta(minutes=i + 1), "image", media_mimetype="image/png")
        waha["archivos"][f"f{i}"] = ("image/png", b"x")
    r = prefetch(_factory(db), AHORA - timedelta(hours=1), limite=2, pausa=0, dormir=lambda s: None)
    assert r["traidos"] == 2 and r["pedidos"] == 2
    r = prefetch(
        _factory(db), AHORA - timedelta(hours=1), limite=10, pausa=0, dormir=lambda s: None, should_stop=lambda: True
    )
    assert r["pedidos"] == 0


def test_a_file_over_the_limit_is_marked_and_never_asked_again(
    client, auth_headers, db, bandeja, solo_ver, waha, monkeypatch
):
    from app.core.config import settings
    from app.services.whatsapp_media import prefetch

    monkeypatch.setattr(settings, "WHATSAPP_MEDIA_MAX_MB", 1)
    grande = _msg(db, bandeja["suelto"], "grande", timedelta(minutes=5), "document", media_mimetype="application/pdf")
    sabido = _msg(
        db,
        bandeja["suelto"],
        "sabido",
        timedelta(minutes=6),
        "document",
        media_mimetype="application/pdf",
        media_size=5 * 1024 * 1024,
    )
    waha["archivos"]["grande"] = ("application/pdf", b"x" * (2 * 1024 * 1024))
    r = prefetch(_factory(db), AHORA - timedelta(hours=1), limite=10, pausa=0, dormir=lambda s: None)
    assert r["grandes"] == 2
    assert "/api/files/grande" in waha["pedidos"]
    assert not any("sabido" in p for p in waha["pedidos"])  # its known size is over the limit: never asked
    waha["pedidos"].clear()
    assert client.get(MEDIA.format(grande.id), headers=auth_headers).status_code == 413
    assert client.get(MEDIA.format(sabido.id), headers=auth_headers).status_code == 413
    assert waha["pedidos"] == []


def test_the_worker_handler_skips_without_waha_and_prefetches_the_last_day(db, bandeja, waha, monkeypatch):
    from app.core.config import settings
    from app.workers.context import WorkerContext
    from app.workers.handlers.whatsapp_media_prefetch import WhatsappMediaPrefetchHandler
    from app.workers.registry import REGISTRY

    handler = WhatsappMediaPrefetchHandler(session_factory=_factory(db), now=lambda: AHORA, dormir=lambda s: None)
    assert handler.name == "whatsapp.media_prefetch" and handler.own_thread
    assert any(h.name == "whatsapp.media_prefetch" for h in REGISTRY)
    ctx = WorkerContext(deadline=AHORA + timedelta(minutes=2), stop_requested=lambda: False)
    _msg(db, bandeja["suelto"], "nueva", timedelta(hours=2), "image", media_mimetype="image/png")
    waha["archivos"]["nueva"] = ("image/png", _png(10, 10))

    monkeypatch.setattr(settings, "WAHA_URL", "")
    assert handler.run(ctx).detail == {"skipped": "waha_not_configured"}
    monkeypatch.setattr(settings, "WAHA_URL", "http://waha.test")
    r = handler.run(ctx)
    assert r.success and r.detail["traidos"] == 1


def test_the_backfill_script_runs_in_chunks_until_nothing_is_left(db, bandeja, waha, capsys):
    from app.scripts import whatsapp_media_backfill

    for i in range(5):
        _msg(db, bandeja["suelto"], f"b{i}", timedelta(days=i + 1), "image", media_mimetype="image/png")
        waha["archivos"][f"b{i}"] = ("image/png", b"x")
    total = whatsapp_media_backfill.backfill(_factory(db), dias=7, lote=2, pausa=0, dormir=lambda s: None, ahora=AHORA)
    assert total["traidos"] == 5 and total["vencidos"] == 1  # m4 of the fixture has no file
    salida = capsys.readouterr().out
    assert salida.count("lote ") == 3  # 6 files in chunks of 2, printed per chunk
