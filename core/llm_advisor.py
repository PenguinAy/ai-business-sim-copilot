# -*- coding: utf-8 -*-
"""Optional OpenAI-compatible LLM collaborative advisor with full-workflow offline intelligence."""
import json
import os
import re
import time
from typing import Any, Dict, List, Optional, Tuple

from .global_reader import load_rules_db

CONFIG_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "llm_config.local.json")
ALLOWED_RPA_SKILLS = {
    "skill_apply_loan",
    "skill_company_expand",
    "skill_build_equipment",
    "skill_hire_staff",
    "skill_dev_and_market",
    "skill_purchase_materials",
    "skill_production_plan",
    "skill_warehouse_auto",
    "skill_scan_market",
    "skill_take_order",
    "skill_deliver_order",
}


class LLMAdvisor:
    def __init__(self):
        self.api_key: str = os.environ.get("LLM_API_KEY") or os.environ.get("OPENAI_API_KEY") or ""
        self.base_url: str = os.environ.get("LLM_BASE_URL") or os.environ.get("OPENAI_BASE_URL") or "https://api.deepseek.com"
        self.model: str = os.environ.get("LLM_MODEL") or "deepseek-flash"
        self.provider: str = os.environ.get("LLM_PROVIDER") or "deepseek"
        env_plan = (os.environ.get("LLM_PLAN_ENABLED") or "true").strip().lower()
        self.llm_plan_enabled: bool = env_plan not in ("0", "false", "no", "off")
        self._load_persisted_config()

    def _load_persisted_config(self) -> None:
        if not os.path.isfile(CONFIG_FILE):
            return
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                cfg = json.load(f)
            if isinstance(cfg, dict):
                if cfg.get("api_key") is not None:
                    self.api_key = str(cfg.get("api_key") or "").strip()
                if cfg.get("base_url"):
                    self.base_url = str(cfg["base_url"]).strip()
                if cfg.get("model"):
                    self.model = str(cfg["model"]).strip()
                if cfg.get("provider"):
                    self.provider = str(cfg["provider"]).strip()
                if "llm_plan_enabled" in cfg:
                    self.llm_plan_enabled = bool(cfg["llm_plan_enabled"])
        except Exception:
            pass

    def _save_persisted_config(self) -> None:
        try:
            with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "provider": self.provider,
                        "api_key": self.api_key,
                        "base_url": self.base_url,
                        "model": self.model,
                        "llm_plan_enabled": self.llm_plan_enabled,
                    },
                    f,
                    ensure_ascii=False,
                    indent=2,
                )
        except Exception:
            pass

    def configure(
        self,
        api_key: Optional[str] = "",
        base_url: str = "",
        model: str = "",
        provider: Optional[str] = None,
        llm_plan_enabled: Optional[bool] = None,
        persist: bool = False,
    ):
        if api_key is not None and api_key != "__KEEP__":
            self.api_key = api_key.strip()
        if base_url:
            self.base_url = base_url.strip()
        if model:
            self.model = model.strip()
        if provider:
            self.provider = provider.strip()
        if llm_plan_enabled is not None:
            self.llm_plan_enabled = bool(llm_plan_enabled)
        if persist:
            self._save_persisted_config()

    def _masked_key(self) -> str:
        k = self.api_key or ""
        if len(k) <= 8:
            return "*" * len(k) if k else ""
        return f"{k[:4]}****{k[-4:]}"

    def status(self) -> Dict[str, Any]:
        return {
            "enabled": bool(self.api_key),
            "provider": self.provider,
            "base_url": self.base_url,
            "model": self.model,
            "llm_plan_enabled": self.llm_plan_enabled,
            "key_masked": self._masked_key(),
            "mode": f"大模型联合规划与对话（{self.model}）" if self.api_key else "本地引擎模式（未接外部大模型）",
        }

    def test_connection(
        self,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
    ) -> Dict[str, Any]:
        k = self.api_key if (api_key is None or api_key in ("", "__KEEP__")) else api_key.strip()
        u = (base_url or self.base_url).strip()
        m = (model or self.model).strip()
        if not k:
            return {"ok": False, "latency_ms": 0, "model": m, "message": "请先填写 API Key 再测试连通性"}
        t0 = time.time()
        try:
            from openai import OpenAI
            client = OpenAI(api_key=k, base_url=u)
            resp = client.chat.completions.create(
                model=m,
                messages=[{"role": "user", "content": "只回复OK"}],
                max_tokens=256,
                timeout=20,
            )
            ms = int((time.time() - t0) * 1000)
            msg = resp.choices[0].message
            txt = (msg.content or "").strip() or str(getattr(msg, "reasoning_content", "") or "").strip()
            if not txt:
                return {"ok": False, "latency_ms": ms, "model": m, "message": f"接口虽通但返回空内容（{ms}ms）。请核对模型名称（如 DeepSeek 建议用 deepseek-flash / deepseek-v4-pro，智谱请配智谱地址 + glm-4-flash）。"}
            return {"ok": True, "latency_ms": ms, "model": m, "message": f"连通成功！耗时 {ms}ms，返回：{txt[:30]}"}
        except Exception as e:
            ms = int((time.time() - t0) * 1000)
            return {"ok": False, "latency_ms": ms, "model": m, "message": f"连通失败：{str(e)[:180]}"}

    # ---------- v3 Strategic Officer Methods ----------

    @staticmethod
    def _compact_v3_context(
        global_state: Dict[str, Any],
        sim_comparison: Dict[str, Any],
        turn_plan: Dict[str, Any],
    ) -> Dict[str, Any]:
        comp = global_state.get("company", {})
        strats = []
        for s in sim_comparison.get("strategies", []):
            strats.append({
                "id": s["strategy_id"],
                "name": s["name"],
                "expected_net_assets": s["expected_net_assets"],
                "worst_net_assets": s["worst_net_assets"],
                "worst_min_cash": s["worst_min_cash"],
                "bankrupt_rate": s["bankrupt_rate"],
                "vs_baseline_gain": s.get("vs_baseline_gain"),
                "milestones": s.get("milestones", [])[:6],
            })
        return {
            "company": {
                "period": comp.get("period"),
                "month": comp.get("month_of_year"),
                "level": comp.get("level"),
                "cash": comp.get("cash"),
                "glory": comp.get("glory"),
                "wh_free": comp.get("warehouse_free"),
            },
            "horizon": sim_comparison.get("total_rounds"),
            "risk_style": sim_comparison.get("risk_style"),
            "recommended_strategy": sim_comparison.get("recommended_name"),
            "strategic_goal": turn_plan.get("strategic_goal"),
            "strategies_summary": strats,
            "turn_actions": turn_plan.get("actions", []),
            "next_round_burn": turn_plan.get("next_round_burn"),
            "cash_safe_for_next_round": turn_plan.get("cash_safe_for_next_round"),
            "budget_guardrail": turn_plan.get("budget_guardrail"),
            "status_monitor": turn_plan.get("status_monitor"),
            "coordination": turn_plan.get("coordination"),
            "procurement_summary": {
                "budget_safe": (turn_plan.get("procurement") or {}).get("budget_safe"),
                "total_cost": (turn_plan.get("procurement") or {}).get("total_cost"),
                "orders": ((turn_plan.get("procurement") or {}).get("orders") or [])[:3],
            },
            "top_orders": turn_plan.get("live_orders", [])[:5],
        }

    def _offline_v3_review(
        self,
        global_state: Dict[str, Any],
        sim_comparison: Dict[str, Any],
        turn_plan: Dict[str, Any],
        total_rounds: int,
        risk_style: str,
    ) -> str:
        comp = global_state.get("company", {})
        period = int(comp.get("period", 1) or 1)
        cash = float(comp.get("cash", 0) or 0)
        lv = int(comp.get("level", 1) or 1)
        strategies = sim_comparison.get("strategies", [])
        non_base = [s for s in strategies if s["strategy_id"] != "baseline_builtin_ai"]
        baseline = next((s for s in strategies if s["strategy_id"] == "baseline_builtin_ai"), None)
        top1 = non_base[0] if non_base else None
        top2 = non_base[1] if len(non_base) > 1 else None

        risk_cn = {"conservative": "保守稳健", "balanced": "均衡推荐", "aggressive": "激进冲榜"}.get(risk_style, risk_style)
        lines = [
            f"【AI 助手总结 · 第 {period} 个月（共 {total_rounds} 个月）· {risk_cn}】",
            f"• 当前家底：公司 Lv.{lv}，现金 ¥{int(cash):,}，声誉 {int(comp.get('glory', 0) or 0)}，可用库容 {int(comp.get('warehouse_free', 0) or 0)}。",
        ]
        if top1:
            base_cmp = (
                f"；比系统自带 AI 多赚 +¥{int(top1.get('vs_baseline_gain', 0)):,}"
                if baseline else ""
            )
            lines.append(
                f"• 推荐方案：「{top1['name']}」预计期末净资产 ¥{int(top1['expected_net_assets']):,}，"
                f"最低现金 ¥{int(top1['worst_min_cash']):,}，破产风险 {top1['bankrupt_rate']*100:.1f}%{base_cmp}。"
            )
        if top2:
            lines.append(
                f"• 备选方案：「{top2['name']}」预计期末净资产 ¥{int(top2['expected_net_assets']):,}（最低现金 ¥{int(top2['worst_min_cash']):,}），可直接点左侧卡片切换。"
            )
        burn = turn_plan.get("next_round_burn", {})
        sm = turn_plan.get("status_monitor", {})
        alerts = sm.get("alerts") or []
        if alerts:
            top_a = alerts[0]
            lines.append(f"• 状态预警【{top_a['title']}】：{top_a['detail']}")
        safe_txt = "安全充足" if turn_plan.get("cash_safe_for_next_round") else "偏紧，需压缩非必要采购"
        lines.append(
            f"• 本月提醒：下个月刚性开支约 ¥{int(burn.get('total_next_burn', 0)):,}（可撑 {burn.get('runway_months', '-')} 个月，评估：{safe_txt}）。{turn_plan.get('monthly_tip', '')}"
        )
        acts = turn_plan.get("actions", [])
        if acts:
            lines.append("• 本月建议顺序：" + " -> ".join([a["title"] for a in acts[:3]]))
        coord = turn_plan.get("coordination") or {}
        if coord.get("executive_summary"):
            nw = coord.get("net_worth_snapshot") or {}
            lines.append(
                f"• 全局统筹（健康分 {coord.get('overall_health_score', '-')}/100 | 估算净资产 ¥{int(nw.get('est_net_assets', 0)):,}）：{coord['executive_summary']}"
            )
        return "\n".join(lines)

    def review_v3_plan(
        self,
        global_state: Dict[str, Any],
        sim_comparison: Dict[str, Any],
        turn_plan: Dict[str, Any],
        total_rounds: int = 12,
        risk_style: str = "balanced",
    ) -> Dict[str, Any]:
        """Produce a grounded executive review comparing multi-round simulations and current turn actions."""
        offline_text = self._offline_v3_review(global_state, sim_comparison, turn_plan, total_rounds, risk_style)
        if not self.api_key:
            return {"ok": True, "mode": "offline", "review": offline_text}

        try:
            from openai import OpenAI
            client = OpenAI(api_key=self.api_key, base_url=self.base_url)
            ctx = self._compact_v3_context(global_state, sim_comparison, turn_plan)
            review_msgs = [
                {
                    "role": "system",
                    "content": (
                        "你是《企业经营模拟》v3混合智能体的AI战略参谋。请严格根据下面给出的蒙特卡洛前瞻仿真数据与本回合前置条件计算结果，"
                        "用简洁中文分4点点评：（1）为何推荐该战略路线及与内置AI/备选路线的量化差距；（2）资金链与破产风险检查；"
                        "（3）前3条当期执行顺序与避坑提示；（4）什么时候应切换路线或止损。禁止编造任何数据。\n"
                        f"仿真与战术JSON：\n{json.dumps(ctx, ensure_ascii=False)}"
                    ),
                },
                {"role": "user", "content": f"请对第{ctx['company']['period']}期（共{total_rounds}期，{risk_style}风格）给出决策复核。"},
            ]
            resp = client.chat.completions.create(
                model=self.model,
                messages=review_msgs,
                temperature=0.25,
                max_tokens=6144,
                timeout=45,
            )
            rev_txt = (resp.choices[0].message.content or "").strip()
            if not rev_txt:
                try:
                    resp2 = client.chat.completions.create(
                        model=self.model,
                        messages=review_msgs,
                        temperature=0.25,
                        max_tokens=2048,
                        timeout=30,
                        extra_body={"thinking": {"type": "disabled"}},
                    )
                except Exception:
                    resp2 = client.chat.completions.create(
                        model=self.model,
                        messages=review_msgs,
                        temperature=0.25,
                        max_tokens=4096,
                        timeout=30,
                    )
                rev_txt = (resp2.choices[0].message.content or "").strip()
            return {
                "ok": True,
                "mode": "llm",
                "model": self.model,
                "review": rev_txt or offline_text,
            }
        except Exception as e:
            return {
                "ok": True,
                "mode": "offline_fallback",
                "error": str(e)[:160],
                "review": f"（外部 LLM 暂不可用：{str(e)[:80]}，已切换本地战略推演复核）\n\n{offline_text}",
            }

    @staticmethod
    def _cn_to_int(token: str) -> Optional[float]:
        s = (token or "").strip()
        if not s:
            return None
        try:
            return float(s)
        except ValueError:
            pass
        cn_digits = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
        if s == "十":
            return 10.0
        if "十" in s:
            parts = s.split("十", 1)
            tens = cn_digits.get(parts[0], 1 if not parts[0] else 0)
            ones = cn_digits.get(parts[1], 0)
            return float(tens * 10 + ones)
        if len(s) == 1 and s in cn_digits:
            return float(cn_digits[s])
        return None

    def parse_user_command(self, question: str, global_state: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
        """Parse plain-Chinese user chat instructions into structured RPA skill calls."""
        q = (question or "").strip()
        if not q:
            return None
        if q.startswith("【引用") or any(w in q for w in ("不行", "做不了", "无法", "改一下", "调整本月", "修正方案", "重新规划", "跳过", "先不", "不需要")):
            return None
        gs = global_state or {}
        comp = gs.get("company", {})
        period = int(comp.get("period", 1) or 1)
        moy = int(comp.get("month_of_year", period % 12 or 12) or 1)
        cur_lv = int(comp.get("level", 1) or 1)
        is_question = any(w in q for w in ("吗", "呢", "么", "？", "?", "多少", "怎么", "要不要", "划算", "建议", "能不能", "可以吗", "是否", "为什么", "为啥", "可行"))

        # 1. Advance round (always requires explicit confirmation!)
        if any(k in q for k in ("进入下个月", "进入下一期", "切换回合", "推进下个月", "推进回合", "到下个月")):
            return {
                "skill": "skill_advance_round",
                "params": {},
                "summary": "进入下个月并结算本回合",
                "is_question": is_question,
                "require_confirm": True,
            }

        # 2. Loan command (must specify amount + loan intent; prefer amounts with 万/w/元/块 or not followed by 月/期)
        q_no_term = re.sub(r"(\d+|[一二两三四五六七八九十]+)\s*(?:个?月|期)", " ", q)
        loan_m = re.search(
            r"(?:创业|商业|临时|救助)?(?:贷款|借贷|借款|借入|借|申请.*?贷|贷)\s*(?:个|一下|一笔)?\s*([\d\.]+|[一二两三四五六七八九十]+)\s*(万|w|W|元|块)?",
            q_no_term,
        ) or re.search(
            r"([\d\.]+|[一二两三四五六七八九十]+)\s*(万|w|W)\s*(?:创业|商业|临时|救助)?(?:贷款|借贷|贷)",
            q_no_term,
        )
        if loan_m:
            num = self._cn_to_int(loan_m.group(1))
            unit = loan_m.group(2) or ""
            if num and num > 0:
                if unit in ("万", "w", "W") or num < 1000:
                    amt_yuan = int(round(num * 10000))
                else:
                    amt_yuan = int(round(num))
                if "创业" in q:
                    ltype = "创业"
                elif "商业" in q:
                    ltype = "商业"
                elif "临时" in q:
                    ltype = "临时"
                elif "救助" in q:
                    ltype = "救助"
                else:
                    ltype = "创业" if period <= 2 else ("商业" if moy in (3, 9) else "临时")
                default_terms = {"创业": 15, "商业": 8, "临时": 4, "救助": 6}
                m_term = re.search(r"(\d+|[一二两三四五六七八九十]+)\s*(?:个?月|期)", q)
                months = int(self._cn_to_int(m_term.group(1)) or default_terms[ltype]) if m_term else default_terms[ltype]
                months = max(1, min(months, default_terms[ltype]))
                return {
                    "skill": "skill_apply_loan",
                    "params": {"loan_type": ltype, "amount": amt_yuan, "months": months},
                    "summary": f"申请{ltype}贷款 {max(1, round(amt_yuan / 10000))} 万元（{months}个月）",
                    "is_question": is_question,
                    "require_confirm": False,
                }

        # 3. Company expand
        if any(k in q for k in ("升级公司", "公司升级", "扩容公司", "公司扩容", "扩建公司", "公司扩建")):
            nxt = min(5, cur_lv + 1)
            return {
                "skill": "skill_company_expand",
                "params": {"target_level": nxt},
                "summary": f"公司升级至 Lv.{nxt}",
                "is_question": is_question,
                "require_confirm": False,
            }

        # 4. Hire staff
        if any(k in q for k in ("招", "聘", "雇", "招人", "招聘")):
            roles: Dict[str, int] = {}
            for dept in ("研发", "销售", "生产", "电商"):
                if dept not in q:
                    continue
                m_pre = re.search(rf"(\d+|[一二两三四五六七八九十]+)\s*(?:个|名|位)?\s*{dept}", q)
                m_post = re.search(rf"{dept}(?:部|人员|员工)?\s*[×\*x]?\s*(\d+|[一二两三四五六七八九十]+)\s*(?:个|名|位|人)?", q)
                val = None
                if m_pre:
                    val = self._cn_to_int(m_pre.group(1))
                elif m_post:
                    val = self._cn_to_int(m_post.group(1))
                roles[dept] = max(1, int(val or 1))
            if roles:
                return {
                    "skill": "skill_hire_staff",
                    "params": {"roles": roles},
                    "summary": "招聘 " + "、".join(f"{k} {v} 人" for k, v in roles.items()),
                    "is_question": is_question,
                    "require_confirm": False,
                }

        db = load_rules_db()

        # 5. Build equipment
        if any(k in q for k in ("搭", "建", "开建", "买", "购买", "上")) and any(k in q for k in ("线", "设备", "外壳", "中枢", "组装")):
            eq_aliases = {
                "大外壳": "大型外壳加工线",
                "小外壳": "小型外壳加工线",
                "大中枢": "大型中枢生产线",
                "小中枢": "小型中枢生产线",
                "大组装": "大型成品组装线",
                "小组装": "小型成品组装线",
                "外壳线": "大型外壳加工线",
                "中枢线": "大型中枢生产线",
                "组装线": "大型成品组装线",
            }
            eq_name = None
            for eq in db.get("equipment", {}).values():
                if eq["name"] in q:
                    eq_name = eq["name"]
                    break
            if not eq_name:
                for alias, full_name in eq_aliases.items():
                    if alias in q:
                        eq_name = full_name
                        break
            if eq_name:
                m_ws = re.search(r"(?:车间|产线|生产线)\s*([1-5])", q)
                if m_ws:
                    ws_id = int(m_ws.group(1))
                else:
                    empty_ws = next((int(w["workshop_id"]) for w in gs.get("workshops", []) if int(w.get("state", -1)) == 0), 1)
                    ws_id = empty_ws
                return {
                    "skill": "skill_build_equipment",
                    "params": {"equipment_name": eq_name, "workshop_id": ws_id},
                    "summary": f"在车间{ws_id}开建「{eq_name}」",
                    "is_question": is_question,
                    "require_confirm": False,
                }

        # 6. Market development
        if any(k in q for k in ("开发", "拓展", "开通", "解锁")) and ("市场" in q or "本地" in q):
            mkt_aliases = {
                "本地市场": "小额外壳市场",
                "本地": "小额外壳市场",
                "小额外壳": "小额外壳市场",
                "外壳市场": "小额外壳市场",
                "中枢市场": "中枢代工市场",
                "机器人市场": "机器人代销市场",
                "大型外壳": "大型外壳加工市场",
                "高端中枢": "高端中枢代工市场",
                "高端机器人": "高端机器人销售市场",
            }
            m_name = None
            for mk in db.get("markets", []):
                if mk["name"] in q:
                    m_name = mk["name"]
                    break
            if not m_name:
                for alias, full_m in mkt_aliases.items():
                    if alias in q:
                        m_name = full_m
                        break
            if m_name:
                return {
                    "skill": "skill_dev_and_market",
                    "params": {"markets": [m_name]},
                    "summary": f"开发市场「{m_name}」",
                    "is_question": is_question,
                    "require_confirm": False,
                }

        # 7. R&D / Certificate
        if any(k in q for k in ("研发", "立项", "考证", "认证", "研究")):
            sk_name = None
            for sk in db.get("development_tree", {}).values():
                if sk["name"] in q:
                    sk_name = sk["name"]
                    break
            if not sk_name:
                for k, v in (
                    ("9001", "质量管理体系构建"),
                    ("14001", "环境管理体系构建"),
                    ("环保", "环境管理体系构建"),
                    ("清扫中枢", "清扫中枢研发"),
                    ("娱乐中枢", "娱乐中枢研发"),
                    ("服务中枢", "服务中枢研发"),
                    ("清扫机器人", "清扫机器人研发"),
                    ("娱乐机器人", "娱乐机器人研发"),
                    ("服务机器人", "服务机器人研发"),
                ):
                    if k in q:
                        sk_name = v
                        break
            if sk_name:
                return {
                    "skill": "skill_dev_and_market",
                    "params": {"skills": [sk_name]},
                    "summary": f"研发立项「{sk_name}」",
                    "is_question": is_question,
                    "require_confirm": False,
                }

        # 8. Warehouse inbound/outbound
        if any(k in q for k in ("一键入库", "一键出库", "仓库入库", "仓库出库", "仓库交货", "去交货", "领料", "领用物料", "处理仓库", "入库交货")):
            return {
                "skill": "skill_warehouse_auto",
                "params": {},
                "summary": "处理仓库一键入库与出库（领料/交货）",
                "is_question": is_question,
                "require_confirm": False,
            }

        # 9. Scan market orders
        if any(k in q for k in ("扫订单", "扫描市场", "扫描订单", "扫一遍市场订单", "抓取订单")):
            return {
                "skill": "skill_scan_market",
                "params": {},
                "summary": "打开订单页扫描可接市场订单",
                "is_question": is_question,
                "require_confirm": False,
            }

        # 10. Purchase materials
        if any(k in q for k in ("买", "采购", "购买", "进货")):
            item_aliases = {"塑胶": "塑胶材料", "塑料": "塑胶材料", "合金": "合金框架"}
            items: Dict[str, int] = {}
            candidates = [(g["name"], g["name"]) for g in db.get("goods", {}).values() if g.get("type_code") in (1, 2)]
            candidates.extend(item_aliases.items())
            for token, canon in candidates:
                if token not in q:
                    continue
                m1 = re.search(rf"(\d+)\s*(?:个|件|套)?\s*{re.escape(token)}", q)
                m2 = re.search(rf"{re.escape(token)}\s*[×\*x]?\s*(\d+)", q)
                qty_v = int(m1.group(1)) if m1 else (int(m2.group(1)) if m2 else 0)
                if qty_v > 0:
                    items[canon] = max(items.get(canon, 0), qty_v)
            if items:
                sup = "隆鑫"
                for sname in ("隆鑫", "环太", "红星", "神州", "AF", "af", "南洋"):
                    if sname in q:
                        sup = "AF" if sname.lower() == "af" else sname
                        break
                else:
                    if not any(k in items for k in ("塑胶材料", "合金框架")):
                        sup = "环太"
                tr = "铁路"
                for tr_k in ("空运", "公路", "铁路"):
                    if tr_k in q:
                        tr = tr_k
                        break
                return {
                    "skill": "skill_purchase_materials",
                    "params": {
                        "supplier": sup,
                        "plastic_qty": items.get("塑胶材料", 0),
                        "alloy_qty": items.get("合金框架", 0),
                        "items": items,
                        "transport": tr,
                    },
                    "summary": f"从{sup}采购 " + "、".join(f"{k}×{v}" for k, v in items.items()) + f"（{tr}）",
                    "is_question": is_question,
                    "require_confirm": False,
                }

        # 11. Production schedule
        if any(k in q for k in ("排产", "安排生产", "计划生产", "生产")):
            for g in db.get("goods", {}).values():
                if g.get("type_code") in (2, 3) and g["name"] in q:
                    m_q = re.search(rf"(?:{re.escape(g['name'])}\s*[×\*x]?\s*(\d+)|(\d+)\s*(?:个|件|台)?\s*{re.escape(g['name'])})", q)
                    qty_p = int((m_q.group(1) or m_q.group(2)) if m_q else 1000)
                    m_ln = re.search(r"(?:产线|生产线|车间)\s*([1-5])", q)
                    ln = f"生产线{m_ln.group(1)}" if m_ln else "生产线1"
                    return {
                        "skill": "skill_production_plan",
                        "params": {"product": g["name"], "qty": qty_p, "line_name": ln},
                        "summary": f"排产 {g['name']} × {qty_p}（{ln}）",
                        "is_question": is_question,
                        "require_confirm": False,
                    }
        return None

    @staticmethod
    def _build_v3_choices(
        question: str,
        sim_comparison: Dict[str, Any],
        turn_plan: Dict[str, Any],
        parsed_cmd: Optional[Dict[str, Any]] = None,
    ) -> List[Dict[str, Any]]:
        """Generate 2-4 context-aware clickable action/strategy/follow-up choices for chat UI."""
        q = (question or "").strip()
        strats = [s for s in sim_comparison.get("strategies", []) if s["strategy_id"] != "baseline_builtin_ai"]
        choices: List[Dict[str, Any]] = []

        if parsed_cmd:
            choices.append({
                "label": f"立即执行：{parsed_cmd['summary']}",
                "action_type": "run_action",
                "payload": {"rpa_skill": parsed_cmd["skill"], "rpa_params": parsed_cmd["params"], "dry_run": False},
            })
            if not parsed_cmd.get("require_confirm"):
                choices.append({
                    "label": "先打开界面预填确认",
                    "action_type": "run_action",
                    "payload": {"rpa_skill": parsed_cmd["skill"], "rpa_params": parsed_cmd["params"], "dry_run": True},
                })

        if any(k in q for k in ("选择", "方案", "路线", "对比", "怎么选", "推荐", "长期", "短期", "12", "24", "最优")):
            for s in strats[:3]:
                choices.append({
                    "label": f"选「{s['name']}」(净资产¥{int(s['expected_net_assets']/10000)}万)",
                    "action_type": "select_strategy",
                    "payload": {"strategy_id": s["strategy_id"]},
                })
            choices.append({"label": "一键预览本月可托管操作", "action_type": "run_auto_turn", "payload": {"dry_run": True}})
            return choices[:4]

        if any(k in q for k in ("订单", "招标", "接单", "交货", "物流", "运费")):
            choices.append({"label": "帮我一键入库/交货", "action_type": "run_action", "payload": {"rpa_skill": "skill_warehouse_auto", "dry_run": False}})
            choices.append({"label": "去扫一遍市场订单", "action_type": "run_action", "payload": {"rpa_skill": "skill_scan_market", "dry_run": False}})
            choices.append({"label": "展开订单利润打分表", "action_type": "open_detail", "payload": {"tab": "orders"}})
            return choices[:4]

        # Default workflow/troubleshoot choices
        choices.append({"label": "一键预览本月可做步骤", "action_type": "run_auto_turn", "payload": {"dry_run": True}})
        if strats:
            top1 = strats[0]
            choices.append({
                "label": f"采用推荐「{top1['name']}」",
                "action_type": "select_strategy",
                "payload": {"strategy_id": top1["strategy_id"]},
            })
        choices.append({"label": "还有哪些方案可选？", "action_type": "ask", "payload": {"question": "给我对比几个经营方案怎么选？"}})
        choices.append({"label": "产线红灯怎么解决？", "action_type": "ask", "payload": {"question": "产线红灯不生产或电商库存为0怎么解决？"}})
        return choices[:4]

    def ask_v3(
        self,
        question: str,
        global_state: Dict[str, Any],
        sim_comparison: Dict[str, Any],
        turn_plan: Dict[str, Any],
        history: Optional[List[Dict[str, str]]] = None,
    ) -> Dict[str, Any]:
        """Answer v3 strategic & tactical questions in plain Chinese with actionable choices."""
        q = (question or "").strip()
        parsed_cmd = self.parse_user_command(q, global_state)
        choices = self._build_v3_choices(q, sim_comparison, turn_plan, parsed_cmd=parsed_cmd)

        if not self.api_key:
            comp = global_state.get("company", {})
            period = int(comp.get("period", 1) or 1)
            moy = int(comp.get("month_of_year", period) or period)
            total_r = int(sim_comparison.get("total_rounds", 12) or 12)
            strats = sim_comparison.get("strategies", [])
            non_base = [s for s in strats if s["strategy_id"] != "baseline_builtin_ai"]
            baseline = next((s for s in strats if s["strategy_id"] == "baseline_builtin_ai"), None)
            top1 = non_base[0] if non_base else None
            acts = turn_plan.get("actions", [])
            orders = turn_plan.get("live_orders", [])
            burn = turn_plan.get("next_round_burn", {})
            diag = turn_plan.get("diagnosis", {})
            sm = turn_plan.get("status_monitor", {})
            sm_alerts = sm.get("alerts") or []
            parts = [f"【第 {period} 个月（{moy}月）/ 共 {total_r} 个月 · AI 全自动参谋】"]
            crit_warn = [a for a in sm_alerts if a.get("level") in ("critical", "warn")]
            if crit_warn and any(k in q for k in ("钱", "现金", "破产", "红灯", "监控", "状况", "状态", "下一步", "干什么", "卡", "不产")):
                parts.append("⚠️ 当前监控检出异常风险：")
                for a in crit_warn[:3]:
                    parts.append(f"  - 【{a['title']}】{a['detail']}")

            if any(k in q for k in ("红灯", "卡", "不产", "领料", "电商", "库存为0", "坑")):
                parts.append("产线不动或库存为 0 的 4 个常见卡点（逐项排查立刻恢复）：")
                parts.append("1. 排产选错产线：在「调整生产任务」中必须把默认的「自定义生产线」改成「生产线1/2」，否则侧边三颗灯永远是红的。")
                parts.append("2. 忘了发领料+仓库点「领用」：排产保存后要勾选任务点「发送物料申请」，然后去「仓库管理员 → 前往出库 → 点「领用」」，少了这一步产线不会转（注意：生产按月结算，成品下月初入库后再交货）。")
                parts.append("3. 电商库存为 0：在电商仓库点「调入」只是生成出库单，同样要去「仓库管理员 → 前往出库 → 确认出库/上架」才会进电子库。")
                parts.append("4. 招人/在建产线未就位：当月招的人和开建的产线都要到下个月初才到岗完工。")
            elif any(k in q for k in ("选择", "方案", "路线", "对比", "怎么选", "推荐", "长期", "短期", "12", "24", "最优")):
                if top1:
                    diff_txt = (
                        f"，比系统自带 AI（¥{int(baseline['expected_net_assets']):,}）多赚 +¥{int(top1.get('vs_baseline_gain', 0)):,}"
                        if baseline else ""
                    )
                    parts.append(f"按 {total_r} 个月总周期算，最推荐「{top1['name']}」（预计净资产 ¥{int(top1['expected_net_assets']):,}{diff_txt}）。")
                parts.append("给你 3 个清晰选择（可直接点下面按钮切换）：")
                for idx_s, s in enumerate(non_base[:3], 1):
                    risk_note = "极稳无破产风险" if s["bankrupt_rate"] == 0 else f"注意波动破产率 {s['bankrupt_rate']*100:.0f}%"
                    parts.append(f"{idx_s}. {s['name']}：预计净资产 ¥{int(s['expected_net_assets']):,} | 最低现金 ¥{int(s['worst_min_cash']):,} | {risk_note}（{s['summary']}）")
            elif any(k in q for k in ("订单", "招标", "接单", "交货", "物流", "运费")):
                if orders:
                    parts.append("• 当前在手/待接订单利润排名：")
                    for o in orders[:3]:
                        parts.append(
                            f"  - {o['client_name']}({o['items_summary']}): {o['recommendation']} | 预估净利 ¥{int(o['est_net_profit']):,} | 备货 {o['stock_cover_pct']}%"
                        )
                else:
                    parts.append("• 当前暂无可接 B2B 订单记录；请先开发对应市场，打开「市场经理 → 商业贸易」后再点右下角「去扫一遍市场订单」。")
                parts.append("• 接单与物流铁律：接单量别超过产线月产能×剩余月份×0.8；平时交货选铁路（1%运费）或公路（3%），只有最后一个月才考虑空运（10%）。")
            elif any(k in q for k in ("统筹", "全局", "未来", "现金流", "净资产", "资产", "窗口", "瓶颈")):
                coord = turn_plan.get("coordination") or {}
                nw = coord.get("net_worth_snapshot") or {}
                parts.append(
                    f"• 全局资产估值（健康分 {coord.get('overall_health_score', '-')}/100）："
                    f"估算净资产 ¥{int(nw.get('est_net_assets', 0)):,}（现金 ¥{int(nw.get('cash', comp.get('cash', 0))):,} + 库存 ¥{int(nw.get('inventory_value', 0)):,} + 设备 ¥{int(nw.get('equipment_value', 0)):,} + 待收尾款 ¥{int(nw.get('receivables_est', 0)):,} - 贷款负债 ¥{int(nw.get('total_debt', 0)):,}）。"
                )
                cf3 = coord.get("cashflow_3m") or []
                if cf3:
                    parts.append("• 未来 3 期滚动现金流推演（含刚性烧钱、已知回款与到期还贷）：")
                    for cf in cf3:
                        r_tag = "⚠️负现金危" if cf["risk"] == "critical" else ("偏紧" if cf["risk"] == "warn" else "安全")
                        parts.append(
                            f"  - 第 {cf['period_num']} 期({cf['month_of_year']}月)：刚性支出 ¥{int(cf['fixed_and_ops']):,} + 还贷 ¥{int(cf['loan_repay']):,} - 回款 ¥{int(cf['expected_inflow']):,} → 结余 ¥{int(cf['est_ending_cash']):,}（{r_tag}）"
                        )
                wins = coord.get("upcoming_windows") or []
                if wins:
                    parts.append("• 战略与还款窗口日历：" + "；".join(w["title"] for w in wins[:3]))
                gaps = coord.get("cross_dept_gaps") or []
                if gaps:
                    parts.append("• 跨部门协同缺口：" + "；".join(g["title"] for g in gaps[:3]))
            elif any(k in q for k in ("钱", "现金", "贷款", "借", "破产", "采购", "材料", "仓库", "季节", "AF", "南洋")):
                parts.append(
                    f"• 资金安全线：现在手头现金 ¥{int(comp.get('cash', 0)):,}，下个月固定刚性开支 ¥{int(burn.get('total_next_burn', 0)):,}（可支撑 {burn.get('runway_months', '-')} 个月）。"
                    f"按当前方案做完预计还剩 ¥{int(turn_plan.get('projected_cash_after_plan', 0)):,}。"
                )
                proc = turn_plan.get("procurement", {})
                parts.append(
                    f"• 采购建议：安全采购上限 ¥{int(proc.get('budget_safe', 0)):,}，本轮建议买 ¥{int(proc.get('total_cost', 0)):,}（严格按配方成套买）。"
                )
                parts.append("• 季节与贷款窗口：每年 3 月和 9 月既有 AF 协会低价材料，也开放 2% 商业贷；创业低息贷（1%）限前两期申办。")
            elif any(k in q for k in ("前置", "升级", "研发", "市场", "开局", "流程", "玩法", "干什么", "下一步", "怎么", "监控", "状况", "状态")):
                parts.append("• 标准每月 6 步玩法主线：")
                parts.append("  ① 仓库一键入库 + 现货成品交货 / 领料单点「领用」 → ② 看钱决定升级/建产线/招人/贷款 → ③ 挑高利润订单 → ④ 按配方成套买料 → ⑤ 排产绑定生产线1 + 发物料申请 + 仓库点「领用」亮绿灯（下月初完工入库再交货） → ⑥ 确认安全垫进下个月。")
                if acts:
                    parts.append(f"• 第 {period} 个月你现在马上要做的动作：")
                    for i, a in enumerate(acts[:5], 1):
                        miss = f" [缺前置: {','.join(a['missing'])}]" if not a["prereq_ok"] else ""
                        parts.append(f"  {i}. {a['title']}{miss} —— {a['reason']}")
                mkts_ready = [m["name"] for m in diag.get("markets", []) if m.get("allowed")]
                if mkts_ready:
                    parts.append(f"• 当前可新开发的市场：{', '.join(mkts_ready)}")
            else:
                parts.append(self._offline_v3_review(global_state, sim_comparison, turn_plan, total_r, sim_comparison.get("risk_style", "balanced")))

            return {"ok": True, "mode": "offline", "reply": "\n".join(parts), "choices": choices}

        try:
            from openai import OpenAI
            client = OpenAI(api_key=self.api_key, base_url=self.base_url)
            ctx = self._compact_v3_context(global_state, sim_comparison, turn_plan)
            messages = [
                {
                    "role": "system",
                    "content": (
                        "你是《企业经营模拟》的全能 AI 经营助手。请用自然通俗的大白话中文与玩家对话，"
                        "避免使用 R1/CDP/蒙特卡洛等技术黑话（改说“第1个月/连接游戏/多轮模拟测算”）。"
                        "你完全掌握游戏流程：仓库入库与现货交货->资金/升级/建线/招人->筛选正毛利订单->按配方成套采购（平时铁路1%，首月或急单公路3%，仅末月考虑空运10%）->排产绑定生产线1+发物料申请+仓库点「领用」亮绿灯（生产按月结算，本批成品下月初完工入库再对客户交货）。"
                        "重要硬规则：排产当月绝对不能对客户交货！只有当订单现货库存已备齐(ready_to_deliver=true)或仓库已有交货单(pending_delivery_out非空)时才列 deliver_orders；若只是原料到货入库或生产领料(pending_material_out)，请使用 warehouse_ops 并注明点「领用」。\n"
                        "动作分级要求：紧急止血标 action_tier='urgent'(P0)，核心必做标 'must'(P1/P2)，非紧急贷款、公司升级、增建第2条产线、提前囤料、加接新单等标 'optional'(P3) 并填写具体 risk_warning。\n"
                        "硬约束 3（开源节流与真实现金纪律）：必须以 budget_guardrail.disposable_cash 为整月花钱上限（已扣留 2 个月刚性烧钱底线），严禁把未实际借入的贷款提前算作可支配预算！先开源（现货交货、接高首付正毛利单、电商清库存）与节流（现金紧时建议辞退闲置高薪、冻结升级建线与无单满产囤料，category 可用 revenue_push/cost_control），再花钱。\n"
                        "严格依据下方实时 JSON 数据回答，直接给清晰可选项与可执行参数，不编造任何数字。\n"
                        "如果用户询问复杂操作安排（如帮我安排闲置人员/怎么贷款买料最划算等），可在回答末尾附带一个可选的 ```actions_json 代码块：\n"
                        '```actions_json\n[{"label":"动作按钮短标题","rpa_skill":"skill_name","rpa_params":{}}]\n```\n'
                        "当用户指出某个步骤执行不了、提出新的限制条件、或引用当前方案要求调整本月安排时，请务必在中文回复的最末尾附带一个 ```plan_update_json 代码块用于直接同步更新左侧「本月操作清单」，格式为：\n"
                        '```plan_update_json\n{"headline":"调整后一句话主线","monthly_tip":"简明提醒","reasoning":["调整理由"],"actions":[{"priority":0,"action_tier":"urgent|must|optional","priority_label":"P0 紧急止血|P1 核心必做|P2 推荐推进|选做 · 需评估风险","risk_warning":"选做项必填风险提示，必做项可留空","category":"loan|deliver_orders|warehouse_ops|revenue_push|cost_control|company_expand|build_equipment|staffing|dev_and_market|procurement|production|take_order","title":"动作标题","reason":"调整原因与依据","est_cost":0,"prereq_ok":true,"missing":[],"rpa_skill":"ALLOWED_SKILLS之一或null","rpa_params":{},"guide_path":"游戏内点击路径","details":[]}]}\n```\n'
                        f"可用 skill：{sorted(ALLOWED_RPA_SKILLS)}。\n"
                        "正文保持精炼清晰、重点突出。\n"
                        f"实时数据：\n{json.dumps(ctx, ensure_ascii=False)}"
                    ),
                }
            ]
            for h in (history or [])[-6:]:
                if h.get("role") in ("user", "assistant") and h.get("content"):
                    messages.append({"role": h["role"], "content": h["content"]})
            messages.append({"role": "user", "content": q})
            resp = client.chat.completions.create(
                model=self.model,
                messages=messages,
                temperature=0.3,
                max_tokens=8192,
                timeout=60,
            )
            choice0 = resp.choices[0]
            raw_reply = (choice0.message.content or "").strip()
            finish_reason = getattr(choice0, "finish_reason", None)
            if not raw_reply:
                try:
                    resp_retry = client.chat.completions.create(
                        model=self.model,
                        messages=messages,
                        temperature=0.3,
                        max_tokens=4096,
                        timeout=35,
                        extra_body={"thinking": {"type": "disabled"}},
                    )
                except Exception:
                    resp_retry = client.chat.completions.create(
                        model=self.model,
                        messages=messages,
                        temperature=0.3,
                        max_tokens=4096,
                        timeout=35,
                    )
                c_retry = resp_retry.choices[0]
                raw_reply = (c_retry.message.content or "").strip()
                finish_reason = getattr(c_retry, "finish_reason", None)
            if finish_reason == "length" and raw_reply:
                cont_msgs = list(messages) + [
                    {"role": "assistant", "content": raw_reply},
                    {"role": "user", "content": "请紧接刚才中断的位置直接续写完剩余内容，不要重复前文。"},
                ]
                try:
                    try:
                        resp_cont = client.chat.completions.create(
                            model=self.model,
                            messages=cont_msgs,
                            temperature=0.25,
                            max_tokens=3072,
                            timeout=35,
                            extra_body={"thinking": {"type": "disabled"}},
                        )
                    except Exception:
                        resp_cont = client.chat.completions.create(
                            model=self.model,
                            messages=cont_msgs,
                            temperature=0.25,
                            max_tokens=3072,
                            timeout=35,
                        )
                    cont_txt = (resp_cont.choices[0].message.content or "").strip()
                    if cont_txt:
                        raw_reply = f"{raw_reply}\n{cont_txt}"
                except Exception:
                    pass
            clean_reply, plan_update = self._extract_plan_update_from_reply(raw_reply)
            clean_reply, extra_choices = self._extract_actions_from_reply(clean_reply)
            if extra_choices:
                choices = (extra_choices + choices)[:4]
            if plan_update is None and (len(clean_reply) > 120 or any(k in q for k in ("调整", "修改", "不行", "做不了", "跳过", "引用", "重排", "方案"))):
                replan_btn = {
                    "label": "✨ 按此建议更新左侧清单",
                    "action_type": "replan_with_feedback",
                    "payload": {"feedback": f"用户要求：{q}\nAI建议要点：{clean_reply[:400]}"},
                }
                choices = ([replan_btn] + choices)[:4]
            return {
                "ok": True,
                "mode": "llm",
                "model": self.model,
                "reply": clean_reply or "",
                "choices": choices,
                "plan_update": plan_update,
            }
        except Exception as e:
            saved_key = self.api_key
            self.api_key = ""
            try:
                offline = self.ask_v3(question, global_state, sim_comparison, turn_plan)
            finally:
                self.api_key = saved_key
            return {
                "ok": True,
                "mode": "offline_fallback",
                "error": str(e)[:160],
                "reply": f"（外部大模型暂不可用：{str(e)[:80]}，已用本地 AI 助手为你解答）\n\n{offline['reply']}",
                "choices": offline.get("choices", choices),
            }

    @staticmethod
    def _strip_json_fences(raw: str) -> str:
        s = (raw or "").strip()
        m = re.search(r"```(?:json)?\s*([\s\S]*?)```", s, re.IGNORECASE)
        if m:
            s = m.group(1).strip()
        i = s.find("{")
        j = s.rfind("}")
        if i != -1 and j > i:
            return s[i : j + 1]
        return s

    @classmethod
    def _extract_plan_update_from_reply(cls, raw_text: str) -> Tuple[str, Optional[Dict[str, Any]]]:
        """Extract and strip optional ```plan_update_json``` block from LLM chat reply."""
        text = raw_text or ""
        pattern = re.compile(r"```plan_update_json\s*([\s\S]*?)```", re.IGNORECASE)
        plan_obj: Optional[Dict[str, Any]] = None
        for m in pattern.finditer(text):
            try:
                cand = json.loads(cls._strip_json_fences(m.group(1)))
                if isinstance(cand, dict) and isinstance(cand.get("actions"), list):
                    plan_obj = cand
            except Exception:
                pass
        cleaned = pattern.sub("", text).strip()
        return cleaned, plan_obj

    @staticmethod
    def _extract_actions_from_reply(reply: str) -> Tuple[str, List[Dict[str, Any]]]:
        text = reply or ""
        extra: List[Dict[str, Any]] = []
        pattern = re.compile(r"```actions_json\s*([\s\S]*?)```", re.IGNORECASE)
        for m in pattern.finditer(text):
            try:
                arr = json.loads(m.group(1).strip())
                if isinstance(arr, list):
                    for item in arr[:2]:
                        if not isinstance(item, dict):
                            continue
                        sk = str(item.get("rpa_skill") or "").strip()
                        lbl = str(item.get("label") or "").strip()
                        params = item.get("rpa_params") if isinstance(item.get("rpa_params"), dict) else {}
                        if sk in ALLOWED_RPA_SKILLS and lbl:
                            extra.append({
                                "label": lbl if lbl.startswith("立即") else f"立即执行：{lbl}",
                                "action_type": "run_action",
                                "payload": {"rpa_skill": sk, "rpa_params": params, "dry_run": False},
                            })
            except Exception:
                pass
        cleaned = pattern.sub("", text).strip()
        return cleaned, extra

    def _validate_and_merge_llm_plan(
        self,
        llm_obj: Dict[str, Any],
        turn_plan: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Validate LLM-proposed tactical actions against local anti-bankruptcy guardrails."""
        import copy
        merged = copy.deepcopy(turn_plan)
        sm = merged.get("status_monitor", {})
        cash = float(merged.get("cash_now", 0.0) or 0.0)
        burn = float((merged.get("next_round_burn") or {}).get("total_next_burn", 0.0) or 0.0)
        is_crit = sm.get("overall_status") == "critical" and cash < burn
        crisis_freeze = cash < burn * 1.5

        wh_sm = sm.get("warehouse") or {}
        live_orders = merged.get("live_orders") or []
        can_deliver_now = bool(
            wh_sm.get("pending_delivery_out")
            or any(o.get("ready_to_deliver") for o in live_orders)
        )
        has_wh_inbound_or_mat = bool(wh_sm.get("pending_inbound") or wh_sm.get("pending_material_out"))

        default_risk_map = {
            "loan": "借款将产生利息与后续固定期还本压力，请结合现金流与借款窗口选择期限。",
            "company_expand": "升级公司会立即扣除资金并永久提高每月固定成本，现金偏紧时可延后。",
            "build_equipment": "增建新线投入较高且次月完工，后续固定增加运维费与配套人工开支。",
            "staffing": "新招人员下月初到岗并持续计提月薪，同部门每月限招 1 次，请避免闲置烧钱。",
            "dev_and_market": "研发或市场开拓需投入资金并占用人员 1~2 个月，期间无法兼顾其他任务。",
            "procurement": "提前备料虽可锁低价，但会占用流动资金与库容（末期 2 个月切勿过度囤料）。",
            "take_order": "加接新单请核对产线月产能与交期（生产按月结算），逾期将扣违约金与荣誉值。",
        }

        raw_actions = llm_obj.get("actions")
        validated: List[Dict[str, Any]] = []
        if isinstance(raw_actions, list) and raw_actions:
            for idx, a in enumerate(raw_actions[:8]):
                if not isinstance(a, dict):
                    continue
                cat = str(a.get("category") or "general")
                title_s = str(a.get("title") or f"大模型建议动作 #{idx+1}")
                reason_s = str(a.get("reason") or "")
                guide_s = str(a.get("guide_path") or "")
                sk = str(a.get("rpa_skill") or "").strip() or None
                if sk and sk not in ALLOWED_RPA_SKILLS:
                    sk = None

                # Guardrail against premature customer delivery during ongoing monthly production
                looks_like_delivery = (
                    cat == "deliver_orders"
                    or (sk == "skill_warehouse_auto" and ("交货" in title_s or "交付" in title_s) and "领用" not in title_s and "非客户交货" not in title_s)
                )
                if looks_like_delivery and not can_deliver_now:
                    if has_wh_inbound_or_mat:
                        cat = "warehouse_ops"
                        title_s = "仓库入库与生产领料（非客户交货）"
                        reason_s = "当前尚无现货备齐订单，仅处理原料入库或车间领料「领用」；生产按月结算，在产成品将于下月初完工入库后再交货。"
                        guide_s = "仓库管理员 → 前往入库(一键入库) → 前往出库(点击生产领料「领用」)"
                    else:
                        continue

                params = a.get("rpa_params") if isinstance(a.get("rpa_params"), dict) else {}
                prereq_ok = bool(a.get("prereq_ok", True))
                missing = [str(x) for x in (a.get("missing") or [])] if isinstance(a.get("missing"), list) else []
                if crisis_freeze and (cat in ("build_equipment", "company_expand") or sk in ("skill_build_equipment", "skill_company_expand")):
                    prereq_ok = False
                    missing = ["资金风控拦截：现金不足覆盖下月刚性支出"]
                raw_prio = a.get("priority")
                prio = int(raw_prio) if raw_prio is not None else (idx + 1)

                tier_raw = str(a.get("action_tier") or "").strip().lower()
                if tier_raw not in ("urgent", "must", "optional"):
                    if prio <= 0:
                        tier_raw = "urgent"
                    elif prio >= 3:
                        tier_raw = "optional"
                    else:
                        tier_raw = "must"

                p_label = str(a.get("priority_label") or "").strip()
                if not p_label:
                    if tier_raw == "urgent":
                        p_label = "P0 紧急止血"
                    elif tier_raw == "optional":
                        p_label = "选做 · 需评估风险"
                    elif prio <= 1:
                        p_label = "P1 核心必做"
                    else:
                        p_label = "P2 推荐推进"

                rw_txt = str(a.get("risk_warning") or "").strip()
                if tier_raw == "optional" and not rw_txt:
                    rw_txt = default_risk_map.get(cat, "该项为策略选做项，请结合现金流与交期评估风险后再执行。")

                from core.turn_planner import infer_task_domain
                dom_id, dom_label = infer_task_domain(cat)
                validated.append({
                    "id": f"llm_{idx+1}_{cat}",
                    "priority": prio,
                    "action_tier": tier_raw,
                    "priority_label": p_label,
                    "task_domain": str(a.get("task_domain") or dom_id),
                    "task_domain_label": str(a.get("task_domain_label") or dom_label),
                    "risk_warning": rw_txt,
                    "category": cat,
                    "title": title_s,
                    "reason": reason_s,
                    "est_cost": float(a.get("est_cost", 0) or 0),
                    "prereq_ok": prereq_ok,
                    "missing": missing,
                    "rpa_skill": sk,
                    "rpa_params": params,
                    "guide_path": guide_s,
                    "details": [str(x) for x in (a.get("details") or [])] if isinstance(a.get("details"), list) else [],
                    "source": "llm",
                })

        if not validated:
            validated = list(merged.get("actions", []))

        # Hard crisis guardrail: ensure Priority 0 emergency loan from local solver is never dropped in critical cash crunch
        if is_crit:
            has_loan = any(x.get("rpa_skill") == "skill_apply_loan" for x in validated)
            if not has_loan:
                solver_loan = next((x for x in merged.get("actions", []) if x.get("rpa_skill") == "skill_apply_loan"), None)
                if solver_loan:
                    validated.insert(0, {**solver_loan, "source": "guardrail"})

        bg = dict(merged.get("budget_guardrail") or {})
        safety_floor = float(bg.get("safety_floor") or max(burn * 2.0, 50000.0))
        disposable_cash = float(bg.get("disposable_cash") if bg.get("disposable_cash") is not None else max(0.0, cash - safety_floor))
        austerity_mode = bool(bg.get("austerity_mode", cash < safety_floor * 1.2))
        zero_rev_freeze = bool(bg.get("zero_revenue_freeze", False))

        tier_order = {"urgent": 0, "must": 1, "optional": 2}
        validated.sort(key=lambda x: (tier_order.get(x.get("action_tier", "must"), 1), int(x["priority"]) if x.get("priority") is not None else 9))

        # Cumulative cash-waterfall guardrail: NEVER pre-credit unborrowed loans; clamp overspend!
        budget_rem = disposable_cash
        for act in validated:
            c = float(act.get("est_cost", 0.0) or 0.0)
            if c <= 0:
                continue
            cat_a = act.get("category")
            sk_a = act.get("rpa_skill")
            is_expand = cat_a in ("build_equipment", "company_expand") or sk_a in ("skill_build_equipment", "skill_company_expand")
            if is_expand and (austerity_mode or zero_rev_freeze or c > budget_rem + 1e-6):
                act["action_tier"] = "optional"
                act["priority_label"] = "选做 · 需评估风险"
                act["prereq_ok"] = False
                act["missing"] = ["资金硬约束拦截：不预支未借贷款且须保留2个月安全底线，请先开源回款或节流"]
                if not act.get("risk_warning"):
                    act["risk_warning"] = "在当前现金流安全垫与订单收入未稳固前扩张极易触发资金链断裂。"
                continue
            if c > budget_rem + 1e-6:
                act["prereq_ok"] = False
                act["missing"] = [f"累计预算不足（本回合真实现金可支配余额仅剩 ¥{int(budget_rem):,}），请缩减规模或先回款"]
                if act.get("action_tier") == "must":
                    act["action_tier"] = "optional"
                    act["priority_label"] = "选做 · 需评估风险"
                    if not act.get("risk_warning"):
                        act["risk_warning"] = "超出本回合真实现金安全预算，执行将直接侵蚀2个月保命底线。"
                continue
            if act.get("prereq_ok", True) and act.get("action_tier") != "optional":
                budget_rem = max(0.0, budget_rem - c)

        validated.sort(key=lambda x: (tier_order.get(x.get("action_tier", "must"), 1), int(x["priority"]) if x.get("priority") is not None else 9))
        merged["actions"] = validated[:12]
        merged["task_domain_counts"] = {
            "all": len(merged["actions"]),
            "focus": sum(1 for a in merged["actions"] if a.get("action_tier") in ("urgent", "must") and int(a.get("priority", 2) or 2) <= 1),
            "production": sum(1 for a in merged["actions"] if a.get("task_domain") == "production"),
            "market": sum(1 for a in merged["actions"] if a.get("task_domain") == "market"),
            "finance_hr": sum(1 for a in merged["actions"] if a.get("task_domain") == "finance_hr"),
            "rd_infra": sum(1 for a in merged["actions"] if a.get("task_domain") == "rd_infra"),
            "optional": sum(1 for a in merged["actions"] if a.get("action_tier") == "optional"),
        }
        planned_must_spend = sum(
            max(0.0, float(a.get("est_cost", 0.0) or 0.0))
            for a in merged["actions"]
            if a.get("prereq_ok", True) and a.get("action_tier") != "optional"
        )
        cash_after = cash - planned_must_spend
        merged["projected_cash_after_plan"] = round(cash_after, 0)
        merged["cash_safe_for_next_round"] = cash_after >= safety_floor
        bg["planned_must_spend"] = round(planned_must_spend, 0)
        bg["cash_after_must"] = round(cash_after, 0)
        merged["budget_guardrail"] = bg
        merged["llm_enhanced"] = True
        merged["llm_plan_mode"] = "llm"
        merged["llm_model"] = self.model
        merged["llm_headline"] = str(llm_obj.get("headline") or "").strip()
        if isinstance(llm_obj.get("reasoning"), list):
            merged["llm_reasoning"] = [str(x) for x in llm_obj["reasoning"][:4]]
        llm_tip = str(llm_obj.get("monthly_tip") or "").strip()
        if llm_tip:
            if sm.get("overall_status") == "critical" and sm.get("alerts"):
                top_a = sm["alerts"][0]
                merged["monthly_tip"] = f"⚠️ {top_a['title']} | 大模型提示：{llm_tip}"
            else:
                merged["monthly_tip"] = llm_tip
        return merged

    def enhance_turn_plan(
        self,
        global_state: Dict[str, Any],
        sim_comparison: Dict[str, Any],
        turn_plan: Dict[str, Any],
        total_rounds: int = 12,
        risk_style: str = "balanced",
        user_feedback: str = "",
    ) -> Dict[str, Any]:
        """Let configured LLM reorder/rewrite tactical turn_plan actions, guarded by local hard constraints."""
        if not self.api_key or not self.llm_plan_enabled:
            return {**turn_plan, "llm_enhanced": False, "llm_plan_mode": "local"}
        try:
            from openai import OpenAI
            client = OpenAI(api_key=self.api_key, base_url=self.base_url)
            ctx = self._compact_v3_context(global_state, sim_comparison, turn_plan)
            ctx["diagnosis_summary"] = turn_plan.get("diagnosis_summary")
            sys_prompt = (
                "你是《企业经营模拟》的 LLM-Led 主规划参谋。请结合实时企业状态、6维监控预警与候选动作，"
                "输出当前回合最优的 3~8 条行动清单 JSON（允许重排顺序、优化参数或合并冗杂步骤，但必须遵守游戏硬约束）。\n"
                "严格输出纯 JSON 对象，不要包含额外解释，字段如下：\n"
                '{"headline":"一句话概括本月核心思路","monthly_tip":"通俗中文提醒","reasoning":["要点1","要点2"],'
                '"actions":[{"priority":0,"action_tier":"urgent|must|optional","priority_label":"P0 紧急止血|P1 核心必做|P2 推荐推进|选做 · 需评估风险","risk_warning":"选做项必填风险提示，必做项可留空",'
                '"category":"loan|deliver_orders|warehouse_ops|revenue_push|cost_control|company_expand|build_equipment|staffing|market_dev|rd_tech|dev_and_market|procurement|production|take_order",'
                '"title":"动作标题","reason":"原因与量化依据","est_cost":0,"prereq_ok":true,"missing":[],'
                '"rpa_skill":"必须是 ALLOWED_SKILLS 之一或 null","rpa_params":{},"guide_path":"游戏内点击路径","details":[]}]}\n'
                f"ALLOWED_SKILLS = {sorted(ALLOWED_RPA_SKILLS)}。\n"
                "硬约束 1（防提前交货）：生产按月推进，排产当月绝对不能对客户交货！仅当 top_orders 存在 ready_to_deliver=true 或 status_monitor.warehouse.pending_delivery_out 非空时才可列 deliver_orders；只有原料到货/生产领料时请列 warehouse_ops 并注明「领用/入库，非客户交货」。\n"
                "硬约束 2（优先级与选做风险分类）：紧急止血标 action_tier='urgent'(priority=0)，核心推进标 'must'(priority=1~2)，非紧急贷款、公司升级、增建新线、提前囤料、加接新单等标 'optional'(priority=3) 并填写具体 risk_warning。\n"
                "硬约束 3（开源节流与累计现金纪律）：整份清单所有花钱动作累计不得超过 budget_guardrail.disposable_cash（须保住 2 个月刚性烧钱底线），严禁预支未借贷款！先安排开源（revenue_push/交货/高首付接单）与节流（cost_control 辞退闲置高薪/冻结扩张与无单囤料）。\n"
                "防破产红线：现金低于下月刚性支出或开启 austerity_mode 时禁止建议扩建产线/升级公司，必须优先开源回款、节流止血或应急贷款。"
            )
            fb_block = (
                f"\n\n【用户最新约束与修改要求（最高优先级，除防破产硬风控外必须严格遵守）】：\n{user_feedback.strip()}"
                if (user_feedback or "").strip() else ""
            )
            msgs = [
                {"role": "system", "content": sys_prompt},
                {"role": "user", "content": f"第{ctx['company']['period']}期（共{total_rounds}期，风格={risk_style}）实时上下文：\n{json.dumps(ctx, ensure_ascii=False)}{fb_block}"},
            ]
            try:
                resp = client.chat.completions.create(
                    model=self.model,
                    messages=msgs,
                    temperature=0.2,
                    max_tokens=8192,
                    timeout=50,
                    response_format={"type": "json_object"},
                )
            except Exception as rf_exc:
                err_l = str(rf_exc).lower()
                if "response_format" in err_l or "400" in err_l or "unsupported" in err_l:
                    resp = client.chat.completions.create(
                        model=self.model,
                        messages=msgs,
                        temperature=0.2,
                        max_tokens=8192,
                        timeout=50,
                    )
                else:
                    raise
            msg = resp.choices[0].message
            raw_txt = (msg.content or "").strip()
            if not raw_txt:
                try:
                    resp2 = client.chat.completions.create(
                        model=self.model,
                        messages=msgs,
                        temperature=0.2,
                        max_tokens=2400,
                        timeout=25,
                        response_format={"type": "json_object"},
                        extra_body={"thinking": {"type": "disabled"}},
                    )
                except Exception:
                    resp2 = client.chat.completions.create(
                        model=self.model,
                        messages=msgs,
                        temperature=0.2,
                        max_tokens=4096,
                        timeout=25,
                    )
                raw_txt = (resp2.choices[0].message.content or "").strip()
            if not raw_txt:
                raise ValueError("模型未返回有效 JSON 内容（reasoning 耗尽或空响应）")
            llm_obj = json.loads(self._strip_json_fences(raw_txt))
            if not isinstance(llm_obj, dict):
                raise ValueError("LLM plan output is not a JSON object")
            return self._validate_and_merge_llm_plan(llm_obj, turn_plan)
        except Exception as e:
            return {**turn_plan, "llm_enhanced": False, "llm_plan_mode": "fallback", "llm_error": str(e)[:120]}
