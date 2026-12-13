# Optimization-Strategy-Agent

讀 Risk 的 `policy_package` 與 ERP／市場／庫存資料，用 SciPy MILP 求出遠期避險組合，輸出 `v3_review_request`。

## 執行
與 `Risk_agent` 放同一層。

    pip install -r requirements.txt
    pip install -r ../Risk_agent/requirements-dev.txt
    python tests/e2e_risk.py      # 發布規範 -> 求解 -> Risk offline 審查

單獨求解（input.json 需含 erp_context、market、inventory）：

    python -m strategy --policy policy.json --input input.json --output request.json

## 模型
- 變數：每個 (部位, 銀行) 的新增遠期本金，以及是否開單
- 目標：最小化手續費＋遠期相對即期的價差（有利價差會使避險量往上限靠）
- 限制：Risk 的 8 項內規，參數讀自 policy_package

## 尚未完成
- 手續費固定用 demo 值 500 TWD／筆，資料來源待定
- 被 REJECT 後的自動修正與升版
- 串接真實 ERP／外匯代理，以及 HTTP API
- INFEASIBLE 時指出是哪條限制衝突（conflict_rule_ids 目前為空）
