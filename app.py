# -*- coding: utf-8 -*-
"""FastAPI backend for AI 经营全自动助手 (Dual-mode: Public Web Demo & Local Windows Live CDP)."""
import json
import os
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel

from core.global_reader import load_rules_db, normalize_raw_snapshot, read_live_global_state
from core.laya_driver import check_cdp_status
from core.llm_advisor import LLMAdvisor
from core.rpa_skills import (
    get_recent_action_logs,
    run_action_skill,
    skill_auto_turn,
    skill_get_screenshot,
    skill_r1_opening,
)
from core.simulator import (
    STRATEGY_CATALOG,
    compare_strategies,
    make_preset_state,
    run_benchmark_suite,
)
from core.strategic_planner import build_strategic_blueprint, get_strategic_options
from core.turn_planner import build_turn_plan

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
APP_VERSION = "3.7.0"
STARTED_AT = time.time()


def _detect_deploy_mode() -> str:
    raw = (os.environ.get("DEPLOY_MODE") or "auto").strip().lower()
    if raw in ("cloud", "local"):
        return raw
    cloud_markers = (
        "RENDER",
        "RAILWAY_ENVIRONMENT",
        "FLY_APP_NAME",
        "K_SERVICE",
        "DOCKER_CONTAINER",
        "VERCEL",
        "ZEABUR",
    )
    if os.name != "nt" or any(os.environ.get(k) for k in cloud_markers):
        return "cloud"
    return "local"


DEPLOY_MODE = _detect_deploy_mode()


def _capabilities() -> Dict[str, Any]:
    is_local = DEPLOY_MODE == "local"
    return {
        "deploy_mode": DEPLOY_MODE,
        "can_launch_edge": is_local and os.path.exists(os.path.join(BASE_DIR, "launch_edge.py")),
        "rpa_available": is_local,
        "supports_state_import": True,
        "supports_llm": True,
        "docs_url": "/docs",
        "health_url": "/health",
        "rules_url": "/api/v3/rules",
    }


def _safe_cdp_status() -> Dict[str, Any]:
    if DEPLOY_MODE == "cloud":
        return {
            "connected": False,
            "sim_found": False,
            "mode": "cloud",
            "message": "公网 Web 展示模式（受控浏览器实盘直连与 RPA 自动操作仅限本地 Windows 环境开启）",
        }
    return check_cdp_status()


app = FastAPI(
    title="AI 经营全自动助手 · Web API",
    description="企业经营虚拟仿真 Neuro-Symbolic 人机协同辅助系统：多回合蒙特卡洛推演、6维健康监控、跨部门全局统筹、LLM 联合规划与受控 RPA。",
    version=APP_VERSION,
)

allow_origins_raw = (os.environ.get("ALLOW_ORIGINS") or "*").strip()
allow_origins = ["*"] if allow_origins_raw == "*" else [x.strip() for x in allow_origins_raw.split(",") if x.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=allow_origins,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

advisor = LLMAdvisor()


class LLMConfigReq(BaseModel):
    api_key: str = ""
    base_url: str = "https://api.deepseek.com"
    model: str = "deepseek-flash"
    provider: Optional[str] = None
    llm_plan_enabled: Optional[bool] = True


class SyncV3Req(BaseModel):
    source: str = "auto"  # auto | live_cdp | r1_standard | demo_r2
    total_rounds: int = 12
    risk_style: str = "balanced"
    use_llm: bool = True


class SelectStrategyReq(BaseModel):
    strategy_id: str
    total_rounds: Optional[int] = None
    risk_style: Optional[str] = None


class ChatV3Req(BaseModel):
    question: str
    history: Optional[List[Dict[str, str]]] = None
    auto_execute: bool = True


class ReplanFeedbackReq(BaseModel):
    feedback: str


class R1OpenReq(BaseModel):
    strategy_id: str = "shell_steady"
    dry_run: bool = True


class AutoTurnReq(BaseModel):
    dry_run: bool = True


class RunActionReq(BaseModel):
    rpa_skill: str
    rpa_params: Optional[Dict[str, Any]] = None
    dry_run: bool = True


class ImportStateReq(BaseModel):
    state: Dict[str, Any]
    label: Optional[str] = None
    total_rounds: int = 12
    risk_style: str = "balanced"
    use_llm: bool = False


class StrategicPlanReq(BaseModel):
    product_type: str = "auto"
    product_id: str = "auto"
    market_id: str = "auto"
    total_rounds: Optional[int] = None
    risk_style: Optional[str] = None
    use_llm: bool = False


V3_STATE: Dict[str, Any] = {
    "source": "r1_standard",
    "source_label": "在线演示场景 · 第 1 个月标准开局",
    "total_rounds": 12,
    "risk_style": "balanced",
    "selected_strategy": "shell_steady",
    "strategic_goal": {"product_type": "auto", "product_id": "auto", "market_id": "auto"},
    "strategic_plan": None,
    "global_state": make_preset_state("r1_standard"),
    "sim_comparison": None,
    "turn_plan": None,
    "llm_review": None,
    "llm_fp": None,
    "benchmark_cache": None,
}


def _state_fingerprint(
    gs: Dict[str, Any],
    total_rounds: int,
    risk_style: str,
    strategy_id: str,
    strategic_goal: Optional[Dict[str, Any]] = None,
) -> str:
    comp = gs.get("company", {})
    mkts = gs.get("markets", {})
    st = gs.get("staff", {})
    payload = {
        "period": comp.get("period"),
        "cash": round(float(comp.get("cash", 0) or 0), 0),
        "level": comp.get("level"),
        "tr": total_rounds,
        "rs": risk_style,
        "sid": strategy_id,
        "sg": strategic_goal or {"product_type": "auto", "product_id": "auto", "market_id": "auto"},
        "ws": [(w.get("workshop_id"), w.get("state"), w.get("equipment_id")) for w in gs.get("workshops", [])],
        "mk": sorted((str(k), int(v.get("state", 0) or 0), int(v.get("dev_time", 0) or 0)) for k, v in mkts.items()),
        "od": [(o.get("order_no"), o.get("state")) for o in gs.get("orders", [])],
        "td": [(t.get("order_no"), t.get("state")) for t in gs.get("tenders", [])],
        "st": (st.get("total_active"), st.get("total_pending")),
        "ln": round(float((gs.get("loans") or {}).get("used_principal", 0) or 0), 0),
        "sk": sorted((str(k), int(v.get("lv", 0) or 0)) for k, v in (gs.get("skills") or {}).items()),
    }
    return json.dumps(payload, ensure_ascii=False, sort_keys=True)


def _recompute_v3(
    total_rounds: Optional[int] = None,
    risk_style: Optional[str] = None,
    strategy_id: Optional[str] = None,
    re_simulate: bool = True,
    use_llm: bool = True,
) -> Dict[str, Any]:
    if total_rounds is not None:
        V3_STATE["total_rounds"] = max(3, min(36, int(total_rounds)))
    if risk_style is not None and risk_style in ("conservative", "balanced", "aggressive"):
        V3_STATE["risk_style"] = risk_style

    tr = int(V3_STATE["total_rounds"])
    rs = str(V3_STATE["risk_style"])
    gs = V3_STATE["global_state"]

    if re_simulate or V3_STATE["sim_comparison"] is None:
        V3_STATE["sim_comparison"] = compare_strategies(gs, total_rounds=tr, risk_style=rs, mc_runs=8)

    sim_cmp = V3_STATE["sim_comparison"]
    if strategy_id is not None:
        V3_STATE["selected_strategy"] = strategy_id
    elif V3_STATE["selected_strategy"] not in {s["strategy_id"] for s in sim_cmp["strategies"] if s["strategy_id"] != "baseline_builtin_ai"}:
        V3_STATE["selected_strategy"] = sim_cmp["recommended_strategy_id"]
    elif not strategy_id and re_simulate:
        V3_STATE["selected_strategy"] = sim_cmp["recommended_strategy_id"]

    sg = V3_STATE.get("strategic_goal") or {"product_type": "auto", "product_id": "auto", "market_id": "auto"}
    sp = build_strategic_blueprint(
        gs,
        product_type=sg.get("product_type", "auto"),
        product_id=sg.get("product_id", "auto"),
        market_id=sg.get("market_id", "auto"),
        total_rounds=tr,
        risk_style=rs,
    )
    V3_STATE["strategic_plan"] = sp
    tp = build_turn_plan(gs, strategy_id=V3_STATE["selected_strategy"], total_rounds=tr, strategic_goal=sg)
    fp = _state_fingerprint(gs, tr, rs, V3_STATE["selected_strategy"], sg)
    prev_tp = V3_STATE.get("turn_plan")
    kept_llm = False
    if use_llm and advisor.api_key and advisor.llm_plan_enabled:
        tp = advisor.enhance_turn_plan(gs, sim_cmp, tp, total_rounds=tr, risk_style=rs)
        V3_STATE["llm_fp"] = fp if tp.get("llm_enhanced") else None
    elif (not use_llm) and prev_tp and prev_tp.get("llm_enhanced") and V3_STATE.get("llm_fp") == fp:
        for k in ("llm_enhanced", "llm_plan_mode", "llm_model", "llm_headline", "llm_reasoning", "actions", "monthly_tip"):
            if k in prev_tp:
                tp[k] = prev_tp[k]
        cash_now = float(tp.get("cash_now", 0.0) or 0.0)
        burn_total = float((tp.get("next_round_burn") or {}).get("total_next_burn", 0.0) or 0.0)
        cash_after = cash_now - sum(
            a.get("est_cost", 0.0) for a in tp.get("actions", [])
            if a.get("prereq_ok", True) and a.get("action_tier") != "optional"
        )
        tp["projected_cash_after_plan"] = round(cash_after, 0)
        tp["cash_safe_for_next_round"] = cash_after >= burn_total
        kept_llm = True
    else:
        tp.setdefault("llm_enhanced", False)
        tp.setdefault("llm_plan_mode", "local")
    V3_STATE["turn_plan"] = tp

    if use_llm and tp.get("llm_enhanced") and (tp.get("llm_headline") or tp.get("llm_reasoning")):
        rev_lines = [f"🧠 大模型主线判断（{tp.get('llm_model', '')}）：{tp.get('llm_headline', '')}"]
        for idx_r, r_item in enumerate(tp.get("llm_reasoning") or [], 1):
            rev_lines.append(f"{idx_r}. {r_item}")
        rev_lines.append("")
        rev_lines.append(advisor._offline_v3_review(gs, sim_cmp, tp, tr, rs))
        V3_STATE["llm_review"] = {"ok": True, "mode": "llm", "model": advisor.model, "review": "\n".join(rev_lines)}
    elif kept_llm and V3_STATE.get("llm_review"):
        pass
    elif use_llm and tp.get("llm_plan_mode") == "fallback":
        err_note = f"（外部大模型暂未就绪：{tp.get('llm_error', '超时或格式异常')}，已自动切换本地规划引擎）\n\n"
        V3_STATE["llm_review"] = {"ok": True, "mode": "offline_fallback", "review": err_note + advisor._offline_v3_review(gs, sim_cmp, tp, tr, rs)}
    elif use_llm:
        V3_STATE["llm_review"] = advisor.review_v3_plan(gs, sim_cmp, tp, total_rounds=tr, risk_style=rs)
    else:
        V3_STATE["llm_review"] = {"ok": True, "mode": "offline", "review": advisor._offline_v3_review(gs, sim_cmp, tp, tr, rs)}
    return _v3_payload()


def _v3_payload() -> Dict[str, Any]:
    return {
        "ok": True,
        "version": APP_VERSION,
        "deploy_mode": DEPLOY_MODE,
        "capabilities": _capabilities(),
        "source": V3_STATE["source"],
        "source_label": V3_STATE["source_label"],
        "total_rounds": V3_STATE["total_rounds"],
        "risk_style": V3_STATE["risk_style"],
        "selected_strategy": V3_STATE["selected_strategy"],
        "strategic_goal": V3_STATE.get("strategic_goal"),
        "strategic_plan": V3_STATE.get("strategic_plan"),
        "strategic_options": get_strategic_options(),
        "global_state": V3_STATE["global_state"],
        "sim_comparison": V3_STATE["sim_comparison"],
        "turn_plan": V3_STATE["turn_plan"],
        "llm_review": V3_STATE["llm_review"],
        "cdp": _safe_cdp_status(),
        "llm": advisor.status(),
    }


# ======================== Web Display & Health Endpoints ========================

@app.get("/")
def index():
    html_path = os.path.join(BASE_DIR, "web", "index.html")
    if not os.path.exists(html_path):
        raise HTTPException(status_code=404, detail="web/index.html not found")
    return FileResponse(html_path)


@app.get("/health")
@app.get("/api/health")
def health_check():
    cdp = _safe_cdp_status()
    llm = advisor.status()
    return {
        "ok": True,
        "status": "healthy",
        "version": APP_VERSION,
        "deploy_mode": DEPLOY_MODE,
        "llm_configured": bool(llm.get("enabled")),
        "cdp_connected": bool(cdp.get("connected") and cdp.get("sim_found")),
        "uptime_sec": round(time.time() - STARTED_AT, 1),
    }


@app.get("/api/info")
def system_info():
    return {
        "ok": True,
        "name": "AI 经营全自动助手",
        "version": APP_VERSION,
        "deploy_mode": DEPLOY_MODE,
        "capabilities": _capabilities(),
        "scenarios": [
            {"id": "r1_standard", "name": "第 1 个月标准开局", "description": "初始资金 ¥500,000、Lv.1、1 个空置车间，适合演示开局策略对比与建线选型"},
            {"id": "demo_r2", "name": "第 2 个月带订单实战", "description": "第 2 期含在岗员工与多笔待接 B2B 订单，适合演示利润核算、采买配比与交期评估"},
        ],
        "strategies": list(STRATEGY_CATALOG.values()),
        "llm": advisor.status(),
    }


@app.get("/api/v3/demo/scenarios")
def v3_demo_scenarios():
    items = []
    for sid, label, desc in (
        ("r1_standard", "第 1 个月标准开局", "零产线初始状态，演示 1%/2% 贷款与建线优先级"),
        ("demo_r2", "第 2 个月带订单实战", "含多笔 B2B 候选订单，演示净利核算与生产周期校验"),
    ):
        gs = make_preset_state(sid)
        comp = gs.get("company", {})
        items.append({
            "id": sid,
            "name": label,
            "description": desc,
            "period": comp.get("period"),
            "cash": comp.get("cash"),
            "level": comp.get("level"),
            "orders_count": len(gs.get("orders", [])) + len(gs.get("tenders", [])),
        })
    return {"ok": True, "deploy_mode": DEPLOY_MODE, "scenarios": items}


@app.post("/api/v3/demo/import_state")
def v3_demo_import_state(req: ImportStateReq):
    raw = req.state
    if not isinstance(raw, dict) or not raw:
        raise HTTPException(status_code=400, detail="请提供非空的 JSON 状态对象")
    try:
        db = load_rules_db()
        if "company" in raw and isinstance(raw.get("markets"), dict) and "loans" in raw:
            gs = raw
        else:
            gs = normalize_raw_snapshot(raw, db=db)
        comp = gs.get("company", {})
        if not comp:
            raise ValueError("缺少 company 企业基础字段")
        V3_STATE["global_state"] = gs
        V3_STATE["source"] = "imported_json"
        V3_STATE["source_label"] = req.label or f"导入快照 · 第 {comp.get('period', 1)} 个月 ({comp.get('name') or '演示企业'})"
        V3_STATE["llm_fp"] = None
        return _recompute_v3(
            total_rounds=req.total_rounds,
            risk_style=req.risk_style,
            re_simulate=True,
            use_llm=req.use_llm,
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"状态快照解析失败：{exc}")


@app.get("/api/v3/rules")
def v3_rules_summary():
    db = load_rules_db()
    return {
        "ok": True,
        "goods_count": len(db.get("goods", {})),
        "equipment_count": len(db.get("equipment", {})),
        "markets": db.get("markets", []),
        "company_expand": db.get("company_expand", []),
        "loans_and_finance": db.get("loans_and_finance", {}),
        "development_tree": db.get("development_tree", {}),
        "equipment": db.get("equipment", {}),
        "goods": db.get("goods", {}),
    }


# ======================== LLM Configuration Endpoints ========================

@app.post("/api/llm/config")
def llm_config(req: LLMConfigReq):
    allow_persist = (DEPLOY_MODE == "local") or (os.environ.get("ALLOW_DISK_LLM_CONFIG") == "1")
    advisor.configure(
        api_key=req.api_key,
        base_url=req.base_url,
        model=req.model,
        provider=req.provider,
        llm_plan_enabled=req.llm_plan_enabled,
        persist=allow_persist,
    )
    return {"ok": True, "persisted": allow_persist, "llm": advisor.status()}


@app.post("/api/llm/test")
def llm_test(req: LLMConfigReq):
    return advisor.test_connection(api_key=req.api_key, base_url=req.base_url, model=req.model)


# ======================== v3 Hybrid-Agent Core Endpoints ========================

@app.get("/api/cdp/status")
def cdp_status():
    return _safe_cdp_status()


@app.get("/api/rpa/screenshot")
def rpa_screenshot():
    if DEPLOY_MODE == "cloud":
        return {"ok": False, "screenshot_b64": "", "message": "公网展示模式不支持抓取本地浏览器截图"}
    try:
        return skill_get_screenshot()
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/v3/overview")
def v3_overview():
    if V3_STATE["sim_comparison"] is None or V3_STATE["turn_plan"] is None:
        return _recompute_v3(re_simulate=True, use_llm=False)
    return _v3_payload()


@app.post("/api/v3/sync_and_plan")
def v3_sync_and_plan(req: SyncV3Req):
    src = (req.source or "auto").strip()
    if src in ("r1_standard", "demo_r2"):
        V3_STATE["global_state"] = make_preset_state(src)
        V3_STATE["source"] = src
        V3_STATE["source_label"] = "在线演示场景 · 第 1 个月标准开局" if src == "r1_standard" else "在线演示场景 · 第 2 个月实战"
    elif src in ("auto", "live_cdp"):
        if DEPLOY_MODE == "cloud":
            if src == "live_cdp":
                raise HTTPException(status_code=400, detail="公网 Web 展示模式不直连本地浏览器，请选择在线演示场景或导入企业状态快照。")
            keep_src = V3_STATE["source"] if V3_STATE["source"] in ("r1_standard", "demo_r2") else "r1_standard"
            if V3_STATE["source"] != "imported_json":
                V3_STATE["global_state"] = make_preset_state(keep_src)
                V3_STATE["source"] = keep_src
                V3_STATE["source_label"] = "在线演示场景 · 第 1 个月标准开局" if keep_src == "r1_standard" else "在线演示场景 · 第 2 个月实战"
        else:
            try:
                V3_STATE["global_state"] = read_live_global_state()
                V3_STATE["source"] = "live_cdp"
                comp = V3_STATE["global_state"]["company"]
                V3_STATE["source_label"] = f"已连接实时游戏 · 第 {comp.get('period')} 个月 ({comp.get('name') or '当前企业'})"
            except Exception as exc:
                if src == "live_cdp":
                    raise HTTPException(status_code=400, detail=f"未检测到游戏浏览器窗口: {exc}")
                V3_STATE["global_state"] = make_preset_state("r1_standard")
                V3_STATE["source"] = "r1_standard"
                V3_STATE["source_label"] = "在线演示场景 · 第 1 个月（未连接本地游戏浏览器）"
    return _recompute_v3(total_rounds=req.total_rounds, risk_style=req.risk_style, re_simulate=True, use_llm=req.use_llm)


@app.get("/api/v3/strategic_options")
def v3_strategic_options():
    return {"ok": True, **get_strategic_options()}


@app.post("/api/v3/strategic_plan")
def v3_strategic_plan(req: StrategicPlanReq):
    V3_STATE["strategic_goal"] = {
        "product_type": (req.product_type or "auto").strip().lower(),
        "product_id": (req.product_id or "auto").strip(),
        "market_id": (req.market_id or "auto").strip(),
    }
    return _recompute_v3(
        total_rounds=req.total_rounds,
        risk_style=req.risk_style,
        re_simulate=(req.total_rounds is not None or req.risk_style is not None or V3_STATE["sim_comparison"] is None),
        use_llm=req.use_llm,
    )


@app.post("/api/v3/select_strategy")
def v3_select_strategy(req: SelectStrategyReq):
    horizon_changed = req.total_rounds is not None and int(req.total_rounds) != int(V3_STATE["total_rounds"])
    risk_changed = req.risk_style is not None and req.risk_style != V3_STATE["risk_style"]
    V3_STATE["strategic_goal"] = {"product_type": "auto", "product_id": "auto", "market_id": "auto"}
    return _recompute_v3(
        total_rounds=req.total_rounds,
        risk_style=req.risk_style,
        strategy_id=req.strategy_id,
        re_simulate=(horizon_changed or risk_changed or V3_STATE["sim_comparison"] is None),
    )


@app.post("/api/v3/chat")
def v3_chat(req: ChatV3Req):
    cdp_info = _safe_cdp_status()
    if DEPLOY_MODE == "local" and cdp_info.get("connected") and cdp_info.get("sim_found"):
        try:
            V3_STATE["global_state"] = read_live_global_state()
            V3_STATE["source"] = "live_cdp"
            comp = V3_STATE["global_state"]["company"]
            V3_STATE["source_label"] = f"已连接实时游戏 · 第 {comp.get('period')} 个月 ({comp.get('name') or '当前企业'})"
        except Exception:
            pass
    if V3_STATE["sim_comparison"] is None or V3_STATE["turn_plan"] is None:
        _recompute_v3(re_simulate=True)

    cmd = advisor.parse_user_command(req.question, V3_STATE["global_state"])
    if cmd and req.auto_execute and not cmd.get("is_question") and not cmd.get("require_confirm"):
        if DEPLOY_MODE == "cloud":
            return {
                "ok": True,
                "mode": "command_cloud_preview",
                "reply": (
                    f"已识别你的指令：「{cmd['summary']}」。\n"
                    "当前站点运行在「公网 Web 展示模式」，无法直接操控你电脑上的浏览器点击游戏。\n"
                    "你可以点击下方「预览托管计划」查看执行参数与游戏内点击路径；若需 AI 自动点击游戏画面，请在本地 Windows 下载运行本助手。"
                ),
                "choices": [
                    {"label": "预览本月托管计划", "action_type": "run_auto_turn", "payload": {"dry_run": True}},
                    {"label": "本月接下来先干什么？", "action_type": "ask", "payload": {"question": "本月我先干什么？具体流程是什么？"}},
                ],
            }
        if not (cdp_info.get("connected") and cdp_info.get("sim_found")):
            return {
                "ok": True,
                "mode": "command_need_cdp",
                "reply": (
                    f"已识别你的指令：「{cmd['summary']}」。\n"
                    "当前还没有连上受控 Edge 游戏窗口，点击下面按钮即可先启动游戏窗口，登录进主界面后再点重试！"
                ),
                "choices": [
                    {"label": "打开受控 Edge 游戏窗口", "action_type": "launch_edge", "payload": {}},
                    {"label": f"连上后重试：{cmd['summary']}", "action_type": "run_action", "payload": {"rpa_skill": cmd["skill"], "rpa_params": cmd["params"], "dry_run": False}},
                ],
            }

        exec_res = run_action_skill(cmd["skill"], cmd["params"], dry_run=False)
        try:
            V3_STATE["global_state"] = read_live_global_state()
            _recompute_v3(re_simulate=False)
        except Exception:
            pass

        step_lines = "\n".join(f"• {s}" for s in (exec_res.get("steps") or [])[:5])
        status_hdr = f"✅ 已自动完成：{cmd['summary']}" if exec_res.get("ok") else f"⚠️ 未能完成：{cmd['summary']}"
        reply = f"{status_hdr}\n{exec_res.get('message', '')}"
        if step_lines:
            reply += f"\n\n执行过程：\n{step_lines}"

        follow_choices: List[Dict[str, Any]] = []
        data = exec_res.get("data") or {}
        if not exec_res.get("ok") and cmd["skill"] == "skill_apply_loan" and int(data.get("max_loan_wan", 0) or 0) > 0:
            max_wan = int(data["max_loan_wan"])
            new_p = {**cmd["params"], "amount": max_wan * 10000}
            follow_choices.append({
                "label": f"改贷当前最高额度 {max_wan} 万元",
                "action_type": "run_action",
                "payload": {"rpa_skill": "skill_apply_loan", "rpa_params": new_p, "dry_run": False},
            })
        follow_choices.append({"label": "查看执行截图与日志", "action_type": "open_detail", "payload": {"tab": "rpa"}})
        follow_choices.append({"label": "本月接下来先干什么？", "action_type": "ask", "payload": {"question": "本月我先干什么？具体流程是什么？"}})
        return {
            "ok": True,
            "mode": "command_exec",
            "reply": reply,
            "choices": follow_choices[:4],
            "executed": exec_res,
            "updated_overview": _v3_payload(),
        }

    ans = advisor.ask_v3(
        req.question,
        V3_STATE["global_state"],
        V3_STATE["sim_comparison"],
        V3_STATE["turn_plan"],
        history=req.history,
    )
    plan_updated = False
    plan_update = ans.pop("plan_update", None)
    if plan_update and V3_STATE["turn_plan"]:
        merged = advisor._validate_and_merge_llm_plan(plan_update, V3_STATE["turn_plan"])
        V3_STATE["turn_plan"] = merged
        V3_STATE["llm_fp"] = _state_fingerprint(
            V3_STATE["global_state"],
            int(V3_STATE["total_rounds"]),
            str(V3_STATE["risk_style"]),
            str(V3_STATE["selected_strategy"]),
        )
        plan_updated = True
    elif (
        any(k in req.question for k in ("不行", "不能", "做不了", "无法", "改一下", "调整", "修正", "跳过", "去掉", "先不", "重新规划", "引用当前方案", "引用第"))
        and advisor.api_key
        and advisor.llm_plan_enabled
        and V3_STATE["turn_plan"]
    ):
        fb = f"用户约束：{req.question}\n刚才讨论结论：{str(ans.get('reply', ''))[:500]}"
        new_tp = advisor.enhance_turn_plan(
            V3_STATE["global_state"],
            V3_STATE["sim_comparison"],
            V3_STATE["turn_plan"],
            total_rounds=int(V3_STATE["total_rounds"]),
            risk_style=str(V3_STATE["risk_style"]),
            user_feedback=fb,
        )
        if new_tp.get("llm_enhanced"):
            V3_STATE["turn_plan"] = new_tp
            V3_STATE["llm_fp"] = _state_fingerprint(
                V3_STATE["global_state"],
                int(V3_STATE["total_rounds"]),
                str(V3_STATE["risk_style"]),
                str(V3_STATE["selected_strategy"]),
            )
            plan_updated = True

    if plan_updated:
        ans["plan_updated"] = True
        ans["updated_overview"] = _v3_payload()
        ans["reply"] = str(ans.get("reply") or "").rstrip() + "\n\n✅ 已自动按本次讨论同步更新左侧「本月操作清单」（已通过本地风控校验）。"
        ans["choices"] = [c for c in (ans.get("choices") or []) if c.get("action_type") != "replan_with_feedback"]
    return ans


@app.post("/api/v3/replan_with_feedback")
def v3_replan_with_feedback(req: ReplanFeedbackReq):
    cdp_info = _safe_cdp_status()
    if DEPLOY_MODE == "local" and cdp_info.get("connected") and cdp_info.get("sim_found"):
        try:
            V3_STATE["global_state"] = read_live_global_state()
            V3_STATE["source"] = "live_cdp"
            comp = V3_STATE["global_state"]["company"]
            V3_STATE["source_label"] = f"已连接实时游戏 · 第 {comp.get('period')} 个月 ({comp.get('name') or '当前企业'})"
        except Exception:
            pass
    if V3_STATE["sim_comparison"] is None:
        _recompute_v3(re_simulate=True, use_llm=False)

    tr = int(V3_STATE["total_rounds"])
    rs = str(V3_STATE["risk_style"])
    gs = V3_STATE["global_state"]
    sim_cmp = V3_STATE["sim_comparison"]
    base_tp = build_turn_plan(gs, strategy_id=V3_STATE["selected_strategy"], total_rounds=tr)
    if advisor.api_key and advisor.llm_plan_enabled:
        new_tp = advisor.enhance_turn_plan(
            gs, sim_cmp, base_tp, total_rounds=tr, risk_style=rs, user_feedback=req.feedback
        )
    else:
        new_tp = {**base_tp, "llm_enhanced": False, "llm_plan_mode": "local"}
    V3_STATE["turn_plan"] = new_tp
    if new_tp.get("llm_enhanced"):
        V3_STATE["llm_fp"] = _state_fingerprint(gs, tr, rs, V3_STATE["selected_strategy"])
        rev_lines = [f"🧠 大模型主线判断（{new_tp.get('llm_model', '')}）：{new_tp.get('llm_headline', '')}"]
        for idx_r, r_item in enumerate(new_tp.get("llm_reasoning") or [], 1):
            rev_lines.append(f"{idx_r}. {r_item}")
        V3_STATE["llm_review"] = {"ok": True, "mode": "llm", "model": advisor.model, "review": "\n".join(rev_lines)}
    else:
        V3_STATE["llm_fp"] = None
    return {
        "ok": True,
        "plan_updated": bool(new_tp.get("llm_enhanced")),
        "message": "已结合你的反馈重新生成左侧「本月操作清单」！" if new_tp.get("llm_enhanced") else "已刷新本地清单（请确认大模型配置与开关已启用）",
        "updated_overview": _v3_payload(),
    }


@app.get("/api/v3/benchmark")
def v3_benchmark():
    if V3_STATE["benchmark_cache"] is None:
        V3_STATE["benchmark_cache"] = run_benchmark_suite()
    return {"ok": True, "benchmark": V3_STATE["benchmark_cache"]}


@app.post("/api/v3/rpa/r1_opening")
def v3_rpa_r1_opening(req: R1OpenReq):
    if DEPLOY_MODE == "cloud" and not req.dry_run:
        return {
            "ok": False,
            "skill": "r1_opening",
            "live_connected": False,
            "steps": ["公网 Web 展示模式不支持实盘点击本地浏览器"],
            "data": {"dry_run": False, "deploy_mode": "cloud"},
            "screenshot_b64": "",
            "message": "公网展示模式不支持直接操作本地游戏画面，请使用 dry_run=True 预览清单或在本地 Windows 运行。",
        }
    try:
        return skill_r1_opening(strategy_id=req.strategy_id, dry_run=req.dry_run)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/v3/auto_turn")
def v3_auto_turn(req: AutoTurnReq):
    if V3_STATE["turn_plan"] is None:
        _recompute_v3(re_simulate=True, use_llm=False)
    if DEPLOY_MODE == "cloud" and not req.dry_run:
        res = skill_auto_turn(V3_STATE["turn_plan"], dry_run=True)
        res["message"] = "当前为公网展示模式，已切换为零点击托管预览（实盘自动操作需在本地 Windows 连接受控 Edge 使用）。"
        return res
    return skill_auto_turn(V3_STATE["turn_plan"], dry_run=req.dry_run)


@app.post("/api/v3/rpa/run_action")
def v3_rpa_run_action(req: RunActionReq):
    if DEPLOY_MODE == "cloud" and not req.dry_run:
        return {
            "ok": False,
            "skill": req.rpa_skill,
            "live_connected": False,
            "steps": [f"公网 Web 展示模式仅提供方案规划与参数预览（技能：{req.rpa_skill}）"],
            "data": {"dry_run": False, "deploy_mode": "cloud", "params": req.rpa_params or {}},
            "screenshot_b64": "",
            "message": "公网展示模式不支持操控访客本地浏览器，请在本地 Windows 环境下启动本系统并连接受控 Edge。",
        }
    return run_action_skill(req.rpa_skill, req.rpa_params, dry_run=req.dry_run)


@app.get("/api/v3/logs")
def v3_rpa_logs(limit: int = 30):
    return {"ok": True, "logs": get_recent_action_logs(limit=max(1, min(int(limit), 100)))}


@app.post("/api/v3/launch_edge")
def v3_launch_edge():
    if DEPLOY_MODE == "cloud":
        return {
            "ok": False,
            "deploy_mode": "cloud",
            "message": "当前站点运行在公网 Web 展示模式（云端服务器无权限弹出访客本地浏览器）；如需连接真实游戏界面自动点击，请在本地 Windows 电脑运行 `start_local.bat`。",
        }
    script_path = os.path.join(BASE_DIR, "launch_edge.py")
    if not os.path.exists(script_path):
        raise HTTPException(status_code=404, detail="launch_edge.py not found")
    cflags = 0
    if os.name == "nt":
        cflags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen([sys.executable, script_path], cwd=BASE_DIR, creationflags=cflags)
    return {
        "ok": True,
        "message": "已为你打开专用受控 Edge 窗口（9222调试口）。请在这个新窗口登录进游戏主界面，再点「同步游戏状态」！",
    }


if __name__ == "__main__":
    import uvicorn

    host = os.environ.get("HOST", "0.0.0.0")
    port = int(os.environ.get("PORT", "8765"))
    uvicorn.run(app, host=host, port=port)
