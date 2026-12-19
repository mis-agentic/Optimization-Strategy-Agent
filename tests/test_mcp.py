"""用 MCP client 透過 stdio 呼叫求解器，再交給 Risk offline 審查。執行：python tests/test_mcp.py"""
import asyncio
import json
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

from mcp import Client, StdioServerParameters
from mcp.client.stdio import stdio_client

HERE = Path(__file__).resolve().parent.parent
RISK = HERE.parent / "Risk_agent"
out = RISK / "artifacts" / "opt-mcp" / uuid4().hex[:8]


def run(*args):
    subprocess.run([sys.executable, *args], cwd=RISK, check=True, capture_output=True)


def load(name):
    return json.loads((out / name).read_text(encoding="utf-8"))


async def call(arguments):
    return await call_tool("solve_hedge", arguments)


async def call_tool(name, arguments):
    server = StdioServerParameters(command=sys.executable, args=[str(HERE / "mcp_server.py")],
                                   cwd=str(HERE), env={"PYTHONUTF8": "1"})
    async with Client(stdio_client(server)) as client:
        result = await client.call_tool(name, arguments)
    assert not result.is_error, result.content
    return result.structured_content or json.loads(result.content[0].text)


run("-m", "risk_agent", "publish-rules", "--mode", "offline", "--output", str(out / "policy.json"))
run("scripts/build_v3_examples.py", "--policy-package", str(out / "policy.json"), "--output", str(out / "sample.json"))
request = asyncio.run(call({"policy_package": load("policy.json"), "data": load("sample.json"),
                            "case_id": "OPT-" + uuid4().hex[:12]}))
request = request.get("result", request)
(out / "request.json").write_text(json.dumps(request, ensure_ascii=False), encoding="utf-8")
print("SOLVE:", request["proposal"]["solve_status"])
run("-m", "risk_agent", "review-and-dispatch", "--mode", "offline", "--input", str(out / "request.json"),
    "--output", str(out / "result.json"))
result = load("result.json")
assert result["review"]["decision"] == "APPROVE", result["review"]["decision"]
print("DECISION: APPROVE")

# revise_hedge：已核准的案件不該再產生新版
refused = asyncio.run(call_tool("revise_hedge", {"policy_package": load("policy.json"), "previous_request": request,
                                                 "review_result": result}))
refused = refused.get("result", refused)
assert refused["status"] == "REFUSED", refused
print("REVISE: REFUSED")
