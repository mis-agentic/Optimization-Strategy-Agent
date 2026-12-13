"""讀 policy_package 與輸入 (erp_context, market, inventory)，輸出 v3_review_request。"""
import argparse
import hashlib
import json
from pathlib import Path
from uuid import uuid4

from .model import solve


def context_hash(request):
    keys = ("erp_context", "market", "inventory", "company_profile_hash", "policy_hash")
    raw = json.dumps({k: request[k] for k in keys}, sort_keys=True, separators=(",", ":"),
                     ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def build_request(package, data, case_id, version=1, fee="500.0000"):
    report = data["erp_context"]["report"]
    if report["status"] != "COMPLETED" or report["validation_status"] != "PASSED":
        raise ValueError("ERP 報表未通過驗證，停止求解")
    if data["inventory"]["completeness"] != "CONFIRMED_COMPLETE":
        raise ValueError("避險庫存未確認完整，停止求解")
    status, legs = solve(report, data["market"], data["inventory"]["existing_hedges"], package, fee)
    request = {
        "contract_version": "3.0", "case_id": case_id,
        **{k: package[k] for k in ("policy_bundle_id", "policy_hash", "company_profile_hash")},
        **{k: data[k] for k in ("erp_context", "market", "inventory")},
        "proposal": {"proposal_id": f"opt-{case_id}", "version": version, "solve_status": status,
                     "market_snapshot_id": data["market"]["snapshot_id"], "legs": legs,
                     "conflict_rule_ids": []},
        "governance_evidence": package["company_profile"]["governance_evidence"],
    }
    request["context_hash"] = context_hash(request)
    return request


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--policy", required=True)
    p.add_argument("--input", required=True)
    p.add_argument("--output", required=True)
    p.add_argument("--case-id", default=None)
    p.add_argument("--fee", default="500.0000", help="每筆手續費 TWD（來源尚未確定，暫用 demo 值）")
    a = p.parse_args()
    load = lambda f: json.loads(Path(f).read_text(encoding="utf-8"))
    request = build_request(load(a.policy), load(a.input), a.case_id or "OPT-" + uuid4().hex[:12], fee=a.fee)
    Path(a.output).parent.mkdir(parents=True, exist_ok=True)
    Path(a.output).write_text(json.dumps(request, ensure_ascii=False, indent=2), encoding="utf-8")
    print(request["proposal"]["solve_status"], len(request["proposal"]["legs"]), "legs ->", a.output)


if __name__ == "__main__":
    main()
