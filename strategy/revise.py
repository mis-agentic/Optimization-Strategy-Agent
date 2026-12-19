"""被 Risk 退回後的修正：同案升版、收緊被打槍的限制再求解一次。

Risk 的規則（Risk_agent/risk_agent/v3_agent.py）：
- 同案不能改 erp_context／market／inventory，也不能換 proposal_id；資料要變就開新案
- 版本號要比上一輪大
- 上一輪 required_action 必須是 REOPTIMIZE，且最多審 calibration.max_review_attempts 次
所以只有「提案本身的問題」能在這裡修；資料過期、範圍不符、治理缺件都要往上游丟。
"""
import copy
from decimal import Decimal

# Risk 內規 → policy_package.limits 裡對應的上限參數（全部都是越小越嚴）
RULE_LIMITS = {
    "INT_HEDGE_CAP": ["max_hedge_ratio"],
    "INT_CONTRACT_NOTIONAL": ["max_single_contract_ratio"],
    "INT_BANK_CONCENTRATION": ["max_counterparty_share"],
    "INT_FEE_BUDGET": ["max_fee_ratio"],
    "INT_TOTAL_RESIDUAL": ["max_total_residual_ratio"],
    "INT_DYNAMIC_CURRENCY_RESIDUAL": ["base_currency_residual"],
    "INT_PORTFOLIO_STRESS": ["max_stress_loss_ratio"],
    "INT_DERIVATIVE_LOSSES": ["max_derivative_loss_ratio", "max_contract_loss_ratio"],
}
STEP = Decimal("0.001")  # 每多退回一輪，被打槍的上限再往內縮 0.1%


class RevisionRefused(ValueError):
    """Strategy 修不了：要重抓資料、人工審查，或已達重算上限。"""

    def __init__(self, message, action=None, rules=()):
        super().__init__(message)
        self.action, self.rules = action, sorted(rules)


def tightened(package, review):
    """回傳只給求解器用的規範包副本；送審時 policy_hash 等識別仍用原包。"""
    failed = [c for c in review["checks"] if c["status"] == "FAIL"]
    factor = 1 - STEP * review["review_attempt"]
    out = copy.deepcopy(package)
    for rule in {c["rule_id"] for c in failed}:
        for name in RULE_LIMITS.get(rule, []):  # 其他規則（手續費、交易 ID…）重解就會對
            out["limits"][name] = str(Decimal(out["limits"][name]) * factor)
    return out


def revise(package, previous, result):
    """依 Risk 的審查結果產生下一版送審；不能修就丟 RevisionRefused。"""
    from .__main__ import build_request

    review = result["review"]
    failed = {c["rule_id"] for c in review["checks"] if c["status"] == "FAIL"}
    if review["decision"] == "APPROVE":
        raise RevisionRefused("Risk 已核准，不需要修正", "NONE")
    if (review["case_id"], review["proposal_id"], review["proposal_version"]) != (
            previous["case_id"], previous["proposal"]["proposal_id"], previous["proposal"]["version"]):
        raise RevisionRefused("審查結果不是這一版送審的", rules=failed)
    if review["policy_hash"] not in (None, package["policy_hash"]) or previous["policy_hash"] != package["policy_hash"]:
        raise RevisionRefused("規範包已換版，請開新案件", rules=failed)
    if review["required_action"] != "REOPTIMIZE":
        # REBUILD_CONTEXT：ERP／市場／庫存要重抓；MANUAL_REVIEW／STOP_FOR_MANUAL_REVIEW：交給人
        raise RevisionRefused(f"Risk 要求 {review['required_action']}，不是重新求解能修的",
                              review["required_action"], failed)
    if review["review_attempt"] >= package["calibration"]["max_review_attempts"]:
        raise RevisionRefused("已達 Risk 重算上限", "STOP_FOR_MANUAL_REVIEW", failed)

    data = {k: previous[k] for k in ("erp_context", "market", "inventory")}  # 同案資料不能動
    request = build_request(package, data, previous["case_id"], previous["proposal"]["version"] + 1,
                            solver_package=tightened(package, review))
    request["proposal"]["proposal_id"] = previous["proposal"]["proposal_id"]
    assert request["context_hash"] == previous["context_hash"], "同案的計算依據不可改變"
    return request
