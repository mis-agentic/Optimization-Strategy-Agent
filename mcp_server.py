"""MCP 伺服器：把避險求解器包成工具 solve_hedge（stdio）。啟動：python mcp_server.py"""
import os
import sys

from mcp.server import MCPServer

from strategy.__main__ import build_request

mcp = MCPServer("optimization-solver")


@mcp.tool()
def solve_hedge(policy_package: dict, data: dict, case_id: str, version: int = 1) -> dict:
    """依 Risk 規範包求解遠期避險方案。data 需含 erp_context、market、inventory。

    回傳 v3_review_request；無解時 proposal.solve_status 為 INFEASIBLE，
    原因列在 proposal.conflict_rule_ids。這個工具不核准、也不執行交易。
    """
    return build_request(policy_package, data, case_id, version)


def protect_stdout():
    """stdio 的標準輸出只能放 MCP 訊息；求解器 C++ 層的除錯輸出改導到 stderr。"""
    channel = os.dup(sys.stdout.fileno())  # 保留原本的輸出管道給 MCP
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    sys.stdout = os.fdopen(channel, "w", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    protect_stdout()
    mcp.run()
