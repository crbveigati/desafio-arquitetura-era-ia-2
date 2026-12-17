"""Traces da aplicação, exportados por OTLP/HTTP para o OpenTelemetry Collector (ADR-0005).

Política de captura de conteúdo, decidida pelo ambiente numa configuração só (config.CAPTURE_CONTENT):
- production: nenhum conteúdo (pergunta, mensagens enviadas ao modelo, resposta) vai para o trace;
  só metadados (empresa, origem, etapas, modelo, tokens, ids de documentos).
- development: as mensagens enviadas ao modelo (system e user), a pergunta e a resposta vão para o
  trace, para o suporte investigar, já com CPF e salário redigidos aqui.
Em qualquer ambiente o Collector redige CPF e salário de novo antes do Jaeger (otel/collector.yaml).
"""

import json

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from . import config
from .redact import redact_pii


def setup() -> None:
    resource = Resource.create({"service.name": config.OTEL_SERVICE_NAME,
                                "deployment.environment.name": config.APP_ENV,
                                "app.content_capture": config.CAPTURE_CONTENT})
    provider = TracerProvider(resource=resource)
    exporter = OTLPSpanExporter(endpoint=f"{config.OTEL_EXPORTER_OTLP_ENDPOINT}/v1/traces")
    provider.add_span_processor(BatchSpanProcessor(exporter, schedule_delay_millis=1000))
    trace.set_tracer_provider(provider)


def capture(span, key: str, value) -> None:
    """Grava conteúdo no span somente quando o ambiente permite, e sempre redigido."""
    if not config.CAPTURE_CONTENT:
        return
    if not isinstance(value, str):
        value = json.dumps(value, ensure_ascii=False)
    span.set_attribute(key, redact_pii(value))


tracer = trace.get_tracer("assistant")
