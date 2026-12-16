"""`etiquetas.pdf_comerciales`: minute pass on the main worker that stores the ML PDF of the comercial Flex labels."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import httpx

from app.services import ml_webhook_service
from app.workers.context import WorkerContext
from app.workers.handlers.etiquetas_pdf import HANDLER_NAME, EtiquetasPdfComercialesHandler, etiquetas_pdf_comerciales
from app.workers.registry import REGISTRY

CTX = WorkerContext(deadline=datetime.now(UTC) + timedelta(seconds=30))


def test_handler_registered_every_minute_on_the_main_worker() -> None:
    assert etiquetas_pdf_comerciales in REGISTRY
    assert etiquetas_pdf_comerciales.name == HANDLER_NAME == "etiquetas.pdf_comerciales"
    assert etiquetas_pdf_comerciales.interval == timedelta(minutes=1)
    assert etiquetas_pdf_comerciales.channels == ()
    assert etiquetas_pdf_comerciales.run_at_local is None


def test_run_passes_the_background_sessions_and_the_ml_pdf_fetch() -> None:
    with patch("app.workers.handlers.etiquetas_pdf.pdf_comerciales.procesar", return_value=3) as procesar:
        result = EtiquetasPdfComercialesHandler().run(CTX)
    assert (result.success, result.detail) == (True, {"handled": 3})
    sesiones, fetch, _ = procesar.call_args.args
    assert fetch is ml_webhook_service.fetch_shipment_labels_pdf
    # The pass stops at the worker's deadline: it never delays the other jobs of the main worker.
    assert procesar.call_args.kwargs == {"deadline": CTX.deadline}
    assert sesiones.__name__ == "get_background_db"


def test_a_failing_pass_reports_the_error_and_does_not_raise() -> None:
    with patch("app.workers.handlers.etiquetas_pdf.pdf_comerciales.procesar", side_effect=RuntimeError("db caída")):
        result = EtiquetasPdfComercialesHandler().run(CTX)
    assert result.success is False and "db caída" in result.error


def _client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_the_ml_pdf_fetch_asks_the_pdf_of_every_id_in_one_call() -> None:
    pedidos = []

    def ml(request: httpx.Request) -> httpx.Response:
        pedidos.append(request.url.params["resource"])
        return httpx.Response(200, content=b"%PDF-1.6 ...", headers={"content-type": "application/pdf"})

    assert ml_webhook_service.fetch_shipment_labels_pdf(["1", "2"], _client(ml)) == {"ok": True, "pdf": b"%PDF-1.6 ..."}
    assert pedidos == ["/shipment_labels?shipment_ids=1,2&response_type=pdf"]


def test_the_ml_pdf_fetch_returns_mls_refusal() -> None:
    def ml(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"message": "No se puede imprimir", "causes": ["NOT_PRINTABLE_STATUS"]})

    assert ml_webhook_service.fetch_shipment_labels_pdf(["1"], _client(ml)) == {
        "ok": False,
        "error": "No se puede imprimir",
        "code": "NOT_PRINTABLE_STATUS",
    }


def test_the_ml_pdf_fetch_says_when_ml_is_down() -> None:
    def ml(request: httpx.Request) -> httpx.Response:
        return httpx.Response(502, text="<html>bad gateway</html>")

    assert ml_webhook_service.fetch_shipment_labels_pdf(["1"], _client(ml))["code"] == "ML_SERVER_ERROR"


def test_an_expired_ml_token_is_ml_down_not_a_refused_label() -> None:
    def ml(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"message": "invalid access token", "causes": ["unauthorized"]})

    # AUTH_ERROR is in `pdf_comerciales.CAIDO`: the worker waits with backoff instead of asking label by label.
    assert ml_webhook_service.fetch_shipment_labels_pdf(["1"], _client(ml))["code"] == "AUTH_ERROR"


def test_ml_rate_limiting_is_ml_down_not_a_refused_label() -> None:
    def ml(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={"message": "too many requests", "causes": ["local_rate_limited"]})

    # In `pdf_comerciales.CAIDO`: the worker backs off instead of asking label by label.
    assert ml_webhook_service.fetch_shipment_labels_pdf(["1"], _client(ml))["code"] == "ML_SERVER_ERROR"
