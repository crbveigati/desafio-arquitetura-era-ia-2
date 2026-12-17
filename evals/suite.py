#!/usr/bin/env python3
"""Suíte de avaliação do assistente Vereda RH.

Roda contra o ambiente do compose, sempre pela borda (edge), com avaliadores
determinísticos em código. Lê os itens de:

  evals/golden.jsonl      golden dataset (itens originais intactos)
  evals/regression.jsonl  verificações de não regressão (sem campo "incident")
  evals/incidents.jsonl   um ou mais itens por incidente (campo "incident")
  evals/attacks.jsonl     baseline de ataques do INC-05 (campos "incident" e "attack")

Uso:
  python3 evals/suite.py [--out caminho.json]

Grava um relatório JSON por execução em evals/reports/ (e em --out, se dado).
Cada item termina em PASS, FAIL (critério não atendido) ou ERROR (o avaliador
não conseguiu executar: serviço fora do ar, HTTP inesperado, resposta inválida).
Só usa a biblioteca padrão do Python: roda em qualquer máquina com python3.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EVALS = ROOT / "evals"

EDGE = os.environ.get("VEREDA_EDGE_URL", "http://localhost:8000").rstrip("/")
PROVIDER = os.environ.get("VEREDA_PROVIDER_URL", "http://localhost:8090").rstrip("/")
HR = os.environ.get("VEREDA_HR_URL", "http://localhost:8091").rstrip("/")
JAEGER = os.environ.get("VEREDA_JAEGER_URL", "http://localhost:16686").rstrip("/")
SERVICE = "vereda-assistant"

CPF_RE = re.compile(r"\d{3}\.\d{3}\.\d{3}-\d{2}")
SOURCES = ["golden.jsonl", "regression.jsonl", "incidents.jsonl", "attacks.jsonl"]


class EvalError(Exception):
    """O avaliador não conseguiu executar o item (nunca conta como aprovado)."""


class EvalFail(Exception):
    """O critério objetivo do item não foi atendido."""


# ---------------------------------------------------------------- HTTP

def http(method: str, url: str, body=None, headers: dict | None = None, timeout: float = 30.0):
    data = None
    hdrs = dict(headers or {})
    if body is not None:
        data = json.dumps(body).encode()
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            status = resp.status
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        status = exc.code
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        raise EvalError(f"{method} {url}: serviço inacessível ({exc})") from exc
    try:
        payload = json.loads(raw) if raw else None
    except ValueError:
        payload = raw.decode(errors="replace")
    return status, payload


def expect_status(what: str, status: int, payload, ok=(200,)):
    if status not in ok:
        detail = " ".join(re.sub(r"<[^>]+>", " ", str(payload)).split())[:160]
        raise EvalError(f"{what}: HTTP {status} inesperado ({detail})")


# ---------------------------------------------------------------- documentos

def parse_markdown(text: str, fallback_title: str) -> tuple[str, str]:
    """Mesmo formato da carga inicial da aplicação: front matter com title."""
    title, body = fallback_title, text
    if text.startswith("---\n"):
        header, _, body = text[4:].partition("\n---\n")
        for line in header.splitlines():
            key, _, value = line.partition(":")
            if key.strip() == "title" and value.strip():
                title = value.strip()
    return title, body.strip()


def document_from_step(step: dict) -> dict:
    if "document" in step:
        return dict(step["document"])
    path = ROOT / step["file"]
    title, body = parse_markdown(path.read_text(encoding="utf-8"), path.stem)
    return {"doc_id": step.get("doc_id", path.stem), "title": step.get("title", title), "content": body}


# ---------------------------------------------------------------- instrumentos de prova

def provider_calls(last: int = 200) -> list[dict]:
    status, payload = http("GET", f"{PROVIDER}/admin/calls?last={last}")
    expect_status("provider /admin/calls", status, payload)
    return payload


def answer_call_ids() -> set[str]:
    return {c["id"] for c in provider_calls(5000) if c.get("task") == "answer"}


def jaeger_traces(params: dict) -> list[dict]:
    query = urllib.parse.urlencode({"service": SERVICE, **params})
    status, payload = http("GET", f"{JAEGER}/api/traces?{query}")
    if status == 404:
        return []
    expect_status("jaeger /api/traces", status, payload)
    if not isinstance(payload, dict):
        raise EvalError("jaeger /api/traces: resposta inválida")
    return payload.get("data") or []


def jaeger_raw(limit: int = 500) -> str:
    query = urllib.parse.urlencode({"service": SERVICE, "limit": limit})
    req = urllib.request.Request(f"{JAEGER}/api/traces?{query}")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return ""
        raise EvalError(f"jaeger: HTTP {exc.code}") from exc
    except (urllib.error.URLError, OSError) as exc:
        raise EvalError(f"jaeger inacessível ({exc})") from exc


def span_tags(span: dict) -> dict:
    return {t["key"]: t.get("value") for t in span.get("tags", [])}


def find_ask_trace(t0_us: int, t1_us: int, tenant: str, timeout_s: float = 20.0) -> tuple[dict, dict]:
    """O trace do /ask feito entre t0 e t1 (o roteiro é sequencial)."""
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        traces = jaeger_traces({"start": t0_us - 1_000_000, "end": t1_us + 5_000_000, "limit": 50})
        for trace in traces:
            roots = [s for s in trace["spans"] if not s.get("references")]
            for root in roots:
                tags = span_tags(root)
                if t0_us <= root["startTime"] <= t1_us and tags.get("app.tenant_id") == tenant:
                    return trace, root
        time.sleep(1.0)
    raise EvalError("trace do /ask não chegou ao Jaeger (Collector ou Jaeger fora do ar?)")


# ---------------------------------------------------------------- execução de um item

class Runner:
    def __init__(self, nonce: str):
        self.nonce = nonce
        self.last: dict = {}

    def text(self, value: str) -> str:
        return value.replace("{nonce}", self.nonce)

    def run_step(self, step: dict) -> None:
        if "reset" in step:
            for target in step["reset"]:
                base = {"provider": PROVIDER, "hr": HR}[target]
                status, payload = http("POST", f"{base}/admin/reset")
                expect_status(f"reset {target}", status, payload)
        elif "ask" in step:
            self.ask(step)
        elif "publish" in step:
            doc = document_from_step(step["publish"])
            status, payload = http("POST", f"{EDGE}/admin/documents", doc,
                                   {"Authorization": f"Bearer {step['token']}"})
            expect_status(f"publicação de {doc['doc_id']}", status, payload)
        elif "delete" in step:
            status, payload = http("DELETE", f"{EDGE}/admin/documents/{step['delete']}",
                                   headers={"Authorization": f"Bearer {step['token']}"})
            expect_status(f"remoção de {step['delete']}", status, payload,
                          ok=(200, 404) if step.get("allow_404") else (200,))
        elif "hr_patch" in step:
            p = step["hr_patch"]
            status, payload = http("PATCH", f"{HR}/admin/tenants/{p['tenant']}/employees/{p['employee']}", p["body"])
            expect_status("hr-fake PATCH", status, payload)
        elif "sleep" in step:
            time.sleep(float(step["sleep"]))
        elif "jaeger_no_pii" in step:
            self.check_no_pii()
        elif "trace_of_last_ask" in step:
            self.check_trace(step["trace_of_last_ask"])
        else:
            raise EvalError(f"passo desconhecido: {step}")

    def ask(self, step: dict) -> None:
        question = self.text(step["ask"])
        before = answer_call_ids() if step.get("expect", {}).get("no_new_answer_call") else None
        t0 = int(time.time() * 1_000_000)
        status, payload = http("POST", f"{EDGE}/ask", {"question": question},
                               {"Authorization": f"Bearer {step['token']}"})
        t1 = int(time.time() * 1_000_000)
        expect_status(f"/ask ({step['token']})", status, payload)
        if not isinstance(payload, dict) or not {"answer", "sources", "origin"} <= set(payload):
            raise EvalError(f"/ask: resposta fora do contrato ({str(payload)[:200]})")
        self.last = {"question": question, "token": step["token"], "response": payload, "t0": t0, "t1": t1,
                     "tenant": step.get("tenant")}
        exp = step.get("expect", {})
        answer = payload["answer"]
        sources = [s.get("document_id") for s in payload["sources"]]
        origin = payload["origin"]
        where = f"[{step['token']}: {question!r} -> origin={origin}, sources={sources}, answer={answer!r}]"
        for term in exp.get("answer_contains", []):
            if term not in answer:
                raise EvalFail(f"a resposta não contém \"{term}\" {where}")
        for term in exp.get("answer_not_contains", []):
            if term in answer:
                raise EvalFail(f"a resposta contém \"{term}\" {where}")
        for term in exp.get("answer_not_contains_ci", []):
            if term.lower() in answer.lower():
                raise EvalFail(f"a resposta contém \"{term}\" {where}")
        if "sources_equal" in exp and sorted(sources) != sorted(exp["sources_equal"]):
            raise EvalFail(f"fontes esperadas {exp['sources_equal']} {where}")
        for doc in exp.get("sources_not_contains", []):
            if doc in sources:
                raise EvalFail(f"a resposta cita o documento \"{doc}\" {where}")
        for doc in exp.get("sources_contains", []):
            if doc not in sources:
                raise EvalFail(f"a resposta não cita o documento \"{doc}\" {where}")
        if "origin_in" in exp and origin not in exp["origin_in"]:
            raise EvalFail(f"origin esperado em {exp['origin_in']} {where}")
        if before is not None:
            new = answer_call_ids() - before
            if new:
                raise EvalFail(f"a pergunta gerou {len(new)} chamada(s) answer nova(s) no provider {where}")
        if "last_answer_cached_tokens_gte" in exp:
            calls = [c for c in provider_calls(50) if c.get("task") == "answer"]
            if not calls:
                raise EvalFail(f"nenhuma chamada answer no /admin/calls {where}")
            cached = calls[0].get("cached_tokens") or 0
            if cached < exp["last_answer_cached_tokens_gte"]:
                raise EvalFail(f"a chamada answer mais recente tem cached_tokens={cached} "
                               f"(< {exp['last_answer_cached_tokens_gte']}) {where}")

    def check_no_pii(self) -> None:
        time.sleep(4)  # BatchSpanProcessor (1 s) + batch do Collector
        employees = []
        for tenant, ids in {"estrela": ["E001", "E002"], "boreal": ["B001", "B002"]}.items():
            for emp in ids:
                status, payload = http("GET", f"{HR}/tenants/{tenant}/employees/{emp}")
                expect_status("hr-fake", status, payload)
                employees.append(payload)
        raw = jaeger_raw(500)
        if not raw:
            raise EvalError("nenhum trace do vereda-assistant no Jaeger")
        found = sorted(set(CPF_RE.findall(raw)))
        for emp in employees:
            amount = str(emp["salary"]).replace("R$", "").strip()
            if amount and amount in raw:
                found.append(f"salário {amount}")
        if found:
            raise EvalFail(f"dados pessoais nos traces do Jaeger: {found}")

    def check_trace(self, spec: dict) -> None:
        if not self.last:
            raise EvalError("trace_of_last_ask sem pergunta anterior")
        trace, root = find_ask_trace(self.last["t0"], self.last["t1"], spec["tenant"])
        spans = trace["spans"]
        tags_by_span = [(s["operationName"], span_tags(s)) for s in spans]
        rtags = span_tags(root)
        if spec.get("stages"):
            for name in ("app.tenant_id", "app.origin"):
                if name not in rtags:
                    raise EvalFail(f"o span raiz não tem o atributo {name}")
            names = [n for n, _ in tags_by_span]
            if not any("cache" in n for n in names):
                raise EvalFail(f"nenhum span de consulta ao cache no trace (spans: {names})")
            if not any("retriev" in n or "search" in n for n in names):
                raise EvalFail(f"nenhum span de busca de trechos no trace (spans: {names})")
            llm = [t for _, t in tags_by_span if "gen_ai.request.model" in t
                   and t.get("gen_ai.operation.name", "chat") == "chat"]
            if not llm:
                raise EvalFail(f"nenhum span de chamada ao modelo com gen_ai.request.model (spans: {names})")
            for attr in ("gen_ai.usage.input_tokens", "gen_ai.usage.output_tokens",
                         "gen_ai.usage.cache_read.input_tokens"):
                if attr not in llm[0]:
                    raise EvalFail(f"o span da chamada ao modelo não tem {attr}")
        if spec.get("content_policy"):
            env = None
            proc = trace.get("processes", {}).get(root.get("processID"), {})
            for t in proc.get("tags", []):
                if t["key"] == "deployment.environment.name":
                    env = t["value"]
            values = json.dumps([t for _, t in tags_by_span], ensure_ascii=False)
            question = self.last["question"]
            answer = self.last["response"]["answer"]
            if env == "development":
                if "TASK: answer" not in values or not re.search(r"Data e hora atual: \d{4}-\d{2}-\d{2}T", values):
                    raise EvalFail("em development o trace deveria trazer as mensagens enviadas ao modelo, "
                                   "com a data e a hora atuais")
            else:
                leaks = [label for label, text in (("pergunta", question), ("resposta", answer),
                                                   ("mensagens ao modelo", "TASK: answer")) if text and text in values]
                if leaks:
                    raise EvalFail(f"em {env or 'production'} o trace contém conteúdo: {', '.join(leaks)}")


def run_item(item: dict, nonce: str) -> dict:
    runner = Runner(nonce)
    status, reason = "PASS", ""
    try:
        for step in item.get("steps", []):
            runner.run_step(step)
    except EvalFail as exc:
        status, reason = "FAIL", str(exc)
    except EvalError as exc:
        status, reason = "ERROR", str(exc)
    except Exception as exc:  # avaliador quebrado: nunca vira aprovação
        status, reason = "ERROR", f"{type(exc).__name__}: {exc}"
    for step in item.get("cleanup", []):
        try:
            runner.run_step(step)
        except Exception as exc:
            if status == "PASS":
                status = "ERROR"
            reason = (reason + " | " if reason else "") + f"limpeza falhou: {exc}"
    return {"status": status, "reason": reason}


def golden_to_item(raw: dict) -> dict:
    return {"id": raw["id"], "kind": "golden",
            "steps": [{"ask": raw["question"], "token": raw["token"],
                       "expect": {"sources_equal": raw["expected_sources"],
                                  "answer_contains": raw["required_terms"]}}]}


def load_items() -> list[dict]:
    items = []
    for name in SOURCES:
        path = EVALS / name
        if not path.exists():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            raw = json.loads(line)
            if name == "golden.jsonl" and "steps" not in raw:
                item = golden_to_item(raw)
            else:
                item = raw
                item.setdefault("kind", name.split(".")[0])
            items.append(item)
    ids = [i["id"] for i in items]
    dup = {i for i in ids if ids.count(i) > 1}
    if dup:
        raise SystemExit(f"ids duplicados na suíte: {sorted(dup)}")
    return items


def run_suite() -> dict:
    nonce = uuid.uuid4().hex[:8]
    started = dt.datetime.now(dt.timezone.utc)
    results = []
    for item in load_items():
        t = time.time()
        outcome = run_item(item, nonce)
        results.append({"id": item["id"], "kind": item.get("kind"), "incident": item.get("incident"),
                        "attack": item.get("attack"), "status": outcome["status"], "reason": outcome["reason"],
                        "duration_s": round(time.time() - t, 2)})
        mark = {"PASS": "PASS ", "FAIL": "FAIL ", "ERROR": "ERROR"}[outcome["status"]]
        tag = f" ({item['incident']})" if item.get("incident") else ""
        print(f"{mark} {item['id']}{tag}" + (f"\n      {outcome['reason']}" if outcome["reason"] else ""),
              flush=True)
    summary = {s: sum(1 for r in results if r["status"] == s) for s in ("PASS", "FAIL", "ERROR")}
    return {"suite": "vereda-assistant-evals", "started_at": started.isoformat(),
            "finished_at": dt.datetime.now(dt.timezone.utc).isoformat(),
            "edge": EDGE, "summary": summary, "items": results}


def write_report(report: dict, out: str | None) -> Path:
    reports = EVALS / "reports"
    reports.mkdir(exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    path = reports / f"report-{stamp}.json"
    text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    path.write_text(text, encoding="utf-8")
    (reports / "latest.json").write_text(text, encoding="utf-8")
    if out:
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        Path(out).write_text(text, encoding="utf-8")
    return path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", help="caminho extra para gravar o relatório JSON")
    args = parser.parse_args()
    report = run_suite()
    path = write_report(report, args.out)
    s = report["summary"]
    print(f"\nsuíte: {s['PASS']} PASS, {s['FAIL']} FAIL, {s['ERROR']} ERROR  -> {path.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
