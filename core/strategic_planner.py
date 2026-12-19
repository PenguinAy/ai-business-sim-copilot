# -*- coding: utf-8 -*-
"""Strategic AI Planner: Product/Market deployment, prerequisite chain resolution, and round-by-round roadmap."""
from typing import Any, Dict, List, Optional, Tuple

from .global_reader import load_rules_db
from .simulator import _build_price_tables, _line_formula, simulate_strategy

PRODUCT_TYPE_META: List[Dict[str, str]] = [
    {
        "id": "auto",
        "name": "智能推荐（12月冲刺赚超50万）",
        "desc": "自动按当前资金与周期选择净利最高部署路线（12月首选人型外壳三线+季节套利）。",
    },
    {
        "id": "shell",
        "name": "外壳系（201/202 · 零研发快周转）",
        "desc": "零研发成本、投产最快、资金周转率最高，12期最稳冲刺50万+净利。",
    },
    {
        "id": "hub",
        "name": "中枢系（203/204/205 · 中高毛利进阶）",
        "desc": "需先研发中枢技术并开发「中枢代工市场」，建议双外壳线造血后再切入。",
    },
    {
        "id": "robot",
        "name": "机器人系（301/302/303 · 高单价成品）",
        "desc": "需研发组装/电源技术及前序市场链（20002→20003），适合中长期高客单布局。",
    },
]

RECOMMENDED_EQ_BY_GOODS: Dict[str, str] = {
    "201": "102",
    "202": "102",
    "203": "104",
    "204": "104",
    "205": "104",
    "301": "105",
    "302": "105",
    "303": "106",
}

REQUIRED_MARKET_BY_GOODS: Dict[str, str] = {
    "201": "20001",
    "202": "20001",
    "203": "20002",
    "204": "20002",
    "205": "20002",
    "301": "20003",
    "302": "20003",
    "303": "20003",
}


def _product_type_of(gid: str) -> str:
    if gid in ("201", "202"):
        return "shell"
    if gid in ("203", "204", "205"):
        return "hub"
    if gid in ("301", "302", "303"):
        return "robot"
    return "shell"


def _default_goods_for_type(product_type: str) -> str:
    if product_type == "hub":
        return "203"
    if product_type == "robot":
        return "301"
    return "202"


def resolve_skill_chain(db: Dict[str, Any], target_skill_ids: List[str]) -> List[str]:
    """Return topologically ordered prerequisite + target skill IDs (deduplicated)."""
    tree = db["development_tree"]
    order: List[str] = []
    seen = set()

    def _visit(sid: str) -> None:
        sid = str(sid)
        if sid in seen or sid not in tree:
            return
        seen.add(sid)
        for pre in (tree[sid].get("prerequisite_ids") or []):
            _visit(str(pre))
        order.append(sid)

    for s in target_skill_ids:
        _visit(str(s))
    return order


def resolve_market_chain(db: Dict[str, Any], target_market_id: str) -> Tuple[List[str], List[str]]:
    """Return (ordered_market_ids, ordered_cert_skill_ids) needed to unlock target_market_id."""
    mkt_map = {str(m["id"]): m for m in db["markets"]}
    market_chain: List[str] = []
    seen_m = set()
    cert_ids: List[str] = []

    def _visit_m(mid: str) -> None:
        mid = str(mid)
        if mid in seen_m or mid not in mkt_map:
            return
        seen_m.add(mid)
        m = mkt_map[mid]
        pre = m.get("sequential_prerequisite_market")
        if pre and pre.get("id"):
            _visit_m(str(pre["id"]))
        for cert in (m.get("required_certificates") or []):
            cid = str(cert.get("id", ""))
            if cid and cid not in cert_ids:
                cert_ids.append(cid)
        market_chain.append(mid)

    _visit_m(str(target_market_id))
    return market_chain, resolve_skill_chain(db, cert_ids)


def get_strategic_options() -> Dict[str, Any]:
    """Return selectable product types, products, and markets for the Strategic AI panel."""
    db = load_rules_db()
    reg_mat, _, _ = _build_price_tables(db)
    products: List[Dict[str, Any]] = []
    for gid in ("202", "201", "203", "204", "205", "301", "302", "303"):
        g = db["goods"][gid]
        eq_id = RECOMMENDED_EQ_BY_GOODS[gid]
        fm = _line_formula(db, eq_id, gid)
        bom_cost = (
            sum(reg_mat.get(m["item_id"], float(db["goods"][m["item_id"]]["ref_buy_price"])) * m["qty_per_unit"] for m in fm["materials_per_unit"])
            if fm else 0.0
        )
        sell_ref = float(g.get("ref_sell_price", 0.0) or 0.0)
        products.append({
            "id": gid,
            "name": g["name"],
            "product_type": _product_type_of(gid),
            "category": g.get("category", ""),
            "ref_sell_price": round(sell_ref, 0),
            "est_bom_cost": round(bom_cost, 0),
            "est_unit_margin": round(sell_ref - bom_cost, 0),
            "required_skill_ids": list(g.get("required_skill_ids") or []),
            "required_skill_names": [db["development_tree"][str(s)]["name"] for s in (g.get("required_skill_ids") or []) if str(s) in db["development_tree"]],
            "recommended_equipment_id": eq_id,
            "recommended_equipment_name": db["equipment"][eq_id]["name"],
            "monthly_capacity": int(fm["monthly_capacity"]) if fm else 0,
            "required_market_id": REQUIRED_MARKET_BY_GOODS[gid],
        })

    markets: List[Dict[str, Any]] = []
    for m in db["markets"]:
        mid = str(m["id"])
        if mid == "10001":
            continue
        m_chain, cert_chain = resolve_market_chain(db, mid)
        markets.append({
            "id": mid,
            "name": m["name"],
            "description": m.get("description", ""),
            "develop_rounds": int(m.get("develop_rounds", 1)),
            "develop_cost_per_round": float(m.get("develop_cost_per_round", 0.0)),
            "total_develop_cost": float(m.get("total_develop_cost", 0.0)),
            "develop_people_per_round": int(m.get("develop_people_per_round", 0)),
            "required_certificates": list(m.get("required_certificates") or []),
            "prerequisite_market": m.get("sequential_prerequisite_market"),
            "market_chain_ids": m_chain,
            "cert_chain_skill_ids": cert_chain,
            "goods_ids": [p["goods_id"] for p in (m.get("products") or [])],
        })

    return {
        "product_types": PRODUCT_TYPE_META,
        "products": products,
        "markets": markets,
    }


def _estimate_unlock_rounds(
    db: Dict[str, Any],
    state: Dict[str, Any],
    market_chain: List[str],
    skill_chain: List[str],
) -> Tuple[int, int, int]:
    """Return (remaining_market_rounds, remaining_skill_rounds, total_serial_min_rounds)."""
    mkts_state = state.get("markets", {})
    done_skills = set(str(s) for s in (state.get("completed_skill_ids") or []))
    skill_lv = {str(k): int(v.get("lv", 0) or 0) for k, v in (state.get("skills") or {}).items()}
    mkt_map = {str(m["id"]): m for m in db["markets"]}

    rem_mkt_rounds = 0
    for mid in market_chain:
        ms = mkts_state.get(mid, {})
        if int(ms.get("state", 0) or 0) == 3:
            continue
        need = int(mkt_map[mid].get("develop_rounds", 1))
        done = int(ms.get("dev_time", 0) or 0)
        rem_mkt_rounds += max(1, need - done)

    # Skills can run up to 2 in parallel with 2 R&D staff, except serial prereq chains
    tree = db["development_tree"]
    rem_skill_work = 0
    for sid in skill_chain:
        if sid in done_skills:
            continue
        need = int(tree[sid].get("rounds_needed", 1))
        done = int(skill_lv.get(sid, 0))
        rem_skill_work += max(1, need - done)
    rem_skill_rounds = (rem_skill_work + 1) // 2 if rem_skill_work > 0 else 0
    # 1 extra month for hiring sales/R&D staff before starting if currently 0
    staff_by_role = state.get("staff", {}).get("by_role", {})
    need_hire_sales = int(staff_by_role.get("1", {}).get("active", 0) or 0) == 0 and rem_mkt_rounds > 0
    need_hire_rd = int(staff_by_role.get("3", {}).get("active", 0) or 0) == 0 and rem_skill_rounds > 0
    hire_lag = 1 if (need_hire_sales or need_hire_rd) else 0
    # Markets & skills run in parallel, so total bottleneck is max + hire_lag (certs block final market)
    has_cert_gate = any(
        bool(mkt_map[mid].get("required_certificates"))
        for mid in market_chain
        if int(mkts_state.get(mid, {}).get("state", 0) or 0) != 3
    )
    est_min = hire_lag + (rem_skill_rounds + 2 if has_cert_gate else max(rem_mkt_rounds, rem_skill_rounds))
    return rem_mkt_rounds, rem_skill_rounds, est_min


def _build_round_roadmap(
    db: Dict[str, Any],
    bp: Dict[str, Any],
    state: Dict[str, Any],
    total_rounds: int,
    sim_res: Dict[str, Any],
    target_goods_name: str,
    target_market_name: str,
) -> List[Dict[str, Any]]:
    """Build actionable R1..RN month-by-month strategic roadmap."""
    cur_period = max(1, int(state.get("company", {}).get("period", 1) or 1))
    primary_lines = bp["primary_lines"]
    products = bp["products_by_slot"]
    target_mkts = bp["target_markets"]
    target_skills = bp["target_skills"]
    use_loan = float(bp.get("use_startup_loan", 0.0) or 0.0)
    rd_start = int(bp.get("rd_start_round", 1) or 1)
    line_names = [db["equipment"][eid]["name"] for eid in primary_lines]
    prod_names = [db["goods"][gid]["name"] for gid in products]
    mkt_map = {str(m["id"]): m["name"] for m in db["markets"]}
    skill_map = {str(k): v["name"] for k, v in db["development_tree"].items()}

    ms_by_round: Dict[int, List[str]] = {}
    for ms in sim_res.get("milestones", []):
        if ms.startswith("R"):
            parts = ms.split(" ", 1)
            if parts[0][1:].isdigit():
                r_num = int(parts[0][1:])
                ms_by_round.setdefault(r_num, []).append(parts[1] if len(parts) > 1 else ms)

    roadmap: List[Dict[str, Any]] = []
    for r in range(1, total_rounds + 1):
        moy = ((r - 1) % 12) + 1
        rem = total_rounds - r
        if r == 1:
            phase = "开局建线期"
            prod_t = f"升级Lv.2后并建2条主力线（{line_names[0]}×2），配齐首批原料（公路1月到）"
            mkt_t = f"确认「{mkt_map.get(target_mkts[0], '小额外壳市场')}」可接单，筹备目标市场「{target_market_name}」"
            rd_hr_t = f"招生产人员配齐车间" + (f" + 招销售{bp['sales_target']}人" if bp['sales_target'] > 0 else "") + (f" + 招研发{bp['rd_target']}人" if (target_skills and rd_start <= 1) else "")
            fin_t = (f"申请1%创业贷 ¥{int(use_loan // 10000)}万（15期到期不挤占本局）" if use_loan > 0 else "留足2个月固定成本安全底线")
        elif r == 2:
            phase = "首轮投产期"
            prod_t = f"车间1/2满产排程「{prod_names[0]}」→ 发物料申请 → 仓库「领用」开工；同步补R3原料"
            mkt_t = "挑高价单（前25%分位）接单锁首付 + 谨慎议价(+5%)；推进目标市场开发进度"
            if target_skills and rd_start <= 2:
                sk_str = "、".join(skill_map.get(s, s) for s in target_skills[:2])
                rd_hr_t = f"推进研发：{sk_str}（如尚未招研发则本月补招）"
            else:
                rd_hr_t = "检查产线工人全部到岗绿灯运转" + ("，准备下月启动研发" if target_skills and rd_start == 3 else "")
            fin_t = "严守2个月现金底线，按BOM套数买料防半套积压"
        elif rem == 0:
            phase = "收官清仓期"
            prod_t = "停止新建与采购，确保仓库完工成品全部出库"
            mkt_t = "全量现货交付回款，核对订单完成率与违约清零"
            rd_hr_t = "停止新增研发/招聘，减少最后月份无意义支出"
            fin_t = "核算最终现金+设备残值+尾款净资产，冲刺目标利润"
        elif rem == 1:
            phase = "末轮冲刺期"
            prod_t = f"最后一批「{prod_names[-1]}」排产赶在下月初收官前完工；停止新增采购"
            mkt_t = "在手现货交付选「空运(1月达)」抢在终局前收回30%尾款！"
            rd_hr_t = "保持产线运转人数即可，不再招新人"
            fin_t = "留足最后一期工资/税费，回收所有在途尾款"
        elif r in (3, 9):
            phase = f"{moy}月低价囤料窗"
            prod_t = f"主线交货腾库后入库，满产「{prod_names[0]}」" + (f" / 筹备第3线「{prod_names[-1]}」" if len(primary_lines) >= 3 and r == 3 else "")
            mkt_t = "高价成品出货优先选铁路(1%最低费率)；" + (f"持续推进「{target_market_name}」" if len(target_mkts) > 1 else "优选大单+谨慎议价")
            if target_skills and r == 3 and rd_start <= 3:
                sk_str = "、".join(skill_map.get(s, s) for s in target_skills[:2])
                rd_hr_t = f"启动/推进研发：{sk_str}"
            elif target_skills:
                rd_hr_t = "研发完成后立即辞退闲置研发省¥8,000/月工资"
            else:
                rd_hr_t = "零研发路线维持精简编制（1销售+产线工人）"
            fin_t = f"🔥 {moy}月AF材料协会特价！扣足基建与安全底线后用铁路(1%)备货2~2.6个月用量"
        elif r in (5, 6):
            phase = "Lv.3扩产跃迁期"
            if len(primary_lines) >= 3:
                prod_t = f"交货回款后升Lv.3解锁车间3，开建「{line_names[2]}」主产「{prod_names[2]}」"
            else:
                prod_t = f"保持双线满负荷运转「{prod_names[0]}」，交货腾库→入库→排产零空转"
            mkt_t = f"冲刺完成10单解锁Lv.3；目标产品「{target_goods_name}」对齐「{target_market_name}」接单"
            rd_hr_t = "车间3建线同期招齐产线工人；冗余研发/多出销售及时释放降本"
            fin_t = "交付回款当日立即升级/扩线，避免现金闲置或误囤料挤占扩线款"
        else:
            phase = "复利放量期"
            prod_t = f"按「交付腾库→入库→排产领料」闭环满产「{target_goods_name if r >= 7 else prod_names[0]}」"
            mkt_t = "优先铁路发货(1%)降低运费损耗，择优接高单价订单与偶数月标书溢价"
            rd_hr_t = "维持低冗余团队；若技能/市场已全开，仅留1销售+满编生产工人"
            fin_t = "季度末(3/6/9/12月)预留25%所得税资金，保证现金≥2个月刚性支出"

        ms_notes = ms_by_round.get(r, [])
        roadmap.append({
            "round": r,
            "month_of_year": moy,
            "phase_name": phase,
            "is_current": (r == cur_period),
            "production_task": prod_t,
            "market_task": mkt_t,
            "rd_hr_task": rd_hr_t,
            "finance_task": fin_t,
            "milestone_note": "；".join(ms_notes),
        })
    return roadmap


def build_strategic_blueprint(
    state: Dict[str, Any],
    product_type: str = "auto",
    product_id: str = "auto",
    market_id: str = "auto",
    total_rounds: int = 12,
    risk_style: str = "balanced",
) -> Dict[str, Any]:
    """
    Resolve user's Strategic AI target (product type / specific product / target market) into:
    - validated blueprint dict (usable by simulate_strategy and turn_planner)
    - prerequisite chain & feasibility evaluation
    - real forward-simulated 12/N-month profit KPIs
    - actionable R1..RN month-by-month roadmap
    """
    db = load_rules_db()
    p_type = (product_type or "auto").strip().lower()
    p_id = (product_id or "auto").strip()
    m_id = (market_id or "auto").strip()
    cur_period = max(1, int(state.get("company", {}).get("period", 1) or 1))
    rem_horizon = max(1, total_rounds - cur_period + 1)

    if p_type == "auto" and p_id != "auto" and p_id in db["goods"]:
        p_type = _product_type_of(p_id)
    if p_type not in ("auto", "shell", "hub", "robot"):
        p_type = "auto"

    # Determine target goods & target market
    if p_type == "auto" and p_id == "auto":
        # Auto mode picks highest 12-month ROI blueprint (人型外壳三线 + 季节套利)
        target_gid = "202"
        eff_type = "shell"
        auto_chosen = True
    elif p_id != "auto" and p_id in RECOMMENDED_EQ_BY_GOODS:
        target_gid = p_id
        eff_type = _product_type_of(p_id)
        auto_chosen = False
    else:
        target_gid = _default_goods_for_type(p_type)
        eff_type = p_type
        auto_chosen = False

    if m_id == "auto" or not any(str(m["id"]) == m_id for m in db["markets"]):
        target_mid = REQUIRED_MARKET_BY_GOODS[target_gid]
    else:
        target_mid = m_id

    # If user picked an advanced market requiring hubs/robots but left product_type=auto, align product gently
    market_chain, cert_chain = resolve_market_chain(db, target_mid)
    goods_req_skills = [str(s) for s in (db["goods"][target_gid].get("required_skill_ids") or [])]
    all_target_skills = resolve_skill_chain(db, list(goods_req_skills) + list(cert_chain))
    # Ensure 20001 is always included when cash-cow shell lines fund the route
    if "20001" not in market_chain:
        full_markets = ["20001"] + market_chain
    else:
        full_markets = list(market_chain)

    target_eq = RECOMMENDED_EQ_BY_GOODS[target_gid]
    target_goods_name = db["goods"][target_gid]["name"]
    mkt_map = {str(m["id"]): m["name"] for m in db["markets"]}
    target_market_name = mkt_map.get(target_mid, target_mid)

    # Compose optimal cash-cow-backed blueprint
    if auto_chosen and target_mid == "20001":
        base_sid = "seasonal_arbitrage" if risk_style != "conservative" else "shell_steady"
        bp = {
            "name": "智能最优部署 · 人型外壳三线套利",
            "tag": "战略AI首选 · 冲50万+",
            "summary": "以2条大型外壳线(202)开局高速造血，Lv.3扩第3线并卡3/9月AF低价铁路囤料，稳冲12月净赚50万+。",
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
            "tender_bonus": 0.03 if risk_style != "conservative" else 0.0,
            "rd_target": 0,
            "rd_start_round": 1,
            "sales_target": 1,
            "ec_target": 0,
            "min_cash_reserve": 35000.0,
            "allow_multi_build_r1": True,
            "use_bulk_discount": True,
        }
    elif eff_type == "shell" and target_mid == "20001":
        base_sid = "shell_steady"
        bp = {
            "name": f"外壳专攻部署 · {target_goods_name}三线复利",
            "tag": "零研发 · 高周转",
            "summary": f"聚焦「{target_goods_name}」与「{target_market_name}」，R1双线开建、Lv.3上第3线，利用铁路与3/9月AF低价最大化周转利润。",
            "primary_lines": [target_eq, target_eq, target_eq],
            "products_by_slot": [target_gid, target_gid, target_gid],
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
            "tender_bonus": 0.03 if target_gid == "202" else 0.0,
            "rd_target": 0,
            "rd_start_round": 1,
            "sales_target": 1,
            "ec_target": 0,
            "min_cash_reserve": 35000.0,
            "allow_multi_build_r1": True,
            "use_bulk_discount": True,
        }
    elif eff_type == "hub":
        base_sid = "hub_leverage"
        bp = {
            "name": f"中枢部署 · 外壳造血转{target_goods_name}",
            "tag": f"目标：{target_market_name}",
            "summary": f"前期双大型外壳线(202)保现金流不中断，R3起并行研发「{target_goods_name}」前置技术并开拓市场链，Lv.3落地{db['equipment'][target_eq]['name']}。",
            "primary_lines": ["102", "102", target_eq],
            "products_by_slot": ["202", "202", target_gid],
            "target_level": 3,
            "target_markets": full_markets,
            "target_skills": all_target_skills,
            "use_startup_loan": 500000.0,
            "use_comm_loan": 0.0,
            "use_rail": True,
            "use_seasonal": True,
            "use_ec": False,
            "use_ad": False,
            "negotiate": True,
            "tender_bonus": 0.0,
            "rd_target": 2,
            "rd_start_round": 3 if len(all_target_skills) <= 2 else 2,
            "sales_target": 2 if len(full_markets) >= 3 else 1,
            "ec_target": 0,
            "min_cash_reserve": 40000.0,
            "allow_multi_build_r1": True,
            "use_bulk_discount": True,
        }
    else:
        # Robot or advanced market
        base_sid = "dual_upgrade"
        bp = {
            "name": f"机器人/高阶市场部署 · 外壳造血→{target_goods_name}",
            "tag": f"目标：{target_market_name}",
            "summary": f"双大型外壳线(202)持续输血，R2起并行推进研发与市场解锁链，Lv.3上线{db['equipment'][target_eq]['name']}（自动保护半成品BOM不被误卖）。",
            "primary_lines": ["102", "102", target_eq],
            "products_by_slot": ["202", "202", target_gid],
            "target_level": 3,
            "target_markets": full_markets,
            "target_skills": all_target_skills,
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

    # Respect already-built workshops if user has started playing mid-game
    existing_ws = state.get("workshops", [])
    for idx_w, w in enumerate(existing_ws[:3]):
        eid_w = w.get("equipment_id")
        if eid_w and str(eid_w) in db["equipment"] and idx_w < len(bp["primary_lines"]):
            bp["primary_lines"][idx_w] = str(eid_w)
            can_p = [str(x["goods_id"]) for x in db["equipment"][str(eid_w)].get("can_produce", [])]
            if bp["products_by_slot"][idx_w] not in can_p and can_p:
                # Prefer highest-margin product on existing line
                bp["products_by_slot"][idx_w] = "202" if "202" in can_p else can_p[0]

    # Prerequisite & feasibility assessment
    rem_mkt_r, rem_sk_r, min_rounds_need = _estimate_unlock_rounds(db, state, market_chain, all_target_skills)
    if min_rounds_need > rem_horizon - 2:
        feasibility = "infeasible_in_horizon"
        feasibility_label = "⚠️ 周期不足（建议延长至24轮或先做外壳/中枢）"
        feasibility_note = (
            f"解锁「{target_market_name}」与「{target_goods_name}」至少需要约 {min_rounds_need} 个月前置筹备"
            f"（市场链剩 {rem_mkt_r} 期 / 研发链折算约 {rem_sk_r} 期），当前仅剩 {rem_horizon} 期，"
            "按 12 期算完难充分回本，建议切回「智能推荐/人型外壳三线」冲 50 万+ 或改为 24 轮长局。"
        )
    elif min_rounds_need >= max(3, rem_horizon - 5):
        feasibility = "tight"
        feasibility_label = "🟡 周期偏紧（可完成部署，回本偏慢）"
        feasibility_note = (
            f"前置筹备约需 {min_rounds_need} 个月（市场链 {rem_mkt_r} 期 / 研发链 {rem_sk_r} 期），"
            f"剩余 {rem_horizon} 期勉强跑通，但受前期研发与设备折旧影响 12 期净利通常低于外壳三线。"
        )
    else:
        feasibility = "feasible"
        feasibility_label = "✅ 周期充裕（推荐立即执行）"
        feasibility_note = (
            f"前置筹备仅需约 {min_rounds_need} 个月（剩余 {rem_horizon} 期），"
            "能够快速达产放量，是当前周期的优质部署路线。"
        )

    sim_res = simulate_strategy(state, strategy_id=base_sid, total_rounds=total_rounds, volatility=0.0, custom_blueprint=bp)
    roadmap = _build_round_roadmap(db, bp, state, total_rounds, sim_res, target_goods_name, target_market_name)

    skill_map = {str(k): v["name"] for k, v in db["development_tree"].items()}
    return {
        "goal": {
            "product_type": p_type,
            "product_id": p_id,
            "market_id": m_id,
            "resolved_product_type": eff_type,
            "resolved_product_id": target_gid,
            "resolved_product_name": target_goods_name,
            "resolved_market_id": target_mid,
            "resolved_market_name": target_market_name,
        },
        "base_strategy_id": base_sid,
        "blueprint": bp,
        "feasibility": feasibility,
        "feasibility_label": feasibility_label,
        "feasibility_note": feasibility_note,
        "prerequisites": {
            "market_chain": [{"id": mid, "name": mkt_map.get(mid, mid)} for mid in market_chain],
            "skill_chain": [{"id": sid, "name": skill_map.get(sid, sid)} for sid in all_target_skills],
            "equipment_chain": [{"id": eid, "name": db["equipment"][eid]["name"]} for eid in bp["primary_lines"]],
            "target_level": bp["target_level"],
            "est_unlock_rounds": min_rounds_need,
        },
        "simulation": {
            "expected_net_profit_12m": sim_res["net_profit_12m"],
            "liquidation_net_profit": sim_res["liquidation_net_profit"],
            "book_net_profit": sim_res["book_net_profit"],
            "ending_net_assets": sim_res["ending_net_assets"],
            "ending_cash": sim_res["ending_cash"],
            "min_cash": sim_res["min_cash"],
            "bankrupt": sim_res["bankrupt"],
            "completed_orders": sim_res["completed_orders"],
            "final_level": sim_res["final_level"],
            "profit_target_500k_met": sim_res["profit_target_500k_met"],
            "milestones": sim_res["milestones"],
            "trajectory": sim_res["trajectory"],
        },
        "round_roadmap": roadmap,
    }
