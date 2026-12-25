"""Traces da aplicação, exportados por OTLP/HTTP para o Collector."""

from contextlib import contextmanager

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import SpanKind, Status, StatusCode

from . import config


def setup() -> None:
    resource = Resource.create({"service.name": config.OTEL_SERVICE_NAME,
                                "deployment.environment.name": config.APP_ENV})
    provider = TracerProvider(resource=resource)
    exporter = OTLPSpanExporter(endpoint=f"{config.OTEL_EXPORTER_OTLP_ENDPOINT}/v1/traces")
    provider.add_span_processor(BatchSpanProcessor(exporter, schedule_delay_millis=1000))
    trace.set_tracer_provider(provider)


tracer = trace.get_tracer("assistant")


@contextmanager
def span(name: str, kind: SpanKind = SpanKind.INTERNAL, **attributes):
    """Um span por etapa. A mensagem de uma exceção pode trazer conteúdo: só o tipo dela é sempre registrado."""
    with tracer.start_as_current_span(name, kind=kind, attributes=attributes, set_status_on_exception=False,
                                      record_exception=config.CAPTURE_CONTENT) as current:
        try:
            yield current
        except Exception as error:
            current.set_status(Status(StatusCode.ERROR))
            current.set_attribute("error.type", type(error).__qualname__)
            raise


def set_content(current: trace.Span, key: str, value: str) -> None:
    """Único caminho para pôr conteúdo no trace. Quem decide é o ambiente."""
    if config.CAPTURE_CONTENT:
        current.set_attribute(key, value)
