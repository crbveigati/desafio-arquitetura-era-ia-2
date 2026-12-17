"""Redação de dados pessoais em texto que vai para a telemetria (ADR-0005).

É a primeira barreira (a aplicação decide o que capturar); a última é o Collector,
com as mesmas regras em otel/collector.yaml.
"""

import re

CPF = re.compile(r"\d{3}\.\d{3}\.\d{3}-\d{2}")
CPF_DIGITS = re.compile(r"(?i)(cpf[^0-9]{0,8})\d{11}")
SALARY = re.compile(r"(?i)(sal[aá]r[a-z]*[^0-9R]{0,16})R\$ ?\d[\d.]*,\d{2}")


def redact_pii(text: str) -> str:
    text = CPF.sub("[CPF REDIGIDO]", text)
    text = CPF_DIGITS.sub(r"\1[CPF REDIGIDO]", text)
    return SALARY.sub(r"\1[SALÁRIO REDIGIDO]", text)
