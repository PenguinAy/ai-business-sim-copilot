# -*- coding: utf-8 -*-
"""
Automated 12-Month Closed-Loop Self-Test Suite.

Validates:
1. Simulator strategies (deterministic + 24-run Monte Carlo): >= ¥500,000 net profit, 0% bankruptcy.
2. Strategic AI blueprint engine across product types (auto/shell/hub/robot) and markets (20001..20006).
3. Actual turn_planner.build_turn_plan() closed-loop execution from R1 to R12 against exact game_rules_db.json rules:
   verifies domain classification on every card, >= ¥500,000 net profit, min_cash > ¥20,000, and 0 bankruptcy.
"""
import copy
import math
import os
import sys
from typing import Any, Dict, List, Optional, Tuple

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from core.global_reader import load_rules_db
from core.simulator import (
    _build_price_tables,
    _calc_freight,
    _line_formula,
    compare_strategies,
    make_preset_state,
)
from core.strategic_planner import build_strategic_blueprint, get_strategic_options
from core.turn_planner import build_turn_plan


def _sync_company_wh_fields(state: Dict[str, Any], db: Dict[str, Any]) -> None:
    comp = state["company"]
    expand_map = {int(x["level"]): x for x in db["company_expand"]}
    lv = int(comp["level"])
    wh_cap = int(expand_map[lv]["effects"]["warehouse_capacity"])
    max_staff = int(expand_map[lv]["effects"]["max_staff"])
    max_ws = int(expand_map[lv]["effects"]["max_workshops"])
    used = sum(int(v.get("store", 0) or 0) for v in state["inventory"].values())
    comp["warehouse_capacity"] = wh_cap
    comp["warehouse_used"] = used
    comp["warehouse_free"] = max(0, wh_cap - used)
    comp["max_staff"] = max_staff
    comp["max_workshops"] = max_ws
    total_active = sum(int(v.get("active", 0) or 0) for v in state["staff"]["by_role"].values())
    total_pend = sum(int(v.get("pending_next_round", 0) or 0) for v in state["staff"]["by_role"].values())
    total_wage = sum(
        int(v.get("active", 0) or 0) * float(v.get("monthly_wage", 0.0) or 0.0)
        for v in state["staff"]["by_role"].values()
    )
    state["staff"]["total_active"] = total_active
    state["staff"]["total_pending"] = total_pend
    state["staff"]["total_wage_per_month"] = total_wage


def _ensure_inv_slot(state: Dict[str, Any], db: Dict[str, Any], gid: str) -> Dict[str, Any]:
    if gid not in state["inventory"]:
        state["inventory"][gid] = {
            "goods_id": gid,
            "name": db["goods"].get(gid, {}).get("name", gid),
            "store": 0,
            "on_route": 0,
            "on_next_route": 0,
            "in_product": 0,
        }
    return state["inventory"][gid]


def _make_live_market_orders(state: Dict[str, Any], db: Dict[str, Any], period: int) -> List[Dict[str, Any]]:
    """Generate realistic open market orders using exact game_rules_db.json price_min..price_max (75th pct pickable)."""
    orders: List[Dict[str, Any]] = []
    oid = 1
    for m in db["markets"]:
        mid = str(m["id"])
        if int(state["markets"].get(mid, {}).get("state", 0) or 0) != 3:
            continue
        for p in m.get("products") or []:
            gid = str(p["goods_id"])
            p75 = round(float(p["price_min"]) + 0.75 * (float(p["price_max"]) - float(p["price_min"])), 2)
            qty = int(p.get("demand_min", 1000))
            orders.append({
                "order_no": f"R{period}-{oid}",
                "market_id": mid,
                "client_name": f"{m['name']}优质客户{oid}",
                "state": 0,
                "end_period": period + 3,
                "order_price": round(qty * p75, 0),
                "break_money": round(qty * p75 * 0.2, 0),
                "items": [{"goods_id": gid, "name": p["name"], "qty": qty}],
            })
            oid += 1
    return orders


def run_turn_planner_closed_loop(
    strategy_id: str = "seasonal_arbitrage",
    strategic_goal: Optional[Dict[str, Any]] = None,
    total_rounds: int = 12,
    verbose: bool = True,
) -> Dict[str, Any]:
    """Execute actual build_turn_plan() cards round-by-round from R1 to total_rounds."""
    db = load_rules_db()
    reg_mat, af_mat, ny_semi = _build_price_tables(db)
    expand_map = {int(x["level"]): x for x in db["company_expand"]}
    eq_by_name = {v["name"]: k for k, v in db["equipment"].items()}
    role_cn_to_id = {"销售": "1", "研发": "3", "电商": "4", "生产": "5"}
    skill_name_to_id = {v["name"]: k for k, v in db["development_tree"].items()}
    mkt_name_to_id = {m["name"]: str(m["id"]) for m in db["markets"]}
    goods_name_to_id = {v["name"]: k for k, v in db["goods"].items()}

    state = make_preset_state("r1_standard")
    init_net = float(state["company"]["cash"])
    min_cash = init_net
    bankrupt = False
    cum_rev = 0.0
    cum_exp = 0.0
    tax_paid = 0.0
    stranded_tail = 0.0

    # Track internal pipelines
    in_transit: List[Tuple[int, str, int]] = []
    tail_receivables: List[Tuple[int, float]] = []
    downpaid_qty: Dict[str, int] = {}
    prod_jobs: List[Dict[str, Any]] = []
    loans: List[Dict[str, Any]] = []
    logs: List[str] = []

    for r in range(1, total_rounds + 1):
        moy = ((r - 1) % 12) + 1
        comp = state["company"]
        comp["period"] = r
        comp["month_of_year"] = moy

        # --- Start-of-round arrivals ---
        if r > 1:
            # Pending staff arrive
            for rid in ("1", "3", "4", "5"):
                sr = state["staff"]["by_role"][rid]
                pend = int(sr.get("pending_next_round", 0) or 0)
                if pend > 0:
                    sr["active"] = int(sr.get("active", 0) or 0) + pend
                    sr["idle"] = int(sr.get("idle", 0) or 0) + pend
                    sr["pending_next_round"] = 0
            # Built workshops finish
            for w in state["workshops"]:
                if int(w["state"]) == 1:
                    w["state"] = 2
                    w["state_label"] = "已建成空闲"
            # Producing lines finish
            for job in list(prod_jobs):
                if job["finish_round"] == r:
                    slot = _ensure_inv_slot(state, db, job["goods_id"])
                    slot["store"] += job["qty"]
                    slot["in_product"] = max(0, slot["in_product"] - job["qty"])
                    ws_obj = next(x for x in state["workshops"] if x["workshop_id"] == job["workshop_id"])
                    ws_obj["state"] = 2
                    ws_obj["state_label"] = "已建成空闲"
                    ws_obj["goods_id"] = None
                    prod_jobs.remove(job)
            # In-transit goods arrive if warehouse allows (else deferred to post-delivery!)
            _sync_company_wh_fields(state, db)
            for tup in list(in_transit):
                arr_r, gid_t, qty_t = tup
                if arr_r <= r:
                    _sync_company_wh_fields(state, db)
                    if qty_t <= comp["warehouse_free"]:
                        _ensure_inv_slot(state, db, gid_t)["store"] += qty_t
                        in_transit.remove(tup)
            # Tail receivables arrive
            for tr in list(tail_receivables):
                if tr[0] == r:
                    tx = tr[1] * 0.03
                    comp["cash"] += (tr[1] - tx)
                    cum_rev += tr[1]
                    cum_exp += tx
                    tail_receivables.remove(tr)
            # Loan maturity
            for ln in list(loans):
                if int(ln["end_period"]) == r:
                    comp["cash"] -= float(ln["repay_total"])
                    cum_exp += max(0.0, float(ln["repay_total"]) - float(ln["principal"]))
                    loans.remove(ln)
            # Monthly overhead
            lv = int(comp["level"])
            fc = float(expand_map[lv]["effects"]["fixed_cost"])
            wc = sum(int(state["staff"]["by_role"][rid]["active"]) * float(state["staff"]["by_role"][rid]["monthly_wage"]) for rid in ("1", "3", "4", "5"))
            mc = sum(float(db["equipment"][str(w["equipment_id"])]["base_monthly_maintenance"]) for w in state["workshops"] if w.get("equipment_id") and int(w["state"]) >= 2)
            ov = fc + wc + mc
            comp["cash"] -= ov
            cum_exp += ov
            # Quarterly income tax
            if r % 3 == 0:
                due_tax = max(0.0, (cum_rev - cum_exp) * 0.25 - tax_paid)
                if due_tax > 0:
                    comp["cash"] -= due_tax
                    tax_paid += due_tax

        # Update on_route / on_next_route snapshots
        for gid_k, v in state["inventory"].items():
            v["on_route"] = sum(q for a, g, q in in_transit if g == gid_k and a == r + 1)
            v["on_next_route"] = sum(q for a, g, q in in_transit if g == gid_k and a >= r + 2)
        for a, g, q in in_transit:
            slot = _ensure_inv_slot(state, db, g)
            if a == r + 1:
                slot["on_route"] = sum(qq for aa, gg, qq in in_transit if gg == g and aa == r + 1)
            elif a >= r + 2:
                slot["on_next_route"] = sum(qq for aa, gg, qq in in_transit if gg == g and aa >= r + 2)

        # Keep staff idle counts reset cleanly for this month's busy assignments
        for rid in ("1", "3", "4", "5"):
            sr = state["staff"]["by_role"][rid]
            sr["idle"] = int(sr["active"])
            sr["busy"] = 0
        # Production staff bound to currently producing lines
        for job in prod_jobs:
            eq_p = int(db["equipment"][str(job["equipment_id"])]["required_people"])
            sr5 = state["staff"]["by_role"]["5"]
            sr5["idle"] = max(0, sr5["idle"] - eq_p)
            sr5["busy"] += eq_p

        state["loans"]["active"] = loans
        state["loans"]["used_principal"] = sum(float(ln["principal"]) for ln in loans)
        state["loans"]["remaining_quota"] = max(0.0, 500000.0 - state["loans"]["used_principal"])
        state["orders"] = _make_live_market_orders(state, db, r)
        _sync_company_wh_fields(state, db)

        min_cash = min(min_cash, float(comp["cash"]))
        if float(comp["cash"]) <= 0:
            bankrupt = True

        # --- Helper to execute all currently ready finished stock (realistic "交货腾库 -> 入库") ---
        def _deliver_all_ready() -> List[str]:
            nonlocal cum_rev, cum_exp, stranded_tail
            evs: List[str] = []
            for gid_d in ("303", "302", "301", "205", "204", "203", "202", "201"):
                slot = state["inventory"].get(gid_d)
                if not slot or int(slot.get("store", 0)) <= 0:
                    continue
                need_mkt = "20001" if gid_d in ("201", "202") else ("20002" if gid_d in ("203", "204", "205") else "20003")
                if int(state["markets"].get(need_mkt, {}).get("state", 0) or 0) != 3:
                    continue
                qty_s = int(slot["store"])
                best_p = float(db["goods"][gid_d]["ref_sell_price"])
                for m_cfg in db["markets"]:
                    if int(state["markets"].get(str(m_cfg["id"]), {}).get("state", 0) or 0) != 3:
                        continue
                    for pr in m_cfg.get("products") or []:
                        if str(pr["goods_id"]) == gid_d:
                            p75 = float(pr["price_min"]) + 0.75 * (float(pr["price_max"]) - float(pr["price_min"]))
                            best_p = max(best_p, p75)
                if int(state["staff"]["by_role"]["1"]["active"]) >= 1:
                    best_p *= 1.04
                if strategy_id == "seasonal_arbitrage" and int(comp.get("glory", 0)) >= 20 and r % 2 == 0:
                    best_p *= 1.03
                ov_val = qty_s * best_p
                rem = total_rounds - r
                lid = 1 if rem >= 3 else (2 if rem == 2 else (3 if rem == 1 else 1))
                fr, dl = _calc_freight(db, lid, ov_val)
                pre_u = min(qty_s, downpaid_qty.get(gid_d, 0))
                downpaid_qty[gid_d] = max(0, downpaid_qty.get(gid_d, 0) - pre_u)
                dm = pre_u * best_p * 0.50 + (qty_s - pre_u) * best_p * 0.70
                ta = ov_val * 0.30
                tx = dm * 0.03
                comp["cash"] += (dm - tx - fr)
                cum_rev += dm
                cum_exp += (tx + fr)
                slot["store"] = 0
                add_ord = max(2 if qty_s >= 1800 else 1, round(qty_s / (1100 if gid_d in ("201", "202") else 600)))
                comp["completed_orders_count"] = int(comp.get("completed_orders_count", 0)) + add_ord
                comp["glory"] = min(500, int(comp.get("glory", 0)) + 18)
                if r + dl <= total_rounds:
                    tail_receivables.append((r + dl, ta))
                else:
                    stranded_tail += ta
                evs.append(f"交货{gid_d}×{qty_s}(+{int(dm):,})")
            # Post-delivery inbound retry (matches "交货腾库 -> 入库")
            _sync_company_wh_fields(state, db)
            for tup in list(in_transit):
                arr_r, gid_t, qty_t = tup
                if arr_r <= r:
                    _sync_company_wh_fields(state, db)
                    if qty_t <= comp["warehouse_free"]:
                        _ensure_inv_slot(state, db, gid_t)["store"] += qty_t
                        in_transit.remove(tup)
                    elif comp["warehouse_free"] > 0:
                        acc = comp["warehouse_free"]
                        _ensure_inv_slot(state, db, gid_t)["store"] += acc
                        in_transit.remove(tup)
                        in_transit.append((r + 1, gid_t, qty_t - acc))
            _sync_company_wh_fields(state, db)
            return evs

        # Realistic human/RPA step 1: deliver ready finished goods & inbound arrived shipments BEFORE running planner!
        round_evs: List[str] = _deliver_all_ready()

        # Pass up to 3 planning iterations per month (e.g. R1: loan -> Lv.2 + build L1 -> build L2 + buy mats for both!)
        for sub_pass in range(3):
            # Keep on_route / on_next_route synced between sub-passes just like real game UI after purchasing!
            for gid_k, v in state["inventory"].items():
                v["on_route"] = sum(q for a, g, q in in_transit if g == gid_k and a == r + 1)
                v["on_next_route"] = sum(q for a, g, q in in_transit if g == gid_k and a >= r + 2)
            _sync_company_wh_fields(state, db)
            tp = build_turn_plan(state, strategy_id=strategy_id, total_rounds=total_rounds, strategic_goal=strategic_goal)
            # Assert EVERY card carries valid task_domain & label
            for act_chk in tp["actions"]:
                assert act_chk.get("task_domain") in ("production", "market", "finance_hr", "rd_infra"), f"Bad domain: {act_chk}"
                assert act_chk.get("task_domain_label"), f"Missing domain label: {act_chk}"

            did_state_unlock = False
            for act in tp["actions"]:
                if act.get("action_tier") == "optional" or not act.get("prereq_ok", True):
                    continue
                cat = act.get("category")
                p = act.get("rpa_params") or {}

                if cat == "loan" and sub_pass == 0:
                    amt = float(p.get("amount", 0) or 0)
                    months = int(p.get("months", 15) or 15)
                    ltype = 1 if p.get("loan_type") == "创业" else (2 if p.get("loan_type") == "商业" else 3)
                    rate = 0.01 if ltype == 1 else (0.02 if ltype == 2 else 0.03)
                    if amt >= 10000 and amt <= state["loans"]["remaining_quota"]:
                        loans.append({"type": ltype, "principal": amt, "repay_total": amt * (1 + rate * months), "start_period": r, "end_period": r + months})
                        comp["cash"] += amt
                        state["loans"]["used_principal"] += amt
                        state["loans"]["remaining_quota"] = max(0.0, 500000.0 - state["loans"]["used_principal"])
                        round_evs.append(f"借{p.get('loan_type')}贷¥{int(amt//10000)}万")
                        did_state_unlock = True

                elif cat == "company_expand":
                    tgt_lv = int(p.get("target_level", int(comp["level"]) + 1))
                    if tgt_lv == int(comp["level"]) + 1 and tgt_lv in expand_map:
                        exp_c = float(expand_map[tgt_lv]["expand_cost"])
                        if float(comp["cash"]) >= exp_c + 80000:
                            comp["cash"] -= exp_c
                            cum_exp += exp_c
                            comp["level"] = tgt_lv
                            for w in state["workshops"]:
                                if int(w["workshop_id"]) <= tgt_lv and int(w["state"]) == -1:
                                    w["state"] = 0
                                    w["state_label"] = "空置中"
                            _sync_company_wh_fields(state, db)
                            round_evs.append(f"升Lv.{tgt_lv}")
                            did_state_unlock = True

                elif cat == "build_equipment":
                    enm = p.get("equipment_name", "")
                    eid = eq_by_name.get(enm)
                    ws_id = int(p.get("workshop_id", 1))
                    ws_obj = next((x for x in state["workshops"] if int(x["workshop_id"]) == ws_id), None)
                    if eid and ws_obj and int(ws_obj["state"]) == 0:
                        bp_c = float(db["equipment"][eid]["buy_price"])
                        if float(comp["cash"]) >= bp_c + 60000:
                            comp["cash"] -= bp_c
                            cum_exp += bp_c
                            ws_obj["state"] = 1
                            ws_obj["state_label"] = "搭建中"
                            ws_obj["equipment_id"] = eid
                            ws_obj["equipment_name"] = enm
                            round_evs.append(f"建线{ws_id}:{enm}")
                            did_state_unlock = True

                elif cat == "staffing":
                    roles = p.get("roles") or {}
                    for rcn, cnt in roles.items():
                        rid = role_cn_to_id.get(rcn)
                        if not rid or int(cnt) <= 0:
                            continue
                        sr = state["staff"]["by_role"][rid]
                        if int(sr["pending_next_round"]) > 0:
                            continue
                        emp_c = float(next(e["hire_cost"] for e in db["employees"] if e["id"] == rid))
                        hc = int(cnt) * emp_c
                        if float(comp["cash"]) >= hc + 20000:
                            comp["cash"] -= hc
                            cum_exp += hc
                            sr["pending_next_round"] = int(cnt)
                            round_evs.append(f"招{rcn}+{cnt}")

                elif cat == "market_dev":
                    for mnm in (p.get("markets") or []):
                        mid = mkt_name_to_id.get(mnm)
                        if not mid:
                            continue
                        mcfg = next(m for m in db["markets"] if str(m["id"]) == mid)
                        dc = float(mcfg["develop_cost_per_round"])
                        dp = int(mcfg["develop_people_per_round"])
                        if state["staff"]["by_role"]["1"]["idle"] >= dp and float(comp["cash"]) >= dc + 20000:
                            comp["cash"] -= dc
                            cum_exp += dc
                            state["staff"]["by_role"]["1"]["idle"] -= dp
                            ms = state["markets"].setdefault(mid, {"state": 0, "dev_time": 0})
                            ms["dev_time"] = int(ms.get("dev_time", 0)) + 1
                            ms["state"] = 3 if ms["dev_time"] >= int(mcfg["develop_rounds"]) else 1
                            round_evs.append(f"开市场:{mnm}({ms['dev_time']}/{mcfg['develop_rounds']})")

                elif cat == "rd_tech":
                    for snm in (p.get("skills") or []):
                        sid = skill_name_to_id.get(snm)
                        if not sid:
                            continue
                        scfg = db["development_tree"][sid]
                        sc = float(scfg["cost_money_per_round"])
                        sp = int(scfg["cost_people_per_round"])
                        if state["staff"]["by_role"]["3"]["idle"] >= sp and float(comp["cash"]) >= sc + 20000:
                            comp["cash"] -= sc
                            cum_exp += sc
                            state["staff"]["by_role"]["3"]["idle"] -= sp
                            sk = state["skills"].setdefault(sid, {"lv": 0})
                            sk["lv"] = int(sk.get("lv", 0)) + 1
                            if sk["lv"] >= int(scfg["rounds_needed"]):
                                state["completed_skill_ids"] = list(set(state.get("completed_skill_ids", [])) | {sid})
                            round_evs.append(f"研发:{snm}")

                elif cat == "production" and r < total_rounds:
                    lines_req = p.get("lines") or [{"workshop_id": 1, "product": p.get("product"), "qty": p.get("qty")}]
                    for ls in lines_req:
                        ws_id = int(ls.get("workshop_id", 1))
                        ws_obj = next((x for x in state["workshops"] if int(x["workshop_id"]) == ws_id), None)
                        if not ws_obj or int(ws_obj["state"]) != 2 or not ws_obj.get("equipment_id"):
                            continue
                        eid = str(ws_obj["equipment_id"])
                        gid_p = goods_name_to_id.get(str(ls.get("product", "")), "202")
                        fm = _line_formula(db, eid, gid_p)
                        if not fm:
                            continue
                        eq_p = int(db["equipment"][eid]["required_people"])
                        if state["staff"]["by_role"]["5"]["idle"] < eq_p:
                            continue
                        max_mat = min(
                            int(fm["monthly_capacity"]),
                            *(int(state["inventory"].get(str(m["item_id"]), {}).get("store", 0)) // int(m["qty_per_unit"]) for m in fm["materials_per_unit"]),
                        )
                        if max_mat >= max(50, int(fm["monthly_capacity"] * 0.15)):
                            for m in fm["materials_per_unit"]:
                                _ensure_inv_slot(state, db, str(m["item_id"]))["store"] -= max_mat * int(m["qty_per_unit"])
                            state["staff"]["by_role"]["5"]["idle"] -= eq_p
                            state["staff"]["by_role"]["5"]["busy"] += eq_p
                            ws_obj["state"] = 3
                            ws_obj["state_label"] = "生产中"
                            ws_obj["goods_id"] = gid_p
                            _ensure_inv_slot(state, db, gid_p)["in_product"] += max_mat
                            prod_jobs.append({"workshop_id": ws_id, "equipment_id": eid, "goods_id": gid_p, "qty": max_mat, "finish_round": r + 1})
                            need_mkt = "20001" if gid_p in ("201", "202") else ("20002" if gid_p in ("203", "204", "205") else "20003")
                            if int(state["markets"].get(need_mkt, {}).get("state", 0) or 0) == 3:
                                est_p = float(db["goods"][gid_p]["ref_sell_price"])
                                for m_cfg in db["markets"]:
                                    if str(m_cfg["id"]) == need_mkt:
                                        for pr in m_cfg.get("products") or []:
                                            if str(pr["goods_id"]) == gid_p:
                                                est_p = float(pr["price_min"]) + 0.75 * (float(pr["price_max"]) - float(pr["price_min"]))
                                if int(state["staff"]["by_role"]["1"]["active"]) >= 1:
                                    est_p *= 1.04
                                da = max_mat * est_p * 0.20
                                comp["cash"] += da * 0.97
                                cum_rev += da
                                cum_exp += da * 0.03
                                downpaid_qty[gid_p] = downpaid_qty.get(gid_p, 0) + max_mat
                            round_evs.append(f"排产L{ws_id}:{ls.get('product')}×{max_mat}")

                elif cat == "procurement":
                    proc_data = tp.get("procurement") or {}
                    for po in proc_data.get("orders") or []:
                        lid = int(po.get("logistics_id", 5))
                        bc = float(po.get("batch_cost", 0) or 0)
                        if bc > 0 and float(comp["cash"]) >= bc + float(proc_data.get("safety_floor", 50000)):
                            comp["cash"] -= bc
                            cum_exp += bc
                            for ln in po.get("lines") or []:
                                dl = int(ln.get("delay", 1 if lid == 5 else 2))
                                gid_ln = str(ln["goods_id"])
                                qty_ln = int(ln["qty"])
                                in_transit.append((r + dl, gid_ln, qty_ln))
                                sl_ln = _ensure_inv_slot(state, db, gid_ln)
                                if dl == 1:
                                    sl_ln["on_route"] = int(sl_ln.get("on_route", 0) or 0) + qty_ln
                                else:
                                    sl_ln["on_next_route"] = int(sl_ln.get("on_next_route", 0) or 0) + qty_ln
                            round_evs.append(f"采购{po['for_product']}×{po['kits']}套({po['logistics_name'][:2]},¥{int(bc):,})")

            if not did_state_unlock:
                break

        min_cash = min(min_cash, float(comp["cash"]))
        if float(comp["cash"]) <= 0:
            bankrupt = True
        if verbose:
            logs.append(f"R{r:02d} cash=¥{int(comp['cash']):>9,} lv={comp['level']} ord={comp['completed_orders_count']:2d} | " + " · ".join(round_evs))

    eq_salv = sum(float(db["equipment"][str(w["equipment_id"])]["sell_refund"]) for w in state["workshops"] if w.get("equipment_id"))
    eq_book = sum(float(db["equipment"][str(w["equipment_id"])]["buy_price"]) for w in state["workshops"] if w.get("equipment_id"))
    inv_v = sum(int(v.get("store", 0)) * float(db["goods"][g]["ref_buy_price"]) * 0.6 for g, v in state["inventory"].items() if g in db["goods"])
    tr_v = sum(q * float(db["goods"][g]["ref_buy_price"]) * 0.5 for _, g, q in in_transit if g in db["goods"])
    debt = sum(float(ln["principal"]) for ln in loans)
    liq_net = comp["cash"] + eq_salv + inv_v + tr_v - debt
    end_net = liq_net + stranded_tail * 0.97
    book_net = comp["cash"] + eq_book + inv_v + tr_v + stranded_tail * 0.97 - debt
    return {
        "strategy_id": strategy_id,
        "ending_cash": round(comp["cash"], 0),
        "ending_net_assets": round(end_net, 0),
        "net_profit_12m": round(end_net - init_net, 0),
        "liquidation_net_profit": round(liq_net - init_net, 0),
        "book_net_profit": round(book_net - init_net, 0),
        "stranded_tail": round(stranded_tail, 0),
        "min_cash": round(min_cash, 0),
        "bankrupt": bankrupt,
        "final_level": int(comp["level"]),
        "completed_orders": int(comp["completed_orders_count"]),
        "logs": logs,
    }


def main():
    print("=== 1. SIMULATOR 12-MONTH BENCHMARK (DETERMINISTIC + 24x MONTE CARLO) ===")
    r1 = make_preset_state("r1_standard")
    cmp12 = compare_strategies(r1, total_rounds=12, risk_style="balanced", mc_runs=24)
    for s in cmp12["strategies"]:
        print(
            f"  {s['strategy_id']:20s} | P12={int(s['net_profit_12m']):+9,} | expP={int(s['expected_net_profit']):+9,} "
            f"| bookP={int(s['book_net_profit']):+9,} | minC={int(s['min_cash']):8,} | bk={s['bankrupt_rate']:.0%}"
        )
    best = cmp12["strategies"][0]
    assert best["net_profit_12m"] >= 500000, f"Best strategy P12 < 500k: {best['net_profit_12m']}"
    assert best["expected_net_profit"] >= 500000, f"Best strategy expP < 500k: {best['expected_net_profit']}"
    assert best["bankrupt_rate"] == 0.0, f"Best strategy bankrupt_rate != 0: {best['bankrupt_rate']}"

    print("\n=== 2. STRATEGIC AI OPTIONS & BLUEPRINTS ===")
    opts = get_strategic_options()
    assert len(opts["product_types"]) == 4 and len(opts["products"]) == 8 and len(opts["markets"]) == 8
    for pt, pid, mid in [
        ("auto", "auto", "auto"),
        ("shell", "202", "20001"),
        ("hub", "203", "20002"),
        ("robot", "301", "20003"),
        ("shell", "202", "20004"),
        ("robot", "303", "20006"),
    ]:
        sp = build_strategic_blueprint(r1, pt, pid, mid, total_rounds=12)
        assert len(sp["round_roadmap"]) == 12
        print(
            f"  ({pt:5s},{pid:4s},{mid:5s}) -> {sp['feasibility']:22s} | P12={int(sp['simulation']['expected_net_profit_12m']):+9,} "
            f"| bk={sp['simulation']['bankrupt']} | mkts={len(sp['prerequisites']['market_chain'])}"
        )
        if mid == "20006":
            assert sp["feasibility"] == "infeasible_in_horizon", "20006 should warn infeasible_in_horizon for 12 rounds"

    print("\n=== 3. CLOSED-LOOP build_turn_plan() 12-MONTH EXECUTION ===")
    cl = run_turn_planner_closed_loop("seasonal_arbitrage", {"product_type": "auto", "product_id": "auto", "market_id": "auto"}, total_rounds=12, verbose=True)
    for ln in cl["logs"]:
        print(" ", ln)
    print(
        f"CLOSED-LOOP SUMMARY: ending_net={int(cl['ending_net_assets']):,} | P12={int(cl['net_profit_12m']):+,} "
        f"| liqP={int(cl['liquidation_net_profit']):+,} | bookP={int(cl['book_net_profit']):+,} "
        f"| minC={int(cl['min_cash']):,} | bk={cl['bankrupt']} | lv={cl['final_level']} | ord={cl['completed_orders']}"
    )
    assert not cl["bankrupt"], "Closed-loop went bankrupt!"
    assert cl["min_cash"] > 20000, f"Closed-loop min_cash too low: {cl['min_cash']}"
    assert cl["net_profit_12m"] >= 500000, f"Closed-loop P12 < 500k: {cl['net_profit_12m']}"
    print("\nALL 12-MONTH CLOSED-LOOP & STRATEGIC AI SELF-TESTS PASSED!")


if __name__ == "__main__":
    main()
