# -*- coding: utf-8 -*-
"""
Turn-by-Turn Tactical Solver (L4) for Business Simulator v3.

Takes the normalized GlobalState + chosen long-horizon strategy + target horizon
and emits:
  1) Scored live B2B orders & tenders with prerequisite checks and deadline safety
  2) Line-matched BOM material procurement plan with seasonal supplier & freight choice
  3) 3-6 prioritized, zero-redundancy action cards for the current round, each verified
     via core.global_reader.check_prerequisites() and checked against next-round burn
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Tuple

from core.global_reader import (
    check_prerequisites,
    diagnose_global_state,
    load_rules_db,
)
from core.simulator import (
    STRATEGY_CATALOG,
    _best_sell_price,
    _calc_freight,
    _line_formula,
    _target_plan_for_strategy,
)

TASK_DOMAIN_MAP: Dict[str, Tuple[str, str]] = {
    "build_equipment": ("production", "🏭 生产任务"),
    "warehouse_ops": ("production", "🏭 生产任务"),
    "procurement": ("production", "🏭 生产任务"),
    "production": ("production", "🏭 生产任务"),
    "deliver_orders": ("market", "📣 市场任务"),
    "take_order": ("market", "📣 市场任务"),
    "revenue_push": ("market", "📣 市场任务"),
    "market_dev": ("market", "📣 市场任务"),
    "loan": ("finance_hr", "💰 财务与人事"),
    "cost_control": ("finance_hr", "💰 财务与人事"),
    "staffing": ("finance_hr", "💰 财务与人事"),
    "rd_tech": ("rd_infra", "🔬 研发与基建"),
    "company_expand": ("rd_infra", "🔬 研发与基建"),
    "dev_and_market": ("rd_infra", "🔬 研发与基建"),
}


def infer_task_domain(category: str) -> Tuple[str, str]:
    return TASK_DOMAIN_MAP.get(str(category or "").strip(), ("production", "🏭 生产任务"))


def _resolve_active_blueprint(
    state: Dict[str, Any],
    strategy_id: str,
    total_rounds: int,
    strategic_goal: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    if strategic_goal:
        pt = str(strategic_goal.get("product_type") or "auto").strip().lower()
        pid = str(strategic_goal.get("product_id") or "auto").strip()
        mid = str(strategic_goal.get("market_id") or "auto").strip()
        if pt != "auto" or pid != "auto" or mid != "auto":
            from core.strategic_planner import build_strategic_blueprint
            sp_res = build_strategic_blueprint(
                state,
                product_type=pt,
                product_id=pid,
                market_id=mid,
                total_rounds=total_rounds,
            )
            return dict(sp_res["blueprint"])
    return _target_plan_for_strategy(strategy_id, total_rounds)


def _need_market_for_goods(gid: str) -> str:
    if gid in ("201", "202"):
        return "20001"
    if gid in ("203", "204", "205"):
        return "20002"
    return "20003"


def _market_dev_progress(mkts: Dict[str, Any], db: Dict[str, Any], mid: str) -> Tuple[int, int, int]:
    """Return (state, dev_time, develop_rounds) for a market id."""
    m = mkts.get(str(mid), {})
    st = int(m.get("state", 0) or 0)
    dt = int(m.get("dev_time", 0) or 0)
    mcfg = next((x for x in db.get("markets", []) if str(x.get("id")) == str(mid)), None)
    req = int(mcfg.get("develop_rounds", 1) or 1) if mcfg else 1
    return st, dt, req


def _seasonal_supplier_price(
    db: Dict[str, Any],
    goods_id: str,
    month_of_year: int,
    supplier_levels: Optional[Dict[str, Any]] = None,
) -> Tuple[float, str, str]:
    """Return best supplier unit price, supplier_id, supplier_name using real tiers & open_months."""
    gmeta = db["goods"].get(goods_id, {})
    best_p = float(gmeta.get("ref_buy_price", 0.0) or 0.0)
    best_sid = "10"
    best_sname = "参考均价/常规"
    found_sup = False
    sup_lv_map = supplier_levels or {}

    for sup in db.get("suppliers", []):
        open_m = sup.get("open_months") or []
        if open_m and month_of_year not in open_m:
            continue
        sid = str(sup.get("id", ""))
        tiers = sup.get("tiers") or {}
        if isinstance(tiers, dict) and tiers:
            lv_info = sup_lv_map.get(sid) or {}
            t_key = str(lv_info.get("level", 1) or 1)
            tier_items = tiers.get(t_key) or tiers.get("1") or []
        else:
            tier_items = sup.get("goods", [])
        for item in tier_items:
            iid = str(item.get("item_id") or item.get("goods_id") or "")
            if iid == str(goods_id):
                p = float(item.get("unit_price") or item.get("price") or 0.0)
                if p > 0 and ((not found_sup) or p < best_p):
                    best_p = p
                    best_sid = sid
                    best_sname = str(sup.get("name", best_sid))
                    found_sup = True
    return best_p, best_sid, best_sname


def _bom_unit_cost(db: Dict[str, Any], gid: str, month_of_year: int) -> float:
    """Estimate reference BOM cost per finished unit (falls back to ref_buy_price * 0.72)."""
    for fm in db.get("formulas", []):
        if str(fm.get("goods_id")) == str(gid):
            cost = 0.0
            for m in fm.get("materials_per_unit", []):
                p, _, _ = _seasonal_supplier_price(db, str(m["item_id"]), month_of_year)
                cost += p * int(m.get("qty_per_unit", 1) or 1)
            if cost > 0:
                return cost
    return float(db["goods"].get(gid, {}).get("ref_buy_price", 0.0) or 0.0) * 0.72


def evaluate_live_orders(state: Dict[str, Any], total_rounds: int = 12) -> List[Dict[str, Any]]:
    """
    Evaluate all live orders & tenders in state['orders'] + state['tenders'].
    Ranks pending/takeable orders and active unshipped orders by net cash contribution,
    delivery feasibility, penalty risk, and prerequisite check.
    """
    db = load_rules_db()
    comp = state.get("company", {})
    period = int(comp.get("period", 1) or 1)
    moy = int(comp.get("month_of_year") or (((period - 1) % 12) + 1))
    inv = state.get("inventory", {})
    workshops = state.get("workshops", [])
    markets = state.get("markets", {})
    sup_levels = state.get("supplier_levels")

    # Monthly production capability currently available by goods_id
    cap_by_gid: Dict[str, int] = {}
    for w in workshops:
        eid = w.get("equipment_id")
        if eid and w.get("state") in (1, 2, 3):
            for c in db["equipment"].get(str(eid), {}).get("can_produce", []):
                cgid = str(c["goods_id"])
                cap_by_gid[cgid] = max(cap_by_gid.get(cgid, 0), int(c.get("monthly_capacity", 0) or 0))

    evaluated: List[Dict[str, Any]] = []
    all_rows = list(state.get("orders", [])) + list(state.get("tenders", []))
    for row in all_rows:
        st = int(row.get("state", 0) or 0)
        # Skip already delivered/completed/cancelled orders when scoring new actions (state >= 2 or < 0)
        if st not in (0, 1):
            continue

        order_val = float(row.get("order_price", 0.0) or 0.0)
        break_money = float(row.get("break_money", 0.0) or 0.0)
        end_p = int(row.get("end_period", period + 3) or (period + 3))
        rounds_left = max(0, end_p - period)
        items = row.get("items") or []
        est_bom = 0.0
        ready_stock_cover_ratio = 1.0
        pipeline_cover_ratio = 1.0
        item_summaries = []
        can_produce_all = True
        est_prod_months = 0

        for it in items:
            gid = str(it.get("goods_id") or it.get("id") or "")
            qty = int(it.get("qty") or it.get("num") or 0)
            if not gid or qty <= 0:
                continue
            gmeta = db["goods"].get(gid, {})
            in_store = int(inv.get(gid, {}).get("store", 0) or 0)
            in_prod = int(inv.get(gid, {}).get("in_product", 0) or 0)
            avail = in_store + in_prod
            ready_cover = min(1.0, in_store / max(1, qty))
            pipe_cover = min(1.0, avail / max(1, qty))
            ready_stock_cover_ratio = min(ready_stock_cover_ratio, ready_cover)
            pipeline_cover_ratio = min(pipeline_cover_ratio, pipe_cover)
            est_bom += _bom_unit_cost(db, gid, moy) * qty

            need_from_prod = max(0, qty - in_store)
            shortfall = max(0, qty - avail)
            cap = cap_by_gid.get(gid, 0)
            if need_from_prod > 0:
                in_prod_wait = 1 if in_prod > 0 else 0
                if shortfall > 0:
                    if cap <= 0:
                        can_produce_all = False
                        est_prod_months = max(est_prod_months, 99)
                    else:
                        est_prod_months = max(est_prod_months, max(in_prod_wait, math.ceil(need_from_prod / cap)))
                elif in_prod > 0:
                    # 全部缺口已在产线生产中，按月推进需下月初完工入库
                    est_prod_months = max(est_prod_months, 1)

            if in_prod > 0:
                item_summaries.append(f"{gmeta.get('name', gid)}×{qty}(库{in_store}/在产{in_prod})")
            else:
                item_summaries.append(f"{gmeta.get('name', gid)}×{qty}(库{in_store})")

        if not items:
            tqty = int(row.get("total_qty", 0) or 0)
            est_bom = order_val * 0.65
            item_summaries.append(f"综合标的×{tqty}")

        # Pick fastest safe outbound logistics that keeps tail before horizon & deadline
        rem_horizon = max(1, total_rounds - period)
        lid = 1 if (rem_horizon >= 3 and rounds_left >= 2) else (2 if rem_horizon >= 2 else 3)
        freight, delay = _calc_freight(db, lid, order_val)
        tax_est = order_val * 0.03
        est_net_profit = round(order_val - est_bom - freight - tax_est, 0)

        mid = str(row.get("market_id", ""))
        mkt_open = int(markets.get(mid, {}).get("state", 0) or 0) == 3
        order_ref = str(row.get("order_no") or row.get("db_id") or "")
        prereq = check_prerequisites(state, "take_order", order_ref)
        if not row.get("is_tender") and not mkt_open:
            mname_req = next((m["name"] for m in db.get("markets", []) if str(m["id"]) == mid), mid)
            prereq = {
                **prereq,
                "allowed": False,
                "missing": list(prereq.get("missing", [])) + [f"尚未开放「{mname_req}」"],
            }
        ready_to_deliver = bool(st == 1 and ready_stock_cover_ratio >= 1.0)
        in_production_waiting = bool(st == 1 and ready_stock_cover_ratio < 1.0 and pipeline_cover_ratio >= 1.0)
        deadline_safe = (ready_stock_cover_ratio >= 1.0 and rounds_left >= 1) or (can_produce_all and est_prod_months <= max(0, rounds_left))
        feasible = prereq["allowed"] and (can_produce_all or pipeline_cover_ratio >= 1.0) and deadline_safe and rounds_left >= 1

        if ready_to_deliver:
            recommendation = "立即出库交付"
            score = est_net_profit + 100000.0
        elif in_production_waiting:
            recommendation = "在产待完工(下月入库再交货)"
            score = est_net_profit + 40000.0
        elif st == 1:
            recommendation = f"在手备货中(现货{int(ready_stock_cover_ratio * 100)}%)"
            score = est_net_profit + 20000.0
        elif st == 0 and prereq["allowed"] and can_produce_all and deadline_safe and est_net_profit > 0:
            recommendation = "推荐接单" if rounds_left >= 2 else "高紧迫可接"
            score = est_net_profit + (30000.0 if row.get("is_tender") else 0.0)
        elif not prereq["allowed"]:
            recommendation = f"前置不足({','.join(prereq['missing'][:2])})"
            score = est_net_profit - 200000.0
        elif not can_produce_all:
            recommendation = "缺对应产线"
            score = est_net_profit - 120000.0
        elif not deadline_safe:
            recommendation = f"交期/产能不足(需{est_prod_months}月>剩{rounds_left}月)"
            score = est_net_profit - 150000.0
        else:
            recommendation = "利润偏低/观察"
            score = est_net_profit - 50000.0

        evaluated.append({
            "db_id": int(row.get("db_id", 0) or 0),
            "order_no": row.get("order_no") or str(row.get("db_id", "")),
            "client_name": row.get("client_name", ""),
            "market_id": mid,
            "market_open": mkt_open,
            "is_tender": bool(row.get("is_tender", False)),
            "state": st,
            "state_label": row.get("state_label", ""),
            "end_period": end_p,
            "rounds_left": rounds_left,
            "est_prod_months": est_prod_months,
            "deadline_safe": deadline_safe,
            "order_price": round(order_val, 0),
            "break_money": round(break_money, 0),
            "est_bom_cost": round(est_bom, 0),
            "est_freight": round(freight, 0),
            "est_net_profit": est_net_profit,
            "stock_cover_pct": round(ready_stock_cover_ratio * 100.0, 1),
            "in_prod_cover_pct": round(pipeline_cover_ratio * 100.0, 1),
            "ready_to_deliver": ready_to_deliver,
            "in_production_waiting": in_production_waiting,
            "feasible": feasible,
            "recommendation": recommendation,
            "missing": prereq["missing"],
            "score": round(score, 0),
            "items_summary": "；".join(item_summaries),
        })

    evaluated.sort(key=lambda x: x["score"], reverse=True)
    return evaluated


def _project_next_burn(state: Dict[str, Any], db: Dict[str, Any]) -> Tuple[float, Dict[str, Any]]:
    """Compute exact next-round cash burn (fixed + active/pending wages + 1x/2x maintenance + due loans)."""
    comp = state.get("company", {})
    period = int(comp.get("period", 1) or 1)
    lv = int(comp.get("level", 1) or 1)
    cash = float(comp.get("cash", 0.0) or 0.0)
    expand_map = {int(x["level"]): x for x in db["company_expand"]}
    fixed_cost = float(expand_map.get(lv, expand_map[1])["effects"]["fixed_cost"])

    staff_by_role = state.get("staff", {}).get("by_role", {})
    wage_burn = 0.0
    for e in db["employees"]:
        rinfo = staff_by_role.get(e["id"], {})
        cnt = int(rinfo.get("active", 0) or 0) + int(rinfo.get("pending_next_round", 0) or 0)
        wage_burn += cnt * float(e["monthly_wage"])

    maint_cost = 0.0
    for w in state.get("workshops", []):
        eid = w.get("equipment_id")
        st = int(w.get("state", -1) or -1)
        if not eid or st not in (1, 2, 3):
            continue
        eq = db["equipment"].get(str(eid), {})
        base_m = float(eq.get("base_monthly_maintenance", 0.0) or 0.0)
        if st == 3:
            maint_cost += float(eq.get("active_monthly_maintenance", base_m * 2.0) or (base_m * 2.0))
        else:
            maint_cost += base_m

    loan_due_soon = 0.0
    for ln in state.get("loans", {}).get("active", []):
        rem = int(ln.get("end_period", 999)) - period
        if rem == 1:
            loan_due_soon += float(ln.get("repay_total", ln.get("principal", 0.0)) or 0.0)
        elif rem == 2:
            loan_due_soon += float(ln.get("repay_total", ln.get("principal", 0.0)) or 0.0) * 0.5

    monthly_op_burn = fixed_cost + wage_burn + maint_cost
    total_burn = monthly_op_burn + loan_due_soon
    runway_months = round(cash / max(1.0, monthly_op_burn), 1) if cash > 0 else 0.0
    breakdown = {
        "fixed_cost": round(fixed_cost, 0),
        "wage_burn": round(wage_burn, 0),
        "maintenance": round(maint_cost, 0),
        "loan_due_reserve": round(loan_due_soon, 0),
        "monthly_operating_burn": round(monthly_op_burn, 0),
        "total_next_burn": round(total_burn, 0),
        "runway_months": runway_months,
    }
    return total_burn, breakdown


def build_status_monitor(
    state: Dict[str, Any],
    db: Dict[str, Any],
    burn_detail: Dict[str, Any],
    live_orders: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Comprehensive 6-dimension real-time enterprise status monitor and anti-bankruptcy watchdog."""
    comp = state.get("company", {})
    period = int(comp.get("period", 1) or 1)
    moy = int(comp.get("month_of_year") or (((period - 1) % 12) + 1))
    cash = float(comp.get("cash", 0.0) or 0.0)
    loans = state.get("loans", {})
    quota_left = float(loans.get("remaining_quota", 0.0) or 0.0)
    used_loan = float(loans.get("used_principal", 0.0) or 0.0)
    total_next_burn = float(burn_detail.get("total_next_burn", 0.0) or 0.0)
    monthly_op_burn = float(burn_detail.get("monthly_operating_burn", 0.0) or 0.0)
    runway_months = float(burn_detail.get("runway_months", 0.0) or 0.0)

    alerts: List[Dict[str, Any]] = []

    def _alert(
        level: str,
        category: str,
        title: str,
        detail: str,
        fix_skill: Optional[str] = None,
        fix_params: Optional[Dict[str, Any]] = None,
        fix_label: Optional[str] = None,
    ) -> None:
        item: Dict[str, Any] = {"level": level, "category": category, "title": title, "detail": detail}
        if fix_skill:
            item["fix_skill"] = fix_skill
            item["fix_params"] = fix_params or {}
            if fix_label:
                item["fix_label"] = fix_label
        alerts.append(item)

    # 1. Cash health & bankruptcy countdown
    active_loans = [
        {
            "type": int(ln.get("type", 3) or 3),
            "principal": float(ln.get("principal", 0.0) or 0.0),
            "repay_total": float(ln.get("repay_total", ln.get("principal", 0.0)) or 0.0),
            "end_period": int(ln.get("end_period", 0) or 0),
            "months_left": max(0, int(ln.get("end_period", 0) or 0) - period),
        }
        for ln in loans.get("active", [])
    ]
    loan_type_rec = "创业" if period <= 2 else ("商业" if moy in (3, 9) else "临时")
    loan_term_rec = {"创业": 15, "商业": 8, "临时": 4}[loan_type_rec]
    if cash <= 0:
        _alert("critical", "cash", "公司现金为负，已触发破产红线", f"当前现金 ¥{int(cash):,}，每月刚性开支 ¥{int(monthly_op_burn):,}。")
    elif cash < total_next_burn:
        need_loan = min(quota_left, max(100000.0, math.ceil(max(0.0, total_next_burn * 2.5 - cash) / 10000.0) * 10000.0))
        _alert(
            "critical", "cash",
            f"下月破产预警：现金不足覆盖刚性支出 ¥{int(total_next_burn):,}",
            f"当前现金 ¥{int(cash):,} 仅够约 {runway_months} 个月；不回款或申贷下个月必破产！",
            fix_skill="skill_apply_loan" if quota_left >= 10000 else None,
            fix_params={"loan_type": loan_type_rec, "amount": int(need_loan), "months": loan_term_rec} if quota_left >= 10000 else None,
        )
    elif runway_months < 2.5 and period >= 2:
        _alert("warn", "cash", f"资金安全垫偏薄（仅够扛 {runway_months} 个月）", f"当前现金 ¥{int(cash):,}，每月固定+工资+维护净烧 ¥{int(monthly_op_burn):,}。")

    # 2. Warehouse & material pipeline inspection
    inv = state.get("inventory", {})
    goods_cfg = db.get("goods", {})
    raw_stock: List[Dict[str, Any]] = []
    finished_stock: List[Dict[str, Any]] = []
    pending_inbound: List[Dict[str, Any]] = []
    pending_outbound: List[Dict[str, Any]] = []
    pending_material_out: List[Dict[str, Any]] = []
    pending_delivery_out: List[Dict[str, Any]] = []
    in_transit: List[Dict[str, Any]] = []
    in_production: List[Dict[str, Any]] = []
    in_transit_raw_qty = 0

    for gid, item in inv.items():
        gmeta = goods_cfg.get(str(gid), {})
        tcode = int(gmeta.get("type_code", 0) or 0)
        name = item.get("name") or gmeta.get("name", str(gid))
        store = int(item.get("store", 0) or 0)
        not_in = int(item.get("not_input", 0) or 0)
        deliv = int(item.get("delivery", 0) or 0)
        al_mat = int(item.get("al_material", 0) or 0)
        on_r = int(item.get("on_route", 0) or 0) + int(item.get("on_next_route", 0) or 0)
        in_p = int(item.get("in_product", 0) or 0)
        if store > 0:
            (raw_stock if tcode == 1 else finished_stock).append({"goods_id": str(gid), "name": name, "qty": store})
        if not_in > 0:
            pending_inbound.append({"goods_id": str(gid), "name": name, "qty": not_in, "type_code": tcode})
        if deliv > 0:
            pending_delivery_out.append({"goods_id": str(gid), "name": name, "qty": deliv, "kind": "订单交货"})
        if al_mat > 0:
            pending_material_out.append({"goods_id": str(gid), "name": name, "qty": al_mat, "kind": "生产领料"})
        if on_r > 0:
            in_transit.append({"goods_id": str(gid), "name": name, "qty": on_r})
            if tcode == 1:
                in_transit_raw_qty += on_r
        if in_p > 0:
            in_production.append({"goods_id": str(gid), "name": name, "qty": in_p})

    pending_outbound = pending_delivery_out + pending_material_out
    if pending_delivery_out:
        _alert(
            "critical", "warehouse",
            f"仓库有 {len(pending_delivery_out)} 笔订单成品待交货出库",
            "、".join(f"{x['name']}×{x['qty']}" for x in pending_delivery_out[:4]) + "；成品已就绪，请立即确认出库交货回笼货款！",
            fix_skill="skill_warehouse_auto", fix_params={},
        )
    if pending_material_out:
        _alert(
            "critical", "warehouse",
            f"仓库有 {len(pending_material_out)} 笔生产领料待「领用」出库",
            "、".join(f"{x['name']}×{x['qty']}" for x in pending_material_out[:4]) + "；排产后需点「领用」向车间发料开工（生产按月结算，成品将于下个月初完工入库后再对客户交货）。",
            fix_skill="skill_warehouse_auto", fix_params={},
        )
    if pending_inbound:
        has_finished_in = any(int(x.get("type_code", 0) or 0) != 1 for x in pending_inbound)
        in_tip = "成品完工待一键入库，入库后即可对客户订单交货。" if has_finished_in else "到货原料待一键入库，入库后即可排产领料。"
        _alert(
            "warn", "warehouse",
            f"仓库有 {len(pending_inbound)} 项到货待入库",
            "、".join(f"{x['name']}×{x['qty']}" for x in pending_inbound[:4]) + "；" + in_tip,
            fix_skill="skill_warehouse_auto", fix_params={},
        )

    # 3. Workshops & misbound task monitor
    ptasks = state.get("product_tasks", []) or []
    misbound_tasks = [
        t for t in ptasks
        if int(t.get("state", 0) or 0) == 0 and (int(t.get("workshopid", 0) or 0) == 0 or "自定义" in str(t.get("info", "")))
    ]
    if misbound_tasks:
        _alert(
            "critical", "workshops",
            f"发现 {len(misbound_tasks)} 条排产任务绑在「自定义生产线」",
            "自定义生产线永远不会真正生产，请进「调整生产任务」改绑为「生产线1/2」！",
        )

    ws_monitor: List[Dict[str, Any]] = []
    idling_ws_ids: List[int] = []
    built_or_active = 0
    for w in state.get("workshops", []):
        st = int(w.get("state", -1) or -1)
        if st < 0:
            continue
        wid = int(w.get("workshop_id", 0) or 0)
        eid = str(w.get("equipment_id") or "")
        eq_meta = db["equipment"].get(eid, {}) if eid else {}
        eq_name = w.get("equipment_name") or eq_meta.get("name") or "空置车间"
        w_tasks = [t for t in ptasks if int(t.get("workshopid", 0) or 0) == wid]
        active_task = next((t for t in w_tasks if int(t.get("state", 0) or 0) > 0), None)
        can_gids = {str(c.get("goods_id")) for c in eq_meta.get("can_produce", [])}
        has_in_prod = any(str(x["goods_id"]) in can_gids for x in in_production)
        is_producing = bool(st == 3 and (w.get("goods_id") or active_task or has_in_prod))

        if st == 0:
            status_tag = "空置未建线"
        elif st == 1:
            status_tag = "搭建中(下月完工)"
        elif st == 2:
            status_tag = "已建成未启动"
            built_or_active += 1
            idling_ws_ids.append(wid)
        elif is_producing:
            status_tag = "生产中"
            built_or_active += 1
        else:
            status_tag = "空转停产(0产出)"
            built_or_active += 1
            idling_ws_ids.append(wid)

        ws_monitor.append({
            "workshop_id": wid,
            "equipment_id": eid or None,
            "equipment_name": eq_name,
            "state": st,
            "status_tag": status_tag,
            "is_idling": status_tag in ("已建成未启动", "空转停产(0产出)"),
            "producing_goods": goods_cfg.get(str(w.get("goods_id")), {}).get("name") if w.get("goods_id") else None,
        })

    if built_or_active > 0 and not raw_stock and not pending_inbound and in_transit_raw_qty == 0:
        if in_production:
            _alert(
                "warn", "warehouse",
                "原料库存已见底（当前产线正在消耗在产料）",
                "仓库原料余额与在途均已为 0，建议提前采购续料，避免本批产完后下个月断料停产。",
            )
        else:
            _alert(
                "critical", "warehouse",
                "断料停产预警：已建成产线但原料库存与在途均为 0",
                f"车间 {built_or_active} 条产线无原料可投料，本回合将 0 产出却继续扣运维费！请立即采购原料。",
            )
    if idling_ws_ids and (raw_stock or pending_inbound or in_transit_raw_qty > 0 or in_production):
        stalled_names = [f"车间{w['workshop_id']}({w['equipment_name']}·{w['status_tag']})" for w in ws_monitor if w["is_idling"]]
        _alert(
            "critical", "workshops",
            f"产线空转预警：{'、'.join(stalled_names)} 未产出",
            "有产线未真正投产（请检查是否完成排产保存、发送物料申请及仓库出库领料）。",
        )

    # 4. Staff utilization monitor
    staff_raw = state.get("staff", {})
    by_role = staff_raw.get("by_role", {})
    dept_rows = []
    idle_warn_parts = []
    for e in db["employees"]:
        r = by_role.get(e["id"], {})
        act = int(r.get("active", 0) or 0)
        idl = int(r.get("idle", 0) or 0)
        bsy = int(r.get("busy", 0) or 0)
        pnd = int(r.get("pending_next_round", 0) or 0)
        dept_rows.append({
            "role_id": e["id"], "role_name": e["role_name"],
            "active": act, "idle": idl, "busy": bsy, "pending": pnd,
            "monthly_wage": float(e["monthly_wage"]),
        })
        if idl > 0 and e["id"] in ("3", "1"):
            idle_warn_parts.append(f"{idl}名{e['role_name']}闲置(¥{int(idl * float(e['monthly_wage'])):,}/月)")
    if idle_warn_parts:
        _alert("warn", "staff", "高薪人员闲置提醒", "当前 " + "、".join(idle_warn_parts) + "，建议立即安排研发或市场/谈单。")

    # 5. Markets & R&D match check (evaluate first so zero-revenue monitor knows whether any market is open)
    mkts = state.get("markets", {})
    open_mkts = [m["name"] for m in mkts.values() if int(m.get("state", 0) or 0) == 3]
    dev_mkts: List[str] = []
    for mid_k, m_val in mkts.items():
        mst_k, mdev_k, mreq_k = _market_dev_progress(mkts, db, mid_k)
        if mst_k != 3 and (mst_k in (1, 2) or mdev_k > 0):
            dev_mkts.append(f"{m_val['name']}({mdev_k}/{mreq_k})")
    skills_in_prog = [
        f"{sk['name']}({sk['lv']}/{sk['required']})"
        for sk in (state.get("skills", {}) or {}).values()
        if int(sk.get("lv", 0) or 0) > 0 and not sk.get("completed")
    ]
    missing_mkt_name: Optional[str] = None
    for w in ws_monitor:
        eid = w.get("equipment_id")
        if not eid:
            continue
        cprod = db["equipment"].get(str(eid), {}).get("can_produce", [])
        if cprod:
            need_mid = _need_market_for_goods(str(cprod[0]["goods_id"]))
            mst, mdev, _ = _market_dev_progress(mkts, db, need_mid)
            if mst == 0 and mdev == 0:
                mname = next((m["name"] for m in db["markets"] if m["id"] == need_mid), need_mid)
                missing_mkt_name = mname
                _alert(
                    "warn", "markets",
                    f"产线配套市场「{mname}」尚未开始开发",
                    f"已建「{w['equipment_name']}」，建议同步开发「{mname}」以免产出来卖不掉。",
                    fix_skill="skill_dev_and_market",
                    fix_params={"skills": [], "markets": [mname]},
                    fix_label=f"一键开发「{mname}」",
                )
                break

    # 6. Orders & zero-revenue monitor
    b2b_orders = list(state.get("orders", []))
    tender_orders = list(state.get("tenders", []))
    orders_all = b2b_orders + tender_orders
    active_cnt = sum(1 for o in orders_all if int(o.get("state", 0) or 0) == 1)
    b2b_takeable = sum(1 for o in b2b_orders if int(o.get("state", 0) or 0) == 0)
    tender_takeable = sum(1 for o in tender_orders if int(o.get("state", 0) or 0) == 0)
    takeable_cnt = b2b_takeable + tender_takeable
    waiting_tail_cnt = sum(1 for o in orders_all if int(o.get("state", 0) or 0) == 2)
    completed_cnt = sum(1 for o in orders_all if int(o.get("state", 0) or 0) == 3)
    urgent_orders = [o for o in live_orders if int(o.get("state", 0) or 0) == 1 and int(o.get("rounds_left", 9) or 9) <= 1]
    if urgent_orders:
        _alert(
            "critical", "orders",
            f"{len(urgent_orders)} 笔在手订单即将到期违约！",
            "、".join(f"{o['client_name']}({o['items_summary']})" for o in urgent_orders[:2]) + "，请优先交付或空运挽救。",
        )
    elif period >= 2 and active_cnt == 0 and completed_cnt == 0:
        if len(open_mkts) == 0:
            target_m = missing_mkt_name or "小额外壳市场"
            tender_note = f"（另有 {tender_takeable} 笔招标会标书）" if tender_takeable else ""
            if not dev_mkts:
                _alert(
                    "warn", "orders",
                    f"0 收入预警：第 {period} 个月仍无在手或已交付订单",
                    f"当前尚未开通任何销售市场{tender_note}，需先开发「{target_m}」才能刷出并承接普通订单。",
                    fix_skill="skill_dev_and_market",
                    fix_params={"skills": [], "markets": [target_m]},
                    fix_label=f"一键开发「{target_m}」",
                )
            else:
                _alert(
                    "warn", "orders",
                    f"0 收入预警：第 {period} 个月仍无在手或已交付订单",
                    f"「{dev_mkts[0]}」正在开发中，开通后即可刷出并承接订单（当前另有 {tender_takeable} 笔招标书）。",
                )
        else:
            tender_note = f"（另有 {tender_takeable} 笔招标书）" if tender_takeable else ""
            _alert(
                "warn", "orders",
                f"0 收入预警：第 {period} 个月仍无在手或已交付订单",
                f"当前已开通市场有 {b2b_takeable} 笔普通待接订单{tender_note}，一直不接单就没有首付和货款回笼，容易被固定成本烧穿。",
                fix_skill="skill_take_order" if b2b_takeable > 0 else None,
                fix_params={} if b2b_takeable > 0 else None,
                fix_label="一键智能接单" if b2b_takeable > 0 else None,
            )

    sev_rank = {"critical": 0, "warn": 1, "ok": 2}
    alerts.sort(key=lambda x: sev_rank.get(x["level"], 9))
    overall = "critical" if any(a["level"] == "critical" for a in alerts) else ("warn" if any(a["level"] == "warn" for a in alerts) else "ok")

    return {
        "overall_status": overall,
        "alerts": alerts,
        "cash_health": {
            "cash": round(cash, 0),
            "monthly_operating_burn": round(monthly_op_burn, 0),
            "total_next_burn": round(total_next_burn, 0),
            "runway_months": runway_months,
            "loan_used": round(used_loan, 0),
            "loan_quota_left": round(quota_left, 0),
            "active_loans": active_loans,
        },
        "workshops": ws_monitor,
        "warehouse": {
            "used": int(comp.get("warehouse_used", 0) or 0),
            "capacity": int(comp.get("warehouse_capacity", 6000) or 6000),
            "free": int(comp.get("warehouse_free", 0) or 0),
            "raw_stock": raw_stock,
            "finished_stock": finished_stock,
            "pending_inbound": pending_inbound,
            "pending_outbound": pending_outbound,
            "pending_material_out": pending_material_out,
            "pending_delivery_out": pending_delivery_out,
            "in_transit": in_transit,
            "in_production": in_production,
        },
        "staff": {
            "total_active": int(staff_raw.get("total_active", 0) or 0),
            "total_pending": int(staff_raw.get("total_pending", 0) or 0),
            "max_staff": int(comp.get("max_staff", 4) or 4),
            "total_wage_per_month": round(float(staff_raw.get("total_wage_per_month", 0.0) or 0.0), 0),
            "by_dept": dept_rows,
        },
        "orders": {
            "active_count": active_cnt,
            "takeable_count": takeable_cnt,
            "waiting_tail_count": waiting_tail_cnt,
            "completed_count": completed_cnt,
            "urgent_count": len(urgent_orders),
        },
        "markets_rd": {
            "open_markets": open_mkts,
            "developing_markets": dev_mkts,
            "completed_tech_count": int(comp.get("completed_tech_count", 0) or 0),
            "in_progress_rd": skills_in_prog,
        },
    }


def plan_procurement(
    state: Dict[str, Any],
    strategy_id: str = "shell_steady",
    total_rounds: int = 12,
    max_budget: Optional[float] = None,
    austerity_mode: bool = False,
    custom_blueprint: Optional[Dict[str, Any]] = None,
    strategic_goal: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Compute exact kit-balanced material procurement recommendations aggregated across
    all active/building lines under a strict 2-month burn safety floor.
    """
    db = load_rules_db()
    comp = state.get("company", {})
    period = int(comp.get("period", 1) or 1)
    moy = int(comp.get("month_of_year") or (((period - 1) % 12) + 1))
    cash = float(comp.get("cash", 0.0) or 0.0)
    wh_free = int(comp.get("warehouse_free", 0) or 0)
    inv = state.get("inventory", {})
    markets = state.get("markets", {})
    bp = dict(custom_blueprint) if custom_blueprint is not None else _resolve_active_blueprint(state, strategy_id, total_rounds, strategic_goal)

    next_burn, burn_detail = _project_next_burn(state, db)
    monthly_op_burn = float(burn_detail.get("monthly_operating_burn", 0.0) or 0.0)
    loan_due_res = float(burn_detail.get("loan_due_reserve", 0.0) or 0.0)
    rem_rounds = total_rounds - period
    if rem_rounds <= 1:
        safety_floor = monthly_op_burn + loan_due_res
    else:
        safety_floor = max(monthly_op_burn * 2.0, 60000.0 if period == 1 else 50000.0) + loan_due_res

    safe_budget = max(0.0, cash - safety_floor)
    budget_left = safe_budget if max_budget is None else max(0.0, min(safe_budget, float(max_budget)))

    if period >= total_rounds - 1:
        return {
            "budget_safe": round(safe_budget, 0),
            "safety_floor": round(safety_floor, 0),
            "burn_detail": burn_detail,
            "wh_free_projected": wh_free,
            "items": [],
            "orders": [],
            "total_cost": 0.0,
        }

    # Aggregate real order demand per finished/semi-finished goods_id
    active_need_by_gid: Dict[str, int] = {}
    takeable_need_by_gid: Dict[str, int] = {}
    for o in list(state.get("orders", [])) + list(state.get("tenders", [])):
        ost = int(o.get("state", 0) or 0)
        if ost not in (0, 1):
            continue
        mid_o = str(o.get("market_id", ""))
        mkt_ok_o = bool(o.get("is_tender")) or int(markets.get(mid_o, {}).get("state", 0) or 0) == 3
        for it in (o.get("items") or []):
            gid_o = str(it.get("goods_id") or it.get("id") or "")
            qty_o = int(it.get("qty") or it.get("num") or 0)
            if not gid_o or qty_o <= 0:
                continue
            covered = int(inv.get(gid_o, {}).get("store", 0) or 0) + int(inv.get(gid_o, {}).get("in_product", 0) or 0)
            unmet = max(0, qty_o - covered)
            if ost == 1:
                active_need_by_gid[gid_o] = active_need_by_gid.get(gid_o, 0) + unmet
            elif ost == 0 and mkt_ok_o:
                takeable_need_by_gid[gid_o] = max(takeable_need_by_gid.get(gid_o, 0), qty_o)

    workshops = state.get("workshops", [])
    procurement_orders: List[Dict[str, Any]] = []
    total_cost = 0.0
    runway_m = float(burn_detail.get("runway_months", 0.0) or 0.0)

    # Track already-allocated in-stock/in-transit material kits across multiple lines sharing the same BOM!
    # First deduct raw materials that currently idle/ready workshops (state==2) will consume THIS month
    # so today's production store is NEVER double-counted as next month's supply.
    store_after_today: Dict[str, int] = {
        str(gid_k): int(v.get("store", 0) or 0) for gid_k, v in inv.items()
    }
    prod_outputs_set = set(str(g) for g in (bp.get("products_by_slot") or []))

    # Collect eligible lines first
    line_entries: List[Dict[str, Any]] = []
    for idx, w in enumerate(workshops):
        eid = w.get("equipment_id")
        w_st = int(w.get("state", -1) or -1)
        if not eid or w_st not in (1, 2, 3):
            continue
        pref_gid = bp["products_by_slot"][min(idx, len(bp["products_by_slot"]) - 1)]
        eq = db["equipment"].get(str(eid), {})
        cand_gids = [pref_gid] + [str(c["goods_id"]) for c in eq.get("can_produce", [])]
        chosen_fm = None
        for cg in cand_gids:
            fm = _line_formula(db, str(eid), cg)
            if fm:
                chosen_fm = fm
                break
        if not chosen_fm:
            continue
        gid_out = str(chosen_fm["goods_id"])
        need_mkt = _need_market_for_goods(gid_out)
        mkt_info = markets.get(need_mkt, {})
        mkt_open = int(mkt_info.get("state", 0) or 0) == 3
        mcfg = next((m for m in db["markets"] if m["id"] == need_mkt), None)
        mkt_rem = 0 if mkt_open else (int(mcfg["develop_rounds"]) - int(mkt_info.get("dev_time", 0)) if mcfg else 9)
        if mkt_rem > 1:
            continue
        cap_i = int(chosen_fm["monthly_capacity"])
        if w_st == 2:
            mats_today = chosen_fm["materials_per_unit"]
            max_by_store = min(
                cap_i,
                *(store_after_today.get(str(m["item_id"]), 0) // max(1, int(m["qty_per_unit"])) for m in mats_today),
            )
            if max_by_store >= max(40, int(cap_i * 0.15)):
                for m in mats_today:
                    mid_t = str(m["item_id"])
                    store_after_today[mid_t] = max(0, store_after_today.get(mid_t, 0) - max_by_store * int(m["qty_per_unit"]))
        line_entries.append({
            "ws": w,
            "w_st": w_st,
            "fm": chosen_fm,
            "gid_out": gid_out,
            "cap": cap_i,
            "mkt_open": mkt_open,
        })

    available_mat: Dict[str, int] = {
        str(gid_k): (
            store_after_today.get(str(gid_k), 0)
            + int(v.get("on_route", 0) or 0)
            + int(v.get("on_next_route", 0) or 0)
        )
        for gid_k, v in inv.items()
    }
    in_transit_next_only: Dict[str, int] = {
        str(gid_k): (store_after_today.get(str(gid_k), 0) + int(v.get("on_route", 0) or 0))
        for gid_k, v in inv.items()
    }
    # Add back raw materials consumed by TODAY's production so wh_left reflects true space when next shipment arrives!
    consumed_today = max(
        0,
        sum(int(v.get("store", 0) or 0) for v in inv.values()) - sum(store_after_today.values()),
    )
    wh_left = max(
        0,
        wh_free
        + consumed_today
        - sum(int(inv.get(g, {}).get("on_route", 0) or 0) + int(inv.get(g, {}).get("on_next_route", 0) or 0) for g in inv),
    )

    for entry in line_entries:
        w = entry["ws"]
        w_st = entry["w_st"]
        chosen_fm = entry["fm"]
        gid_out = entry["gid_out"]
        cap = entry["cap"]
        mkt_open = entry["mkt_open"]
        mats = [m for m in chosen_fm["materials_per_unit"] if str(m["item_id"]) not in prod_outputs_set or str(m["item_id"]) == gid_out]
        if not mats:
            mats = chosen_fm["materials_per_unit"]

        kits_ready = min(
            available_mat.get(str(m["item_id"]), 0) // max(1, int(m["qty_per_unit"]))
            for m in mats
        )
        kits_next_only = min(
            in_transit_next_only.get(str(m["item_id"]), 0) // max(1, int(m["qty_per_unit"]))
            for m in mats
        )
        # Deduct reserved kits for this line from available_mat so Line 2/3 properly buy their own kits!
        reserve_kits = min(cap, kits_ready)
        reserve_next = min(cap, kits_next_only)
        for m in mats:
            mid_r = str(m["item_id"])
            available_mat[mid_r] = max(0, available_mat.get(mid_r, 0) - reserve_kits * int(m["qty_per_unit"]))
            in_transit_next_only[mid_r] = max(0, in_transit_next_only.get(mid_r, 0) - reserve_next * int(m["qty_per_unit"]))

        in_prod_out = int(inv.get(gid_out, {}).get("in_product", 0) or 0)
        active_need_qty = active_need_by_gid.get(gid_out, 0)
        takeable_qty = takeable_need_by_gid.get(gid_out, 0)

        # In austerity mode with 0 active orders and running line, avoid speculative hoarding
        if austerity_mode and active_need_qty == 0 and (w_st == 3 or kits_ready >= int(cap * 0.5)):
            continue

        # Target 1.0x full monthly capacity whenever market is open & not in austerity;
        # during AF discount months (3/9月) allow 1.5x rail buffer when cash/warehouse allow!
        af_rail_ok = (
            bp["use_rail"]
            and bp.get("use_seasonal", True)
            and moy in (3, 9)
            and (total_rounds - period) >= 4
            and kits_next_only >= int(cap * 0.9)
            and (not austerity_mode)
            and runway_m >= 4.0
        )
        if austerity_mode or (not mkt_open):
            target_horizon = min(int(cap * 0.6), max(takeable_qty, int(cap * 0.5)))
        elif af_rail_ok:
            target_horizon = int(cap * 1.5)
        elif active_need_qty > cap:
            target_horizon = active_need_qty
        else:
            target_horizon = cap

        need_kits = max(0, target_horizon - kits_ready)
        if need_kits <= 0:
            continue

        # Use rail (1% freight, 2m) ONLY when next month is already covered (>=0.9x cap in store/on_route)
        use_rail = (
            bp["use_rail"]
            and (total_rounds - period) >= 4
            and kits_next_only >= int(cap * 0.9)
            and (not austerity_mode)
            and runway_m >= 4.0
        )

        kit_cost = 0.0
        mats_per_kit = 0
        mat_rows = []
        for m in mats:
            mid = str(m["item_id"])
            qpu = int(m["qty_per_unit"])
            up, sid, sname = _seasonal_supplier_price(db, mid, moy, supplier_levels=state.get("supplier_levels"))
            if bp.get("use_bulk_discount") and need_kits * qpu >= 1500:
                up = round(up * 0.975, 2)
            kit_cost += up * qpu
            mats_per_kit += qpu
            mat_rows.append({"goods_id": mid, "name": db["goods"][mid]["name"], "qpu": qpu, "unit_price": up, "supplier_id": sid, "supplier_name": sname})

        max_wh_kits = wh_left // max(1, mats_per_kit)
        max_cash_kits = int((budget_left * 0.95) // max(1.0, kit_cost))
        buy_kits = min(need_kits, max_wh_kits, max_cash_kits)
        if buy_kits < max(40, int(cap * 0.2)):
            continue

        lid = 6 if use_rail else 5
        logistics_name = "铁路直运(2月/1%)" if lid == 6 else "公路直运(1月/3%)"
        goods_val_total = sum(buy_kits * mr["qpu"] * mr["unit_price"] for mr in mat_rows)
        freight_batch, delay = _calc_freight(db, lid, goods_val_total)
        batch_cost = round(goods_val_total + freight_batch, 0)
        order_lines = []
        for mr in mat_rows:
            qty = buy_kits * mr["qpu"]
            val = qty * mr["unit_price"]
            share_fr = round(freight_batch * (val / max(1.0, goods_val_total)), 0)
            pay = round(val + share_fr, 0)
            order_lines.append({**mr, "qty": qty, "freight": share_fr, "delay": delay, "total_pay": pay})

        if batch_cost <= budget_left + 1.0:
            budget_left = max(0.0, budget_left - batch_cost)
            wh_left -= buy_kits * mats_per_kit
            total_cost += batch_cost
            procurement_orders.append({
                "workshop_id": w.get("workshop_id"),
                "for_product": db["goods"][gid_out]["name"],
                "kits": buy_kits,
                "logistics_id": lid,
                "logistics_name": logistics_name,
                "batch_cost": round(batch_cost, 0),
                "lines": order_lines,
            })

    return {
        "budget_safe": round(safe_budget, 0),
        "safety_floor": round(safety_floor, 0),
        "burn_detail": burn_detail,
        "wh_free_projected": wh_left,
        "total_cost": round(total_cost, 0),
        "orders": procurement_orders,
    }


def build_global_coordination(
    state: Dict[str, Any],
    db: Dict[str, Any],
    burn_detail: Dict[str, Any],
    live_orders: List[Dict[str, Any]],
    proc_plan: Dict[str, Any],
    status_monitor: Dict[str, Any],
    strategy_id: str,
    total_rounds: int,
) -> Dict[str, Any]:
    """Global coordination engine: 3-month rolling cashflow, strategic calendar windows, cross-dept gaps & net worth."""
    comp = state.get("company", {})
    period = int(comp.get("period", 1) or 1)
    moy = int(comp.get("month_of_year") or (((period - 1) % 12) + 1))
    cash = float(comp.get("cash", 0.0) or 0.0)
    loans = state.get("loans", {})
    active_loans = loans.get("active", [])
    quota_left = float(loans.get("remaining_quota", 0.0) or 0.0)
    op_burn = float(burn_detail.get("monthly_operating_burn", 0.0) or 0.0)

    # A. 3-month rolling cashflow forecast (no fake sales assumed, only committed tails & ready deliverables)
    receivables_t1 = 0.0
    for o in list(state.get("orders", [])) + list(state.get("tenders", [])):
        if int(o.get("state", 0) or 0) == 2:
            receivables_t1 += float(o.get("order_price", 0.0) or 0.0) * 0.30
    for o in live_orders:
        if int(o.get("state", 0) or 0) == 1 and float(o.get("stock_cover_pct", 0.0) or 0.0) >= 100.0:
            receivables_t1 += float(o.get("order_price", 0.0) or 0.0) * 0.50

    cashflow_3m: List[Dict[str, Any]] = []
    rolling_cash = cash
    for offset in range(1, min(4, max(1, total_rounds - period + 1))):
        p_next = period + offset
        m_next = ((p_next - 1) % 12) + 1
        loan_repay = sum(
            float(ln.get("repay_total", ln.get("principal", 0.0)) or 0.0)
            for ln in active_loans
            if int(ln.get("end_period", 0) or 0) == p_next
        )
        inflow = round(receivables_t1, 0) if offset == 1 else 0.0
        rolling_cash = rolling_cash + inflow - op_burn - loan_repay
        risk = "critical" if rolling_cash < 0 else ("warn" if rolling_cash < op_burn else "ok")
        cashflow_3m.append({
            "period_num": p_next,
            "month_of_year": m_next,
            "fixed_and_ops": round(op_burn, 0),
            "loan_repay": round(loan_repay, 0),
            "expected_inflow": round(inflow, 0),
            "est_ending_cash": round(rolling_cash, 0),
            "risk": risk,
        })

    # B. Upcoming strategic & loan windows
    upcoming_windows: List[Dict[str, Any]] = []
    if period <= 2 and quota_left >= 100000:
        upcoming_windows.append({
            "urgency": 0,
            "tag": "融资窗口",
            "title": "1% 创业低息贷（前两期限定）",
            "detail": f"当前剩余授信 ¥{int(quota_left):,}，下期之后将无法再借 1% 创业贷。",
        })
    for off in (0, 1, 2):
        m_chk = ((moy - 1 + off) % 12) + 1
        when_lbl = "本月生效" if off == 0 else f"{off}个月后({m_chk}月)"
        if m_chk in (3, 9):
            upcoming_windows.append({
                "urgency": off,
                "tag": "季节红利",
                "title": f"{m_chk}月 AF 低价展销 + 2% 商业贷双窗口（{when_lbl}）",
                "detail": "AF 协会全品类材料直降，且开放 2% 商业贷，适合用铁路提前备 2 个月原料。",
            })
        elif m_chk in (1, 4, 7, 10) and off <= 1:
            upcoming_windows.append({
                "urgency": off + 1,
                "tag": "半成品窗口",
                "title": f"{m_chk}月南洋机贸半成品开放（{when_lbl}）",
                "detail": "产线产能不足时可外购外壳/中枢半成品救急交单。",
            })
    for ln in active_loans:
        rem_ln = int(ln.get("end_period", 999)) - period
        if 0 < rem_ln <= 3:
            upcoming_windows.append({
                "urgency": rem_ln,
                "tag": "还款节点",
                "title": f"贷款将于第 {ln['end_period']} 期到期还本息 ¥{int(ln.get('repay_total', 0)):,}",
                "detail": f"距离还款还剩 {rem_ln} 期，请提前保留或回笼足够现金。",
            })
    rem_rounds = total_rounds - period
    if rem_rounds <= 3:
        upcoming_windows.append({
            "urgency": 0,
            "tag": "收尾清仓",
            "title": f"经营周期收尾期（剩余 {rem_rounds} 期）",
            "detail": "停止扩建与慢速铁路囤货，优先交付手头成品并回收尾款。",
        })
    upcoming_windows.sort(key=lambda x: x["urgency"])
    upcoming_windows = upcoming_windows[:6]

    # C. Cross-department synergy gaps (Workshops x R&D x Market x Staff x Warehouse)
    cross_dept_gaps: List[Dict[str, str]] = []
    workshops = state.get("workshops", [])
    done_skills = set(state.get("completed_skill_ids", []))
    skills_state = state.get("skills", {}) or {}
    markets = state.get("markets", {})
    prod_need = 0
    for w in workshops:
        st = int(w.get("state", -1) or -1)
        if st not in (1, 2, 3):
            continue
        wid = int(w.get("workshop_id", 0) or 0)
        eid = str(w.get("equipment_id") or "")
        eq_meta = db["equipment"].get(eid, {})
        eq_name = w.get("equipment_name") or eq_meta.get("name") or f"车间{wid}"
        prod_need += int(eq_meta.get("required_people", 0) or 0)
        cprod = eq_meta.get("can_produce", [])
        if cprod:
            any_unlocked = any(
                all(str(sid) in done_skills for sid in (c.get("required_skill_ids") or []))
                for c in cprod
            )
            if not any_unlocked:
                req_sids = [str(s) for s in (cprod[0].get("required_skill_ids") or []) if str(s) not in done_skills]
                in_prog_any = any(int((skills_state.get(sid) or {}).get("lv", 0) or 0) > 0 for sid in req_sids)
                if not in_prog_any:
                    req_names = [db["development_tree"].get(sid, {}).get("name", sid) for sid in req_sids[:2]]
                    cross_dept_gaps.append({
                        "dept": "产线×研发",
                        "level": "warn",
                        "title": f"车间{wid}（{eq_name}）尚缺前置研发（{' -> '.join(req_names)}）",
                        "detail": "不立项研发即使产线完工也无法生产对应产品。",
                    })
            need_mid = _need_market_for_goods(str(cprod[0]["goods_id"]))
            mst_g, mdev_g, _ = _market_dev_progress(markets, db, need_mid)
            if mst_g == 0 and mdev_g == 0:
                mname = next((m["name"] for m in db["markets"] if m["id"] == need_mid), need_mid)
                cross_dept_gaps.append({
                    "dept": "产线×市场",
                    "level": "warn",
                    "title": f"车间{wid}配套市场「{mname}」未开发",
                    "detail": "建线与开市场同步推进，完工当月就能马上接单变现。",
                })

    staff_by_role = state.get("staff", {}).get("by_role", {})
    prod_have = int(staff_by_role.get("5", {}).get("active", 0) or 0) + int(staff_by_role.get("5", {}).get("pending_next_round", 0) or 0)
    if prod_have < prod_need:
        diff = prod_need - prod_have
        cross_dept_gaps.append({
            "dept": "产线×人力",
            "level": "warn",
            "title": f"产线满负荷还差 {diff} 名生产工人",
            "detail": "招聘下月初到岗，本轮不招下月产线仍将因缺人停摆。",
        })

    wh_cap = int(comp.get("warehouse_capacity", 6000) or 6000)
    wh_used = int(comp.get("warehouse_used", 0) or 0)
    inv = state.get("inventory", {})
    in_transit_qty = sum(int(g.get("on_route", 0) or 0) + int(g.get("on_next_route", 0) or 0) for g in inv.values())
    plan_buy_qty = sum(int(ln.get("qty", 0) or 0) for po in proc_plan.get("orders", []) for ln in po.get("lines", []))
    proj_wh_pct = round(((wh_used + in_transit_qty + plan_buy_qty) / max(1, wh_cap)) * 100.0, 1)
    if proj_wh_pct >= 85.0:
        cross_dept_gaps.append({
            "dept": "采购×仓储",
            "level": "critical" if proj_wh_pct > 100.0 else "warn",
            "title": f"库容紧张预警（含在途/拟购预计占用 {proj_wh_pct}%）",
            "detail": "库容上限不足会导致采购或入库失败，建议先交货清库或升级公司扩容。",
        })

    # D. Net worth snapshot (prefer precomputed financial_summary from global_reader)
    fin = state.get("financial_summary")
    if not fin:
        eq_v = sum(
            float(db["equipment"].get(str(w["equipment_id"]), {}).get("buy_price", 0.0) or 0.0) * 0.7
            for w in workshops if w.get("equipment_id") and w.get("state") in (1, 2, 3)
        )
        inv_v = sum(
            (int(g.get("store", 0) or 0) + int(g.get("in_product", 0) or 0) + int(g.get("not_input", 0) or 0))
            * float(db["goods"].get(str(gid), {}).get("ref_buy_price") or (float(db["goods"].get(str(gid), {}).get("ref_sell_price") or 0.0) * 0.7))
            for gid, g in inv.items()
        )
        debt_v = sum(float(ln.get("repay_total", 0.0) or 0.0) for ln in active_loans)
        fin = {
            "cash": round(cash, 0),
            "inventory_value": round(inv_v, 0),
            "equipment_value": round(eq_v, 0),
            "receivables_est": round(sum(float(o.get("order_price", 0.0) or 0.0) * 0.30 for o in list(state.get("orders", [])) + list(state.get("tenders", [])) if int(o.get("state", 0) or 0) == 2), 0),
            "total_debt": round(debt_v, 0),
            "est_net_assets": round(cash + inv_v + eq_v - debt_v, 0),
            "wh_utilization_pct": round((wh_used / max(1, wh_cap)) * 100.0, 1),
        }

    # E. Overall health score (0-100) & concise executive summary
    score = 100
    score -= sum(22 if a.get("level") == "critical" else 8 for a in status_monitor.get("alerts", []))
    score -= len(cross_dept_gaps) * 6
    if any(cf["risk"] == "critical" for cf in cashflow_3m):
        score -= 18
    score = max(0, min(100, int(score)))
    if status_monitor.get("overall_status") == "critical":
        exec_sum = f"当前健康度 {score}/100（高危）：需优先止血防断链并解决红灯告警，再按路线稳步扩产。"
    elif cross_dept_gaps:
        exec_sum = f"当前健康度 {score}/100：存在 {len(cross_dept_gaps)} 项跨部门协同缺口（{cross_dept_gaps[0]['title']}），建议优先补齐。"
    else:
        exec_sum = f"当前健康度 {score}/100：资金、产线与市场协同顺畅，可按「{STRATEGY_CATALOG.get(strategy_id, {}).get('name', strategy_id)}」稳定推进。"

    return {
        "overall_health_score": score,
        "executive_summary": exec_sum,
        "cashflow_3m": cashflow_3m,
        "upcoming_windows": upcoming_windows,
        "cross_dept_gaps": cross_dept_gaps,
        "net_worth_snapshot": fin,
    }


def build_turn_plan(
    state: Dict[str, Any],
    strategy_id: str = "shell_steady",
    total_rounds: int = 12,
    strategic_goal: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Generate domain-classified, prioritized, prerequisite-checked tactical action cards
    bounded by a real-cash waterfall, aligned with Strategic AI goals.
    """
    if strategy_id not in STRATEGY_CATALOG or strategy_id == "baseline_builtin_ai":
        strategy_id = "shell_steady"
    db = load_rules_db()
    bp = _resolve_active_blueprint(state, strategy_id, total_rounds, strategic_goal)
    comp = state.get("company", {})
    period = int(comp.get("period", 1) or 1)
    moy = int(comp.get("month_of_year") or (((period - 1) % 12) + 1))
    lv = int(comp.get("level", 1) or 1)
    cash = float(comp.get("cash", 0.0) or 0.0)
    rem = total_rounds - period

    diag = diagnose_global_state(state)
    live_orders = evaluate_live_orders(state, total_rounds=total_rounds)
    next_burn, burn_detail = _project_next_burn(state, db)
    status_monitor = build_status_monitor(state, db, burn_detail, live_orders)
    wh_mon = status_monitor["warehouse"]

    monthly_op_burn = float(burn_detail.get("monthly_operating_burn", 0.0) or 0.0)
    loan_due_res = float(burn_detail.get("loan_due_reserve", 0.0) or 0.0)
    runway_months = float(burn_detail.get("runway_months", 0.0) or 0.0)
    safety_floor = (
        (monthly_op_burn + loan_due_res)
        if rem <= 1
        else (max(monthly_op_burn * 2.0, 60000.0 if period == 1 else 50000.0) + loan_due_res)
    )
    real_disposable_cash = max(0.0, cash - safety_floor)
    active_cnt = int((status_monitor.get("orders") or {}).get("active_count", 0) or 0)
    completed_cnt = max(
        int((status_monitor.get("orders") or {}).get("completed_count", 0) or 0),
        int(comp.get("completed_orders_count", 0) or 0),
    )
    austerity_mode = (runway_months < 3.5) or (cash < safety_floor * 1.2) or (period >= 2 and active_cnt == 0 and completed_cnt == 0 and cash < 220000.0)
    zero_rev_freeze = (period >= 2 and active_cnt == 0 and completed_cnt == 0)

    actions: List[Dict[str, Any]] = []
    # Real cash waterfall: NEVER pre-credit unborrowed optional/strategy loans!
    remaining_budget = real_disposable_cash
    added_monthly_burn = 0.0

    def _can_afford_with_burn(one_time_cost: float, extra_monthly: float = 0.0) -> Tuple[bool, str]:
        if one_time_cost > remaining_budget + 1e-6:
            return False, f"真实现金可支配余额仅 ¥{int(remaining_budget):,}（需保留2个月安全底线 ¥{int(safety_floor):,}）"
        new_floor = safety_floor + (added_monthly_burn + extra_monthly) * (1.0 if rem <= 1 else 2.0)
        if one_time_cost > max(0.0, cash - new_floor) - (real_disposable_cash - remaining_budget) + 1e-6 and extra_monthly > 0:
            return False, f"计入新增固定月支出 +¥{int(extra_monthly):,}/月 后安全垫跌破 2 个月底线"
        return True, ""

    def _add_card(
        priority: int,
        category: str,
        title: str,
        reason: str,
        cost: float,
        prereq_ok: bool = True,
        missing: Optional[List[str]] = None,
        rpa_skill: Optional[str] = None,
        details: Optional[List[str]] = None,
        rpa_params: Optional[Dict[str, Any]] = None,
        guide_path: str = "",
        action_tier: str = "must",
        priority_label: str = "",
        risk_warning: str = "",
    ) -> None:
        if len(actions) >= 12:
            return
        tier = action_tier if action_tier in ("urgent", "must", "optional") else "must"
        if not priority_label:
            if tier == "urgent":
                priority_label = "P0 紧急止血"
            elif tier == "optional":
                priority_label = "选做 · 需评估风险"
            elif priority <= 1:
                priority_label = "P1 核心必做"
            else:
                priority_label = "P2 推荐推进"
        rw = (risk_warning or "").strip()
        if tier == "optional" and not rw:
            rw = "该项为策略选做项，请结合现金流与交期评估风险后再执行。"
        dom_id, dom_label = infer_task_domain(category)
        actions.append({
            "id": f"act_{len(actions)+1}_{category}",
            "priority": priority,
            "action_tier": tier,
            "priority_label": priority_label,
            "task_domain": dom_id,
            "task_domain_label": dom_label,
            "risk_warning": rw,
            "category": category,
            "title": title,
            "reason": reason,
            "est_cost": round(cost, 0),
            "prereq_ok": prereq_ok,
            "missing": missing or [],
            "rpa_skill": rpa_skill,
            "rpa_params": rpa_params or {},
            "guide_path": guide_path,
            "details": details or [],
        })

    # 1. Revenue First & Warehouse Ops (deliver ready orders first, then inbound/material issue)
    ready_orders = [o for o in live_orders if o.get("ready_to_deliver")]
    pending_deliv = wh_mon.get("pending_delivery_out") or []
    pending_in = wh_mon.get("pending_inbound") or []
    pending_mat = wh_mon.get("pending_material_out") or []

    if ready_orders or pending_deliv:
        deliv_labels = []
        if pending_deliv:
            deliv_labels.append("待交货 " + "、".join(f"{x['name']}×{x['qty']}" for x in pending_deliv[:2]))
        if ready_orders:
            deliv_labels.append("现货可交 " + "、".join(f"{o['client_name']}" for o in ready_orders[:2]))
        top_deliv = " / ".join(deliv_labels)
        rec_lid = "空运(仅末轮冲尾款)" if rem == 1 else ("公路(2月到账)" if rem == 2 else "铁路(1%最低费率)")
        has_urgent_deliv = any(int(o.get("rounds_left", 9) or 9) <= 1 for o in ready_orders)
        _add_card(
            priority=0 if has_urgent_deliv else 1,
            category="deliver_orders",
            title=f"订单成品交货回款：{top_deliv}",
            reason=f"现货成品已备齐，确认出库交货即可回笼货款；当前剩余 {rem} 期，交付物流建议【{rec_lid}】。",
            cost=0.0,
            prereq_ok=True,
            rpa_skill="skill_deliver_order",
            rpa_params=(
                {"order_no": ready_orders[0]["order_no"], "db_id": ready_orders[0].get("db_id", 0)}
                if ready_orders else {}
            ),
            guide_path="订单详情 → 申请出库（选物流）→ 仓库管理员 → 前往出库「交货」",
            details=[f"{o['order_no']} {o['client_name']} ¥{int(o['order_price']):,}" for o in ready_orders[:3]],
            action_tier="urgent" if has_urgent_deliv else "must",
            risk_warning="订单即将到期，逾期未交将扣违约金并损失荣誉值。" if has_urgent_deliv else "",
        )

    if pending_in or pending_mat:
        wh_labels = []
        if pending_in:
            wh_labels.append("入库 " + "、".join(f"{x['name']}×{x['qty']}" for x in pending_in[:2]))
        if pending_mat:
            wh_labels.append("生产领料 " + "、".join(f"{x['name']}×{x['qty']}" for x in pending_mat[:2]))
        _add_card(
            priority=1,
            category="warehouse_ops",
            title=f"仓库入库与生产领料：{' / '.join(wh_labels)}",
            reason="将到货原料/完工成品一键入库，并对排产领料单点「领用」出库让产线开工（注意：生产领料不是客户交货，在产成品将于下个月初完工入库）。",
            cost=0.0,
            prereq_ok=True,
            rpa_skill="skill_warehouse_auto",
            rpa_params={},
            guide_path="仓库管理员 → 前往入库(一键入库) → 前往出库(点击生产领料「领用」)",
            action_tier="must",
        )

    # 1b. Revenue push if finished stock sits idle without matched active orders
    fin_stock = wh_mon.get("finished_stock") or []
    if fin_stock and (not ready_orders) and (not pending_deliv):
        fin_desc = "、".join(f"{x['name']}×{x['qty']}" for x in fin_stock[:3])
        _add_card(
            priority=1,
            category="revenue_push",
            title=f"开源变现：清理现货成品库存（{fin_desc}）",
            reason="仓库积压成品未变现会占压资金与库容；优先去市场承接匹配 B2B 订单，或调入淘淘网电商现货出清回血。",
            cost=0.0,
            prereq_ok=True,
            rpa_skill="skill_scan_market",
            rpa_params={},
            guide_path="市场经理 → 订单/商业贸易（挑匹配成品订单） 或 淘淘网电商 → 调入成品上架变现",
            action_tier="must",
        )

    # 2. Financing step (strictly separating survival P0 loan vs optional strategy loan; NEVER pre-credit optional loans!)
    used_loan = float(state.get("loans", {}).get("used_principal", 0.0) or 0.0)
    quota_left = float(state.get("loans", {}).get("remaining_quota", 0.0) or 0.0)
    emergency_loan_needed = cash < next_burn + 15000

    if emergency_loan_needed and quota_left >= 10000:
        em_type = "创业" if period <= 2 else ("商业" if moy in (3, 9) else "临时")
        em_term = {"创业": 15, "商业": 8, "临时": 4}[em_type]
        em_amt = min(quota_left, max(100000.0, math.ceil(max(0.0, next_burn * 2.5 - cash) / 10000.0) * 10000.0))
        em_tid = {"创业": "1", "商业": "2", "临时": "3"}[em_type]
        chk_em = check_prerequisites(state, "loan", em_tid)
        _add_card(
            priority=0,
            category="loan",
            title=f"紧急防破产贷款：申请{em_type}贷 ¥{int(em_amt):,} ({em_term}个月)",
            reason=f"当前现金 ¥{int(cash):,} 逼近或低于下月刚性支出 ¥{int(next_burn):,}！立即补足营运资金避免断链破产。",
            cost=-em_amt,
            prereq_ok=chk_em["allowed"],
            missing=chk_em["missing"],
            rpa_skill="skill_apply_loan",
            rpa_params={"loan_type": em_type, "amount": int(em_amt), "months": em_term},
            guide_path=f"财务贷款 / 财务经理 → {em_type}贷款 → 填 {int(em_amt // 10000)} 万元 / {em_term} 个月",
            details=[f"剩余可用授信额度 ¥{int(quota_left):,}"],
            action_tier="urgent",
            risk_warning="若不及时补充流动资金，下月固定支出与工资扣除后极易直接破产。",
        )
    elif period <= 2 and bp["use_startup_loan"] > 0 and used_loan < bp["use_startup_loan"] and quota_left >= 100000:
        want = min(quota_left, bp["use_startup_loan"] - used_loan)
        chk = check_prerequisites(state, "loan", "1")
        has_any_line = any(w.get("equipment_id") for w in state.get("workshops", []))
        is_r1_growth_loan = (period == 1 and (not has_any_line) and bp["use_startup_loan"] >= 300000)
        _add_card(
            priority=1 if is_r1_growth_loan else 3,
            category="loan",
            title=(
                f"核心低息融资：申请1%创业贷 ¥{int(want):,} (15期·仅前2月开放)"
                if is_r1_growth_loan
                else f"可选融资：申请创业低息贷 ¥{int(want):,} (月息1%·15期)"
            ),
            reason=(
                f"1%低息创业贷仅前2期开放、15期到期不挤占12期现金流，是开局双线满产冲刺50万+净利的核心启动资金；未实际借入前绝不预支到可支配预算。"
                if is_r1_growth_loan
                else f"路线「{STRATEGY_CATALOG[strategy_id]['name']}」前两期可锁定 1% 低息备用金；但本规划器不提前透支这笔未借资金，能靠回款自转则可不借。"
            ),
            cost=-want,
            prereq_ok=chk["allowed"],
            missing=chk["missing"],
            rpa_skill="skill_apply_loan",
            rpa_params={"loan_type": "创业", "amount": int(want), "months": 15},
            guide_path="财务贷款 / 财务经理 → 创业贷款（周期选15个月）",
            details=[f"可用授信额度 ¥{int(quota_left):,}", "未实际借入前不计入可用花钱预算"],
            action_tier="must" if is_r1_growth_loan else "optional",
            risk_warning="" if is_r1_growth_loan else "借款会增加月息负担与到期还本压力；建议优先通过交货回款与接单自造血，仅在确认投产净回报高于利息时再借。",
        )
    elif moy in (3, 9) and bp["use_comm_loan"] > 0 and cash < 180000 and quota_left >= 100000 and rem >= 4:
        chk = check_prerequisites(state, "loan", "2")
        want = min(quota_left, bp["use_comm_loan"])
        _add_card(
            priority=3,
            category="loan",
            title=f"可选融资：把握{moy}月窗口申商业贷 ¥{int(want):,} (月息2%)",
            reason="商业贷仅在 3 月 / 9 月开放，可用于补充在手订单充足时的流动资金。",
            cost=-want,
            prereq_ok=chk["allowed"],
            missing=chk["missing"],
            rpa_skill="skill_apply_loan",
            rpa_params={"loan_type": "商业", "amount": int(want), "months": 8},
            guide_path="财务贷款 / 财务经理 → 商业贷（3月/9月开放）",
            action_tier="optional",
            risk_warning="商业贷月息 2% 且周期较短（8 个月），若订单回款慢会放大资金压力，严禁无单盲目借贷。",
        )

    crisis_freeze = (cash < safety_floor) or emergency_loan_needed

    # 3. Revenue First: Take profitable order urgently when revenue is 0 (put BEFORE expansion spending!)
    top_takeable = [o for o in live_orders if o["state"] == 0 and o["feasible"] and o["est_net_profit"] > 0]
    if top_takeable and (period >= 2 and active_cnt == 0):
        best_o = top_takeable[0]
        _add_card(
            priority=1,
            category="take_order",
            title=f"开源优先·立即挑单：{best_o['client_name']} ({best_o['items_summary']})",
            reason=f"当前无在手订单！本单预估净利 +¥{int(best_o['est_net_profit']):,}（货款 ¥{int(best_o['order_price']):,}，剩 {best_o['rounds_left']} 期截止），接单立拿首付造血。",
            cost=0.0,
            prereq_ok=True,
            rpa_skill="skill_take_order",
            rpa_params={"order_no": best_o["order_no"], "db_id": best_o.get("db_id", 0), "client_name": best_o["client_name"]},
            guide_path="市场经理 → 订单/商业贸易 → 核对利润与交期后接单拿首付",
            details=[f"现货备货率 {best_o['stock_cover_pct']}% | 运费估算 ¥{int(best_o['est_freight']):,}"],
            action_tier="must",
            risk_warning="接单前请核对生产周期与交期（生产按月结算），切勿超产线月产能接单导致逾期违约。",
        )

    # 4. Active Cost-Cutting (节流): flag idle high-wage R&D/Sales or austerity discipline when runway < 3.5m
    staff_by_role = state.get("staff", {}).get("by_role", {})
    workshops = state.get("workshops", [])
    done_skills = set(state.get("completed_skill_ids", []))
    rd_idle_cnt = int(staff_by_role.get("3", {}).get("idle", 0) or 0)
    sales_idle_cnt = int(staff_by_role.get("1", {}).get("idle", 0) or 0)
    rd_pend = int(staff_by_role.get("3", {}).get("pending_next_round", 0) or 0)
    sales_pend = int(staff_by_role.get("1", {}).get("pending_next_round", 0) or 0)
    prod_pend = int(staff_by_role.get("5", {}).get("pending_next_round", 0) or 0)
    prod_need = sum(
        int(db["equipment"][str(w["equipment_id"])]["required_people"])
        for w in workshops if w.get("equipment_id") and w.get("state") in (1, 2, 3)
    )
    prod_have = int(staff_by_role.get("5", {}).get("active", 0) or 0) + prod_pend
    rd_have = int(staff_by_role.get("3", {}).get("active", 0) or 0) + rd_pend
    sales_have = int(staff_by_role.get("1", {}).get("active", 0) or 0) + sales_pend

    # 4a. R&D & Market plan evaluation (so we know whether idle staff is needed)
    synergy_skills: List[str] = []
    for w in workshops:
        eid = w.get("equipment_id")
        if eid and w.get("state") in (1, 2, 3):
            cprod = db["equipment"].get(str(eid), {}).get("can_produce", [])
            if cprod:
                for req_sid in (cprod[0].get("required_skill_ids") or []):
                    if str(req_sid) not in done_skills and str(req_sid) not in synergy_skills:
                        synergy_skills.append(str(req_sid))
    skills_pending: List[str] = []
    for sid in list(bp["target_skills"]) + synergy_skills:
        if sid not in done_skills and sid not in skills_pending:
            skills_pending.append(sid)

    rd_idle = rd_idle_cnt
    sales_idle = sales_idle_cnt
    dev_skills_names: List[str] = []
    dev_markets_names: List[str] = []
    dev_skills_cost = 0.0
    dev_markets_cost = 0.0
    dev_market_labels: List[str] = []
    rd_start_r = int(bp.get("rd_start_round", 1) or 1)
    if period >= rd_start_r:
        for sid in skills_pending[:3]:
            chk_d = check_prerequisites(state, "development", sid)
            req_rd = int(db["development_tree"][sid]["cost_people_per_round"])
            if chk_d["allowed"] and rd_idle >= req_rd and (not austerity_mode or float(chk_d["cost_money"]) <= remaining_budget):
                sname = db["development_tree"][sid]["name"]
                dev_skills_names.append(sname)
                dev_skills_cost += float(chk_d["cost_money"])
                rd_idle -= req_rd
    markets = state.get("markets", {})
    for mid in bp["target_markets"]:
        mst_p, mdev_p, mreq_p = _market_dev_progress(markets, db, mid)
        if mst_p == 3:
            continue
        chk_m = check_prerequisites(state, "market", mid)
        req_sales = int(next((m.get("develop_people_per_round", 1) for m in db["markets"] if m["id"] == mid), 1))
        if chk_m["allowed"] and sales_idle >= req_sales:
            mname = next(m["name"] for m in db["markets"] if m["id"] == mid)
            dev_market_labels.append(f"继续开拓「{mname}」({mdev_p}/{mreq_p})" if mdev_p > 0 else f"开拓「{mname}」")
            dev_markets_names.append(mname)
            dev_markets_cost += float(chk_m["cost_money"])
            sales_idle -= req_sales
            break

    # Release idle R&D staff immediately once all target skills are done (even outside austerity mode!)
    skills_all_done = all(s in done_skills for s in bp["target_skills"])
    if austerity_mode:
        unused_rd = rd_idle
        unused_sales = sales_idle
        save_monthly = unused_rd * 8000 + unused_sales * 6000
        cut_tips = []
        if unused_rd > 0 or unused_sales > 0:
            idle_parts = []
            if unused_rd > 0:
                idle_parts.append(f"研发{unused_rd}名")
            if unused_sales > 0:
                idle_parts.append(f"销售{unused_sales}名")
            cut_tips.append(f"辞退闲置高薪人员（{'、'.join(idle_parts)}），下月起立省工资 ¥{save_monthly:,}/月")
        cut_tips.append("已按资金纪律冻结公司升级、扩建第2条线及无单满产囤料，优先保住 2 个月安全底线。")
        _add_card(
            priority=1,
            category="cost_control",
            title=f"节流止血：压减固定开支" + (f"（可省 ¥{save_monthly:,}/月）" if save_monthly > 0 else "（冻结扩张与囤料）"),
            reason=f"当前现金 ¥{int(cash):,}，扣除 2 个月安全底线 ¥{int(safety_floor):,} 后可支配仅 ¥{int(remaining_budget):,}。" + "；".join(cut_tips),
            cost=0.0,
            prereq_ok=True,
            rpa_skill=None,
            guide_path="人事经理 → 人力资源 → 对闲置高薪岗位点「辞退」降本；非必要扩建延后至订单回款充足再做",
            details=[f"月刚性固定+工资+维护 ¥{int(monthly_op_burn):,}", f"当前续航 {runway_months} 个月"],
            action_tier="must",
        )
    elif skills_all_done and rd_idle_cnt > 0 and rem >= 4:
        save_rd = rd_idle_cnt * 8000
        _add_card(
            priority=2,
            category="cost_control",
            title=f"释放闲置研发 {rd_idle_cnt} 人（下月起省 ¥{save_rd:,}/月）",
            reason="目标战略技能已全部研发完成，及时辞退闲置研发人员可大幅压降月固定工资，显著抬升 12 月净利润。",
            cost=float(rd_idle_cnt * 16000),
            prereq_ok=(cash >= rd_idle_cnt * 16000 + 35000),
            rpa_skill=None,
            guide_path="人事经理 → 人力资源 → 研发部 → 辞退闲置人员",
            action_tier="must",
        )

    # 5. Core Must: First & scaling production lines (allow up to 2 lines in R1 and Lv.3 line 3 when affordable!)
    empty_ws = [w for w in workshops if w.get("state") == 0]
    built_eids = [w.get("equipment_id") for w in workshops if w.get("equipment_id")]
    max_build_cards = 2 if (period == 1 and bp.get("allow_multi_build_r1")) else 1
    built_cards = 0
    if empty_ws and rem >= 4:
        for slot_i, eq_cand in enumerate(bp["primary_lines"]):
            if built_cards >= len(empty_ws) or built_cards >= max_build_cards:
                break
            if slot_i < len(built_eids):
                continue
            target_ws = empty_ws[built_cards]
            chk = check_prerequisites(state, "equipment", eq_cand)
            eq_meta = db["equipment"][eq_cand]
            buy_p = float(eq_meta["buy_price"])
            eq_maint = float(eq_meta.get("base_monthly_maintenance", 0.0) or 0.0)
            first_line = (len(built_eids) + built_cards) == 0
            afford_ok, afford_msg = _can_afford_with_burn(buy_p, eq_maint)
            can_scale_must = (not crisis_freeze) and (not austerity_mode) and (not zero_rev_freeze) and afford_ok and (
                first_line or period == 1 or completed_cnt >= 2 or active_cnt >= 1
            )
            if can_scale_must:
                _add_card(
                    priority=1 if first_line else 2,
                    category="build_equipment",
                    title=f"车间{target_ws['workshop_id']}开建「{eq_meta['name']}」",
                    reason=f"投入 ¥{int(buy_p):,}（已扣足 2 个月安全底线），下期完工即可投入批量生产；需配套生产人员 {eq_meta['required_people']} 人。",
                    cost=buy_p,
                    prereq_ok=chk["allowed"],
                    missing=chk["missing"],
                    rpa_skill="skill_build_equipment",
                    rpa_params={"equipment_name": eq_meta["name"], "workshop_id": target_ws["workshop_id"]},
                    guide_path=f"生产经理 → 生产管理 → 搭建设备 → 车间{target_ws['workshop_id']}购买「{eq_meta['name']}」",
                    details=chk.get("next_steps", []),
                    action_tier="must",
                )
                if chk["allowed"]:
                    remaining_budget -= buy_p
                    added_monthly_burn += eq_maint
                built_cards += 1
            elif (not first_line) and (not crisis_freeze) and (not austerity_mode) and (not zero_rev_freeze) and afford_ok:
                _add_card(
                    priority=3,
                    category="build_equipment",
                    title=f"车间{target_ws['workshop_id']}开建「{eq_meta['name']}」",
                    reason=f"投入 ¥{int(buy_p):,}，下期完工即可投入批量生产；需配套生产人员 {eq_meta['required_people']} 人。",
                    cost=buy_p,
                    prereq_ok=chk["allowed"],
                    missing=chk["missing"],
                    rpa_skill="skill_build_equipment",
                    rpa_params={"equipment_name": eq_meta["name"], "workshop_id": target_ws["workshop_id"]},
                    guide_path=f"生产经理 → 生产管理 → 搭建设备 → 车间{target_ws['workshop_id']}购买「{eq_meta['name']}」",
                    details=chk.get("next_steps", []),
                    action_tier="optional",
                    risk_warning=f"增建新线需投入 ¥{int(buy_p):,}（下月才完工），此后每月固定增加运维费 ¥{int(eq_maint):,} 且须同步招人与开市场，现金偏紧时慎建。",
                )
                built_cards += 1

    # 5b. Split Market Development (📣 市场任务) and R&D Tech (🔬 研发与基建) into distinct cards!
    if dev_markets_names:
        open_mkts_now = status_monitor.get("markets_rd", {}).get("open_markets") or []
        need_market_urgently = (not open_mkts_now) or bool(
            any("尚未开始开发" in str(a.get("title", "")) for a in status_monitor.get("alerts", []))
        )
        afford_mkt, mkt_afford_msg = _can_afford_with_burn(dev_markets_cost)
        if need_market_urgently and afford_mkt:
            mkt_prio, mkt_tier, mkt_risk = 1, "must", ""
        elif (not austerity_mode) and runway_months >= 3.5 and afford_mkt:
            mkt_prio, mkt_tier, mkt_risk = 2, "must", ""
        else:
            mkt_prio, mkt_tier = 3, "optional"
            mkt_risk = "市场开发需投入现金并占用销售人员，资金安全垫低于 3.5 个月时请先保现有回款。"
        _add_card(
            priority=mkt_prio,
            category="market_dev",
            title="市场开发：" + " + ".join(dev_market_labels),
            reason="打通目标市场接单通道（部分高阶市场需按顺序开发完前序市场）。",
            cost=dev_markets_cost,
            prereq_ok=afford_mkt,
            missing=[] if afford_mkt else [mkt_afford_msg],
            rpa_skill="skill_dev_and_market",
            rpa_params={"skills": [], "markets": dev_markets_names},
            guide_path="市场经理 → 市场开发 → 选中目标市场点击「开发市场」",
            action_tier=mkt_tier,
            risk_warning=mkt_risk,
        )
        if mkt_tier != "optional" and afford_mkt:
            remaining_budget -= dev_markets_cost

    if dev_skills_names:
        afford_rd, rd_afford_msg = _can_afford_with_burn(dev_skills_cost)
        if (not austerity_mode) and runway_months >= 3.5 and afford_rd:
            rd_prio, rd_tier, rd_risk = 2, "must", ""
        else:
            rd_prio, rd_tier = 3, "optional"
            rd_risk = "研发需投入现金并占用研发人员 1~2 个月，期间无法兼顾其他任务；资金安全垫低于 3.5 个月时请先保开源回款。"
        _add_card(
            priority=rd_prio,
            category="rd_tech",
            title="研发立项：" + " + ".join(f"「{n}」" for n in dev_skills_names),
            reason="利用闲置研发人手推进目标产品前置技术或高阶市场资质证书。",
            cost=dev_skills_cost,
            prereq_ok=afford_rd,
            missing=[] if afford_rd else [rd_afford_msg],
            rpa_skill="skill_dev_and_market",
            rpa_params={"skills": dev_skills_names, "markets": []},
            guide_path="研发部门 → 选择对应技能/资质立项研发",
            action_tier=rd_tier,
            risk_warning=rd_risk,
        )
        if rd_tier != "optional" and afford_rd:
            remaining_budget -= dev_skills_cost

    # 5c. Staffing (in austerity mode ONLY hire required line workers if affordable; freeze speculative R&D/Sales hiring!)
    hire_msgs = []
    hire_skipped_msgs = []
    hire_cost = 0.0
    hire_extra_wage = 0.0
    hire_dict: Dict[str, int] = {}
    planned_new_prod_need = 0
    for a in actions:
        if a.get("category") == "build_equipment" and a.get("action_tier") != "optional" and a.get("prereq_ok"):
            enm = (a.get("rpa_params") or {}).get("equipment_name", "")
            ek = next((k for k, v in db["equipment"].items() if v["name"] == enm), None)
            if ek:
                planned_new_prod_need += int(db["equipment"][ek]["required_people"])
    r1_planned_prod = 0
    if period == 1 and bp.get("allow_multi_build_r1"):
        for eid_r1 in bp.get("primary_lines", [])[:2]:
            if eid_r1 in db["equipment"]:
                r1_planned_prod += int(db["equipment"][eid_r1]["required_people"])
    need_workers_for_lines = prod_have < max(prod_need, planned_new_prod_need, r1_planned_prod)
    target_prod = max(prod_need, planned_new_prod_need, r1_planned_prod if not austerity_mode else 0, 2 if (period == 1 and not austerity_mode) else prod_need)
    if prod_have < target_prod:
        if prod_pend == 0:
            need_cnt = target_prod - prod_have
            hire_msgs.append(f"生产+{need_cnt}")
            hire_dict["生产"] = need_cnt
            hire_cost += need_cnt * 6000
            hire_extra_wage += need_cnt * 4000
        else:
            hire_skipped_msgs.append(f"生产部本月已招{prod_pend}人(同部门每月限招1次)")
    if (not austerity_mode) and period >= rd_start_r and skills_pending and rd_have < bp["rd_target"]:
        if rd_pend == 0:
            need_cnt = bp["rd_target"] - rd_have
            hire_msgs.append(f"研发+{need_cnt}")
            hire_dict["研发"] = need_cnt
            hire_cost += need_cnt * 12000
            hire_extra_wage += need_cnt * 8000
        else:
            hire_skipped_msgs.append(f"研发部本月已招{rd_pend}人(同部门每月限招1次)")
    if (not austerity_mode) and sales_have < bp["sales_target"]:
        if sales_pend == 0:
            need_cnt = bp["sales_target"] - sales_have
            hire_msgs.append(f"销售+{need_cnt}")
            hire_dict["销售"] = need_cnt
            hire_cost += need_cnt * 9000
            hire_extra_wage += need_cnt * 6000
        else:
            hire_skipped_msgs.append(f"销售部本月已招{sales_pend}人(同部门每月限招1次)")

    if hire_msgs:
        staff_must = bool(need_workers_for_lines or (period == 1 and not austerity_mode))
        afford_hire, hire_afford_msg = _can_afford_with_burn(hire_cost, hire_extra_wage)
        if not afford_hire:
            staff_must = False
        _add_card(
            priority=2 if staff_must else 3,
            category="staffing",
            title=f"人事聘请：{' / '.join(hire_msgs)}（次期到岗）",
            reason="当期聘请下期到岗，仅补齐产线运转刚需人员，避免冗余高薪空耗。" if austerity_mode else "当期聘请下期到岗，补齐产线与研发/开拓所需人员。",
            cost=hire_cost,
            prereq_ok=afford_hire,
            missing=[] if afford_hire else [hire_afford_msg],
            rpa_skill="skill_hire_staff",
            rpa_params={"roles": hire_dict},
            guide_path="人事经理 → 人力资源 → 点击对应部门「发布招聘」（下个月初到岗）",
            details=hire_skipped_msgs,
            action_tier="must" if staff_must else "optional",
            risk_warning="" if staff_must else f"新招人员下月初到岗并将永久新增月薪 +¥{int(hire_extra_wage):,}/月（同部门每月限招1次），请确认下月有足够订单回款再招。",
        )
        if staff_must and afford_hire:
            remaining_budget -= hire_cost
            added_monthly_burn += hire_extra_wage

    # 6. Company expansion (Lv.2 in R1 & Lv.3 at >=10 orders become must when cash-safe!)
    if (not crisis_freeze) and (not austerity_mode) and (not zero_rev_freeze) and lv < bp["target_level"] and rem >= 5:
        nxt_lv = str(lv + 1)
        chk = check_prerequisites(state, "company_expand", nxt_lv)
        exp_cost = float(chk.get("cost_money", 0.0) or 0.0)
        expand_map = {int(x["level"]): x for x in db["company_expand"]}
        cur_fixed = float(expand_map.get(lv, expand_map[1])["effects"]["fixed_cost"])
        nxt_fixed = float(expand_map.get(int(nxt_lv), expand_map[1])["effects"]["fixed_cost"])
        extra_fixed = max(0.0, nxt_fixed - cur_fixed)
        afford_exp, exp_afford_msg = _can_afford_with_burn(exp_cost, extra_fixed)
        exp_must = bool(chk["allowed"] and afford_exp and ((lv == 1 and period == 1) or (lv == 2 and cash >= exp_cost + 140000)))
        if afford_exp:
            _add_card(
                priority=1 if (lv == 1 and exp_must) else (2 if exp_must else 3),
                category="company_expand",
                title=f"升级公司至 Lv.{nxt_lv}（库容与车间扩容）",
                reason=f"解锁新车间与更大库容以承接路线「{STRATEGY_CATALOG[strategy_id]['name']}」放量。",
                cost=exp_cost,
                prereq_ok=chk["allowed"],
                missing=chk["missing"],
                rpa_skill="skill_company_expand",
                rpa_params={"target_level": int(nxt_lv)},
                guide_path=f"左上角 Lv.{lv} / 战略 → 公司升级至 Lv.{nxt_lv}",
                details=chk.get("next_steps", []),
                action_tier="must" if exp_must else "optional",
                risk_warning="" if exp_must else f"升级公司需投入 ¥{int(exp_cost):,} 且每月固定成本将永久增加 +¥{int(extra_fixed):,}；若现有产线尚未满载变现，建议延后升级。",
            )
            if exp_must:
                remaining_budget -= exp_cost
                added_monthly_burn += extra_fixed

    # 7. Demand-driven Procurement AFTER higher-priority must-spends have reserved their cash!
    proc_plan = plan_procurement(
        state,
        strategy_id=strategy_id,
        total_rounds=total_rounds,
        max_budget=remaining_budget,
        austerity_mode=austerity_mode,
        custom_blueprint=bp,
        strategic_goal=strategic_goal,
    )
    stalled_ws_ids = {wm["workshop_id"] for wm in status_monitor["workshops"] if wm.get("is_idling")}
    idle_lines = [w for w in workshops if int(w.get("workshop_id", 0) or 0) in stalled_ws_ids or w.get("state") == 2]
    no_raw_stock = (not wh_mon["raw_stock"]) and (not wh_mon["pending_inbound"])

    building_lines = [w for w in workshops if int(w.get("state", -1) or -1) == 1 and w.get("equipment_id")]
    if proc_plan["orders"]:
        summary_strs = []
        sup_short_map = {"10": "隆鑫", "20": "环太", "30": "红星", "40": "神州", "50": "AF", "60": "南洋"}
        first_po = proc_plan["orders"][0]
        first_sup_id = str(first_po["lines"][0]["supplier_id"]) if first_po.get("lines") else "10"
        sup_kw = sup_short_map.get(first_sup_id, first_po["lines"][0]["supplier_name"][:2] if first_po.get("lines") else "隆鑫")
        items_dict = {
            ln["name"]: int(ln["qty"])
            for po in proc_plan["orders"]
            for ln in po["lines"]
            if str(ln["supplier_id"]) == first_sup_id and int(ln.get("qty", 0) or 0) > 0
        }
        plastic_buy = items_dict.get("塑胶材料", 0)
        alloy_buy = items_dict.get("合金框架", 0)
        trans_kw = "铁路" if int(first_po.get("logistics_id", 5)) == 6 else "公路"
        for po in proc_plan["orders"]:
            parts = " + ".join([f"{x['name']}×{x['qty']}({x['supplier_name']})" for x in po["lines"]])
            summary_strs.append(f"供「{po['for_product']}」{po['kits']}套 [{po['logistics_name']}]: {parts}")
        has_road_urgent = any(int(po.get("logistics_id", 5)) == 5 for po in proc_plan["orders"])
        if (idle_lines or building_lines) and no_raw_stock:
            proc_prio, proc_tier, proc_risk = 1, "must", ""
        elif has_road_urgent and (not austerity_mode):
            proc_prio, proc_tier, proc_risk = 2, "must", ""
        elif idle_lines:
            proc_prio, proc_tier, proc_risk = 2, "must", ""
        else:
            proc_prio = 3
            proc_tier = "optional"
            proc_risk = "当前产线已在运行，提前备料可锁定低价但会占用现金与库容（铁路下月到货，无在手订单切忌过度囤料）。"
        _add_card(
            priority=proc_prio,
            category="procurement",
            title=f"以销定产采购 ¥{int(proc_plan['total_cost']):,}（{sup_kw} · {trans_kw}）",
            reason=f"已扣除 2 个月安全底线 ¥{int(safety_floor):,} 及本轮前序必须支出；按配方与在手需求定量买料，拒绝盲目满仓压款。",
            cost=proc_plan["total_cost"],
            prereq_ok=True,
            rpa_skill="skill_purchase_materials",
            rpa_params={"supplier": sup_kw, "plastic_qty": plastic_buy, "alloy_qty": alloy_buy, "items": items_dict, "transport": trans_kw},
            guide_path=f"采购经理 → 采购中心 → 选「{sup_kw}」 → 购买原料 → 选「{trans_kw}」运输 → 支付",
            details=summary_strs,
            action_tier=proc_tier,
            risk_warning=proc_risk,
        )
        if proc_tier != "optional":
            remaining_budget = max(0.0, remaining_budget - float(proc_plan["total_cost"]))

    # 8. Production schedule for ALL idling lines (covers every idle workshop!)
    if idle_lines and period < total_rounds:
        line_specs_list: List[Dict[str, Any]] = []
        for iw in idle_lines:
            iw_eid = str(iw.get("equipment_id") or "")
            iw_slot = max(0, int(iw.get("workshop_id", 1) or 1) - 1)
            iw_pref = bp["products_by_slot"][min(iw_slot, len(bp["products_by_slot"]) - 1)]
            fm_iw = _line_formula(db, iw_eid, iw_pref)
            if not fm_iw and iw_eid in db["equipment"] and db["equipment"][iw_eid].get("can_produce"):
                fallback_gid = str(db["equipment"][iw_eid]["can_produce"][0]["goods_id"])
                fm_iw = _line_formula(db, iw_eid, fallback_gid)
            g_iw = str(fm_iw["goods_id"]) if fm_iw else iw_pref
            line_specs_list.append({
                "workshop_id": iw.get("workshop_id", 1),
                "line_name": f"生产线{iw.get('workshop_id', 1)}",
                "goods_id": g_iw,
                "product": db["goods"].get(g_iw, {}).get("name", "人型外壳"),
                "qty": int(fm_iw["monthly_capacity"]) if fm_iw else 1700,
                "equipment_name": iw.get("equipment_name", ""),
            })
        first_spec = line_specs_list[0]
        prod_name = first_spec["product"]
        prod_qty = first_spec["qty"]
        line_nm = first_spec["line_name"]
        prod_title = (
            f"缺料待采购后排产：{prod_name} × {prod_qty}（共{len(line_specs_list)}条空闲/空转产线）"
            if no_raw_stock
            else f"安排生产排程：{prod_name} × {prod_qty}（共{len(line_specs_list)}条空闲/空转产线）"
        )
        _add_card(
            priority=2,
            category="production",
            title=prod_title,
            reason="排产时必须改选「生产线1/2/3」（不能留默认自定义），保存后发送物料申请并去仓库点「领用」出库让产线亮绿灯开工；生产按月结算，本批成品将于下个月初完工入库，届时再对客户订单交货。",
            cost=0.0,
            prereq_ok=not no_raw_stock,
            missing=["仓库原料为 0，请先采购原料入库（或先保存排产单待原料到货）"] if no_raw_stock else [],
            rpa_skill="skill_production_plan",
            rpa_params={"product": prod_name, "qty": prod_qty, "line_name": line_nm, "lines": line_specs_list},
            guide_path=f"生产经理 → 生产管理 → 调整生产任务 → 选「{prod_name}」填 {prod_qty} → 切换为「{line_nm}」 → 计划生产并保存 → 发送物料申请 → 仓库点「领用」",
            details=[f"车间{ls['workshop_id']} {ls['equipment_name']} → {ls['product']}×{ls['qty']}" for ls in line_specs_list],
            action_tier="must",
        )

    # 9. Optional add-on takeable order when company already has active orders
    if top_takeable and not (period >= 2 and active_cnt == 0) and len(actions) < 8:
        best_o = top_takeable[0]
        _add_card(
            priority=3,
            category="take_order",
            title=f"筛选接单：{best_o['client_name']} ({best_o['items_summary']})",
            reason=f"预估毛净利 +¥{int(best_o['est_net_profit']):,}（货款 ¥{int(best_o['order_price']):,}，剩 {best_o['rounds_left']} 期截止）。",
            cost=0.0,
            prereq_ok=True,
            rpa_skill="skill_take_order",
            rpa_params={"order_no": best_o["order_no"], "db_id": best_o.get("db_id", 0), "client_name": best_o["client_name"]},
            guide_path="市场经理 → 订单/商业贸易 → 核对利润与交期后接单",
            details=[f"现货备货率 {best_o['stock_cover_pct']}% | 运费估算 ¥{int(best_o['est_freight']):,}"],
            action_tier="optional",
            risk_warning=(
                f"加接新单可增收，但需确保产线产能与剩余 {best_o['rounds_left']} 期交期匹配"
                f"（本单预估需产 {best_o['est_prod_months']} 个月），逾期将扣违约金 ¥{int(best_o.get('break_money', 0)):,} 及荣誉值。"
            ),
        )

    # Sort actions strictly by tier (urgent -> must -> optional) then priority
    tier_rank_map = {"urgent": 0, "must": 1, "optional": 2}
    actions.sort(key=lambda x: (tier_rank_map.get(x.get("action_tier", "must"), 1), x["priority"]))

    planned_must_spend = sum(
        max(0.0, float(a["est_cost"]))
        for a in actions
        if a.get("prereq_ok", True) and a.get("action_tier") != "optional"
    )
    cash_after_plan = cash - planned_must_spend
    effective_next_burn = float(burn_detail["total_next_burn"]) + added_monthly_burn
    safe_next_round = cash_after_plan >= safety_floor
    budget_guardrail = {
        "cash_now": round(cash, 0),
        "safety_floor": round(safety_floor, 0),
        "disposable_cash": round(real_disposable_cash, 0),
        "planned_must_spend": round(planned_must_spend, 0),
        "cash_after_must": round(cash_after_plan, 0),
        "added_monthly_burn": round(added_monthly_burn, 0),
        "austerity_mode": austerity_mode,
        "zero_revenue_freeze": zero_rev_freeze,
    }

    coordination = build_global_coordination(
        state=state,
        db=db,
        burn_detail=burn_detail,
        live_orders=live_orders,
        proc_plan=proc_plan,
        status_monitor=status_monitor,
        strategy_id=strategy_id,
        total_rounds=total_rounds,
    )

    top_crit = next((a for a in status_monitor["alerts"] if a["level"] == "critical"), None)
    if top_crit and period >= 2:
        monthly_tip = f"⚠️ {top_crit['title']}：{top_crit['detail']}"
    elif austerity_mode and period >= 2:
        monthly_tip = f"🛡️ 资金节流模式生效：可支配安全预算仅 ¥{int(real_disposable_cash):,}（已扣2个月底线 ¥{int(safety_floor):,}），优先开源接单/清库存、辞退闲置高薪人员并冻结扩张！"
    elif period <= 1:
        monthly_tip = "第1个月开局重点：按现金安全预算办好必做项，不预支未借贷款；员工和在建产线都要下个月才就位。"
    elif rem <= 1:
        monthly_tip = f"已进入倒数第 {rem + 1} 个月冲刺清仓期！停止新建和慢速铁路囤料，优先把仓库成品全发出收回尾款。"
    elif moy in (3, 9):
        monthly_tip = f"本月是 {moy} 月低价窗口！AF 材料便宜且开放 2% 商业贷，资金充裕（非节流态）时可适当备料。"
    elif moy in (1, 4, 7, 10):
        monthly_tip = f"本月南洋机贸开放（{moy}月），如果自己产线产能吃紧且有在手订单，可看外购半成品应急。"
    else:
        monthly_tip = "稳健经营月：现货交付回款 → 排产领料「领用」开工 → 有余钱且在手订单有需求再定量补料，切忌无单囤货与盲目扩张。"

    workflow_summary = [
        {"step": 1, "name": "仓库入库与现货交货", "desc": "先把到货/上月完工成品一键入库；仅现货成品点「交货」回款，排产领料点「领用」开工", "auto": True},
        {"step": 2, "name": "资金底线与开源节流", "desc": "严格扣留 2 个月刚性烧钱底线、不预支未借贷款；缺订单先开源或清库存，现金紧时辞退闲置高薪", "auto": False},
        {"step": 3, "name": "市场扫描与选单", "desc": "只接产线够用、交期来得及（生产按月结算）、扣除运费和税后正利润的订单", "auto": True},
        {"step": 4, "name": "以销定产成套买料", "desc": "只用扣除前序支出后的真实余钱定量买料，拒绝无单满产囤货", "auto": True},
        {"step": 5, "name": "排产绑定与领料亮绿灯", "desc": "选中实际生产线→保存→发送物料申请→仓库出库点「领用」开工（下月初完工入库再交货）", "auto": True},
        {"step": 6, "name": "核对安全垫进下个月", "desc": "确认剩余现金含新增固定成本仍高于 2 个月安全底线后，点击顶部时钟推进下个月", "auto": True},
    ]

    final_actions = actions[:12]
    task_domain_counts = {
        "all": len(final_actions),
        "focus": sum(1 for a in final_actions if a.get("action_tier") in ("urgent", "must") and a.get("priority", 2) <= 1),
        "production": sum(1 for a in final_actions if a.get("task_domain") == "production"),
        "market": sum(1 for a in final_actions if a.get("task_domain") == "market"),
        "finance_hr": sum(1 for a in final_actions if a.get("task_domain") == "finance_hr"),
        "rd_infra": sum(1 for a in final_actions if a.get("task_domain") == "rd_infra"),
        "optional": sum(1 for a in final_actions if a.get("action_tier") == "optional"),
    }

    return {
        "strategy_id": strategy_id,
        "strategy_name": STRATEGY_CATALOG[strategy_id]["name"],
        "strategic_goal": strategic_goal or {"product_type": "auto", "product_id": "auto", "market_id": "auto"},
        "period": period,
        "month_of_year": moy,
        "total_rounds": total_rounds,
        "cash_now": round(cash, 0),
        "projected_cash_after_plan": round(cash_after_plan, 0),
        "next_round_burn": {**burn_detail, "effective_next_burn": round(effective_next_burn, 0)},
        "cash_safe_for_next_round": safe_next_round,
        "budget_guardrail": budget_guardrail,
        "monthly_tip": monthly_tip,
        "workflow_summary": workflow_summary,
        "actions": final_actions,
        "task_domain_counts": task_domain_counts,
        "live_orders": live_orders,
        "procurement": proc_plan,
        "diagnosis_summary": diag["summary"],
        "diagnosis": diag,
        "status_monitor": status_monitor,
        "coordination": coordination,
    }
