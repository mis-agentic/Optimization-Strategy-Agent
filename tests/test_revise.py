"""被 Risk 退回後的修正與升版。執行：python tests/test_revise.py

1. 超過避險上限被退回（REOPTIMIZE）→ 升版重算 → Risk 核准
2. Risk 要求重抓資料（REBUILD_CONTEXT）→ 拒絕修正，CLI 回 exit 3
3. 一直被退回 → 到 Risk 的重算上限就停，不會無限來回
"""
import copy
import json
import subprocess
import sys
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).resolve().parent.parent
RISK = HERE.parent / "Risk_agent"
sys.path.insert(0, str(HERE))
from strategy.__main__ import build_request  # noqa: E402
from strategy.revise import RevisionRefused, revise  # noqa: E402

out = RISK / "artifacts" / "opt-revise" / uuid4().hex[:8]
out.mkdir(parents=True)
env = {"RISK_DATABASE_URL": f"sqlite:///{out / 'risk.sqlite'}"}  # 發布與審查共用同一個 DB
step = iter(range(1, 100))


def run(*args):
    import os
    subprocess.run([sys.executable, *args], cwd=RISK, check=True, capture_output=True, env={**os.environ, **env})


def load(name):
    return json.loads((out / name).read_text(encoding="utf-8"))


def review(request):
    n = next(step)
    (out / f"request-{n}.json").write_text(json.dumps(request, ensure_ascii=False), encoding="utf-8")
    run("-m", "risk_agent", "review-and-dispatch", "--mode", "offline", "--input", str(out / f"request-{n}.json"),
        "--output", str(out / f"result-{n}.json"))
    return load(f"result-{n}.json")


def overhedge(request):
    """把第一個部位的避險量灌到超過上限，模擬一版會被 Risk 打槍的提案。"""
    leg = request["proposal"]["legs"][0]
    leg["notional"] = str((Decimal(leg["notional"]) * 2).quantize(Decimal("0.0001")))
    return request


def failed(result):
    return {c["rule_id"] for c in result["review"]["checks"] if c["status"] == "FAIL"}


run("-m", "risk_agent", "publish-rules", "--mode", "offline", "--output", str(out / "policy.json"))
run("scripts/build_v3_examples.py", "--policy-package", str(out / "policy.json"), "--output", str(out / "sample.json"))
package, sample = load("policy.json"), load("sample.json")

# 1. 退回 → 升版 → 核准
v1 = overhedge(build_request(package, sample, "OPT-" + uuid4().hex[:12]))
r1 = review(v1)
assert r1["review"]["decision"] == "REJECT" and "INT_HEDGE_CAP" in failed(r1), failed(r1)
assert r1["review"]["required_action"] == "REOPTIMIZE"
v2 = revise(package, v1, r1)
assert v2["proposal"]["version"] == 2 and v2["case_id"] == v1["case_id"]
assert v2["proposal"]["proposal_id"] == v1["proposal"]["proposal_id"]
assert v2["context_hash"] == v1["context_hash"]
r2 = review(v2)
assert r2["review"]["decision"] == "APPROVE", failed(r2)
assert r2["review"]["review_attempt"] == 2
try:
    revise(package, v2, r2)
    raise AssertionError("已核准的案件不該再修正")
except RevisionRefused:
    pass
print("PASSED 退回後升版核准")

# 2. 資料問題不是 Strategy 能修的：CLI 要以 exit 3 拒絕
stale = build_request(package, sample, "OPT-" + uuid4().hex[:12])
stale["proposal"]["market_snapshot_id"] = "OTHER-SNAPSHOT"
r = review(stale)
assert r["review"]["required_action"] == "REBUILD_CONTEXT", r["review"]["required_action"]
(out / "stale.json").write_text(json.dumps(stale), encoding="utf-8")
(out / "stale-result.json").write_text(json.dumps(r), encoding="utf-8")
cli = subprocess.run([sys.executable, "-m", "strategy", "--policy", str(out / "policy.json"),
                      "--revise", str(out / "stale.json"), "--review", str(out / "stale-result.json"),
                      "--output", str(out / "never.json")], cwd=HERE, capture_output=True, text=True)
assert cli.returncode == 3 and "REBUILD_CONTEXT" in cli.stderr, (cli.returncode, cli.stderr)
assert not (out / "never.json").exists()
print("PASSED 資料問題拒絕修正")

# 3. 每一版都被打槍：到上限就停
maximum = package["calibration"]["max_review_attempts"]
request = overhedge(build_request(package, sample, "OPT-" + uuid4().hex[:12]))
for attempt in range(1, maximum + 1):
    result = review(request)
    assert result["review"]["decision"] == "REJECT" and result["review"]["review_attempt"] == attempt
    try:
        request = overhedge(revise(package, request, result))
    except RevisionRefused as exc:
        assert attempt == maximum and exc.action == "STOP_FOR_MANUAL_REVIEW", (attempt, exc.action)
        break
else:
    raise AssertionError("超過重算上限還在產生新版")
print(f"PASSED 第 {maximum} 次退回後停止")
