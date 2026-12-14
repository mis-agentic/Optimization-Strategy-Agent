"""避險最佳化：決定每個 (部位, 銀行) 要新增多少遠期。限制式參數全部讀自 Risk 的 policy_package。"""
from decimal import Decimal, ROUND_HALF_EVEN
from itertools import product
from math import ceil

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp

MARGIN = 1e-6  # Risk 比較時不給容差，所以求解時把每條限制往內縮一點


def solve(report, market, existing, package, diagnose=False):
    """回傳 (solve_status, 新增 legs)。成本 = 手續費 + 遠期相對即期的價差。

    diagnose=True 時不產生方案，改回傳 ("DIAGNOSIS", {規則代號: 超標量約當 TWD})。
    """
    lim = {k: float(v) for k, v in package["limits"].items() if k != "spot_shocks"}
    shocks = [float(s) for s in package["limits"]["spot_shocks"]]
    banks = package["proposal_contract"]["allowed_counterparties"]
    # 手續費一律照 Risk 發布的費率表，不能自己填
    schedule = package["proposal_contract"]["fee_schedule"]["entries"]
    fee_of = {e["counterparty_id"]: e["fee_twd"] for e in schedule if e["product"] == "deliverable_forward"}
    quotes = {q["currency"]: q for q in market["quotes"]}
    spot = {c: float(q["spot_twd"]) for c, q in quotes.items()}
    rows = [r for r in report["exposures"] if Decimal(r["net_exposure"]) != 0]
    if not rows:
        return "NO_ACTION", []

    D = {}
    for r in rows:
        c = r["currency"]
        D[c] = D.get(c, 0) + abs(float(r["net_exposure"])) * spot[c]
    D0 = sum(D.values())
    currencies = sorted(D)

    # 候選合約：30% D0 上限是「同部位＋同銀行」合計，拆單沒有用，每組最多一筆
    legs = []
    for r in rows:
        c = r["currency"]
        key = f'{r["entity_id"]}|{r["period"]}|{c}'
        rate = next(f["rate_twd"] for f in quotes[c]["forward_rates"] if f["period"] == r["period"])
        room = lim["max_hedge_ratio"] * abs(float(r["net_exposure"]))
        size = lim["max_single_contract_ratio"] * D0 / spot[c]
        buy = float(r["net_exposure"]) < 0
        for bank in banks:
            used = sum(float(h["notional"]) for h in existing
                       if h["exposure_key"] == key and h["counterparty_id"] == bank)
            # 診斷時放開上限，讓下面的限制式去記錄是哪一條超標
            top = (abs(float(r["net_exposure"])) if diagnose
                   else max(0.0, min(room, size - used)) * (1 - MARGIN))
            legs.append(dict(key=key, c=c, period=r["period"], bank=bank, rate=rate,
                             sign=1 if buy else -1, max=top, notional_room=(size - used) * (1 - MARGIN)))

    n = len(legs)  # 變數 = [本金 x (n 個), 是否開單 y (n 個)]
    rowsA, lo, hi, rules = [], [], [], []

    def add(x=None, y=None, low=-np.inf, high=np.inf, rule=None, unit=D0):
        rowsA.append(np.r_[x if x is not None else np.zeros(n), y if y is not None else np.zeros(n)])
        lo.append(low)
        hi.append(high)
        rules.append((rule, unit))  # rule=None 是模型本身的關係式，不可放寬

    def mask(test):
        return np.array([1.0 if test(leg) else 0.0 for leg in legs])

    S = np.array([spot[g["c"]] for g in legs])
    fees_y = np.array([float(fee_of[g["bank"]]) for g in legs])
    old_fee = sum(float(h["fee_twd"]) for h in existing)
    old_by = lambda f: sum(float(h["notional"]) * spot[h["currency"]] for h in existing if f(h))

    for i, g in enumerate(legs):  # x > 0 才需要 y = 1
        e = np.eye(n)[i]
        add(e, -g["max"] * e, high=0)
        add(e, high=g["notional_room"], rule="INT_CONTRACT_NOTIONAL", unit=D0 / spot[g["c"]])

    for r in rows:  # 單一部位避險上限
        key = f'{r["entity_id"]}|{r["period"]}|{r["currency"]}'
        old = sum(float(h["notional"]) for h in existing if h["exposure_key"] == key)
        cap = lim["max_hedge_ratio"] * abs(float(r["net_exposure"]))
        add(mask(lambda g: g["key"] == key), high=cap * (1 - MARGIN) - old,
            rule="INT_HEDGE_CAP", unit=D0 / spot[r["currency"]])

    residual_floor = {}  # 各幣別與整體剩餘曝險
    for c in currencies:
        rho = lim["base_currency_residual"] - lim["concentration_penalty"] * D[c] / D0
        need = D[c] - rho * D[c] - old_by(lambda h: h["currency"] == c)
        residual_floor[c] = need
        add(mask(lambda g: g["c"] == c) * S, low=need + MARGIN * D0, rule="INT_DYNAMIC_CURRENCY_RESIDUAL")
    need_total = D0 * (1 - lim["max_total_residual_ratio"]) - old_by(lambda h: True)
    add(S, low=need_total + MARGIN * D0, rule="INT_TOTAL_RESIDUAL")

    share = lim["max_counterparty_share"]  # 銀行集中度
    for bank in {*banks, *(h["counterparty_id"] for h in existing)}:
        add((mask(lambda g: g["bank"] == bank) - share) * S,
            high=share * old_by(lambda h: True) - old_by(lambda h: h["counterparty_id"] == bank) - MARGIN * D0,
            rule="INT_BANK_CONCENTRATION")

    add(y=fees_y, high=lim["max_fee_ratio"] * D0 - old_fee, rule="INT_FEE_BUDGET")

    # 壓力情境
    for combo in product(shocks, repeat=len(currencies)):
        q = dict(zip(currencies, combo))
        unit = np.array([g["sign"] * (spot[g["c"]] * (1 + q[g["c"]]) - float(g["rate"])) for g in legs])
        old_pnl = sum((1 if h["direction"] == "BUY_FOREIGN" else -1) * float(h["notional"])
                      * (spot[h["currency"]] * (1 + q[h["currency"]]) - float(h["forward_rate_twd"]))
                      for h in existing)
        under = sum(float(r["net_exposure"]) * spot[r["currency"]] * q[r["currency"]] for r in rows)
        add(unit, -fees_y, low=-lim["max_stress_loss_ratio"] * D0 * (1 - MARGIN) - under - old_pnl + old_fee,
            rule="INT_PORTFOLIO_STRESS")
        add(-unit, fees_y, high=lim["max_derivative_loss_ratio"] * D0 * (1 - MARGIN) + old_pnl - old_fee,
            rule="INT_DERIVATIVE_LOSSES")
        for i in range(n):  # 單筆合約損失
            e = np.eye(n)[i]
            add(-unit[i] * e, fees_y * e, high=lim["max_contract_loss_ratio"] * D0 * (1 - MARGIN),
                rule="INT_DERIVATIVE_LOSSES")

    unit_cost = np.array([g["sign"] * (float(g["rate"]) - spot[g["c"]]) for g in legs])
    if diagnose:
        return "DIAGNOSIS", _diagnose(np.array(rowsA), lo, hi, rules, legs, D0)
    res = milp(c=np.r_[unit_cost, fees_y], constraints=LinearConstraint(np.array(rowsA), lo, hi),
               integrality=np.r_[np.zeros(n), np.ones(n)],
               bounds=Bounds(0, np.r_[[g["max"] for g in legs], np.ones(n)]),
               options={"time_limit": 60})
    if res.status == 2:
        return "INFEASIBLE", []
    if res.x is None:
        raise RuntimeError("求解器未找到解：" + res.message)

    out = []
    for i, (g, x) in enumerate(zip(legs, res.x[:n])):
        notional = Decimal(str(x)).quantize(Decimal("0.0001"), ROUND_HALF_EVEN)
        if res.x[n + i] > 0.5 and notional > 0:
            out.append({"trade_id": f"OPT-{len(out) + 1:03d}", "exposure_key": g["key"],
                        "product": "deliverable_forward", "currency": g["c"], "period": g["period"],
                        "direction": "BUY_FOREIGN" if g["sign"] == 1 else "SELL_FOREIGN",
                        "notional": str(notional), "forward_rate_twd": g["rate"],
                        "fee_twd": fee_of[g["bank"]], "counterparty_id": g["bank"]})
    return ("OPTIMAL" if res.status == 0 else "FEASIBLE"), out


def _diagnose(A, lo, hi, rules, legs, D0):
    """無解時：允許各條內規超標，找「總超標量最小」的解，回報仍超標的規則。

    這只是其中一種放寬方式，用來說明原因，不能當成避險方案送出。
    """
    n = len(legs)
    soft = [i for i, (rule, _) in enumerate(rules) if rule]
    slack = np.zeros((len(rules), len(soft)))
    for k, i in enumerate(soft):
        unit = rules[i][1]
        slack[i, k] = unit if np.isfinite(lo[i]) else -unit  # 下限往下放、上限往上放
    res = milp(c=np.r_[np.zeros(2 * n), np.ones(len(soft))],
               constraints=LinearConstraint(np.hstack([A, slack]), lo, hi),
               integrality=np.r_[np.zeros(n), np.ones(n), np.zeros(len(soft))],
               bounds=Bounds(0, np.r_[[g["max"] for g in legs], np.ones(n), np.full(len(soft), np.inf)]),
               options={"time_limit": 60})
    if res.x is None:
        return {}
    over = {}
    for k, i in enumerate(soft):
        amount = res.x[2 * n + k] * D0
        if amount > 1:  # 小於 1 TWD 視為數值誤差
            over[rules[i][0]] = max(over.get(rules[i][0], 0), round(amount))
    return over
