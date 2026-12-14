# -*- coding: utf-8 -*-
"""Zero-click live GlobalState reader (via CDP memory DTOs) & prerequisite diagnostic engine."""
import json
import os
import time
from typing import Any, Dict, List, Optional, Tuple

import websocket

from .laya_driver import find_sim_tab

RULES_DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "game_rules_db.json")
_RULES_CACHE: Optional[Dict[str, Any]] = None

JS_GLOBAL_SNAPSHOT = r"""
(() => {
  if (typeof CacheBusiness === 'undefined' || !CacheBusiness.getInstance) {
    return JSON.stringify({error: 'game_not_ready'});
  }
  const dumpObj = (v, d=0) => {
    if (v === null || v === undefined) return v;
    if (typeof v !== 'object') return typeof v === 'function' ? undefined : v;
    if (d > 3) return Array.isArray(v) ? [] : {};
    if (Array.isArray(v)) return v.map(x => dumpObj(x, d+1));
    const o = {};
    for (const k of Object.getOwnPropertyNames(v)) {
      if (k.startsWith('$') || k.startsWith('_') || k === 'constructor') continue;
      try {
        const val = v[k];
        if (typeof val !== 'function') o[k] = dumpObj(val, d+1);
      } catch(e) {}
    }
    return o;
  };
  try {
    const cb = CacheBusiness.getInstance();
    if (!cb || !cb.companyData || !cb.companyData.id) {
      return JSON.stringify({error: 'company_not_entered'});
    }
    const cwh = CacheWH.getInstance();
    const rw = RobotWareHouseDBManager.getInstance();
    const cfm = CacheFMarket.getInstance();
    const cfc = CacheFCompany.getInstance();
    const cfs = CacheFStores.getInstance();
    const cos = CacheOnlineShop.getInstance();
    const ced = CacheExpData.getInstance();

    return JSON.stringify({
    captured_at: Date.now(),
    company: dumpObj(cb.companyData),
    workshops: dumpObj(cwh.productionRoomlist || []),
    warehouse_used_total: cwh.totle_whgoods_num || 0,
    warehouse_loss_num: (cwh.getLossWHNums ? cwh.getLossWHNums() : 0) || 0,
    goods: (rw.goodsList || []).map(g => ({
      id: String(g.goodsId),
      name: g.goodsName,
      store: Number(g.storeNum || 0),
      on_route: Number(g.onRouteNum || 0),
      on_next_route: Number(g.onNextRouteNum || 0),
      not_input: Number(g.notInputNum || 0),
      delivery: Number(g.deliveryNum || 0),
      al_material: Number(g.alMaterialNum || 0),
      in_product: Number(g.productNum || 0)
    })),
    markets: dumpObj(cfm.marketList || []),
    orders: dumpObj(cfm.orderList || []),
    tenders: dumpObj(cfm.tenderList || []),
    market_ads: dumpObj(cfm.marketComADList || []),
    develop_list: dumpObj(cfc.developDataList || []),
    ad_rd_list: dumpObj(cfc.adDataList || []),
    suppliers: dumpObj(cb.supplierDataList || []),
    loans: dumpObj(cb.loanDatalist || []),
    product_tasks: dumpObj(cb.productTaskList || []),
    product_plans: dumpObj(cb.productPlanList || []),
    ec_shops: dumpObj(cos.onlineShopList || []),
    store_areas: dumpObj(cfs.store_area_list || []),
      exp_data: dumpObj(ced.exp_data_list || []),
      unexpected_events: (typeof CacheUnExpected !== 'undefined' && CacheUnExpected.getInstance && CacheUnExpected.getInstance().unExpectedList)
        ? dumpObj(CacheUnExpected.getInstance().unExpectedList || []) : []
    });
  } catch(e) {
    return JSON.stringify({error: 'company_not_entered'});
  }
})()
"""


def load_rules_db(force_reload: bool = False) -> Dict[str, Any]:
    """Load the compiled rules database from core/game_rules_db.json."""
    global _RULES_CACHE
    if _RULES_CACHE is None or force_reload:
        with open(RULES_DB_PATH, "r", encoding="utf-8") as f:
            _RULES_CACHE = json.load(f)
    return _RULES_CACHE


def _parse_order_items(raw_items: List[str], goods_map: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], int, float]:
    parsed: List[Dict[str, Any]] = []
    total_qty = 0
    total_amount = 0.0
    for row in raw_items or []:
        parts = str(row).split(",")
        if len(parts) < 3:
            continue
        gid = parts[0].strip()
        qty = int(float(parts[1]))
        price = float(parts[2])
        gmeta = goods_map.get(gid, {})
        amt = round(qty * price, 2)
        total_qty += qty
        total_amount += amt
        parsed.append({
            "goods_id": gid,
            "name": gmeta.get("name", gid),
            "qty": qty,
            "unit_price": price,
            "amount": amt,
            "ref_buy_price": gmeta.get("ref_buy_price", 0.0),
        })
    return parsed, total_qty, round(total_amount, 2)


def _build_staff_summary(emp_list: List[Dict[str, Any]], period: int, emp_cfg: List[Dict[str, Any]]) -> Dict[str, Any]:
    role_meta = {str(r["id"]): r for r in emp_cfg}
    by_role: Dict[str, Dict[str, Any]] = {}
    for rid, rmeta in role_meta.items():
        by_role[rid] = {
            "role_id": rid,
            "role_name": rmeta["role_name"],
            "active": 0,
            "idle": 0,
            "busy": 0,
            "pending_next_round": 0,
            "monthly_wage": rmeta["monthly_wage"],
        }
    for emp in emp_list or []:
        rid = str(emp.get("employeetype", ""))
        if rid not in by_role:
            continue
        emp_date = int(emp.get("empDate", 0))
        if emp_date >= period:
            by_role[rid]["pending_next_round"] += 1
            continue
        by_role[rid]["active"] += 1
        if int(emp.get("state", 0)) == 0:
            by_role[rid]["idle"] += 1
        else:
            by_role[rid]["busy"] += 1

    total_active = sum(v["active"] for v in by_role.values())
    total_pending = sum(v["pending_next_round"] for v in by_role.values())
    total_wage = sum(v["active"] * v["monthly_wage"] for v in by_role.values())
    return {
        "by_role": by_role,
        "total_active": total_active,
        "total_pending": total_pending,
        "total_wage_per_month": total_wage,
    }


def normalize_raw_snapshot(raw: Dict[str, Any], db: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Transform raw JS cache dump into a unified, self-describing GlobalState dict."""
    db = db or load_rules_db()
    comp = raw.get("company") or {}
    period = int(comp.get("period", 1) or 1)
    lv = int(comp.get("lv", 1) or 1)
    r_money = float(comp.get("rMoney", comp.get("r_money", 0)) or 0)
    glory = int(comp.get("glory", 0) or 0)
    max_staff = int(comp.get("employeemaxnum", 4) or 4)
    wh_list = comp.get("warehouseList") or []
    wh_cap_base = int(wh_list[0].get("maxnum", 6000)) if wh_list else 6000
    wh_cap = max(0, wh_cap_base - int(raw.get("warehouse_loss_num", 0) or 0))
    wh_used = int(raw.get("warehouse_used_total", 0) or 0)
    if wh_used == 0 and raw.get("goods"):
        wh_used = sum(int(g.get("store", 0)) for g in raw["goods"])

    goods_map = db.get("goods", {})
    staff = _build_staff_summary(comp.get("empList", []), period, db.get("employees", []))

    dev_map = db.get("development_tree", {})
    skills_state: Dict[str, Any] = {}
    completed_skills = set()
    completed_tech_count = 0
    for item in raw.get("develop_list", []):
        did = str(item.get("did", ""))
        lv_cur = int(item.get("lv", 0) or 0)
        dmeta = dev_map.get(did, {})
        req = int(dmeta.get("rounds_needed", 1) or 1)
        done = lv_cur >= req
        if done:
            completed_skills.add(did)
            if int(dmeta.get("type_code", 1)) == 1:
                completed_tech_count += 1
        skills_state[did] = {
            "id": did,
            "name": dmeta.get("name", did),
            "kind": dmeta.get("kind", ""),
            "lv": lv_cur,
            "required": req,
            "completed": done,
        }

    workshops = []
    eq_map = db.get("equipment", {})
    state_labels = db["meta"]["condition_codes"]["workshop_state"]
    for ws_dto in raw.get("workshops", []):
        eid = str(ws_dto.get("equipmentId", 0) or 0)
        st = int(ws_dto.get("state", -1))
        workshops.append({
            "workshop_id": int(ws_dto.get("workshopId", 0)),
            "state": st,
            "state_label": state_labels.get(str(st), str(st)),
            "equipment_id": eid if eid != "0" else None,
            "equipment_name": eq_map.get(eid, {}).get("name") if eid != "0" else None,
            "goods_id": str(ws_dto.get("goodsId", 0)) if ws_dto.get("goodsId") else None,
            "construct_period": int(ws_dto.get("constructPeriod", 0) or 0),
            "product_period": int(ws_dto.get("productPeriod", 0) or 0),
            "proficiency": int(ws_dto.get("proficiency", 0) or 0),
        })

    markets_state = []
    for m in raw.get("markets", []):
        markets_state.append({
            "market_id": str(m.get("marketId")),
            "name": m.get("marketName", ""),
            "state": int(m.get("marketState", 0)),
            "dev_time": int(m.get("devTime", 0)),
            "share": float(m.get("share", 0) or 0),
            "friendly": float(m.get("friendly", 0) or 0),
        })

    def _norm_orders(olist: List[Dict[str, Any]], is_tender: bool = False) -> List[Dict[str, Any]]:
        out = []
        for o in olist or []:
            items, tqty, tamt = _parse_order_items(o.get("items", []), goods_map)
            amt = float(o.get("orderPrice") or tamt)
            out.append({
                "db_id": o.get("dbId"),
                "order_no": o.get("orderNo", ""),
                "client_name": o.get("orderName", ""),
                "market_id": str(o.get("marketId", "")),
                "is_tender": is_tender,
                "period": int(o.get("period", 0) or 0),
                "end_period": int(o.get("endPeriod", 0) or 0),
                "state": int(o.get("state", 0) or 0),
                "state_label": db["meta"]["condition_codes"]["order_state"].get(str(o.get("state", 0)), ""),
                "bstate": int(o.get("bstate", 0) or 0),
                "outbound": int(o.get("outbound", 0) or 0),
                "payway": o.get("payway", "20%,50%,30%"),
                "break_money": float(o.get("breakmoney", 0) or 0),
                "order_price": round(amt, 2),
                "total_qty": tqty,
                "items": items,
            })
        return out

    orders = _norm_orders(raw.get("orders", []), is_tender=False)
    tenders = _norm_orders(raw.get("tenders", []), is_tender=True)
    completed_orders = sum(1 for o in orders if o["state"] in (2, 3))
    completed_tenders = sum(1 for o in tenders if o["state"] in (2, 3))

    active_loans = []
    used_loan_principal = 0.0
    for ln in raw.get("loans", []):
        if int(ln.get("returned", 0) or 0) == 1:
            continue
        bm = float(ln.get("bmoney", 0) or 0)
        ltype = int(ln.get("type", 3) or 3)
        if ltype != 4:
            used_loan_principal += bm
        active_loans.append({
            "type": ltype,
            "principal": bm,
            "repay_total": float(ln.get("rmoney", bm) or bm),
            "start_period": int(ln.get("sdate", 0) or 0),
            "end_period": int(ln.get("edate", 0) or 0),
        })
    max_cap = float(db["loans_and_finance"]["max_total_principal"])
    remaining_loan_quota = max(0.0, max_cap - used_loan_principal)

    goods_by_id = {g["id"]: g for g in raw.get("goods", [])}
    supplier_levels: Dict[str, Dict[str, Any]] = {}
    for s in raw.get("suppliers", []) or []:
        sid = str(s.get("serialid") or s.get("id") or "").strip()
        if not sid:
            continue
        lv_raw = int(s.get("lv", 0) or 0)
        supplier_levels[sid] = {
            "supplier_id": sid,
            "name": str(s.get("name") or sid),
            "level": max(1, min(3, lv_raw + 1)),
            "friendliness": float(s.get("friendliness", 0) or 0),
        }

    inventory_value = 0.0
    for gid, g in goods_by_id.items():
        gmeta = goods_map.get(str(gid), {})
        qty_v = int(g.get("store", 0) or 0) + int(g.get("in_product", 0) or 0) + int(g.get("not_input", 0) or 0)
        if qty_v <= 0:
            continue
        ref_bp = float(gmeta.get("ref_buy_price") or 0.0)
        ref_sp = float(gmeta.get("ref_sell_price") or 0.0)
        unit_v = ref_bp if ref_bp > 0 else ref_sp * 0.7
        inventory_value += qty_v * unit_v

    equipment_value = 0.0
    for w in workshops:
        eid = w.get("equipment_id")
        if eid and w.get("state") in (1, 2, 3):
            equipment_value += float(eq_map.get(str(eid), {}).get("buy_price", 0.0) or 0.0) * 0.7

    receivables_est = 0.0
    for o in orders + tenders:
        if int(o.get("state", 0) or 0) != 2:
            continue
        parts = [p.strip().rstrip("%") for p in str(o.get("payway", "")).split(",") if p.strip()]
        tail_pct = 0.30
        if parts:
            try:
                v = float(parts[-1]) / 100.0
                if 0.05 <= v <= 1.0:
                    tail_pct = v
            except Exception:
                pass
        receivables_est += float(o.get("order_price", 0.0) or 0.0) * tail_pct

    total_debt = sum(float(ln.get("repay_total", 0.0) or 0.0) for ln in active_loans)
    est_net_assets = round(r_money + inventory_value + equipment_value + receivables_est - total_debt, 0)
    financial_summary = {
        "cash": round(r_money, 0),
        "inventory_value": round(inventory_value, 0),
        "equipment_value": round(equipment_value, 0),
        "receivables_est": round(receivables_est, 0),
        "total_debt": round(total_debt, 0),
        "est_net_assets": est_net_assets,
        "wh_utilization_pct": round((wh_used / max(1, wh_cap)) * 100.0, 1),
    }

    return {
        "captured_at": raw.get("captured_at", int(time.time() * 1000)),
        "company": {
            "id": comp.get("id"),
            "name": comp.get("name", ""),
            "period": period,
            "month_of_year": ((period - 1) % 12) + 1,
            "level": lv,
            "cash": r_money,
            "start_money": float(comp.get("sMoney", 500000) or 500000),
            "glory": glory,
            "max_staff": max_staff,
            "max_workshops": int(comp.get("workshopmaxnum", lv) or lv),
            "warehouse_capacity": wh_cap,
            "warehouse_used": wh_used,
            "warehouse_free": max(0, wh_cap - wh_used),
            "completed_orders_count": completed_orders,
            "completed_tenders_count": completed_tenders,
            "completed_tech_count": completed_tech_count,
        },
        "staff": staff,
        "workshops": workshops,
        "inventory": goods_by_id,
        "markets": {m["market_id"]: m for m in markets_state},
        "orders": orders,
        "tenders": tenders,
        "skills": skills_state,
        "completed_skill_ids": sorted(completed_skills),
        "loans": {
            "active": active_loans,
            "used_principal": used_loan_principal,
            "remaining_quota": remaining_loan_quota,
        },
        "ec_shops": {str(e.get("ecid")): e for e in raw.get("ec_shops", [])},
        "store_areas": {str(a.get("areaid")): a for a in raw.get("store_areas", [])},
        "market_ads": raw.get("market_ads", []),
        "ad_rd_levels": raw.get("ad_rd_list", []),
        "product_tasks": raw.get("product_tasks", []),
        "product_plans": raw.get("product_plans", []),
        "suppliers": raw.get("suppliers", []),
        "supplier_levels": supplier_levels,
        "financial_summary": financial_summary,
        "unexpected_events": raw.get("unexpected_events", []),
    }


def read_live_global_state(ws_url: Optional[str] = None) -> Dict[str, Any]:
    """Read live simulation caches via CDP in <0.3s and return normalized GlobalState."""
    if ws_url is None:
        tab = find_sim_tab()
        if not tab:
            raise RuntimeError("未找到运行中的 ent.bjtu.edu.cn 仿真标签页")
        ws_url = tab["webSocketDebuggerUrl"]

    ws = websocket.create_connection(
        ws_url, timeout=15, max_size=64 * 1024 * 1024, suppress_origin=True
    )
    try:
        ws.send(json.dumps({
            "id": 1,
            "method": "Runtime.evaluate",
            "params": {"expression": JS_GLOBAL_SNAPSHOT, "returnByValue": True},
        }))
        raw_str = None
        while True:
            msg = json.loads(ws.recv())
            if msg.get("id") == 1:
                if "error" in msg:
                    raise RuntimeError(msg["error"])
                res = msg.get("result", {})
                if res.get("exceptionDetails"):
                    raise RuntimeError(res["exceptionDetails"])
                raw_str = res.get("result", {}).get("value")
                break
    finally:
        ws.close()

    raw = json.loads(raw_str)
    if "error" in raw:
        if raw["error"] == "company_not_entered":
            raise RuntimeError("当前游戏仍在登录/大厅界面，尚未进入企业主画面")
        raise RuntimeError(f"游戏前端状态尚未就绪: {raw['error']}")
    return normalize_raw_snapshot(raw)


def _res(
    allowed: bool,
    missing: Optional[List[str]] = None,
    warnings: Optional[List[str]] = None,
    cost_money: float = 0.0,
    cost_people: Optional[Dict[str, Any]] = None,
    next_steps: Optional[List[str]] = None,
) -> Dict[str, Any]:
    return {
        "allowed": allowed,
        "missing": missing or [],
        "warnings": warnings or [],
        "cost_money": cost_money,
        "cost_people": cost_people or {},
        "next_steps": next_steps or [],
    }


def _check_company_expand(state: Dict[str, Any], db: Dict[str, Any], target_id: str) -> Dict[str, Any]:
    comp = state["company"]
    cur_lv = comp["level"]
    tgt_lv = int(target_id) if str(target_id).isdigit() else cur_lv + 1
    row = next((x for x in db["company_expand"] if x["level"] == tgt_lv), None)
    if not row:
        return _res(False, [f"不存在公司等级 Lv.{tgt_lv}"])
    if tgt_lv <= cur_lv:
        return _res(False, [f"公司已达到 Lv.{cur_lv}"])
    if tgt_lv != cur_lv + 1:
        return _res(False, [f"必须先升至 Lv.{cur_lv + 1}，不能跳级"])

    missing, steps = [], []
    cost = float(row["expand_cost"])
    field_vals = {
        "recent_3y_completed_orders": comp["completed_orders_count"],
        "glory": comp["glory"],
        "r_money": comp["cash"],
        "completed_tenders": comp["completed_tenders_count"],
        "completed_tech_count": comp["completed_tech_count"],
    }
    for cond in row["conditions"]:
        cur = field_vals.get(cond["field"], 0)
        need = cond["min_value"]
        if cur < need:
            missing.append(f"{cond['label']}不足（当前 {int(cur)} / 需 {need}）")
            if cond["field"] == "r_money":
                steps.append("回笼现金或申请贷款使现金满足门槛")
            elif cond["field"] == "glory":
                steps.append("按时交货或投放带声誉加成广告提升荣誉值")
            elif cond["field"] == "recent_3y_completed_orders":
                steps.append(f"需累计完成 {need} 笔订单后再升级")
    if comp["cash"] < cost:
        missing.append(f"扩容手续费现金不足（需 ¥{int(cost)}）")
    return _res(not missing, missing, [], cost_money=cost, next_steps=steps)


def _check_market(state: Dict[str, Any], db: Dict[str, Any], target_id: str) -> Dict[str, Any]:
    mkt_cfg = next((m for m in db["markets"] if m["id"] == str(target_id)), None)
    if not mkt_cfg:
        return _res(False, [f"未知市场ID: {target_id}"])
    m_state = state["markets"].get(str(target_id), {})
    if m_state.get("state", 0) == 3:
        return _res(False, [f"市场「{mkt_cfg['name']}」已开发完成，无需重复开发"])

    missing, steps = [], []
    comp = state["company"]
    cost = float(mkt_cfg["develop_cost_per_round"])
    req_people = int(mkt_cfg["develop_people_per_round"])
    role_id = str(mkt_cfg["order_people_type"])
    idle = state["staff"]["by_role"].get(role_id, {}).get("idle", 0)

    if comp["cash"] < cost:
        missing.append(f"现金不足（本轮开发费 ¥{int(cost)}，当前 ¥{int(comp['cash'])}）")
    if idle < req_people:
        missing.append(f"空闲销售人员不足（需 {req_people} 人，当前空闲 {idle} 人）")
        steps.append("人事经理招聘销售人员（次月到岗）或等待占用销售释放")
    done_skills = set(state["completed_skill_ids"])
    for cert in mkt_cfg["required_certificates"]:
        if cert["id"] not in done_skills:
            missing.append(f"缺少前置资质证书「{cert['name']}({cert['id']})」")
            steps.append(f"先通过研发经理研发 {cert['name']}")
    pre_mkt = mkt_cfg.get("sequential_prerequisite_market")
    if pre_mkt:
        pm_state = state["markets"].get(pre_mkt["id"], {}).get("state", 0)
        if pm_state != 3:
            missing.append(f"序贯门槛：必须先完成前序市场「{pre_mkt['name']}({pre_mkt['id']})」开发")
            steps.append(f"先完成市场 {pre_mkt['name']} 的开发")

    return _res(
        not missing,
        missing,
        cost_money=cost,
        cost_people={"role_id": role_id, "role_name": "销售人员", "count": req_people},
        next_steps=steps,
    )


def _check_equipment(state: Dict[str, Any], db: Dict[str, Any], target_id: str) -> Dict[str, Any]:
    eq = db["equipment"].get(str(target_id))
    if not eq:
        return _res(False, [f"未知产线设备ID: {target_id}"])
    missing, warnings, steps = [], [], []
    comp = state["company"]
    empty_ws = [w["workshop_id"] for w in state["workshops"] if w["state"] == 0]
    if not empty_ws:
        missing.append("没有空置车间（当前车间已占满或未解锁）")
        steps.append(f"将公司升级到 Lv.{comp['level'] + 1} 以解锁新车间，或拆售现有产线")
    if comp["cash"] < eq["buy_price"]:
        missing.append(f"现金不足（购置费 ¥{int(eq['buy_price'])}，当前 ¥{int(comp['cash'])}）")
    done_skills = set(state["completed_skill_ids"])
    for sid in eq.get("build_licence_ids", []):
        if sid not in done_skills:
            missing.append(f"缺少建线资质 {sid}")

    req_p = int(eq["required_people"])
    prod_staff = state["staff"]["by_role"].get("5", {})
    avail_next = prod_staff.get("idle", 0) + prod_staff.get("pending_next_round", 0)
    if avail_next < req_p:
        warnings.append(f"下月建成启动需 {req_p} 名空闲生产人员，当前空闲+待到岗仅 {avail_next} 人，建议同步招聘")
    return _res(
        not missing,
        missing,
        warnings,
        cost_money=eq["buy_price"],
        cost_people={"role_id": "5", "role_name": "生产人员(建成启动时绑定)", "count": req_p},
        next_steps=steps,
    )


def _check_development(state: Dict[str, Any], db: Dict[str, Any], target_id: str) -> Dict[str, Any]:
    node = db["development_tree"].get(str(target_id))
    if not node:
        return _res(False, [f"未知研发/证书ID: {target_id}"])
    done_skills = set(state["completed_skill_ids"])
    if node["id"] in done_skills:
        return _res(False, [f"「{node['name']}」已研发完成"])

    missing, steps = [], []
    comp = state["company"]
    if comp["cash"] < node["cost_money_per_round"]:
        missing.append(f"现金不足（单轮研发费 ¥{int(node['cost_money_per_round'])}）")
    idle_rd = state["staff"]["by_role"].get("3", {}).get("idle", 0)
    if idle_rd < node["cost_people_per_round"]:
        missing.append(f"空闲研发人员不足（需 {node['cost_people_per_round']} 人，当前空闲 {idle_rd} 人）")
        steps.append("招聘研发人员（次月到岗）")
    for pid, pname in zip(node["prerequisite_ids"], node["prerequisite_names"]):
        if pid not in done_skills:
            missing.append(f"缺少前置研发「{pname}({pid})」")
            steps.append(f"先完成研发 {pname}({pid})")
    return _res(
        not missing,
        missing,
        cost_money=node["cost_money_per_round"],
        cost_people={"role_id": "3", "role_name": "研发人员", "count": node["cost_people_per_round"]},
        next_steps=steps,
    )


def _check_produce(state: Dict[str, Any], db: Dict[str, Any], target_id: str) -> Dict[str, Any]:
    g = db["goods"].get(str(target_id))
    if not g or g["type_code"] not in (2, 3):
        return _res(False, [f"商品 {target_id} 不是可生产成品/半成品"])
    missing, warnings, steps = [], [], []
    done_skills = set(state["completed_skill_ids"])
    for sid in g.get("required_skill_ids", []):
        if sid not in done_skills:
            sname = db["development_tree"].get(sid, {}).get("name", sid)
            missing.append(f"尚未研发必需技术「{sname}({sid})」")
            steps.append(f"先由研发人员完成 {sname}({sid})")

    compat_eq_ids = {f["equipment_id"] for f in db["formulas"] if f["goods_id"] == g["id"]}
    owned_ready = [w for w in state["workshops"] if w.get("equipment_id") in compat_eq_ids and w["state"] in (2, 3)]
    owned_building = [w for w in state["workshops"] if w.get("equipment_id") in compat_eq_ids and w["state"] == 1]
    if not owned_ready:
        if owned_building:
            missing.append("兼容产线正在搭建中（下月才可投产）")
        else:
            missing.append(f"缺少可生产「{g['name']}」的兼容产线（兼容设备ID: {sorted(compat_eq_ids)}）")
            steps.append("先搭建兼容生产线并确保次月配置生产人员")
    else:
        for w in owned_ready:
            if w["state"] == 2:
                eq = db["equipment"].get(w["equipment_id"], {})
                req_p = int(eq.get("required_people", 1))
                idle_p = state["staff"]["by_role"].get("5", {}).get("idle", 0)
                if idle_p < req_p:
                    missing.append(f"车间{w['workshop_id']}待启动，但空闲生产人员不足（需 {req_p}，空闲 {idle_p}）")

    sample_formula = next((f for f in db["formulas"] if f["goods_id"] == g["id"]), None)
    if sample_formula:
        inv = state["inventory"]
        for m in sample_formula["materials_per_unit"]:
            mid = m["item_id"]
            st_qty = inv.get(mid, {}).get("store", 0)
            if st_qty <= 0:
                warnings.append(f"仓库当前现货「{m['name']}({mid})」为 0，排产后领料前需先采购入库")
    return _res(not missing, missing, warnings, next_steps=steps)


def _check_loan(state: Dict[str, Any], db: Dict[str, Any], target_id: str) -> Dict[str, Any]:
    ltype = int(target_id) if str(target_id).isdigit() else 1
    lcfg = next((x for x in db["loans_and_finance"]["loan_types"] if x["type_id"] == ltype), None)
    if not lcfg:
        return _res(False, [f"未知贷款类型: {target_id}"])
    comp = state["company"]
    period = comp["period"]
    moy = comp["month_of_year"]
    quota = state["loans"]["remaining_quota"]
    missing = []
    if lcfg["counts_toward_cap"] and quota <= 0:
        missing.append("普通贷款已达 ¥500,000 上限，无法再贷")
    if ltype == 1 and period > 2:
        missing.append(f"创业贷款仅前 2 个月可申请（当前第 {period} 轮）")
    elif ltype == 2 and moy not in (3, 9):
        missing.append(f"商业贷款仅 3 月和 9 月可申请（当前 {moy} 月）")
    elif ltype == 4 and comp["cash"] >= 25000:
        missing.append("救助贷款仅资金低于 ¥25,000 且对抗模式可用")
    return _res(not missing, missing, warnings=[f"当前剩余可贷额度: ¥{int(quota)}"])


def _check_retail_area(state: Dict[str, Any], db: Dict[str, Any], target_id: str) -> Dict[str, Any]:
    area = next((a for a in db["retail_areas"] if a["id"] == str(target_id)), None)
    if not area:
        return _res(False, [f"未知门店区域: {target_id}"])
    cur = state["store_areas"].get(area["id"], {})
    if int(cur.get("shopnum", 0) or 0) > 0:
        return _res(False, [f"门店「{area['name']}」已注册开设"])
    missing, steps = [], []
    cost = float(area["estimated_register_cost"])
    if state["company"]["cash"] < cost:
        missing.append(f"开店注册资金不足（需 ¥{int(cost)}，当前 ¥{int(state['company']['cash'])}）")
    done = set(state["completed_skill_ids"])
    for c in area["required_certificates"]:
        if c["id"] not in done:
            missing.append(f"缺少资质证书「{c['name']}({c['id']})」")
            steps.append(f"先研发证书 {c['name']}({c['id']})")
    return _res(not missing, missing, cost_money=cost, next_steps=steps)


def _check_take_order(state: Dict[str, Any], db: Dict[str, Any], target_id: str) -> Dict[str, Any]:
    pool = state.get("orders", []) + state.get("tenders", [])
    order = next(
        (o for o in pool if str(o.get("order_no")) == str(target_id) or str(o.get("db_id")) == str(target_id)),
        None,
    )
    if not order:
        return _res(False, [f"未找到订单/标书: {target_id}"])
    if int(order.get("state", 0) or 0) != 0:
        return _res(False, [f"订单 {order.get('order_no', target_id)} 状态为「{order.get('state_label', '')}」，不可重复接取"])

    missing, warnings, steps = [], [], []
    comp = state["company"]
    if order.get("is_tender"):
        idle_sales = state["staff"]["by_role"].get("1", {}).get("idle", 0)
        if idle_sales < 1:
            missing.append("报名投标需消耗 1 名空闲销售人员")
        price_wan = float(order.get("order_price", 0.0) or 0.0) / 10000.0
        for tc in db["negotiation_and_tender"]["tender"]["bid_conditions"]:
            lo, hi = [float(x) for x in tc["money_range_wan"].split("-")]
            if lo <= price_wan <= hi:
                if comp["level"] < tc["min_company_level"]:
                    missing.append(f"公司等级不足（需 Lv.{tc['min_company_level']}，当前 Lv.{comp['level']}）")
                if comp["cash"] < tc["min_cash"]:
                    missing.append(f"持有现金不足（需 ¥{int(tc['min_cash'])}，当前 ¥{int(comp['cash'])}）")
                if tc["certificate_id"] and tc["certificate_id"] not in set(state["completed_skill_ids"]):
                    missing.append(f"缺少招投标资质「{tc['certificate_name']}」")
                break

    inv = state["inventory"]
    end_p = int(order.get("end_period", comp["period"] + 3) or (comp["period"] + 3))
    months_left = max(0, end_p - comp["period"])
    for it in order.get("items", []):
        gid = str(it.get("goods_id") or "")
        need_qty = int(it.get("qty", 0) or 0)
        if not gid or need_qty <= 0:
            continue
        in_stock = inv.get(gid, {}).get("store", 0)
        if in_stock < need_qty:
            pchk = _check_produce(state, db, gid)
            iname = it.get("name") or db.get("goods", {}).get(gid, {}).get("name", gid)
            if not pchk["allowed"]:
                missing.append(f"现货 {iname} 仅有 {in_stock}/{need_qty}，且当前无法直接自产：{'; '.join(pchk['missing'])}")
            elif months_left <= 1:
                warnings.append(f"现货不足（{in_stock}/{need_qty}）且距交期仅 {months_left} 月，自产+入库可能赶不上")
    return _res(not missing, missing, warnings, next_steps=steps)


def check_prerequisites(state: Dict[str, Any], category: str, target_id: str = "") -> Dict[str, Any]:
    """Check whether a planned enterprise action satisfies all game prerequisites."""
    db = load_rules_db()
    cat = category.strip().lower()
    if cat == "company_expand":
        return _check_company_expand(state, db, target_id)
    if cat == "market":
        return _check_market(state, db, target_id)
    if cat == "equipment":
        return _check_equipment(state, db, target_id)
    if cat == "development":
        return _check_development(state, db, target_id)
    if cat == "produce":
        return _check_produce(state, db, target_id)
    if cat == "loan":
        return _check_loan(state, db, target_id)
    if cat == "retail_area":
        return _check_retail_area(state, db, target_id)
    if cat == "take_order":
        return _check_take_order(state, db, target_id)
    if cat == "ec_platform":
        ec = next((x for x in db["ec_platforms"] if x["id"] == str(target_id)), None)
        if not ec:
            return _res(False, [f"未知电商平台: {target_id}"])
        if int(state["ec_shops"].get(ec["id"], {}).get("state", 0) or 0) != 0:
            return _res(False, [f"{ec['name']} 已注册"])
        missing = []
        if state["company"]["cash"] < ec["deposit_margin"]:
            missing.append(f"保证金不足（需 ¥{int(ec['deposit_margin'])}）")
        done = set(state["completed_skill_ids"])
        for c in ec["required_certificates"]:
            if c["id"] not in done:
                missing.append(f"缺少资质证书「{c['name']}({c['id']})」")
        return _res(not missing, missing, cost_money=ec["deposit_margin"])
    if cat == "ad_contract":
        mid = str(target_id).split(":")[0]
        mstate = state["markets"].get(mid, {}).get("state", 0)
        missing = [] if mstate == 3 else [f"目标市场 {mid} 尚未开发完成(marketState={mstate})，无法投广告"]
        return _res(not missing, missing)
    return _res(False, [f"不支持的前置检查类别: {category}"])


def diagnose_global_state(state: Dict[str, Any]) -> Dict[str, Any]:
    """Produce a concise diagnostic report of executable vs blocked actions for UI & LLM."""
    db = load_rules_db()
    comp = state["company"]
    next_lv = str(comp["level"] + 1)

    expand_diag = (
        {"target_level": int(next_lv), **check_prerequisites(state, "company_expand", next_lv)}
        if comp["level"] < 5 else {"allowed": False, "missing": ["已达最高Lv.5"]}
    )

    markets_diag = []
    for m in db["markets"]:
        if m["id"] == "10001":
            continue
        mkt_s = state["markets"].get(m["id"], {})
        cur_st = int(mkt_s.get("state", 0) or 0)
        dev_t = int(mkt_s.get("dev_time", 0) or 0)
        req_r = int(m.get("develop_rounds", 1) or 1)
        if cur_st == 3:
            markets_diag.append({"id": m["id"], "name": m["name"], "status": "已开放", "allowed": True})
        else:
            chk = check_prerequisites(state, "market", m["id"])
            st_label = f"开发中({dev_t}/{req_r})" if (cur_st in (1, 2) or dev_t > 0) else f"state={cur_st}"
            markets_diag.append({"id": m["id"], "name": m["name"], "status": st_label, **chk})

    equip_diag = [
        {"id": eid, "name": eq["name"], **check_prerequisites(state, "equipment", eid)}
        for eid, eq in db["equipment"].items()
    ]
    prod_diag = [
        {"id": gid, "name": g["name"], **check_prerequisites(state, "produce", gid)}
        for gid, g in db["goods"].items() if g["type_code"] in (2, 3)
    ]
    loans_diag = [
        {"type_id": lt["type_id"], "name": lt["name"], **check_prerequisites(state, "loan", str(lt["type_id"]))}
        for lt in db["loans_and_finance"]["loan_types"]
    ]
    dev_ready = [
        {"id": did, "name": node["name"], "kind": node["kind"], "rounds": node["rounds_needed"]}
        for did, node in db["development_tree"].items()
        if did not in state["completed_skill_ids"] and check_prerequisites(state, "development", did)["allowed"]
    ]

    return {
        "summary": {
            "company_name": comp["name"],
            "period": comp["period"],
            "month": comp["month_of_year"],
            "level": comp["level"],
            "cash": comp["cash"],
            "glory": comp["glory"],
            "warehouse": f"{comp['warehouse_used']}/{comp['warehouse_capacity']}",
            "staff": f"{state['staff']['total_active']}在岗 + {state['staff']['total_pending']}待到岗 / 上限{comp['max_staff']}",
            "loan_quota_left": state["loans"]["remaining_quota"],
        },
        "expand_next": expand_diag,
        "markets": markets_diag,
        "equipment_buildable": equip_diag,
        "producible_products": prod_diag,
        "dev_ready_now": dev_ready,
        "loans_available": loans_diag,
        "pending_orders_count": sum(1 for o in state["orders"] if o["state"] == 0),
        "active_orders_count": sum(1 for o in state["orders"] if o["state"] == 1),
        "open_tenders_count": len(state["tenders"]),
    }
