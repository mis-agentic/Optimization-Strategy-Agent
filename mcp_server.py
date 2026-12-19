"""MCP 伺服器：把避險求解器包成工具 solve_hedge、revise_hedge（stdio）。啟動：python mcp_server.py"""
import os
import sys

from mcp.server import MCPServer

from strategy.__main__ import build_request
from strategy.revise import RevisionRefused, revise

mcp = MCPServer("optimization-solver")


@mcp.tool()
def solve_hedge(policy_package: dict, data: dict, case_id: str, version: int = 1) -> dict:
    """依 Risk 規範包求解遠期避險方案。data 需含 erp_context、market、inventory。

    回傳 v3_review_request；無解時 proposal.solve_status 為 INFEASIBLE，
    原因列在 proposal.conflict_rule_ids。這個工具不核准、也不執行交易。
    """
    return build_request(policy_package, data, case_id, version)


@mcp.tool()
def revise_hedge(policy_package: dict, previous_request: dict, review_result: dict) -> dict:
    """Risk 退回（required_action=REOPTIMIZE）後，同案升版並收緊被打槍的限制重新求解。

    review_result 是 Risk review-and-dispatch 的輸出（含 review）。資料過期、需人工審查
    或已達重算上限時不產生新版，回 {"status": "REFUSED", ...}，請依 required_action 處理。
    """
    try:
        return revise(policy_package, previous_request, review_result)
    except RevisionRefused as exc:
        return {"status": "REFUSED", "reason": str(exc), "required_action": exc.action,
                "rules": exc.rules}


def protect_stdout():
    """stdio 的標準輸出只能放 MCP 訊息；求解器 C++ 層的除錯輸出改導到 stderr。"""
    channel = os.dup(sys.stdout.fileno())  # 保留原本的輸出管道給 MCP
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    sys.stdout = os.fdopen(channel, "w", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    protect_stdout()
    mcp.run()
