"""無解診斷：遠期價差過大時應回 INFEASIBLE 並指出規則。執行：python tests/test_infeasible.py"""
import copy
import json
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).resolve().parent.parent
RISK = HERE.parent / "Risk_agent"
sys.path.insert(0, str(HERE))
from strategy.__main__ import build_request  # noqa: E402

out = RISK / "artifacts" / "opt-infeasible" / uuid4().hex[:8]


def run(*args):
    subprocess.run([sys.executable, *args], cwd=RISK, check=True, capture_output=True)


def load(name):
    return json.loads((out / name).read_text(encoding="utf-8"))


run("-m", "risk_agent", "publish-rules", "--mode", "offline", "--output", str(out / "policy.json"))
run("scripts/build_v3_examples.py", "--policy-package", str(out / "policy.json"), "--output", str(out / "sample.json"))
package, sample = load("policy.json"), load("sample.json")

normal = build_request(package, sample, "OPT-" + uuid4().hex[:12])["proposal"]
assert normal["solve_status"] == "OPTIMAL" and normal["conflict_rule_ids"] == []

bad = copy.deepcopy(sample)
for quote in bad["market"]["quotes"]:  # 讓每個遠期匯率都很不利
    spot = float(quote["spot_twd"])
    for row in bad["erp_context"]["report"]["exposures"]:
        if row["currency"] == quote["currency"]:
            factor = 1.3 if float(row["net_exposure"]) < 0 else 0.7
            for forward in quote["forward_rates"]:
                if forward["period"] == row["period"]:
                    forward["rate_twd"] = f"{spot * factor:.6f}"
proposal = build_request(package, bad, "OPT-" + uuid4().hex[:12])["proposal"]
assert proposal["solve_status"] == "INFEASIBLE" and proposal["legs"] == []
assert proposal["conflict_rule_ids"]
print("PASSED", proposal["conflict_rule_ids"])
