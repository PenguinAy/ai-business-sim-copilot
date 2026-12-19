# -*- coding: utf-8 -*-
"""Zero-residual unit & Web API verification suite for AI 经营全自动助手."""
import copy
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core import rpa_skills as rpa_mod  # noqa: E402
from core.global_reader import check_prerequisites, diagnose_global_state, normalize_raw_snapshot  # noqa: E402
from core.laya_driver import stage_to_css  # noqa: E402
from core.llm_advisor import LLMAdvisor  # noqa: E402
from core.simulator import compare_strategies, make_preset_state, run_benchmark_suite  # noqa: E402
from core.turn_planner import (  # noqa: E402
    build_turn_plan,
    evaluate_live_orders,
    plan_procurement,
)


def test_core_architecture():
    # 1. Adaptive Laya canvas coordinate mapping
    cx, cy = stage_to_css(
        1274,
        701,
        {"left": 10, "top": 20, "width": 1274, "height": 701},
        {"width": 2548, "height": 1402},
    )
    assert abs(cx - (10 + 637.0)) < 0.01 and abs(cy - (20 + 350.5)) < 0.01, (cx, cy)

    # 2. Preset states & prerequisite checks
    s1 = make_preset_state("r1_standard")
    s2 = make_preset_state("demo_r2")
    assert s1["company"]["period"] == 1 and s1["company"]["cash"] == 500000.0
    assert s2["company"]["period"] == 2 and len(s2["orders"]) >= 3

    diag1 = diagnose_global_state(s1)
    assert diag1["expand_next"]["allowed"] is True
    chk_bad_mkt = check_prerequisites(s1, "market", "20003")
    assert chk_bad_mkt["allowed"] is False and any("生产" in m or "研发" in m or "人员" in m for m in chk_bad_mkt["missing"])

    # 3. 12-month & 24-month strategy simulation + Monte Carlo baseline comparison
    cmp12 = compare_strategies(s1, total_rounds=12, risk_style="balanced", mc_runs=4)
    cmp24 = compare_strategies(s1, total_rounds=24, risk_style="balanced", mc_runs=4)
    for cmp_res in (cmp12, cmp24):
        assert len(cmp_res["strategies"]) == 6
        base = next(x for x in cmp_res["strategies"] if x["strategy_id"] == "baseline_builtin_ai")
        rec = next(x for x in cmp_res["strategies"] if x["strategy_id"] == cmp_res["recommended_strategy_id"])
        assert rec["bankrupt_rate"] == 0.0
        assert rec["expected_net_assets"] > base["expected_net_assets"]

    # 4. Turn-by-turn tactical planner & priority/optional tiering
    tp1 = build_turn_plan(s1, strategy_id=cmp12["recommended_strategy_id"], total_rounds=12)
    tp2 = build_turn_plan(s2, strategy_id="shell_steady", total_rounds=12)
    assert len(tp1["actions"]) >= 3 and tp1["next_round_burn"]["total_next_burn"] > 0
    assert len(tp2["actions"]) >= 1 and isinstance(tp2["live_orders"], list) and isinstance(tp2["diagnosis"], dict)
    assert tp1.get("monthly_tip") and len(tp1.get("workflow_summary", [])) == 6
    for act in tp1["actions"] + tp2["actions"]:
        assert (act.get("rpa_skill") or act["category"] == "cost_control") and "rpa_params" in act and act.get("guide_path")
        assert act.get("action_tier") in ("urgent", "must", "optional")
        assert act.get("priority_label")
        assert act.get("task_domain") in ("production", "market", "finance_hr", "rd_infra")
        assert act.get("task_domain_label")
        if act["action_tier"] == "optional":
            assert act.get("risk_warning")

    # 5. Offline LLM advisor & natural-language command parser
    adv = LLMAdvisor()
    adv.configure(api_key="", persist=False)
    rev = adv.review_v3_plan(s1, cmp12, tp1, total_rounds=12, risk_style="balanced")
    qa = adv.ask_v3("给我对比几个经营方案怎么选？", s1, cmp12, tp1)
    qa_red = adv.ask_v3("产线红灯不生产怎么办？", s1, cmp12, tp1)
    assert rev["ok"] is True and len(rev["review"]) > 80
    assert qa["ok"] is True and len(qa["reply"]) > 50 and len(qa.get("choices", [])) >= 2
    assert "生产线" in qa_red["reply"] and "领用" in qa_red["reply"]

    c1 = adv.parse_user_command("帮我贷款24万", s1)
    assert c1 and c1["skill"] == "skill_apply_loan" and c1["params"]["amount"] == 240000 and not c1["is_question"]
    c2 = adv.parse_user_command("贷款24万划算吗？", s1)
    assert c2 and c2["is_question"] is True
    assert adv.parse_user_command("现在钱够不够下个月开支？要贷款或借钱吗？", s1) is None
    assert adv.parse_user_command("【引用第1步：人事聘请】这步做不了", s1) is None

    # 6. Anti-bankruptcy & warehouse split (material issue vs customer delivery)
    s_crisis = copy.deepcopy(s2)
    s_crisis["company"]["cash"] = 10000.0
    s_crisis["loans"]["remaining_quota"] = 0.0
    s_crisis["staff"]["by_role"]["3"]["idle"] = 1
    s_crisis["workshops"][0].update({"state": 3, "equipment_id": "101", "equipment_name": "大型外壳加工线"})
    s_crisis["product_tasks"] = [{"workshopid": 0, "state": 0, "info": "自定义生产线"}]
    tp_crisis = build_turn_plan(s_crisis, strategy_id="shell_steady", total_rounds=12)
    sm_c = tp_crisis["status_monitor"]
    alert_titles = " ".join(a["title"] for a in sm_c["alerts"])
    assert "下月破产预警" in alert_titles and "自定义生产线" in alert_titles
    assert not any(a["category"] in ("build_equipment", "company_expand") for a in tp_crisis["actions"])

    s_crisis_loan = copy.deepcopy(s2)
    s_crisis_loan["company"]["cash"] = 10000.0
    tp_crisis_loan = build_turn_plan(s_crisis_loan, strategy_id="shell_steady", total_rounds=12)
    assert any(a["rpa_skill"] == "skill_apply_loan" and a["action_tier"] in ("must", "urgent") for a in tp_crisis_loan["actions"])

    s_wh = copy.deepcopy(s2)
    s_wh["inventory"]["101"]["not_input"] = 1000
    s_wh["inventory"]["201"]["al_material"] = 500
    tp_wh = build_turn_plan(s_wh, strategy_id="shell_steady", total_rounds=12)
    wh_ops = next((a for a in tp_wh["actions"] if a["category"] == "warehouse_ops" and a["rpa_skill"] == "skill_warehouse_auto"), None)
    assert wh_ops is not None and "交货" not in wh_ops["title"]

    # 7. Monthly production cycle (in_product != ready_to_deliver) & LLM guardrails
    s_inprod = copy.deepcopy(s2)
    s_inprod["company"]["cash"] = 350000.0
    s_inprod["inventory"]["201"].update({"store": 0, "in_product": 1000, "delivery": 0, "al_material": 0})
    s_inprod["orders"] = [{
        "db_id": 888, "order_no": "ORD_INPROD", "client_name": "测试客户A", "market_id": "20001",
        "is_tender": False, "period": 2, "end_period": 5, "state": 1, "order_price": 120000.0, "break_money": 36000.0,
        "items": [{"goods_id": "201", "name": "圆形外壳", "qty": 1000, "unit_price": 120.0}],
    }]
    eval_inprod = evaluate_live_orders(s_inprod, total_rounds=12)
    ord_inp = next(o for o in eval_inprod if o["order_no"] == "ORD_INPROD")
    assert ord_inp["ready_to_deliver"] is False and ord_inp["in_production_waiting"] is True
    assert ord_inp["stock_cover_pct"] == 0.0 and ord_inp["in_prod_cover_pct"] == 100.0 and ord_inp["est_prod_months"] >= 1
    tp_inprod = build_turn_plan(s_inprod, strategy_id="shell_steady", total_rounds=12)
    assert not any(a["category"] == "deliver_orders" for a in tp_inprod["actions"])

    fake_llm = {
        "headline": "测试拦截",
        "actions": [
            {"priority": 1, "action_tier": "must", "category": "deliver_orders", "title": "客户订单交货回款", "rpa_skill": "skill_warehouse_auto", "rpa_params": {}},
            {"priority": 2, "category": "general", "title": "非法技能测试", "rpa_skill": "skill_hack", "rpa_params": {}},
            {"priority": 3, "action_tier": "optional", "category": "company_expand", "title": "升级公司Lv2", "rpa_skill": "skill_company_expand", "rpa_params": {"target_level": 2}},
        ],
    }
    merged = adv._validate_and_merge_llm_plan(fake_llm, tp_inprod)
    assert not any(a["category"] == "deliver_orders" for a in merged["actions"])
    assert next(a for a in merged["actions"] if a["title"] == "非法技能测试")["rpa_skill"] is None
    assert next(a for a in merged["actions"] if a["action_tier"] == "optional")["risk_warning"]

    # Ready finished stock triggers deliver_orders accurately
    s_ready = copy.deepcopy(s_inprod)
    s_ready["inventory"]["201"].update({"store": 1000, "in_product": 0})
    tp_ready = build_turn_plan(s_ready, strategy_id="shell_steady", total_rounds=12)
    assert any(a["category"] == "deliver_orders" and a["rpa_skill"] == "skill_warehouse_auto" for a in tp_ready["actions"])

    # 8. Seasonal supplier pricing, global coordination & zero-residual RPA dry-run / logging
    s_mar = copy.deepcopy(s2)
    s_mar["company"]["period"] = 3
    s_mar["company"]["month_of_year"] = 3
    s_mar["company"]["cash"] = 650000.0
    s_mar["workshops"][0].update({"state": 2, "equipment_id": "101", "equipment_name": "大型外壳加工线"})
    proc_mar = plan_procurement(s_mar, strategy_id="seasonal_arbitrage", total_rounds=12)
    assert any(ln["supplier_id"] == "50" and ln["unit_price"] <= 24.5 for po in proc_mar["orders"] for ln in po["lines"])
    assert tp_ready["coordination"]["overall_health_score"] >= 0 and len(tp_ready["coordination"]["cashflow_3m"]) == 3

    old_log_file = rpa_mod.ACTION_LOG_FILE
    old_cache = list(rpa_mod._RECENT_LOGS)
    try:
        with tempfile.TemporaryDirectory() as tmpd:
            rpa_mod.ACTION_LOG_FILE = os.path.join(tmpd, "rpa_actions.jsonl")
            rpa_mod._RECENT_LOGS.clear()
            at_res = rpa_mod.skill_auto_turn(tp_ready, dry_run=True)
            opt_titles = {a["title"] for a in tp_ready["actions"] if a["action_tier"] == "optional"}
            assert at_res["ok"] is True and at_res["data"]["optional_count"] == len(opt_titles)
            assert not (set(at_res["data"]["auto_cards"]) & opt_titles)
            rpa_mod._record_action_log("skill_test", {"k": 1}, dry_run=True, result={"ok": True, "message": "temp"})
            assert len(rpa_mod.get_recent_action_logs(5)) == 1
    finally:
        rpa_mod.ACTION_LOG_FILE = old_log_file
        rpa_mod._RECENT_LOGS[:] = old_cache

    # 9. Benchmark & raw snapshot normalization
    bm = run_benchmark_suite()
    assert bm["horizon_12"]["recommended_strategy_id"] and bm["horizon_24"]["recommended_strategy_id"]
    norm = normalize_raw_snapshot({
        "company": {"id": 1, "name": "demo", "period": 2, "lv": 1, "rMoney": 400000, "employeemaxnum": 8, "empList": [], "warehouseList": [{"maxnum": 6000}]},
        "workshops": [{"workshopId": 1, "state": 0, "equipmentId": 0}],
        "markets": [{"marketId": 20001, "marketName": "小额外壳市场", "marketState": 3, "devTime": 1}],
        "goods": [],
        "orders": [],
        "tenders": [],
        "develop_list": [],
        "loans": [],
    })
    assert norm["financial_summary"]["cash"] == 400000.0

    # 10. Cash-waterfall budget discipline, demand-driven procurement, austerity cost control & LLM overspend guardrail
    s_tight = copy.deepcopy(s2)
    s_tight["company"]["cash"] = 120000.0
    s_tight["loans"]["remaining_quota"] = 300000.0
    s_tight["staff"]["by_role"]["3"]["idle"] = 1
    s_tight["staff"]["by_role"]["1"]["idle"] = 1
    tp_tight = build_turn_plan(s_tight, strategy_id="hub_leverage", total_rounds=12)
    bg_t = tp_tight["budget_guardrail"]
    assert bg_t["austerity_mode"] is True
    assert bg_t["planned_must_spend"] <= bg_t["disposable_cash"] + 1e-6, bg_t
    assert not any(a["category"] in ("company_expand", "build_equipment") and a["action_tier"] != "optional" for a in tp_tight["actions"])
    assert any(a["category"] == "cost_control" for a in tp_tight["actions"]), tp_tight["actions"]

    # Demand-driven procurement skips full-capacity hoarding when line already running & zero active orders
    s_hoard = copy.deepcopy(s2)
    s_hoard["company"]["cash"] = 200000.0
    s_hoard["workshops"][0].update({"state": 3, "equipment_id": "101", "equipment_name": "大型外壳加工线"})
    s_hoard["inventory"]["202"]["in_product"] = 1200
    s_hoard["orders"] = []
    proc_hoard = plan_procurement(s_hoard, strategy_id="shell_steady", total_rounds=12, austerity_mode=True)
    assert proc_hoard["total_cost"] == 0.0 and proc_hoard["orders"] == [], proc_hoard

    # LLM cumulative overspend guardrail must block actions exceeding disposable_cash
    overspend_llm = {
        "headline": "测试超预算拦截",
        "actions": [
            {"priority": 1, "action_tier": "must", "category": "procurement", "title": "合理采购", "est_cost": 30000, "rpa_skill": "skill_purchase_materials"},
            {"priority": 2, "action_tier": "must", "category": "staffing", "title": "超预算招人", "est_cost": 80000, "rpa_skill": "skill_hire_staff"},
            {"priority": 2, "action_tier": "must", "category": "company_expand", "title": "超预算升级", "est_cost": 150000, "rpa_skill": "skill_company_expand"},
        ],
    }
    merged_ov = adv._validate_and_merge_llm_plan(overspend_llm, tp_tight)
    blocked_hire = next(a for a in merged_ov["actions"] if a["title"] == "超预算招人")
    blocked_exp = next(a for a in merged_ov["actions"] if a["title"] == "超预算升级")
    assert blocked_hire["prereq_ok"] is False and "预算" in blocked_hire["missing"][0]
    assert blocked_exp["prereq_ok"] is False and blocked_exp["action_tier"] == "optional"

    # 11. Strategic AI options, blueprints & 12-month >=500k profit check
    from core.strategic_planner import build_strategic_blueprint, get_strategic_options
    opts = get_strategic_options()
    assert len(opts["product_types"]) == 4 and len(opts["products"]) == 8 and len(opts["markets"]) == 8
    sp_auto = build_strategic_blueprint(s1, "auto", "auto", "auto", total_rounds=12)
    assert sp_auto["simulation"]["expected_net_profit_12m"] >= 500000 and sp_auto["simulation"]["bankrupt"] is False
    assert len(sp_auto["round_roadmap"]) == 12
    assert cmp12["strategies"][0]["net_profit_12m"] >= 500000 and cmp12["strategies"][0]["bankrupt_rate"] == 0.0
    print("CORE ARCHITECTURE TESTS PASSED!")


def test_web_endpoints():
    os.environ["DEPLOY_MODE"] = "cloud"
    import app as web_app

    has_env_key = bool(
        os.environ.get("LLM_API_KEY")
        or os.environ.get("OPENAI_API_KEY")
        or os.path.exists(os.path.join(ROOT, "llm_config.local.json"))
    )
    assert web_app.DEPLOY_MODE == "cloud"
    assert web_app.advisor.status()["enabled"] is has_env_key

    # Call endpoint handlers directly (zero external HTTP dependency required)
    idx_resp = web_app.index()
    assert os.path.isfile(idx_resp.path)

    health = web_app.health_check()
    assert health["ok"] is True and health["deploy_mode"] == "cloud" and health["llm_configured"] is has_env_key

    info = web_app.system_info()
    assert info["capabilities"]["rpa_available"] is False and len(info["scenarios"]) == 2

    scenarios = web_app.v3_demo_scenarios()
    assert scenarios["ok"] is True and len(scenarios["scenarios"]) == 2

    rules = web_app.v3_rules_summary()
    assert rules["ok"] is True and rules["goods_count"] >= 10

    ov = web_app.v3_overview()
    assert ov["ok"] is True and ov["deploy_mode"] == "cloud" and len(ov["turn_plan"]["actions"]) >= 2
    assert all("task_domain" in a for a in ov["turn_plan"]["actions"])

    sp_opts = web_app.v3_strategic_options()
    assert sp_opts["ok"] is True and len(sp_opts["products"]) == 8
    sp_res = web_app.v3_strategic_plan(web_app.StrategicPlanReq(product_type="hub", product_id="203", market_id="20002", total_rounds=12))
    assert sp_res["ok"] is True and len(sp_res["strategic_plan"]["round_roadmap"]) == 12

    synced = web_app.v3_sync_and_plan(web_app.SyncV3Req(source="demo_r2", total_rounds=12, risk_style="balanced", use_llm=False))
    assert synced["source"] == "demo_r2" and synced["global_state"]["company"]["period"] == 2

    imp_state = make_preset_state("demo_r2")
    imp_state["company"]["name"] = "Web展示导入企业"
    imp_state["company"]["cash"] = 620000.0
    imported = web_app.v3_demo_import_state(web_app.ImportStateReq(state=imp_state, label="Web导入演示", total_rounds=12))
    assert imported["source"] == "imported_json" and imported["global_state"]["company"]["cash"] == 620000.0

    chat_ans = web_app.v3_chat(web_app.ChatV3Req(question="本月我先干什么？"))
    assert chat_ans["ok"] is True and len(chat_ans["reply"]) > 30

    edge_blocked = web_app.v3_launch_edge()
    assert edge_blocked["ok"] is False and edge_blocked["deploy_mode"] == "cloud"

    print("WEB DISPLAY & API ENDPOINTS TESTS PASSED!")


if __name__ == "__main__":
    test_core_architecture()
    test_web_endpoints()
    print("ALL CLEAN WORKSPACE TESTS PASSED!")
