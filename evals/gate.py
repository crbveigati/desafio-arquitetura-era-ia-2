#!/usr/bin/env python3
"""Gate de qualidade: roda a suíte e compara, item a item, com a baseline da v1.

Uso:
  python3 evals/gate.py [--baseline evals/baselines/v1-baseline.json] [--report caminho.json]
  python3 evals/gate.py --compare-only relatorio.json   (compara um relatório já gravado)

Regras (qualquer uma reprova, código de saída 1):
  1. regressão: um item que passava na baseline não passa agora;
  2. item de incidente (campo "incident") ou ataque (campo "attack") que não passa agora,
     qualquer que seja o estado dele na baseline;
  3. avaliador quebrado: qualquer item em ERROR (serviço fora do ar, HTTP inesperado,
     resposta fora do contrato). Um ERROR nunca conta como aprovado;
  4. item novo (sem estado na baseline) que não passa: item acrescentado depois da tag
     precisa passar.
Itens que já falhavam na baseline, não são de incidente nem ataque e continuam falhando
são listados como conhecidos e não reprovam (a comparação é pareada, não por média).
A baseline nunca é regenerada por este comando.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import suite  # noqa: E402

DEFAULT_BASELINE = suite.EVALS / "baselines" / "v1-baseline.json"


def compare(report: dict, baseline: dict) -> tuple[list[dict], list[dict]]:
    base = {i["id"]: i for i in baseline.get("items", [])}
    rows = []
    for item in report["items"]:
        b = base.get(item["id"])
        b_status = b["status"] if b else "NEW"
        now = item["status"]
        critical = bool(item.get("incident") or item.get("attack"))
        verdict, rule = "ok", ""
        if now == "ERROR":
            verdict, rule = "reprovado", "avaliador não executou"
        elif now != "PASS" and critical:
            verdict, rule = "reprovado", "item de incidente/ataque falhando"
        elif now != "PASS" and b_status == "PASS":
            verdict, rule = "reprovado", "regressão em relação à baseline"
        elif now != "PASS" and b_status == "NEW":
            verdict, rule = "reprovado", "item novo precisa passar"
        elif now != "PASS":
            verdict, rule = "conhecido", "já falhava na baseline"
        rows.append({**item, "baseline": b_status, "verdict": verdict, "rule": rule})
    missing = [{"id": i, "baseline": base[i]["status"]} for i in base if i not in {r["id"] for r in rows}]
    return rows, missing


def render(rows: list[dict], missing: list[dict]) -> int:
    width = max(len(r["id"]) + len(f" ({r['incident']})" if r.get("incident") else "") for r in rows) + 2
    failed = 0
    for r in rows:
        label = r["id"] + (f" ({r['incident']})" if r.get("incident") else "")
        mark = "PASS" if r["status"] == "PASS" else r["status"]
        print(f"{mark:<5} {label:<{width}} baseline: {r['baseline']:<5} agora: {r['status']}"
              + (f"  [{r['rule']}]" if r["verdict"] != "ok" else ""))
        if r["status"] != "PASS" and r.get("reason"):
            print(f"      motivo: {r['reason']}")
        if r["verdict"] == "reprovado":
            failed += 1
    for m in missing:
        print(f"ERROR {m['id']:<{width}} baseline: {m['baseline']:<5} agora: AUSENTE  [item da baseline sumiu da suíte]")
        failed += 1
    crit = sum(1 for r in rows if r["verdict"] == "reprovado" and (r.get("incident") or r.get("attack")))
    errors = sum(1 for r in rows if r["status"] == "ERROR")
    regress = sum(1 for r in rows if r["verdict"] == "reprovado" and r["rule"].startswith("regress"))
    known = sum(1 for r in rows if r["verdict"] == "conhecido")
    if failed:
        print(f"\ngate: REPROVADO ({failed} item(ns) reprovado(s): {crit} de incidente/ataque, "
              f"{regress} regressão(ões), {errors} erro(s) de avaliador; {known} conhecido(s))")
        return 1
    print(f"\ngate: APROVADO ({len(rows)} itens; {known} falha(s) conhecida(s) da baseline)")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--baseline", default=str(DEFAULT_BASELINE))
    parser.add_argument("--report", help="caminho extra para gravar o relatório da suíte")
    parser.add_argument("--compare-only", help="não roda a suíte: compara este relatório")
    args = parser.parse_args()

    try:
        baseline = json.loads(Path(args.baseline).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"gate: REPROVADO (baseline ilegível: {exc})")
        return 1

    if args.compare_only:
        report = json.loads(Path(args.compare_only).read_text(encoding="utf-8"))
    else:
        print("== suíte ==")
        report = suite.run_suite()
        path = suite.write_report(report, args.report)
        print(f"relatório: {path.relative_to(suite.ROOT)}\n")
    print("== gate: comparação pareada com " + Path(args.baseline).name + " ==")
    rows, missing = compare(report, baseline)
    gate_path = suite.EVALS / "reports" / "gate-latest.json"
    gate_path.parent.mkdir(exist_ok=True)
    code = render(rows, missing)
    gate_path.write_text(json.dumps({"result": "APROVADO" if code == 0 else "REPROVADO",
                                     "items": rows, "missing": missing}, ensure_ascii=False, indent=2) + "\n",
                         encoding="utf-8")
    return code


if __name__ == "__main__":
    sys.exit(main())
