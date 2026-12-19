"""讀 policy_package 與輸入 (erp_context, market, inventory)，輸出 v3_review_request。"""
import argparse
import hashlib
import json
import sys
from pathlib import Path
from uuid import uuid4

from .model import solve
from .revise import RevisionRefused, revise


def context_hash(request):
    keys = ("erp_context", "market", "inventory", "company_profile_hash", "policy_hash")
    raw = json.dumps({k: request[k] for k in keys}, sort_keys=True, separators=(",", ":"),
                     ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def build_request(package, data, case_id, version=1, solver_package=None):
    """solver_package：修正時用的收緊版規範包，只影響求解；識別與 hash 仍綁原本的 package。"""
    solver_package = solver_package or package
    report = data["erp_context"]["report"]
    if report["status"] != "COMPLETED" or report["validation_status"] != "PASSED":
        raise ValueError("ERP 報表未通過驗證，停止求解")
    if data["inventory"]["completeness"] != "CONFIRMED_COMPLETE":
        raise ValueError("避險庫存未確認完整，停止求解")
    status, legs = solve(report, data["market"], data["inventory"]["existing_hedges"], solver_package)
    conflicts = {}
    if status == "INFEASIBLE":
        _, conflicts = solve(report, data["market"], data["inventory"]["existing_hedges"], solver_package,
                             diagnose=True)
        for rule, amount in sorted(conflicts.items()):
            print(f"衝突限制 {rule}：約超出 {amount:,} TWD", file=sys.stderr)
    request = {
        "contract_version": "3.0", "case_id": case_id,
        **{k: package[k] for k in ("policy_bundle_id", "policy_hash", "company_profile_hash")},
        **{k: data[k] for k in ("erp_context", "market", "inventory")},
        "proposal": {"proposal_id": f"opt-{case_id}", "version": version, "solve_status": status,
                     "market_snapshot_id": data["market"]["snapshot_id"], "legs": legs,
                     "conflict_rule_ids": sorted(conflicts)},
        "governance_evidence": package["company_profile"]["governance_evidence"],
    }
    request["context_hash"] = context_hash(request)
    return request


def main():
    p = argparse.ArgumentParser(description="求解避險方案；加 --revise/--review 則依 Risk 退回結果升版重算")
    p.add_argument("--policy", required=True)
    p.add_argument("--input", help="erp_context、market、inventory（第一版求解用）")
    p.add_argument("--revise", metavar="REQUEST", help="上一版送給 Risk 的 v3_review_request")
    p.add_argument("--review", metavar="RESULT", help="Risk 回的審查結果（含 review）")
    p.add_argument("--output", required=True)
    p.add_argument("--case-id", default=None)
    a = p.parse_args()
    if bool(a.revise) != bool(a.review) or bool(a.input) == bool(a.revise):
        p.error("第一版用 --input；修正用 --revise 加 --review（擇一）")
    load = lambda f: json.loads(Path(f).read_text(encoding="utf-8"))
    if a.revise:
        try:
            request = revise(load(a.policy), load(a.revise), load(a.review))
        except RevisionRefused as exc:
            print(f"無法修正：{exc}（required_action={exc.action}，規則={exc.rules}）", file=sys.stderr)
            sys.exit(3)
    else:
        request = build_request(load(a.policy), load(a.input), a.case_id or "OPT-" + uuid4().hex[:12])
    Path(a.output).parent.mkdir(parents=True, exist_ok=True)
    Path(a.output).write_text(json.dumps(request, ensure_ascii=False, indent=2), encoding="utf-8")
    proposal = request["proposal"]
    print(proposal["solve_status"], len(proposal["legs"]), f"legs v{proposal['version']} ->", a.output)


if __name__ == "__main__":
    main()
