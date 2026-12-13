"""端到端：Risk 發布規範 → 本 agent 求解 → Risk offline 審查。需把本 repo 與 Risk_agent 放同一層。"""
import json
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).resolve().parent.parent
RISK = HERE.parent / "Risk_agent"
sys.path.insert(0, str(HERE))
from strategy.__main__ import build_request  # noqa: E402

out = RISK / "artifacts" / "opt-e2e" / uuid4().hex[:8]


def run(*args):
    done = subprocess.run([sys.executable, *args], cwd=RISK, capture_output=True, text=True)
    print(done.stdout[-600:], done.stderr[-1500:])


def load(name):
    return json.loads((out / name).read_text(encoding="utf-8"))


run("-m", "risk_agent", "publish-rules", "--mode", "offline", "--output", str(out / "policy.json"))
run("scripts/build_v3_examples.py", "--policy-package", str(out / "policy.json"), "--output", str(out / "sample.json"))
sample = load("sample.json")  # 只借用合成的 ERP／市場／庫存，提案由本 agent 重算
request = build_request(load("policy.json"), sample, "OPT-" + uuid4().hex[:12])
(out / "request.json").write_text(json.dumps(request, ensure_ascii=False), encoding="utf-8")
print(request["proposal"]["solve_status"])
for leg in request["proposal"]["legs"]:
    print(leg["exposure_key"], leg["direction"], leg["notional"], leg["counterparty_id"])
run("-m", "risk_agent", "review-and-dispatch", "--mode", "offline", "--input", str(out / "request.json"),
    "--output", str(out / "result.json"))
result = load("result.json")
print("DECISION:", result["review"]["decision"])
print("FAIL:", [c["rule_id"] for c in result["review"]["checks"] if c["status"] == "FAIL"])
print("DELIVERY:", (result.get("delivery") or {}).get("status"))
