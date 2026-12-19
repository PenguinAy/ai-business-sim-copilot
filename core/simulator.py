# -*- coding: utf-8 -*-
"""Multi-round forward sandbox simulator (12/24/N rounds) + Monte Carlo evaluation."""
import copy
import math
import random
import time
from typing import Any, Dict, List, Optional, Tuple

from .global_reader import load_rules_db

STRATEGY_CATALOG: Dict[str, Dict[str, Any]] = {
    "shell_steady": {
        "id": "shell_steady",
        "name": "人型外壳三线复利流",
        "tag": "零研发 · 12月冲刺50万+王牌",
        "best_horizon": "12轮首选",
        "summary": "R1锁1%创业贷50万并开建双大型外壳线，零研发零等待满产人型外壳(202)，R5/R6升Lv.3上第3线配合3/9月AF低价铁路囤料，稳冲净赚50万+。",
    },
    "hub_leverage": {
        "id": "hub_leverage",
        "name": "外壳造血转大中枢冲刺流",
        "tag": "低息杠杆 · 高毛利中枢",
        "best_horizon": "12~24轮进阶",
        "summary": "前期双大型外壳线高速造血保底，R3起补研发并开拓中枢代工市场，Lv.3切入大型中枢线(203)拉升单台毛利天花板。",
    },
    "dual_upgrade": {
        "id": "dual_upgrade",
        "name": "外壳造血 → 机器人组装跃迁流",
        "tag": "24轮长局天花板",
        "best_horizon": "24轮首选",
        "summary": "前期双大型外壳线赚足现金流，同步推进研发与市场链，Lv.3解锁机器人代销市场与组装线，实现中后程高客单价复利跃迁。",
    },
    "seasonal_arbitrage": {
        "id": "seasonal_arbitrage",
        "name": "3/9月低价囤料 + 招投标套利流",
        "tag": "AF窗口 · 铁路囤料 · 标书溢价",
        "best_horizon": "12~24轮高利",
        "summary": "双/三线大型外壳(202)为现金底座，精准卡3/9月AF低价窗口铁路备货2.5倍+招投标溢价议价，把净利率拉到极致。",
    },
    "hybrid_ec": {
        "id": "hybrid_ec",
        "name": "B2B主攻 + 电商清尾流",
        "tag": "全渠道 · 零积压",
        "best_horizon": "12~24轮清库",
        "summary": "双大型外壳线B2B满负荷交单，利用淘淘网(无证)快速消化富余半成品与临近终局尾货，资金周转更稳。",
    },
    "baseline_builtin_ai": {
        "id": "baseline_builtin_ai",
        "name": "对照组：平台内置静态 AI",
        "tag": "基线参照",
        "best_horizon": "对照组",
        "summary": "复现平台自带静态阈值 AI 行为：缺钱时才借 3% 临时贷、不利用铁路/季节特价囤货、无多线扩容与收官控制。",
    },
}


def make_preset_state(scene: str = "r1_standard") -> Dict[str, Any]:
    """Create a normalized GlobalState preset for R1 opening or demo_r2 R2 live-case demo."""
    db = load_rules_db()
    inv = {
        gid: {
            "id": gid, "name": g["name"], "store": 0, "on_route": 0,
            "on_next_route": 0, "not_input": 0, "delivery": 0, "al_material": 0, "in_product": 0,
        }
        for gid, g in db["goods"].items()
    }
    mkts = {
        m["id"]: {
            "market_id": m["id"], "name": m["name"],
            "state": 3 if m["id"] == "20001" else 0,
            "dev_time": 1 if m["id"] == "20001" else 0,
            "share": 0.0, "friendly": 0.0,
        }
        for m in db["markets"]
    }
    workshops = [
        {"workshop_id": i, "state": 0 if i == 1 else -1, "state_label": "空置中" if i == 1 else "未开放",
         "equipment_id": None, "equipment_name": None, "goods_id": None, "construct_period": 0, "product_period": 0, "proficiency": 0}
        for i in range(1, 6)
    ]
    by_role = {
        str(e["id"]): {
            "role_id": str(e["id"]), "role_name": e["role_name"],
            "active": 0, "idle": 0, "busy": 0, "pending_next_round": 0, "monthly_wage": e["monthly_wage"],
        }
        for e in db["employees"]
    }
    skills = {
        did: {"id": did, "name": node["name"], "kind": node["kind"], "lv": 0, "required": node["rounds_needed"], "completed": False}
        for did, node in db["development_tree"].items()
    }
    ec_shops = {ec["id"]: {"ecid": int(ec["id"]), "state": 0, "hot": 0} for ec in db["ec_platforms"]}
    store_areas = {a["id"]: {"areaid": int(a["id"]), "shopnum": 0} for a in db["retail_areas"]}

    base = {
        "captured_at": int(time.time() * 1000),
        "company": {
            "id": 10001, "name": "标准模拟企业(第1期)" if scene == "r1_standard" else "实战演示企业(第2期)",
            "period": 1, "month_of_year": 1, "level": 1, "cash": 500000.0, "start_money": 500000.0,
            "glory": 0, "max_staff": 4, "max_workshops": 1,
            "warehouse_capacity": 6000, "warehouse_used": 0, "warehouse_free": 6000,
            "completed_orders_count": 0, "completed_tenders_count": 0, "completed_tech_count": 0,
        },
        "staff": {"by_role": by_role, "total_active": 0, "total_pending": 0, "total_wage_per_month": 0.0},
        "workshops": workshops,
        "inventory": inv,
        "markets": mkts,
        "orders": [],
        "tenders": [],
        "skills": skills,
        "completed_skill_ids": [],
        "loans": {"active": [], "used_principal": 0.0, "remaining_quota": 500000.0},
        "ec_shops": ec_shops,
        "store_areas": store_areas,
        "market_ads": [], "ad_rd_levels": [], "product_tasks": [], "product_plans": [], "suppliers": [],
    }

    if scene == "demo_r2":
        base["company"]["period"] = 2
        base["company"]["month_of_year"] = 2
        base["company"]["cash"] = 459000.0
        for rid in ("1", "3", "4", "5"):
            by_role[rid]["active"] = 1
            by_role[rid]["idle"] = 1
        base["staff"]["total_active"] = 4
        base["staff"]["total_wage_per_month"] = 24000.0
        base["orders"] = [
            {"db_id": 1218854, "order_no": "A098271", "client_name": "发霆机械公司", "market_id": "20001", "is_tender": False,
             "period": 2, "end_period": 3, "state": 0, "state_label": "待接取", "payway": "20%,50%,30%", "break_money": 44923.2,
             "order_price": 112308.0, "total_qty": 2674,
             "items": [{"goods_id": "201", "name": "圆形外壳", "qty": 2674, "unit_price": 42.0, "amount": 112308.0, "ref_buy_price": 37.0}]},
            {"db_id": 1218853, "order_no": "A046873", "client_name": "维达科技公司", "market_id": "20001", "is_tender": False,
             "period": 2, "end_period": 4, "state": 0, "state_label": "待接取", "payway": "10%,40%,50%", "break_money": 49932.4,
             "order_price": 249662.0, "total_qty": 3624,
             "items": [
                 {"goods_id": "201", "name": "圆形外壳", "qty": 1918, "unit_price": 43.0, "amount": 82474.0, "ref_buy_price": 37.0},
                 {"goods_id": "202", "name": "人型外壳", "qty": 1706, "unit_price": 98.0, "amount": 167188.0, "ref_buy_price": 84.0},
             ]},
            {"db_id": 1218852, "order_no": "A010647", "client_name": "翔永电子厂", "market_id": "20001", "is_tender": False,
             "period": 2, "end_period": 4, "state": 0, "state_label": "待接取", "payway": "10%,40%,50%", "break_money": 16826.4,
             "order_price": 84132.0, "total_qty": 2052,
             "items": [{"goods_id": "201", "name": "圆形外壳", "qty": 2052, "unit_price": 41.0, "amount": 84132.0, "ref_buy_price": 37.0}]},
            {"db_id": 1218850, "order_no": "A022823", "client_name": "弘欣电子厂", "market_id": "20001", "is_tender": False,
             "period": 2, "end_period": 4, "state": 0, "state_label": "待接取", "payway": "10%,40%,50%", "break_money": 25411.8,
             "order_price": 127059.0, "total_qty": 3099,
             "items": [{"goods_id": "201", "name": "圆形外壳", "qty": 3099, "unit_price": 41.0, "amount": 127059.0, "ref_buy_price": 37.0}]},
            {"db_id": 1218848, "order_no": "A095662", "client_name": "高营电子厂", "market_id": "20001", "is_tender": False,
             "period": 2, "end_period": 4, "state": 0, "state_label": "待接取", "payway": "30%,30%,40%", "break_money": 60024.0,
             "order_price": 100040.0, "total_qty": 2501,
             "items": [{"goods_id": "201", "name": "圆形外壳", "qty": 2501, "unit_price": 40.0, "amount": 100040.0, "ref_buy_price": 37.0}]},
        ]
        base["tenders"] = [
            {"db_id": 1218847, "order_no": "A013230", "client_name": "兴钟电子2", "market_id": "20002", "is_tender": True,
             "period": 2, "end_period": 6, "state": 0, "state_label": "待接取", "payway": "25%,50%,25%", "break_money": 209000.0,
             "order_price": 418000.0, "total_qty": 1000,
             "items": [{"goods_id": "204", "name": "娱乐中枢", "qty": 1000, "unit_price": 418.0, "amount": 418000.0, "ref_buy_price": 337.0}]},
            {"db_id": 1218849, "order_no": "A095835", "client_name": "通信电子2", "market_id": "20004", "is_tender": True,
             "period": 2, "end_period": 6, "state": 0, "state_label": "待接取", "payway": "20%,50%,30%", "break_money": 58800.0,
             "order_price": 147000.0, "total_qty": 3500,
             "items": [{"goods_id": "201", "name": "圆形外壳", "qty": 3500, "unit_price": 42.0, "amount": 147000.0, "ref_buy_price": 37.0}]},
            {"db_id": 1218851, "order_no": "A041172", "client_name": "万邦电子3", "market_id": "20006", "is_tender": True,
             "period": 2, "end_period": 6, "state": 0, "state_label": "待接取", "payway": "30%,40%,30%", "break_money": 684000.0,
             "order_price": 1140000.0, "total_qty": 1200,
             "items": [{"goods_id": "302", "name": "娱乐机器人", "qty": 1200, "unit_price": 950.0, "amount": 1140000.0, "ref_buy_price": 706.0}]},
        ]
    return base


def _build_price_tables(db: Dict[str, Any]) -> Tuple[Dict[str, float], Dict[str, float], Dict[str, float]]:
    reg_mat: Dict[str, float] = {}
    af_mat: Dict[str, float] = {}
    nanyang_semi: Dict[str, float] = {}
    for s in db["suppliers"]:
        for it in s["tiers"].get("1", []):
            iid = it["item_id"]
            p = float(it["unit_price"])
            if s["is_all_year"]:
                if iid not in reg_mat or p < reg_mat[iid]:
                    reg_mat[iid] = p
            elif s["id"] == "50":
                af_mat[iid] = p
            elif s["id"] == "60":
                nanyang_semi[iid] = p
    return reg_mat, af_mat, nanyang_semi


def _calc_freight(db: Dict[str, Any], logistics_id: int, goods_value: float) -> Tuple[float, int]:
    all_l = db["logistics"]["procurement"] + db["logistics"]["sales_delivery"]
    row = next((x for x in all_l if x["id"] == logistics_id), None)
    if not row:
        return 0.0, 1
    cost = math.floor(row["base_price"] + goods_value * row["insurance_rate_pct"] / 100.0)
    return float(cost), int(row["delay_months"])


def _best_sell_price(
    db: Dict[str, Any],
    goods_id: str,
    open_markets: set,
    mkt_factor: float = 1.0,
    cherry_pick: bool = False,
) -> float:
    best = float(db["goods"][goods_id]["ref_sell_price"])
    for m in db["markets"]:
        if m["id"] not in open_markets:
            continue
        for p in m["products"]:
            if p["goods_id"] == goods_id:
                if cherry_pick:
                    # Picking top-margin orders among 4-6 live market orders (75th pct)
                    val = p["price_min"] + 0.75 * (p["price_max"] - p["price_min"])
                else:
                    val = (p["price_min"] + p["price_max"]) / 2.0
                if val > best:
                    best = val
    return round(best * mkt_factor, 2)


def _line_formula(db: Dict[str, Any], eq_id: str, goods_id: str) -> Optional[Dict[str, Any]]:
    return next((f for f in db["formulas"] if f["equipment_id"] == eq_id and f["goods_id"] == goods_id), None)


def _target_plan_for_strategy(strategy_id: str, total_rounds: int) -> Dict[str, Any]:
    """Return strategic target blueprint tuned to strategy_id and horizon."""
    is_long = total_rounds >= 18
    if strategy_id == "shell_steady":
        return {
            "primary_lines": ["102", "102", "102"],
            "products_by_slot": ["202", "202", "202"],
            "target_level": 3,
            "target_markets": ["20001"],
            "target_skills": [],
            "use_startup_loan": 500000.0,
            "use_comm_loan": 0.0,
            "use_rail": True,
            "use_seasonal": True,
            "use_ec": False,
            "use_ad": False,
            "negotiate": True,
            "tender_bonus": 0.0,
            "rd_target": 0,
            "rd_start_round": 1,
            "sales_target": 1,
            "ec_target": 0,
            "min_cash_reserve": 35000.0,
            "allow_multi_build_r1": True,
            "use_bulk_discount": True,
        }
    if strategy_id == "hub_leverage":
        return {
            "primary_lines": ["102", "102", "104", "104"] if is_long else ["102", "102", "104"],
            "products_by_slot": ["202", "202", "203", "203"] if is_long else ["202", "202", "203"],
            "target_level": 4 if is_long else 3,
            "target_markets": ["20001", "20002"],
            "target_skills": ["201", "202"],
            "use_startup_loan": 500000.0,
            "use_comm_loan": 150000.0 if is_long else 0.0,
            "use_rail": True,
            "use_seasonal": True,
            "use_ec": False,
            "use_ad": False,
            "negotiate": True,
            "tender_bonus": 0.0,
            "rd_target": 2,
            "rd_start_round": 3,
            "sales_target": 1,
            "ec_target": 0,
            "min_cash_reserve": 40000.0,
            "allow_multi_build_r1": True,
            "use_bulk_discount": True,
        }
    if strategy_id == "dual_upgrade":
        return {
            "primary_lines": ["102", "102", "105"],
            "products_by_slot": ["202", "202", "301"],
            "target_level": 3,
            "target_markets": ["20001", "20002", "20003"],
            "target_skills": ["206", "207"],
            "use_startup_loan": 500000.0,
            "use_comm_loan": 0.0,
            "use_rail": True,
            "use_seasonal": True,
            "use_ec": False,
            "use_ad": False,
            "negotiate": True,
            "tender_bonus": 0.0,
            "rd_target": 2,
            "rd_start_round": 2,
            "sales_target": 2,
            "ec_target": 0,
            "min_cash_reserve": 40000.0,
            "allow_multi_build_r1": True,
            "use_bulk_discount": True,
        }
    if strategy_id == "seasonal_arbitrage":
        return {
            "primary_lines": ["102", "102", "102"],
            "products_by_slot": ["202", "202", "202"],
            "target_level": 3,
            "target_markets": ["20001"],
            "target_skills": [],
            "use_startup_loan": 500000.0,
            "use_comm_loan": 0.0,
            "use_rail": True,
            "use_seasonal": True,
            "use_ec": False,
            "use_ad": False,
            "negotiate": True,
            "tender_bonus": 0.03,
            "rd_target": 0,
            "rd_start_round": 1,
            "sales_target": 1,
            "ec_target": 0,
            "min_cash_reserve": 35000.0,
            "allow_multi_build_r1": True,
            "use_bulk_discount": True,
        }
    if strategy_id == "hybrid_ec":
        return {
            "primary_lines": ["102", "102", "102"] if is_long else ["102", "102"],
            "products_by_slot": ["202", "202", "202"] if is_long else ["202", "202"],
            "target_level": 3 if is_long else 2,
            "target_markets": ["20001"],
            "target_skills": [],
            "use_startup_loan": 300000.0,
            "use_comm_loan": 0.0,
            "use_rail": True,
            "use_seasonal": True,
            "use_ec": True,
            "use_ad": False,
            "negotiate": True,
            "tender_bonus": 0.0,
            "rd_target": 0,
            "rd_start_round": 1,
            "sales_target": 1,
            "ec_target": 1,
            "min_cash_reserve": 35000.0,
            "allow_multi_build_r1": True,
            "use_bulk_discount": True,
        }
    return {
        "primary_lines": ["101"],
        "products_by_slot": ["201"],
        "target_level": 1,
        "target_markets": ["20001"],
        "target_skills": [],
        "use_startup_loan": 0.0,
        "use_comm_loan": 0.0,
        "use_rail": False,
        "use_seasonal": False,
        "use_ec": False,
        "use_ad": False,
        "negotiate": False,
        "tender_bonus": 0.0,
        "rd_target": 0,
        "rd_start_round": 1,
        "sales_target": 1,
        "ec_target": 0,
        "min_cash_reserve": 25000.0,
        "allow_multi_build_r1": False,
        "use_bulk_discount": False,
    }


def simulate_strategy(
    initial_state: Dict[str, Any],
    strategy_id: str,
    total_rounds: int = 12,
    rng: Optional[random.Random] = None,
    volatility: float = 0.0,
    custom_blueprint: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Forward simulate enterprise state from current period to total_rounds."""
    db = load_rules_db()
    bp = dict(custom_blueprint) if custom_blueprint is not None else _target_plan_for_strategy(strategy_id, total_rounds)
    reg_mat, af_mat, nanyang_semi = _build_price_tables(db)
    is_baseline = (strategy_id == "baseline_builtin_ai") and (custom_blueprint is None)

    comp0 = initial_state["company"]
    start_period = max(1, int(comp0.get("period", 1)))
    if total_rounds < start_period:
        total_rounds = start_period + 1

    cash = float(comp0.get("cash", 500000.0))
    lv = int(comp0.get("level", 1))
    glory = int(comp0.get("glory", 0))
    completed_orders = int(comp0.get("completed_orders_count", 0))
    cum_revenue = 0.0
    cum_expense = 0.0
    tax_paid = 0.0
    bankrupt = False
    min_cash = cash
    min_cash_round = start_period
    stranded_tail = 0.0

    # Bug E fix: compute initial_net_assets accurately from initial_state
    init_eq_salvage = sum(
        float(db["equipment"][str(w["equipment_id"])]["sell_refund"])
        for w in initial_state.get("workshops", [])
        if w.get("equipment_id") and str(w["equipment_id"]) in db["equipment"]
    )
    init_inv_val = sum(
        int(v.get("store", 0)) * float(db["goods"][gid]["ref_buy_price"]) * 0.6
        for gid, v in initial_state.get("inventory", {}).items()
        if gid in db["goods"] and int(v.get("store", 0)) > 0
    )
    init_loan_p = sum(float(ln.get("principal", 0.0)) for ln in initial_state.get("loans", {}).get("active", []))
    initial_net_assets = round(cash + init_eq_salvage + init_inv_val - init_loan_p, 0)

    # Bug A fix: semi-finished items consumed as BOM by any planned/active robot line
    bom_reserved_semi: set = set()
    for slot_idx_b, eq_id_b in enumerate(bp.get("primary_lines", [])):
        gid_b = bp["products_by_slot"][min(slot_idx_b, len(bp["products_by_slot"]) - 1)]
        if gid_b in ("301", "302", "303"):
            fm_b = _line_formula(db, eq_id_b, gid_b)
            if fm_b:
                for m_b in fm_b["materials_per_unit"]:
                    if m_b["item_id"].startswith("2"):
                        bom_reserved_semi.add(m_b["item_id"])

    expand_map = {r["level"]: r for r in db["company_expand"]}
    wh_cap = expand_map[lv]["effects"]["warehouse_capacity"]
    max_staff = expand_map[lv]["effects"]["max_staff"]

    # Staff tracking: role -> active count, plus pending arrivals [(arrive_round, role, count)]
    staff_active = {
        rid: int(initial_state["staff"]["by_role"].get(rid, {}).get("active", 0))
        for rid in ("1", "3", "4", "5")
    }
    staff_pending: List[Tuple[int, str, int]] = []
    for rid in ("1", "3", "4", "5"):
        pend = int(initial_state["staff"]["by_role"].get(rid, {}).get("pending_next_round", 0))
        if pend > 0:
            staff_pending.append((start_period + 1, rid, pend))

    # Workshops: list of dicts
    ws_list = []
    for w in copy.deepcopy(initial_state.get("workshops", [])):
        ws_list.append({
            "workshop_id": w["workshop_id"],
            "state": int(w["state"]),
            "equipment_id": w.get("equipment_id"),
            "ready_round": start_period + 1 if int(w["state"]) == 1 else start_period,
            "producing_gid": None,
            "producing_qty": 0,
            "finish_round": 0,
        })

    # Inventory & in-transit shipments: [(arrive_round, gid, qty)]
    inv: Dict[str, int] = {gid: int(v.get("store", 0)) for gid, v in initial_state.get("inventory", {}).items()}
    in_transit: List[Tuple[int, str, int]] = []
    for gid, v in initial_state.get("inventory", {}).items():
        if int(v.get("on_route", 0)) > 0:
            in_transit.append((start_period + 1, gid, int(v["on_route"])))
        if int(v.get("on_next_route", 0)) > 0:
            in_transit.append((start_period + 2, gid, int(v["on_next_route"])))

    # Markets & skills & EC & ads
    open_markets = {mid for mid, m in initial_state.get("markets", {}).items() if int(m.get("state", 0)) == 3}
    mkt_progress: Dict[str, int] = {
        mid: int(m.get("dev_time", 0)) for mid, m in initial_state.get("markets", {}).items()
    }
    done_skills = set(initial_state.get("completed_skill_ids", []))
    skill_progress: Dict[str, int] = {
        sid: int(s.get("lv", 0)) for sid, s in initial_state.get("skills", {}).items()
    }
    ec_open = any(int(e.get("state", 0)) != 0 for e in initial_state.get("ec_shops", {}).values())
    ad_active_until = 0

    # Receivables (tail payments) & loans
    tail_receivables: List[Tuple[int, float]] = []
    downpaid_qty: Dict[str, int] = {}
    loans: List[Dict[str, Any]] = copy.deepcopy(initial_state.get("loans", {}).get("active", []))

    milestones: List[str] = []
    trajectory: List[Dict[str, Any]] = []

    def _inv_total() -> int:
        return sum(max(0, q) for q in inv.values())

    def _loan_used() -> float:
        return sum(float(ln["principal"]) for ln in loans if int(ln.get("type", 3)) != 4)

    for r in range(start_period, total_rounds + 1):
        moy = ((r - 1) % 12) + 1
        mkt_shock = 1.0 + (rng.uniform(-volatility, volatility) if (rng and volatility > 0) else 0.0)
        mat_shock = 1.0 + (rng.uniform(-volatility * 0.6, volatility * 0.6) if (rng and volatility > 0) else 0.0)

        # 1. Start-of-round arrivals & settlements (for rounds > start_period, or pending at r)
        for arr_r, rid, cnt in list(staff_pending):
            if arr_r <= r:
                staff_active[rid] = staff_active.get(rid, 0) + cnt
                staff_pending.remove((arr_r, rid, cnt))

        for w in ws_list:
            if w["state"] == 1 and w["ready_round"] <= r:
                w["state"] = 2
            if w["state"] == 3 and w["finish_round"] == r and w["producing_qty"] > 0:
                gid = w["producing_gid"]
                qty = w["producing_qty"]
                free_wh = max(0, wh_cap - _inv_total())
                accepted = min(qty, free_wh) if not is_baseline else (qty if qty <= free_wh else 0)
                if accepted > 0:
                    inv[gid] = inv.get(gid, 0) + accepted
                    w["producing_qty"] = 0
                w["state"] = 2

        for tup in list(in_transit):
            arr_r, gid, qty = tup
            if arr_r <= r:
                free_wh = max(0, wh_cap - _inv_total())
                if qty <= free_wh:
                    inv[gid] = inv.get(gid, 0) + qty
                    in_transit.remove(tup)
                # Otherwise leave in_transit for post-delivery inbound pass (10c) right after finished goods ship out!

        # Tail collections
        for tr in list(tail_receivables):
            due_r, amt = tr
            if due_r == r:
                tax = amt * 0.03
                cash += (amt - tax)
                cum_revenue += amt
                cum_expense += tax
                tail_receivables.remove(tr)

        # Loan maturity
        for ln in list(loans):
            if int(ln.get("end_period", 999)) == r:
                repay = float(ln.get("repay_total", ln["principal"]))
                cash -= repay
                cum_expense += max(0.0, repay - float(ln["principal"]))
                loans.remove(ln)

        # Monthly fixed costs, staff wages, line maintenance
        fixed_cost = float(expand_map[lv]["effects"]["fixed_cost"])
        wage_cost = sum(
            staff_active[e["id"]] * float(e["monthly_wage"])
            for e in db["employees"]
        )
        maint_cost = 0.0
        for w in ws_list:
            if w["equipment_id"] and w["state"] in (2, 3):
                eq = db["equipment"][w["equipment_id"]]
                maint_cost += float(eq["base_monthly_maintenance"])
        ad_cost = 7400.0 if r <= ad_active_until else 0.0
        monthly_overhead = fixed_cost + wage_cost + maint_cost + ad_cost
        cash -= monthly_overhead
        cum_expense += monthly_overhead

        # Quarterly income tax (at rounds divisible by 3)
        if r % 3 == 0:
            taxable = max(0.0, (cum_revenue - cum_expense) * 0.25)
            due_tax = max(0.0, taxable - tax_paid)
            if due_tax > 0:
                cash -= due_tax
                tax_paid += due_tax

        if cash < min_cash:
            min_cash = cash
            min_cash_round = r
        if cash <= 0:
            bankrupt = True

        # 2. Loans (proactive low-cost for self-developed; reactive 3% temp loan for baseline)
        quota_left = max(0.0, 500000.0 - _loan_used())
        if not is_baseline:
            if r <= 2 and bp["use_startup_loan"] > 0 and _loan_used() < bp["use_startup_loan"] and quota_left > 0:
                take = min(quota_left, bp["use_startup_loan"] - _loan_used(), 500000.0)
                if take >= 100000:
                    dur = 15
                    repay = take * (1.0 + 0.01 * dur)
                    loans.append({"type": 1, "principal": take, "repay_total": repay, "start_period": r, "end_period": r + dur})
                    cash += take
                    milestones.append(f"R{r} 申请1%创业贷 ¥{int(take/10000)}万({dur}个月)")
            else:
                due_soon = sum(float(ln["repay_total"]) for ln in loans if 0 < int(ln["end_period"]) - r <= 3)
                if moy in (3, 9) and bp["use_comm_loan"] > 0 and (cash < 180000 or cash < due_soon + 40000) and quota_left >= 100000 and (total_rounds - r) >= 4:
                    take = min(quota_left, max(bp["use_comm_loan"], due_soon + 150000 - cash))
                    take = math.floor(take / 10000.0) * 10000.0
                    if take >= 100000:
                        dur = min(8, total_rounds - r)
                        repay = take * (1.0 + 0.02 * dur)
                        loans.append({"type": 2, "principal": take, "repay_total": repay, "start_period": r, "end_period": r + dur})
                        cash += take
                        milestones.append(f"R{r} 趁{moy}月窗口申2%商业贷 ¥{int(take/10000)}万")
                elif cash < 75000 and quota_left >= 100000 and (total_rounds - r) >= 3:
                    # Emergency bridge to avoid factory shutdown!
                    take = min(quota_left, 150000.0)
                    dur = min(4, total_rounds - r)
                    repay = take * (1.0 + 0.03 * dur)
                    loans.append({"type": 3, "principal": take, "repay_total": repay, "start_period": r, "end_period": r + dur})
                    cash += take
        else:
            if cash < 80000 and quota_left >= 100000:
                take = min(quota_left, 150000.0)
                dur = 4
                repay = take * (1.0 + 0.03 * dur)
                loans.append({"type": 3, "principal": take, "repay_total": repay, "start_period": r, "end_period": r + dur})
                cash += take

        # Sinking fund reserve for loans maturing within 3 rounds (keep enough to pay loan + next batch BOM!)
        sinking_reserve = 0.0
        if not is_baseline:
            for ln in loans:
                rounds_to_due = int(ln["end_period"]) - r
                if 1 <= rounds_to_due <= 3:
                    repay = float(ln.get("repay_total", ln["principal"]))
                    sinking_reserve += repay * ((4 - rounds_to_due) / 3.0)

        # 3. Company expand (unlock warehouse/staff/workshops; skip if loan sinking reserve needed)
        if lv < bp["target_level"] and (total_rounds - r) >= 5 and sinking_reserve == 0:
            nxt = expand_map[lv + 1]
            ok_cond = True
            for cond in nxt["conditions"]:
                val = {"r_money": cash, "glory": glory, "recent_3y_completed_orders": completed_orders}.get(cond["field"], 0)
                if val < cond["min_value"]:
                    ok_cond = False
            exp_cost = float(nxt["expand_cost"])
            min_buf = 180000.0 if (lv == 1 and bp["use_startup_loan"] == 0) else 100000.0
            if ok_cond and cash >= exp_cost + min_buf:
                cash -= exp_cost
                cum_expense += exp_cost
                lv += 1
                wh_cap = nxt["effects"]["warehouse_capacity"]
                max_staff = nxt["effects"]["max_staff"]
                for w in ws_list:
                    if w["workshop_id"] <= lv and w["state"] == -1:
                        w["state"] = 0
                milestones.append(f"R{r} 升级公司至 Lv.{lv}（库容{wh_cap}/车间{lv}个）")

        # 4. Build production lines in unlocked empty workshops (up to 2 slots in R1 when allowed!)
        max_build_now = 2 if (r == start_period and bp.get("allow_multi_build_r1")) else 1
        built_this_round = 0
        for idx_slot, eq_id in enumerate(bp["primary_lines"]):
            if (total_rounds - r) < 4 or built_this_round >= max_build_now or sinking_reserve > 0:
                break
            if idx_slot >= len(ws_list):
                break
            w = ws_list[idx_slot]
            if w["state"] == 0 and w["workshop_id"] <= lv:
                target_gid = bp["products_by_slot"][min(idx_slot, len(bp["products_by_slot"]) - 1)]
                req_skills = db["goods"][target_gid]["required_skill_ids"]
                missing_rounds = sum(
                    max(0, db["development_tree"][s]["rounds_needed"] - skill_progress.get(s, 0))
                    for s in req_skills if s not in done_skills
                )
                if missing_rounds > 2:
                    continue
                eq = db["equipment"][eq_id]
                need_wc = 80000.0 if bp.get("allow_multi_build_r1") else 100000.0
                if cash >= eq["buy_price"] + need_wc:
                    cash -= eq["buy_price"]
                    cum_expense += eq["buy_price"]
                    w["state"] = 1
                    w["equipment_id"] = eq_id
                    w["ready_round"] = r + 1
                    built_this_round += 1
                    milestones.append(f"R{r} 车间{w['workshop_id']}开建「{eq['name']}」")

        # 5. Hiring needed staff dynamically matching actual built/building lines + planned R&D/Sales
        prod_needed = sum(
            db["equipment"][w["equipment_id"]]["required_people"]
            for w in ws_list if w["equipment_id"] and w["state"] >= 1
        )
        if prod_needed == 0 and bp["primary_lines"]:
            prod_needed = db["equipment"][bp["primary_lines"][0]]["required_people"]
        rd_start_r = int(bp.get("rd_start_round", 1) or 1)
        need_rd_now = (r >= rd_start_r) and any(s not in done_skills for s in bp["target_skills"])
        need_sales_more = any(m not in open_markets for m in bp["target_markets"])
        dyn_target_staff = {
            "5": prod_needed,
            "1": bp["sales_target"] if need_sales_more else max(1, min(1, bp["sales_target"])),
            "3": bp["rd_target"] if need_rd_now else 0,
            "4": bp["ec_target"],
        }
        total_headcount = sum(staff_active.values()) + sum(c for _, _, c in staff_pending)
        headroom = max(0, max_staff - total_headcount)
        for rid in ("5", "1", "3", "4"):
            tgt_cnt = dyn_target_staff[rid]
            cur_and_pend = staff_active.get(rid, 0) + sum(c for _, rr, c in staff_pending if rr == rid)
            need = min(headroom, max(0, tgt_cnt - cur_and_pend))
            if need > 0 and (total_rounds - r) >= 2:
                emp_row = next(e for e in db["employees"] if e["id"] == rid)
                hcost = need * float(emp_row["hire_cost"])
                if cash >= hcost + 20000:
                    cash -= hcost
                    cum_expense += hcost
                    staff_pending.append((r + 1, rid, need))
                    headroom -= need

        # 6. Market Ads (paper ad on 20001 for quick glory if desired)
        if bp["use_ad"] and r <= 2 and ad_active_until < r and cash >= 180000 and (total_rounds - r) >= 5:
            ad_active_until = r + 3
            glory += 25
            milestones.append(f"R{r} 签3个月纸媒广告提声誉")

        # 7. R&D skills (parallel within idle R&D staff) + fire redundant R&D staff when all target skills complete
        idle_rd = staff_active.get("3", 0)
        for sid in bp["target_skills"]:
            if sid in done_skills:
                continue
            node = db["development_tree"][sid]
            if any(p not in done_skills for p in node["prerequisite_ids"]):
                continue
            if idle_rd >= node["cost_people_per_round"] and cash >= node["cost_money_per_round"] + 60000 and (total_rounds - r) >= 4:
                cash -= node["cost_money_per_round"]
                cum_expense += node["cost_money_per_round"]
                idle_rd -= node["cost_people_per_round"]
                skill_progress[sid] = skill_progress.get(sid, 0) + 1
                if skill_progress[sid] >= node["rounds_needed"]:
                    done_skills.add(sid)
                    milestones.append(f"R{r} 研发完成「{node['name']}」")
        if not is_baseline and all(s in done_skills for s in bp["target_skills"]) and idle_rd > 0 and (total_rounds - r) >= 4:
            fire_cost = idle_rd * 16000.0
            if cash >= fire_cost + 35000.0:
                cash -= fire_cost
                cum_expense += fire_cost
                staff_active["3"] -= idle_rd
                milestones.append(f"R{r} 释放闲置研发 {idle_rd} 人(省¥{idle_rd*8000}/月)")

        # 8. Sequential Market Development
        idle_sales = staff_active.get("1", 0)
        for mid in bp["target_markets"]:
            if mid in open_markets:
                continue
            mcfg = next(m for m in db["markets"] if m["id"] == mid)
            pre = mcfg.get("sequential_prerequisite_market")
            if pre and pre["id"] not in open_markets:
                continue
            if any(c["id"] not in done_skills for c in mcfg["required_certificates"]):
                continue
            if idle_sales >= mcfg["develop_people_per_round"] and cash >= mcfg["develop_cost_per_round"] + 20000 and (total_rounds - r) >= 3:
                cash -= mcfg["develop_cost_per_round"]
                cum_expense += mcfg["develop_cost_per_round"]
                idle_sales -= mcfg["develop_people_per_round"]
                mkt_progress[mid] = mkt_progress.get(mid, 0) + 1
                if mkt_progress[mid] >= mcfg["develop_rounds"]:
                    open_markets.add(mid)
                    milestones.append(f"R{r} 市场「{mcfg['name']}」开发成功")
        if not is_baseline and all(m in open_markets for m in bp["target_markets"]) and staff_active.get("1", 0) > 1 and (total_rounds - r) >= 4:
            excess_sales = staff_active["1"] - 1
            fire_scost = excess_sales * 12000.0
            if cash >= fire_scost + 35000.0:
                cash -= fire_scost
                cum_expense += fire_scost
                staff_active["1"] -= excess_sales
                milestones.append(f"R{r} 释放冗余销售 {excess_sales} 人(省¥{excess_sales*6000}/月)")

        # 9. EC registration if enabled
        if bp["use_ec"] and not ec_open and r >= 3 and cash >= 120000 and (total_rounds - r) >= 3:
            cash -= 20000.0  # 10k deposit + 10k logistics sign fee
            cum_expense += 10000.0
            ec_open = True
            milestones.append(f"R{r} 开通「淘淘网」电商清尾通道")

        # 10. Deliver finished goods in stock (B2B orders + EC; protect BOM semi-finished for robot lines!)
        b2b_cap_factor = 1.0 + 0.5 * max(0, len(open_markets) - 1)
        for gid in ("303", "302", "301", "205", "204", "203", "202", "201"):
            qty_avail = inv.get(gid, 0)
            if qty_avail <= 0:
                continue
            if gid in bom_reserved_semi:
                keep_for_robot = 0
                for sl_idx, eq_id_s in enumerate(bp.get("primary_lines", [])):
                    w_s = ws_list[sl_idx] if sl_idx < len(ws_list) else None
                    tgt_g_s = bp["products_by_slot"][min(sl_idx, len(bp["products_by_slot"]) - 1)]
                    if w_s and w_s["equipment_id"] and w_s["state"] >= 1 and tgt_g_s in ("301", "302", "303"):
                        fm_s = _line_formula(db, w_s["equipment_id"], tgt_g_s)
                        if fm_s:
                            for m_s in fm_s["materials_per_unit"]:
                                if m_s["item_id"] == gid:
                                    keep_for_robot += int(fm_s["monthly_capacity"]) * int(m_s["qty_per_unit"])
                qty_avail = max(0, qty_avail - keep_for_robot)
                if qty_avail <= 0:
                    continue
            need_mkt = "20001" if gid in ("201", "202") else ("20002" if gid in ("203", "204", "205") else "20003")
            sell_b2b = 0
            if need_mkt in open_markets:
                max_batch = 6000 if db["goods"][gid]["type_code"] == 2 else 1500
                sell_b2b = min(qty_avail, int(max_batch * b2b_cap_factor))
                unit_p = _best_sell_price(db, gid, open_markets, mkt_shock, cherry_pick=(not is_baseline))
                if bp.get("negotiate") and staff_active.get("1", 0) >= 1:
                    unit_p *= 1.04  # 80% base success rate * +5% cautious price negotiation
                t_bonus = float(bp.get("tender_bonus", 0.0) or 0.0)
                if t_bonus > 0 and glory >= 20 and r % 2 == 0:
                    unit_p *= (1.0 + t_bonus)
                elif strategy_id == "seasonal_arbitrage" and glory >= 20 and cash >= 200000 and gid in ("203", "204", "205"):
                    unit_p *= 1.04
                order_val = sell_b2b * unit_p
                rem = total_rounds - r
                if is_baseline:
                    lid = 2
                elif rem >= 3 and (cash >= 60000 or sinking_reserve == 0):
                    lid = 1
                elif rem >= 2:
                    lid = 2
                elif rem == 1:
                    lid = 3
                else:
                    lid = 1
                freight, delay = _calc_freight(db, lid, order_val)
                pre_u = min(sell_b2b, downpaid_qty.get(gid, 0))
                if pre_u > 0:
                    downpaid_qty[gid] = max(0, downpaid_qty.get(gid, 0) - pre_u)
                fresh_u = sell_b2b - pre_u
                down_mid = pre_u * unit_p * 0.50 + fresh_u * unit_p * 0.70
                tail_amt = order_val * 0.30
                tax_now = down_mid * 0.03
                cash += (down_mid - tax_now - freight)
                cum_revenue += down_mid
                cum_expense += (tax_now + freight)
                inv[gid] -= sell_b2b
                # Realistic order count: 20001 shell orders are ~1100 units/order, hub/robot ~600
                completed_orders += max(2 if sell_b2b >= 1800 else 1, round(sell_b2b / (1100 if gid in ("201", "202") else 600)))
                glory = min(500, glory + 18)
                if r + delay <= total_rounds:
                    tail_receivables.append((r + delay, tail_amt))
                else:
                    stranded_tail += tail_amt

            leftover = inv.get(gid, 0)
            if ec_open and leftover > 0 and (need_mkt not in open_markets or r >= total_rounds - 1):
                ec_qty = min(leftover, 450 if gid in ("201", "202") else 200)
                ec_p = float(db["goods"][gid]["ref_sell_price"]) * mkt_shock
                ec_rev = ec_qty * ec_p * 0.96
                cash += ec_rev * 0.97
                cum_revenue += ec_rev
                cum_expense += ec_rev * 0.03
                inv[gid] -= ec_qty

        # 10b. Post-delivery expansion check (so R5/R6 delivery cash immediately funds Lv.3 + Line 3!)
        if not is_baseline and lv < bp["target_level"] and (total_rounds - r) >= 5 and sinking_reserve == 0:
            nxt = expand_map[lv + 1]
            ok_cond = True
            for cond in nxt["conditions"]:
                val = {"r_money": cash, "glory": glory, "recent_3y_completed_orders": completed_orders}.get(cond["field"], 0)
                if val < cond["min_value"]:
                    ok_cond = False
            exp_cost = float(nxt["expand_cost"])
            if ok_cond and cash >= exp_cost + 140000.0:
                cash -= exp_cost
                cum_expense += exp_cost
                lv += 1
                wh_cap = nxt["effects"]["warehouse_capacity"]
                max_staff = nxt["effects"]["max_staff"]
                for w in ws_list:
                    if w["workshop_id"] <= lv and w["state"] == -1:
                        w["state"] = 0
                milestones.append(f"R{r} 升级公司至 Lv.{lv}（库容{wh_cap}/车间{lv}个）")
        if not is_baseline and (total_rounds - r) >= 5 and sinking_reserve == 0:
            for idx_slot, eq_id in enumerate(bp["primary_lines"]):
                if idx_slot >= len(ws_list):
                    break
                w = ws_list[idx_slot]
                if w["state"] == 0 and w["workshop_id"] <= lv:
                    target_gid = bp["products_by_slot"][min(idx_slot, len(bp["products_by_slot"]) - 1)]
                    if any(s not in done_skills for s in db["goods"][target_gid]["required_skill_ids"]):
                        continue
                    eq = db["equipment"][eq_id]
                    if cash >= eq["buy_price"] + 80000.0:
                        cash -= eq["buy_price"]
                        cum_expense += eq["buy_price"]
                        w["state"] = 1
                        w["equipment_id"] = eq_id
                        w["ready_round"] = r + 1
                        milestones.append(f"R{r} 车间{w['workshop_id']}开建「{eq['name']}」")
                        # Hire required workers immediately so they arrive with the line next round!
                        p_need_now = sum(
                            db["equipment"][ww["equipment_id"]]["required_people"]
                            for ww in ws_list if ww["equipment_id"] and ww["state"] >= 1
                        )
                        p_have_now = staff_active.get("5", 0) + sum(c for _, rr, c in staff_pending if rr == "5")
                        h_gap = min(max(0, max_staff - (sum(staff_active.values()) + sum(c for _, _, c in staff_pending))), max(0, p_need_now - p_have_now))
                        if h_gap > 0 and cash >= h_gap * 6000.0 + 25000.0:
                            cash -= h_gap * 6000.0
                            cum_expense += h_gap * 6000.0
                            staff_pending.append((r + 1, "5", h_gap))
                        break

        # 10c. Re-check arriving in_transit shipments AFTER finished goods shipped out (matches real "交货腾库 → 入库" workflow!)
        for tup in list(in_transit):
            arr_r, gid_t, qty_t = tup
            if arr_r <= r:
                free_wh = max(0, wh_cap - _inv_total())
                if qty_t <= free_wh:
                    inv[gid_t] = inv.get(gid_t, 0) + qty_t
                    in_transit.remove(tup)
                elif free_wh > 0 and not is_baseline:
                    inv[gid_t] = inv.get(gid_t, 0) + free_wh
                    in_transit.remove(tup)
                    in_transit.append((r + 1, gid_t, qty_t - free_wh))

        # 11. Production scheduling & Line-by-Line Proportional Material Procurement
        idle_prod = staff_active.get("5", 0)
        active_line_specs: List[Dict[str, Any]] = []

        if r < total_rounds:
            for idx_slot, w in enumerate(ws_list):
                if w["state"] not in (1, 2) or not w["equipment_id"]:
                    continue
                eq_id = w["equipment_id"]
                eq = db["equipment"][eq_id]
                pref_gid = bp["products_by_slot"][min(idx_slot, len(bp["products_by_slot"]) - 1)]
                cand_gids = [pref_gid] + [x["goods_id"] for x in eq["can_produce"]]
                chosen_formula = None
                for cg in cand_gids:
                    if any(s not in done_skills for s in db["goods"][cg]["required_skill_ids"]):
                        continue
                    fm = _line_formula(db, eq_id, cg)
                    if fm:
                        chosen_formula = fm
                        break
                if not chosen_formula:
                    continue

                cap = int(chosen_formula["monthly_capacity"])
                gid_out = chosen_formula["goods_id"]
                need_mkt_out = "20001" if gid_out in ("201", "202") else ("20002" if gid_out in ("203", "204", "205") else "20003")
                mkt_obj = next((m for m in db["markets"] if m["id"] == need_mkt_out), None)
                mkt_rem = 0 if need_mkt_out in open_markets else (
                    int(mkt_obj["develop_rounds"]) - mkt_progress.get(need_mkt_out, 0) if mkt_obj else 9
                )

                # Only pre-buy materials for this line if output market is open or <= 1 round from opening
                if r <= total_rounds - 2 and mkt_rem <= 1:
                    active_line_specs.append({
                        "formula": chosen_formula,
                        "cap": cap,
                        "unit_margin": _best_sell_price(db, gid_out, open_markets) - sum(
                            reg_mat.get(m["item_id"], float(db["goods"][m["item_id"]]["ref_buy_price"])) * m["qty_per_unit"]
                            for m in chosen_formula["materials_per_unit"]
                        ),
                    })

                if w["state"] != 2 or idle_prod < eq["required_people"] or mkt_rem > 1:
                    continue

                max_by_mat = cap
                for m in chosen_formula["materials_per_unit"]:
                    max_by_mat = min(max_by_mat, inv.get(m["item_id"], 0) // m["qty_per_unit"])

                if max_by_mat >= max(50, int(cap * 0.15)):
                    run_qty = min(cap, max_by_mat)
                    for m in chosen_formula["materials_per_unit"]:
                        inv[m["item_id"]] = inv.get(m["item_id"], 0) - run_qty * m["qty_per_unit"]
                    w["state"] = 3
                    w["producing_gid"] = gid_out
                    w["producing_qty"] = run_qty
                    w["finish_round"] = r + 1
                    idle_prod -= eq["required_people"]
                    if need_mkt_out in open_markets:
                        est_p = _best_sell_price(db, gid_out, open_markets, mkt_shock, cherry_pick=(not is_baseline))
                        if bp.get("negotiate") and staff_active.get("1", 0) >= 1:
                            est_p *= 1.04
                        down_amt = run_qty * est_p * 0.20
                        down_tax = down_amt * 0.03
                        cash += (down_amt - down_tax)
                        cum_revenue += down_amt
                        cum_expense += down_tax
                        downpaid_qty[gid_out] = downpaid_qty.get(gid_out, 0) + run_qty

        # Bug C fix: Aggregate multi-line raw material requirements + batch freight + bulk discount + next_capex reserve!
        if r <= total_rounds - 2 and active_line_specs:
            next_wage_burn = wage_cost + sum(
                c * float(next(e["monthly_wage"] for e in db["employees"] if e["id"] == rr))
                for arr_r, rr, c in staff_pending if arr_r <= r + 1
            )
            next_due_loan = sum(
                float(ln.get("repay_total", ln["principal"])) * max(0.0, (4 - (int(ln["end_period"]) - r)) / 3.0)
                for ln in loans if 1 <= int(ln["end_period"]) - r <= 3
            )
            cash_floor = fixed_cost + next_wage_burn + maint_cost + 20000.0 + next_due_loan

            agg_need_1m: Dict[str, int] = {}
            for spec in active_line_specs:
                fm = spec["formula"]
                cap = spec["cap"]
                for m in fm["materials_per_unit"]:
                    mid_m = m["item_id"]
                    agg_need_1m[mid_m] = agg_need_1m.get(mid_m, 0) + cap * int(m["qty_per_unit"])

            next_capex = 0.0
            lines_built_cnt = sum(1 for ww in ws_list if ww["equipment_id"] and ww["state"] >= 1)
            if (not is_baseline) and lines_built_cnt < len(bp["primary_lines"]) and (total_rounds - r) >= 5:
                nxt_eq = bp["primary_lines"][lines_built_cnt]
                if lv == 2 and completed_orders >= 6:
                    next_capex = 30000.0 + float(db["equipment"][nxt_eq]["buy_price"]) + 40000.0
                elif lv >= 3 and any(ww["state"] == 0 for ww in ws_list):
                    next_capex = float(db["equipment"][nxt_eq]["buy_price"]) + 40000.0

            use_bulk = bool(bp.get("use_bulk_discount"))
            budget_left = max(0.0, cash - cash_floor)
            for pass_i in (1, 2):
                if pass_i == 2:
                    if not (bp["use_rail"] and (total_rounds - r) >= 4 and sinking_reserve == 0):
                        continue
                    pass_budget = max(0.0, budget_left - next_capex)
                    lid = 6
                    mult = 2.6 if (bp["use_seasonal"] and moy in (3, 9)) else 2.0
                else:
                    pass_budget = budget_left
                    lid = 5
                    mult = 1.0

                req_map: Dict[str, int] = {}
                for mid_m, qty_1m in agg_need_1m.items():
                    have_qty = inv.get(mid_m, 0) + sum(
                        q for arr_r, g, q in in_transit
                        if g == mid_m and (arr_r <= r + 1 if pass_i == 1 else True)
                    )
                    tgt_qty = int(qty_1m * mult)
                    if tgt_qty > have_qty:
                        req_map[mid_m] = tgt_qty - have_qty
                if not req_map:
                    continue

                mat_prices_map: Dict[str, float] = {}
                for mid_m, q_m in req_map.items():
                    if bp["use_seasonal"] and moy in (3, 9) and mid_m in af_mat:
                        up = af_mat[mid_m] * mat_shock
                    elif bp["use_seasonal"] and moy in (1, 4, 7, 10) and mid_m in nanyang_semi:
                        up = nanyang_semi[mid_m] * mat_shock
                    else:
                        up = reg_mat.get(mid_m, float(db["goods"][mid_m]["ref_buy_price"])) * mat_shock
                    if use_bulk and q_m >= 1500:
                        up *= 0.975
                    mat_prices_map[mid_m] = up

                wh_used_proj = _inv_total() + sum(q for _, _, q in in_transit)
                # Always leave headroom so next month's finished output fits cleanly without clogging!
                output_reserve = sum(spec["cap"] for spec in active_line_specs) if pass_i == 2 else 0
                wh_free = max(0, wh_cap - wh_used_proj - output_reserve - 150)
                wh_scale = min(1.0, wh_free / max(1, sum(req_map.values())))
                goods_val_all = sum(q * mat_prices_map[mid_m] for mid_m, q in req_map.items())
                fr_all, delay = _calc_freight(db, lid, goods_val_all)
                cash_scale = min(1.0, max(0.0, pass_budget * 0.98) / max(1.0, goods_val_all + fr_all))
                scale = min(wh_scale, cash_scale)
                if scale < 0.2:
                    continue

                goods_val_act = 0.0
                to_add: List[Tuple[int, str, int]] = []
                for mid_m, q_m in req_map.items():
                    bq = int(q_m * scale)
                    if bq <= 0:
                        continue
                    goods_val_act += bq * mat_prices_map[mid_m]
                    to_add.append((r + delay, mid_m, bq))
                fr_act, _ = _calc_freight(db, lid, goods_val_act)
                pay_act = goods_val_act + fr_act
                if pay_act > 0 and cash >= pay_act + cash_floor - 1.0:
                    cash -= pay_act
                    cum_expense += pay_act
                    budget_left = max(0.0, budget_left - pay_act)
                    in_transit.extend(to_add)

        if cash < min_cash:
            min_cash = cash
            min_cash_round = r
        if cash <= 0:
            bankrupt = True

        # End-of-round snapshot (including in-transit & within-horizon receivables so mid-run curve reflects true equity)
        eq_salvage = sum(float(db["equipment"][w["equipment_id"]]["sell_refund"]) for w in ws_list if w["equipment_id"])
        unpaid_loan = sum(float(ln["principal"]) for ln in loans)
        inv_cost_val = sum(
            inv.get(gid, 0) * float(db["goods"][gid]["ref_buy_price"]) * 0.7
            for gid in inv
        )
        transit_val = sum(
            q * float(db["goods"][gid]["ref_buy_price"]) * 0.8
            for _, gid, q in in_transit
        )
        wip_val = sum(
            w["producing_qty"] * float(db["goods"][w["producing_gid"]]["ref_buy_price"]) * 0.7
            for w in ws_list if w["state"] == 3 and w["producing_gid"]
        )
        recv_val = sum(amt * 0.97 for _, amt in tail_receivables)
        net_assets = cash + eq_salvage + inv_cost_val + transit_val + wip_val + recv_val - unpaid_loan
        trajectory.append({
            "round": r,
            "cash": round(cash, 0),
            "net_assets": round(net_assets, 0),
            "level": lv,
            "completed_orders": completed_orders,
        })

    eq_salvage_end = sum(float(db["equipment"][w["equipment_id"]]["sell_refund"]) for w in ws_list if w["equipment_id"])
    eq_book_end = sum(float(db["equipment"][w["equipment_id"]]["buy_price"]) for w in ws_list if w["equipment_id"])
    unpaid_loan_end = sum(float(ln["principal"]) for ln in loans)
    inv_val_end = sum(inv.get(gid, 0) * float(db["goods"][gid]["ref_buy_price"]) * 0.6 for gid in inv)
    transit_val_end = sum(q * float(db["goods"][gid]["ref_buy_price"]) * 0.5 for _, gid, q in in_transit)
    liquidation_net_assets = cash + eq_salvage_end + inv_val_end + transit_val_end - unpaid_loan_end
    ending_net_assets = liquidation_net_assets + stranded_tail * 0.97
    book_net_assets = cash + eq_book_end + inv_val_end + transit_val_end + stranded_tail * 0.97 - unpaid_loan_end
    net_profit_12m = ending_net_assets - initial_net_assets
    liquidation_net_profit = liquidation_net_assets - initial_net_assets
    book_net_profit = book_net_assets - initial_net_assets

    seen_m = set()
    uniq_milestones = []
    for m in milestones:
        if m not in seen_m:
            seen_m.add(m)
            uniq_milestones.append(m)

    meta = STRATEGY_CATALOG.get(strategy_id, {"name": bp.get("name", strategy_id), "tag": "战略定制", "summary": bp.get("summary", "")})
    return {
        "strategy_id": strategy_id,
        "name": bp.get("name") if custom_blueprint else meta["name"],
        "tag": bp.get("tag") if custom_blueprint else meta["tag"],
        "summary": bp.get("summary") if custom_blueprint else meta["summary"],
        "total_rounds": total_rounds,
        "initial_net_assets": round(initial_net_assets, 0),
        "ending_cash": round(cash, 0),
        "equipment_salvage": round(eq_salvage_end, 0),
        "inventory_value": round(inv_val_end, 0),
        "unpaid_loan_principal": round(unpaid_loan_end, 0),
        "ending_net_assets": round(ending_net_assets, 0),
        "net_profit_12m": round(net_profit_12m, 0),
        "liquidation_net_profit": round(liquidation_net_profit, 0),
        "book_net_profit": round(book_net_profit, 0),
        "profit_target_500k_met": bool(net_profit_12m >= 500000),
        "stranded_tail_receivables": round(stranded_tail, 0),
        "min_cash": round(min_cash, 0),
        "min_cash_round": min_cash_round,
        "bankrupt": bankrupt,
        "completed_orders": completed_orders,
        "final_level": lv,
        "milestones": uniq_milestones[:12],
        "trajectory": trajectory,
    }


def compare_strategies(
    initial_state: Dict[str, Any],
    total_rounds: int = 12,
    risk_style: str = "balanced",
    mc_runs: int = 10,
) -> Dict[str, Any]:
    """Compare all candidate strategies + builtin AI baseline with Monte Carlo stress testing."""
    results = []
    for sid in STRATEGY_CATALOG:
        base_res = simulate_strategy(initial_state, sid, total_rounds=total_rounds, rng=None, volatility=0.0)
        mc_nets = []
        mc_min_cashes = []
        bankrupt_cnt = 1 if base_res["bankrupt"] else 0
        for i in range(mc_runs):
            rng = random.Random(42 + i * 17)
            mc = simulate_strategy(initial_state, sid, total_rounds=total_rounds, rng=rng, volatility=0.08)
            mc_nets.append(mc["ending_net_assets"])
            mc_min_cashes.append(mc["min_cash"])
            if mc["bankrupt"]:
                bankrupt_cnt += 1

        exp_net = round(sum([base_res["ending_net_assets"]] + mc_nets) / (1 + len(mc_nets)), 0)
        worst_net = round(min([base_res["ending_net_assets"]] + mc_nets), 0)
        worst_cash = round(min([base_res["min_cash"]] + mc_min_cashes), 0)
        bankrupt_rate = round(bankrupt_cnt / (1 + mc_runs), 3)

        if risk_style == "conservative":
            score = worst_net * 0.5 + exp_net * 0.35 + worst_cash * 0.15 - bankrupt_rate * 2_000_000
        elif risk_style == "aggressive":
            score = exp_net * 0.8 + worst_net * 0.2 - bankrupt_rate * 1_500_000
        else:
            score = exp_net * 0.6 + worst_net * 0.3 + min(worst_cash, 200000) * 0.1 - bankrupt_rate * 2_000_000

        init_net = float(base_res.get("initial_net_assets", 500000.0))
        results.append({
            **base_res,
            "expected_net_assets": exp_net,
            "expected_net_profit": round(exp_net - init_net, 0),
            "worst_net_assets": worst_net,
            "worst_net_profit": round(worst_net - init_net, 0),
            "worst_min_cash": worst_cash,
            "bankrupt_rate": bankrupt_rate,
            "score": round(score, 0),
        })

    baseline = next((r for r in results if r["strategy_id"] == "baseline_builtin_ai"), None)
    base_net = baseline["expected_net_assets"] if baseline else 0.0
    for r in results:
        r["vs_baseline_gain"] = round(r["expected_net_assets"] - base_net, 0)
        r["vs_baseline_pct"] = round(((r["expected_net_assets"] - base_net) / max(1.0, abs(base_net))) * 100.0, 1)

    non_baseline = [r for r in results if r["strategy_id"] != "baseline_builtin_ai"]
    non_baseline.sort(key=lambda x: x["score"], reverse=True)
    recommended = non_baseline[0]

    ordered = non_baseline + ([baseline] if baseline else [])
    return {
        "total_rounds": total_rounds,
        "start_period": int(initial_state["company"].get("period", 1)),
        "risk_style": risk_style,
        "recommended_strategy_id": recommended["strategy_id"],
        "recommended_name": recommended["name"],
        "strategies": ordered,
    }


def run_benchmark_suite() -> Dict[str, Any]:
    """Run standardized 12-round and 24-round A/B comparison vs builtin AI baseline."""
    r1 = make_preset_state("r1_standard")
    cmp12 = compare_strategies(r1, total_rounds=12, risk_style="balanced", mc_runs=8)
    cmp24 = compare_strategies(r1, total_rounds=24, risk_style="balanced", mc_runs=8)
    return {"horizon_12": cmp12, "horizon_24": cmp24}
