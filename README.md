# Optimization-Strategy-Agent

讀 Risk 的 `policy_package` 與 ERP／市場／庫存資料，用 SciPy MILP 求出遠期避險組合，輸出 `v3_review_request`。

## 執行
與 `Risk_agent` 放同一層。

    pip install -r requirements.txt
    pip install -r ../Risk_agent/requirements-dev.txt
    python tests/e2e_risk.py      # 發布規範 -> 求解 -> Risk offline 審查

單獨求解（input.json 需含 erp_context、market、inventory）：

    python -m strategy --policy policy.json --input input.json --output request.json

被 Risk 退回後升版重算（同案、版本 +1、收緊被退回規則的上限）：

    python -m strategy --policy policy.json --revise request.json --review result.json --output request-v2.json

只有 Risk 回 `required_action=REOPTIMIZE` 才會產生新版；`REBUILD_CONTEXT`（資料過期、範圍不符）、
需人工審查或已達 `calibration.max_review_attempts` 時以 exit 3 拒絕，請依 required_action 往上游處理。
測試：`python tests/test_revise.py`

## MCP
`python mcp_server.py` 以 stdio 提供工具：
- `solve_hedge`（參數：policy_package、data、case_id、version）
- `revise_hedge`（參數：policy_package、previous_request、review_result）：不能修正時回 `{"status": "REFUSED", ...}`

測試：`python tests/test_mcp.py`

## 模型
- 變數：每個 (部位, 銀行) 的新增遠期本金，以及是否開單
- 目標：最小化手續費＋遠期相對即期的價差（有利價差會使避險量往上限靠）
- 限制：Risk 的 8 項內規，參數與手續費率讀自 policy_package

## 無解時
回傳 INFEASIBLE，並在 `conflict_rule_ids` 填入衝突的規則（以總超標量最小的放寬方式判斷，僅供診斷）。

## 退回後的修正
被退回的規則對應到 `limits` 的上限參數（見 `strategy/revise.py` 的 `RULE_LIMITS`），每多退回一輪往內縮 0.1%
再求解；手續費、交易 ID 這類問題重新求解就會照 Risk 費率表產生，不另外收緊。
收緊後的包只給求解器用，送審的 policy_hash 仍是 Risk 發布的原包。

## 尚未完成
- 串接真實 ERP／外匯代理，以及 HTTP API
