"""Mail signatures (handoffs/mail-firmas-tarea.md): the signature's text is sanitized on an allowlist, the logo is a
remote https image, and the mail carries it inside an email-safe table (inline styles, no external CSS)."""

from __future__ import annotations

import pytest

from app.services.mail import firmas


class TestLimpiar:
    def test_keeps_bold_links_and_colors(self) -> None:
        html = (
            '<p><strong>Ana</strong> <a href="https://example.com">web</a> <span style="color: #1a73e8">azul</span></p>'
        )
        assert firmas.limpiar(html) == (
            '<p><strong>Ana</strong> <a href="https://example.com">web</a> <span style="color: #1a73e8">azul</span></p>'
        )

    @pytest.mark.parametrize(
        "sucio",
        [
            "<script>alert(1)</script>",
            '<p onclick="alert(1)">x</p>',
            '<a href="javascript:alert(1)">x</a>',
            '<img src="http://example.com/a.png">',
            '<img src="https://example.com/a.png" onerror="alert(1)">',
            '<span style="background:url(https://evil.example/x)">x</span>',
            '<span style="color: expression(alert(1))">x</span>',
            '<link rel="stylesheet" href="https://evil.example/a.css">',
            "<style>p{color:red}</style>",
            '<iframe src="https://evil.example"></iframe>',
        ],
    )
    def test_drops_scripts_handlers_javascript_urls_and_foreign_markup(self, sucio: str) -> None:
        limpio = firmas.limpiar(sucio)
        for prohibido in (
            "<script",
            "onclick",
            "onerror",
            "javascript:",
            "<img",
            "url(",
            "expression",
            "<link",
            "<style",
            "<iframe",
        ):
            assert prohibido not in limpio.lower()

    def test_mailto_and_tel_links_stay(self) -> None:
        html = '<a href="mailto:ana@example.com">ana</a><a href="tel:+541100000000">tel</a>'
        assert firmas.limpiar(html) == html


class TestLogo:
    @pytest.mark.parametrize("url", ["https://example.com/logo.png", None, ""])
    def test_https_or_none_is_accepted(self, url) -> None:
        assert firmas.logo_valido(url) == (url or None)

    @pytest.mark.parametrize(
        "url",
        [
            "http://example.com/logo.png",
            "javascript:alert(1)",
            'https://example.com/a.png" onerror="x',
            "data:image/png;base64,AAAA",
        ],
    )
    def test_anything_else_is_refused(self, url: str) -> None:
        with pytest.raises(ValueError):
            firmas.logo_valido(url)


class TestComponer:
    def test_logo_divider_and_text_in_one_inline_styled_table(self) -> None:
        html = firmas.componer("https://example.com/logo.png", "<p><strong>Ana</strong></p><p>Ventas</p>")
        assert html.startswith("<table") and 'role="presentation"' in html
        assert '<img src="https://example.com/logo.png"' in html and 'width="90"' in html
        assert "border-left:2px solid #d9d9d9" in html
        assert '<p style="margin:0;"><strong>Ana</strong></p><p style="margin:0;">Ventas</p>' in html
        assert "<style" not in html and "<link" not in html and "class=" not in html

    def test_without_logo_there_is_no_image_nor_divider(self) -> None:
        html = firmas.componer(None, "<p>Ana</p>")
        assert "<img" not in html and "border-left" not in html and "Ana" in html

    def test_it_sanitizes_what_it_composes(self) -> None:
        html = firmas.componer(None, '<p onclick="x">Ana<script>alert(1)</script></p>')
        assert "onclick" not in html and "<script" not in html


class TestTexto:
    def test_plain_text_keeps_one_line_per_paragraph(self) -> None:
        assert (
            firmas.texto("<p><strong>Ana</strong></p><p>Ventas &amp; más</p><p>a<br>b</p>") == "Ana\nVentas & más\na\nb"
        )


class TestPlantilla:
    def test_prefilled_from_the_data_with_optional_phone(self) -> None:
        contenido = firmas.plantilla(nombre="Ana <Pérez>", cargo="Ventas", email="ana@example.com", telefono="")
        assert "<strong>Ana &lt;Pérez&gt;</strong>" in contenido
        assert "<p>Ventas</p>" in contenido
        assert '<a href="mailto:ana@example.com">ana@example.com</a>' in contenido
        assert "tel:" not in contenido
        assert firmas.limpiar(contenido) == contenido

    def test_the_phone_becomes_a_tel_link(self) -> None:
        contenido = firmas.plantilla(nombre="Ana", cargo="", email="", telefono="+54 11 0000-0000")
        assert '<a href="tel:+541100000000">+54 11 0000-0000</a>' in contenido
        assert "mailto:" not in contenido


class TestGuardar:
    def test_a_row_created_meanwhile_is_updated_not_duplicated(self, db, active_user, monkeypatch) -> None:
        """Two first saves at once: the second finds the row the first inserted and updates it (no 500)."""
        from app.models.mail_firma import MailFirma

        db.add(MailFirma(usuario_id=active_user.id, contenido="<p>Primera</p>"))
        db.flush()
        monkeypatch.setattr(firmas, "de_usuario", lambda _db, _id, _real=firmas.de_usuario: None)
        firma = firmas.guardar(
            db, usuario_id=active_user.id, logo_url=None, contenido="<p>Segunda</p>", cargo=None, telefono=None, por=1
        )
        assert [f.contenido for f in db.query(MailFirma).all()] == ["<p>Segunda</p>"]
        assert firma.contenido == "<p>Segunda</p>"


class TestGeneral:
    def test_general_is_an_address_that_is_no_users_mail(self) -> None:
        correos = {"ana@example.com"}
        assert firmas.general_para("ventas@example.com", correos) is True
        assert firmas.general_para("ANA@example.com", correos) is False
