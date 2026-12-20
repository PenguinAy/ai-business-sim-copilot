# -*- coding: utf-8 -*-
"""6 Turn-based RPA automation skills built on LayaDriver with dry-run & verification."""
import json
import os
import re
import shutil
import time
from typing import Any, Dict, List, Optional

from .laya_driver import LayaDriver

LOG_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "logs")
ACTION_LOG_FILE = os.path.join(LOG_DIR, "rpa_actions.jsonl")
_RECENT_LOGS: List[Dict[str, Any]] = []


def _record_action_log(
    skill_name: str,
    params: Dict[str, Any],
    dry_run: bool,
    result: Dict[str, Any],
) -> None:
    """Persist structured RPA execution record (without base64 screenshot) to memory & JSONL."""
    data = result.get("data") if isinstance(result.get("data"), dict) else {}
    entry = {
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        "skill": str(skill_name),
        "dry_run": bool(dry_run),
        "params": params or {},
        "ok": bool(result.get("ok", False)),
        "live_connected": bool(result.get("live_connected", False)),
        "message": str(result.get("message") or ""),
        "steps": [str(s) for s in (result.get("steps") or [])[:8]],
        "toasts": [str(t) for t in (data.get("toasts") or [])[:6]],
    }
    _RECENT_LOGS.append(entry)
    if len(_RECENT_LOGS) > 100:
        del _RECENT_LOGS[:-100]
    try:
        os.makedirs(os.path.dirname(ACTION_LOG_FILE), exist_ok=True)
        with open(ACTION_LOG_FILE, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception:
        pass
    try:
        print(f"[RPA] {skill_name} dry_run={dry_run} ok={entry['ok']} | {entry['message']}", flush=True)
    except Exception:
        pass


def get_recent_action_logs(limit: int = 30) -> List[Dict[str, Any]]:
    """Return recent RPA action logs sorted newest-first."""
    n = max(1, int(limit or 30))
    if os.path.exists(ACTION_LOG_FILE):
        try:
            with open(ACTION_LOG_FILE, "r", encoding="utf-8") as fh:
                lines = [ln.strip() for ln in fh if ln.strip()]
            parsed = []
            for ln in lines[-n:]:
                try:
                    parsed.append(json.loads(ln))
                except Exception:
                    continue
            if parsed:
                return list(reversed(parsed))
        except Exception:
            pass
    return list(reversed(_RECENT_LOGS[-n:]))


def _markets_changed(before_markets: Any, after_markets: Any) -> bool:
    """Safely detect market state or dev_time changes across dict or list structures."""
    def _to_map(mkts: Any) -> Dict[str, Dict[str, Any]]:
        if isinstance(mkts, dict):
            return {str(v.get("market_id") or k): v for k, v in mkts.items() if isinstance(v, dict)}
        if isinstance(mkts, list):
            return {str(m.get("market_id") or m.get("id") or i): m for i, m in enumerate(mkts) if isinstance(m, dict)}
        return {}

    bmap = _to_map(before_markets)
    amap = _to_map(after_markets)
    for mid, am in amap.items():
        bm = bmap.get(mid)
        if not bm:
            if int(am.get("state", 0) or 0) != 0 or int(am.get("dev_time", 0) or 0) > 0:
                return True
            continue
        if int(am.get("state", 0) or 0) != int(bm.get("state", 0) or 0):
            return True
        if int(am.get("dev_time", 0) or 0) != int(bm.get("dev_time", 0) or 0):
            return True
    return False


def _cluster_rows(items: List[List[Any]], y_tol: int = 16) -> List[List[List[Any]]]:
    sorted_items = sorted(items, key=lambda r: (r[2], r[1]))
    rows: List[List[List[Any]]] = []
    for it in sorted_items:
        if not rows or abs(it[2] - rows[-1][0][2]) > y_tol:
            rows.append([it])
        else:
            rows[-1].append(it)
    for r in rows:
        r.sort(key=lambda x: x[1])
    return rows


def _extract_topbar(items: List[List[Any]]) -> Dict[str, Any]:
    cash = None
    month = None
    year = None
    reputation = None
    for it in items:
        txt, x, y = it[0], it[1], it[2]
        if y < 95:
            if txt.isdigit() and 200 <= x <= 700 and cash is None:
                cash = float(txt)
            elif txt.isdigit() and x < 260 and int(txt) <= 2000 and reputation is None:
                reputation = int(txt)
            elif re.match(r"^\d{4}年$", txt):
                year = txt
            elif re.match(r"^\d{1,2}月$", txt):
                month = txt
    return {
        "cash": cash,
        "month_label": f"{year or ''}{month or ''}".strip(),
        "reputation": reputation,
    }


def _extract_candidates_from_rows(rows: List[List[List[Any]]]) -> List[Dict[str, Any]]:
    candidates = []
    known_products = ("圆形外壳", "人型外壳", "清扫中枢", "服务中枢", "娱乐中枢", "清扫机器人", "服务机器人", "娱乐机器人")
    for row in rows:
        row_text = " ".join(x[0] for x in row)
        oid_m = re.search(r"\b(A\d{6})\b", row_text)
        prod = next((p for p in known_products if p in row_text), None)
        if not (oid_m or prod):
            continue
        nums = [float(n.replace(",", "")) for n in re.findall(r"\b\d[\d,]*(?:\.\d+)?\b", row_text)]
        ratio_m = re.search(r"(\d+%[,\s/]+\d+%[,\s/]+\d+%)", row_text)
        term_m = re.search(r"(\d+)\s*个?月", row_text)
        qty = 0
        price = 0.0
        for n in nums:
            if 200 <= n <= 20000 and qty == 0:
                qty = int(n)
            elif 20 <= n <= 2000 and price == 0 and n != qty:
                price = float(n)
        if prod and qty > 0 and price > 0:
            candidates.append({
                "order_id": oid_m.group(1) if oid_m else f"屏幕识别_{len(candidates)+1}",
                "product": prod,
                "qty": qty,
                "unit_price": price,
                "deadline_months": int(term_m.group(1)) if term_m else 2,
                "payment_ratio": ratio_m.group(1).replace(" ", "") if ratio_m else "20%,50%,30%",
                "source": "cdp_screen",
            })
    return candidates


def _capture_safe(drv: LayaDriver) -> str:
    try:
        return drv.capture_screenshot_b64()
    except Exception:
        return ""


def skill_get_screenshot() -> Dict[str, Any]:
    with LayaDriver() as drv:
        b64 = _capture_safe(drv)
        return {"ok": bool(b64), "skill": "screenshot", "screenshot_b64": b64, "message": "已截取游戏当前画面"}


def skill_sense_live(download_dir: Optional[str] = None, auto_export: bool = False) -> Dict[str, Any]:
    """Read live stage state, dynamic inventory, visible candidates, and optionally trigger Excel export."""
    steps: List[str] = []
    with LayaDriver() as drv:
        data = drv.scan_stage(strict=True)
        items = data["items"]
        top = _extract_topbar(items)
        steps.append(f"读取舞台文本节点 {len(items)} 个（视口 {int(data['rect']['width'])}x{int(data['rect']['height'])}）")

        dyn_inv: Dict[str, int] = {}
        inv_items = [it for it in items if it[1] < 560 and 420 <= it[2] <= 760]
        for r in _cluster_rows(inv_items, y_tol=14):
            if len(r) >= 2 and r[0][0] in ("塑胶材料", "合金框架", "圆形外壳", "人型外壳", "清扫中枢", "服务中枢", "娱乐中枢"):
                for cell in r[1:]:
                    if cell[0].isdigit():
                        dyn_inv[r[0][0]] = int(cell[0])
                        break

        candidates = _extract_candidates_from_rows(_cluster_rows(items))
        exported_files: List[str] = []

        if auto_export and download_dir:
            user_dl = os.path.join(os.path.expanduser("~"), "Downloads")
            os.makedirs(download_dir, exist_ok=True)
            before_app = set(os.listdir(download_dir))
            before_sys = set(os.listdir(user_dl)) if os.path.isdir(user_dl) else set()
            drv.set_download_dir(download_dir)

            export_btn = next((r for r in items if ("导出数据" in r[0] or r[0] == "导出") and 0 <= r[1] <= 2550), None)
            if not export_btn:
                rec_btn = drv.tap_text("数据记录", exact=False, wait=1.5)
                if not rec_btn:
                    return {
                        "ok": False, "skill": "sense_live", "steps": steps,
                        "data": {"top": top, "dynamic_inventory": dyn_inv, "detected_candidates": candidates},
                        "screenshot_b64": _capture_safe(drv),
                        "message": "未找到右下角「数据记录」按钮，请先关闭遮挡弹窗后再试",
                    }
                steps.append("已打开「数据记录」弹窗")
                items2 = drv.texts(strict=True)
                export_btn = next((r for r in items2 if ("导出数据" in r[0] or r[0] == "导出") and 0 <= r[1] <= 2550), None)

            if not export_btn:
                return {
                    "ok": False, "skill": "sense_live", "steps": steps,
                    "data": {"top": top, "dynamic_inventory": dyn_inv},
                    "screenshot_b64": _capture_safe(drv),
                    "message": "未定位到「导出数据」按钮",
                }
            drv.click_stage(export_btn[1] + max(8, export_btn[3] / 2), export_btn[2] + max(8, export_btn[4] / 2), wait=1.0)
            steps.append("已点击「导出数据」，等待文件落盘")

            deadline = time.time() + 10.0
            while time.time() < deadline:
                time.sleep(0.5)
                diff_app = [f for f in (set(os.listdir(download_dir)) - before_app) if f.lower().endswith(".xlsx") and not f.endswith(".crdownload")]
                if diff_app:
                    exported_files = [os.path.join(download_dir, f) for f in sorted(diff_app)]
                    break
                if os.path.isdir(user_dl):
                    diff_sys = [f for f in (set(os.listdir(user_dl)) - before_sys) if f.lower().endswith(".xlsx") and not f.endswith(".crdownload")]
                    if diff_sys:
                        for f in sorted(diff_sys):
                            src = os.path.join(user_dl, f)
                            dst = os.path.join(download_dir, f)
                            shutil.copy2(src, dst)
                            exported_files.append(dst)
                        break

            drv.close_popups(times=1)
            if not exported_files:
                return {
                    "ok": False, "skill": "sense_live", "steps": steps,
                    "data": {"top": top, "dynamic_inventory": dyn_inv},
                    "screenshot_b64": _capture_safe(drv),
                    "message": "已点击导出但超时未检测到 .xlsx 文件（请检查浏览器是否拦截了多文件下载）",
                }
            steps.append(f"成功接管导出文件：{', '.join(os.path.basename(p) for p in exported_files)}")

        return {
            "ok": True,
            "skill": "sense_live",
            "steps": steps,
            "data": {
                **top,
                "dynamic_inventory": dyn_inv,
                "detected_candidates": candidates,
                "visible_node_count": len(items),
                "exported_files": exported_files,
            },
            "screenshot_b64": _capture_safe(drv),
            "message": "实时感知成功" if not auto_export else f"自动导出完成（{len(exported_files)} 份）",
        }


def skill_warehouse_auto(dry_run: bool = False, leave_open: bool = False) -> Dict[str, Any]:
    """Check or process pending warehouse inbound & outbound (material issue 领用 + delivery 交货)."""
    steps: List[str] = []
    in_count = 0
    out_count = 0

    if dry_run and not leave_open:
        try:
            from core.global_reader import read_live_global_state
            gs = read_live_global_state()
            inv = gs.get("inventory", {})
            pend_in = [g["name"] for g in inv.values() if int(g.get("not_input", 0) or 0) > 0]
            pend_out = [g["name"] for g in inv.values() if int(g.get("delivery", 0) or 0) > 0 or int(g.get("al_material", 0) or 0) > 0]
            steps.append(f"零点击核对仓库待办：待入库 {len(pend_in)} 项，待出库(领料/交货) {len(pend_out)} 项")
            return {
                "ok": True, "skill": "warehouse_auto", "steps": steps,
                "data": {"dry_run": True, "pending_inbound": pend_in, "pending_outbound": pend_out},
                "screenshot_b64": "",
                "message": f"仓库预览：待入库 {len(pend_in)} 项、待出库 {len(pend_out)} 项（未点击游戏画面）",
            }
        except Exception:
            pass

    with LayaDriver() as drv:
        drv.close_popups()
        drv.install_toast_hook()
        if dry_run:
            drv.open_action_panel(3813, wait=0.9)
            _unfreeze_dialogs(drv)
            steps.append("已直接打开「仓库管理」界面（保留画面未关闭）")
            return {
                "ok": True, "skill": "warehouse_auto", "steps": steps,
                "data": {"dry_run": True}, "screenshot_b64": _capture_safe(drv),
                "message": "已打开仓库管理界面，可直接查看或处理入/出库",
            }

        toasts: List[str] = []
        failed_reasons: List[str] = []

        def _pending_total(panel_code: int) -> int:
            try:
                from core.global_reader import read_live_global_state
                gs = read_live_global_state()
                inv = (gs.get("inventory") or {}).values()
                if panel_code == 3821:
                    return sum(int(g.get("not_input", 0) or 0) for g in inv)
                return sum(int(g.get("al_material", 0) or 0) + int(g.get("delivery", 0) or 0) for g in inv)
            except Exception:
                return -1

        def _process_store_list(panel_code: int, action_label: str, btn_name: str, fallback_texts: List[str]) -> int:
            drv.open_action_panel(panel_code, wait=0.9)
            _unfreeze_dialogs(drv)
            dlg_cls = "StoreInDialog" if panel_code == 3821 else "StoreOutDialog"
            drv.js(f"if (typeof {dlg_cls} !== 'undefined' && {dlg_cls}.getInstance().update) {dlg_cls}.getInstance().update();")
            time.sleep(0.35)
            done = 0
            idx = 0
            for _ in range(8):
                before_len = int(drv.js(
                    f"(() => {{ if (typeof {dlg_cls} === 'undefined') return 0; const d = {dlg_cls}.getInstance();"
                    " return (d && d.visible && d._ui && d._ui.list && d._ui.list.array) ? d._ui.list.array.length : 0; })()"
                ) or 0)
                if before_len <= 0 or idx >= before_len:
                    break
                before_pending = _pending_total(panel_code)
                clicked = drv.click_laya_node_by_name(btn_name, exact=True, nth=idx, wait=0.85)
                if not clicked:
                    for ft in fallback_texts:
                        if drv.click_laya_text(ft, exact=True, wait=0.85):
                            clicked = True
                            break
                if not clicked:
                    break
                drv.click_laya_text("确定", exact=True, wait=0.6)
                t_now: List[str] = []
                after_len = before_len
                dlg_closed = False
                for _poll in range(6):
                    time.sleep(0.4)
                    t_now.extend(drv.pop_toasts())
                    meta = drv.js(
                        f"(() => {{ if (typeof {dlg_cls} === 'undefined') return {{vis:false, len:0}}; const d = {dlg_cls}.getInstance();"
                        " return {vis: !!(d && d.visible), len: (d && d._ui && d._ui.list && d._ui.list.array) ? d._ui.list.array.length : 0}; })()"
                    )
                    if isinstance(meta, dict):
                        dlg_closed = not meta.get("vis", True)
                        after_len = int(meta.get("len", before_len) or 0)
                    if after_len < before_len or dlg_closed:
                        break
                toasts.extend(t_now)
                after_pending = _pending_total(panel_code) if (after_len >= before_len and before_pending >= 0) else -1
                pending_dropped = (before_pending > 0 and 0 <= after_pending < before_pending)
                if after_len < before_len or pending_dropped:
                    done += 1
                    if dlg_closed or (pending_dropped and after_len >= before_len):
                        if pending_dropped and after_pending == 0:
                            break
                else:
                    if t_now:
                        failed_reasons.append(f"{action_label}第{idx + 1}条未处理：{'; '.join(t_now)}")
                    else:
                        failed_reasons.append(f"{action_label}第{idx + 1}条点击后未消除（可能资金/库存条件未满足）")
                    idx += 1
            drv.close_popups()
            return done

        # 1. Inbound (3821 -> StoreInDialog, button name is onekeystrore_btn)
        in_count = _process_store_list(3821, "入库", "onekeystrore_btn", ["一键入库"])
        if in_count:
            steps.append(f"已完成 {in_count} 笔「一键入库」并确认")

        # 2. Outbound (3822 -> StoreOutDialog, button name is btn_out)
        out_count = _process_store_list(3822, "出库", "btn_out", ["交货", "领用", "上架"])
        if out_count:
            steps.append(f"已完成 {out_count} 笔出库（领用/交货）确认")

        shot = _capture_safe(drv)
        if toasts:
            steps.append(f"游戏提示：{'; '.join(toasts[-3:])}")
        if failed_reasons:
            steps.extend(failed_reasons[:3])
        if failed_reasons and (in_count + out_count == 0):
            return {
                "ok": False,
                "skill": "warehouse_auto",
                "steps": steps,
                "data": {"inbound_done": in_count, "outbound_done": out_count, "toasts": toasts, "failed_reasons": failed_reasons},
                "screenshot_b64": shot,
                "message": f"仓库操作未完成：{'；'.join(failed_reasons[:2])}",
            }
        return {
            "ok": True,
            "skill": "warehouse_auto",
            "steps": steps or ["已核查入库与出库窗口（当前无待处理单据）"],
            "data": {"inbound_done": in_count, "outbound_done": out_count, "toasts": toasts, "failed_reasons": failed_reasons},
            "screenshot_b64": shot,
            "message": f"仓库处理完成：入库 {in_count} 次、出库(领用/交货) {out_count} 次" + (f"（提示：{toasts[-1]}）" if toasts else ""),
        }


def skill_purchase_materials(
    supplier: str = "隆鑫",
    plastic_qty: int = 0,
    alloy_qty: int = 0,
    transport: str = "铁路",
    items: Optional[Dict[str, int]] = None,
    dry_run: bool = True,
) -> Dict[str, Any]:
    """Open ShoppingPage directly for target supplier, fill item quantities & transport, and optionally pay."""
    import json as _json
    from core.global_reader import load_rules_db, read_live_global_state

    want_items: Dict[str, int] = {}
    if items:
        for k, v in items.items():
            if int(v or 0) > 0:
                want_items[str(k)] = int(v)
    if int(plastic_qty or 0) > 0:
        want_items["塑胶材料"] = int(plastic_qty)
    if int(alloy_qty or 0) > 0:
        want_items["合金框架"] = int(alloy_qty)

    db = load_rules_db()
    sup_id = 10
    sup_full = supplier
    for s in db.get("suppliers", []):
        if supplier in s["name"] or s["name"] in supplier:
            sup_id = int(s["id"])
            sup_full = s["name"]
            break

    steps: List[str] = []
    before_state = read_live_global_state()
    before_cash = float(before_state["company"]["cash"])

    with LayaDriver() as drv:
        drv.close_popups()
        drv.install_toast_hook()
        drv.js(f"if (typeof ShoppingPage !== 'undefined') ShoppingPage.getInstance().show(String({sup_id}));")
        time.sleep(1.0)
        _unfreeze_dialogs(drv)
        steps.append(f"已打开采购商城「{sup_full}」(ID={sup_id})")

        # Only call sp.update() if the initial show() left list_cell empty (calling it
        # redundantly schedules an async Laya callLater render that resets txt_input to 0).
        did_fallback_update = bool(drv.js(
            "(() => {"
            " if (typeof ShoppingPage === 'undefined') return false;"
            " const sp = ShoppingPage.getInstance();"
            " if (!sp || !sp._ui || !sp._ui.list_cell) return false;"
            " const arr = sp._ui.list_cell.array || [];"
            " if (arr.length === 0 && sp.update) { try { sp.update(); return true; } catch(e) {} }"
            " return false;"
            "})()"
        ))
        if did_fallback_update:
            time.sleep(0.5)

        drv.js(
            "(() => {"
            f" const tr = {_json.dumps(transport)};"
            " if (typeof ShoppingPage === 'undefined') return;"
            " const sp = ShoppingPage.getInstance();"
            " if (!sp || !sp._ui || !sp._ui.comMoveType) return;"
            " const arts = (typeof BusinessUtil !== 'undefined' && BusinessUtil.getArticleList) ? (BusinessUtil.getArticleList(1) || []) : [];"
            " const key = (tr.indexOf('空') >= 0 || tr.indexOf('飞') >= 0) ? '飞' : (tr.indexOf('公') >= 0 ? '公' : (tr.indexOf('铁') >= 0 ? '铁' : tr));"
            " let idx = arts.findIndex(a => String(a.name || a.title || '').indexOf(key) >= 0);"
            " if (idx < 0) { idx = (key === '飞') ? 0 : (key === '公' ? 1 : 2); }"
            " if (idx >= 0) sp._ui.comMoveType.selectedIndex = idx;"
            " try { sp.onEnterFrame(); } catch(e) {}"
            "})()"
        )
        time.sleep(0.25)

        _fill_js = (
            "(() => {"
            f" const want = {_json.dumps(want_items)};"
            " if (typeof ShoppingPage === 'undefined') return JSON.stringify({ok:false, msg:'no ShoppingPage'});"
            " const sp = ShoppingPage.getInstance();"
            " if (!sp || !sp._ui || !sp._ui.list_cell) return JSON.stringify({ok:false, msg:'no list_cell'});"
            " const comp = (typeof CacheBusiness !== 'undefined') ? CacheBusiness.getInstance().companyData : null;"
            " const p_raw = comp ? Number(comp.period || 1) : 1;"
            " let p_conv = p_raw % 12; if (p_conv === 0) p_conv = 12;"
            " const appTimes = Array.isArray(sp.applyTimes) ? sp.applyTimes.map(String) : [];"
            " const isOpen = appTimes.length === 0 || appTimes.indexOf(String(p_conv)) >= 0;"
            " const lc = sp._ui.list_cell;"
            " const arr = lc.array || [];"
            " const filled = []; const skipped = [];"
            " for (let i = 0; i < arr.length; i++) {"
            "   const cell = lc.getCell(i);"
            "   const obj = arr[i];"
            "   if (!cell || !obj) continue;"
            "   const itemM = (typeof BusinessUtil !== 'undefined' && BusinessUtil.getItemModel) ? BusinessUtil.getItemModel(obj.itemid) : null;"
            "   const nm = itemM ? String(itemM.name || '') : '';"
            "   const lastTxt = cell.getChildByName('txt_last') ? String(cell.getChildByName('txt_last').text || '') : '';"
            "   let avail = parseInt(lastTxt, 10);"
            "   if (isNaN(avail) && typeof BusinessUtil !== 'undefined' && BusinessUtil.getShopItemLast) {"
            "     avail = parseInt(BusinessUtil.getShopItemLast(obj.goodsid, sp.supplierId) || '0', 10) || 0;"
            "   }"
            "   if (isNaN(avail)) avail = 0;"
            "   for (const k of Object.keys(want)) {"
            "     if (nm && (nm === k || nm.indexOf(k) >= 0 || k.indexOf(nm) >= 0)) {"
            "       if (avail <= 0) { skipped.push({name: nm, reason: '本月库存为0'}); continue; }"
            "       const actualQty = Math.min(Number(want[k] || 0), avail);"
            "       const ti = cell.getChildByName('txt_input');"
            "       if (ti && actualQty > 0) { ti.text = String(actualQty); filled.push({name: nm, qty: actualQty, avail}); }"
            "     }"
            "   }"
            " }"
            " try { sp.onEnterFrame(); } catch(e) {}"
            " return JSON.stringify({ok:true, isOpen, arrLen: arr.length, filled, skipped});"
            "})()"
        )
        _readback_js = (
            "(() => {"
            " if (typeof ShoppingPage === 'undefined') return JSON.stringify({tol_count:0, tol_money:0, pay_text:''});"
            " const sp = ShoppingPage.getInstance();"
            " if (!sp || !sp._ui) return JSON.stringify({tol_count:0, tol_money:0, pay_text:''});"
            " try { sp.onEnterFrame(); } catch(e) {}"
            " let tolCount = 0; let tolMoney = 0;"
            " const gbd = sp.goodsBuyData || {};"
            " for (const gid of Object.keys(gbd)) {"
            "   tolCount += Number(gbd[gid].num || 0);"
            "   tolMoney += Number(gbd[gid].tolPrice || 0);"
            " }"
            " const payText = sp._ui.txt_pay_money ? String(sp._ui.txt_pay_money.text || '') : '';"
            " return JSON.stringify({tol_count: tolCount, tol_money: tolMoney, pay_text: payText});"
            "})()"
        )
        fill_info = drv.js(_fill_js)
        try:
            fobj = _json.loads(fill_info) if isinstance(fill_info, str) else {}
        except Exception:
            fobj = {}
        time.sleep(0.35)
        rb_raw = drv.js(_readback_js)
        try:
            rb = _json.loads(rb_raw) if isinstance(rb_raw, str) else {}
        except Exception:
            rb = {}
        if int(rb.get("tol_count", 0) or 0) == 0 and (fobj.get("filled") or []):
            fill_info2 = drv.js(_fill_js)
            try:
                fobj = _json.loads(fill_info2) if isinstance(fill_info2, str) else fobj
            except Exception:
                pass
            time.sleep(0.3)
            rb_raw = drv.js(_readback_js)
            try:
                rb = _json.loads(rb_raw) if isinstance(rb_raw, str) else {}
            except Exception:
                rb = {}

        cost_txt = rb.get("pay_text") or "￥0"
        filled_list = fobj.get("filled") or []
        skipped_list = fobj.get("skipped") or []
        tol_count = int(rb.get("tol_count", 0) or 0)
        tol_money = int(rb.get("tol_money", 0) or 0)
        is_open = fobj.get("isOpen", True)
        if filled_list:
            steps.append("已填入清单：" + "、".join(f"{x['name']}×{x['qty']}" for x in filled_list))
        if skipped_list:
            steps.append("跳过缺货项：" + "、".join(f"{x['name']}({x['reason']})" for x in skipped_list))
        steps.append(f"物流：{transport} | 货款 ¥{tol_money:,} | 预估应付(含运费)：{cost_txt}")

        shot = _capture_safe(drv)
        if not is_open:
            drv.close_popups()
            return {
                "ok": False,
                "skill": "purchase_materials",
                "steps": steps + [f"「{sup_full}」本月停止营业"],
                "data": {"dry_run": dry_run, "cost_preview": cost_txt, "before_cash": before_cash, "filled": filled_list, "skipped": skipped_list},
                "screenshot_b64": shot,
                "message": f"采购取消：「{sup_full}」本月停止营业，请改选本月营业供应商",
            }
        if tol_count <= 0 or tol_money <= 0:
            if not dry_run:
                drv.close_popups()
            return {
                "ok": False,
                "skill": "purchase_materials",
                "steps": steps + ["未填入任何有效采购商品，已安全取消提交"],
                "data": {"dry_run": dry_run, "cost_preview": cost_txt, "before_cash": before_cash, "filled": filled_list, "skipped": skipped_list},
                "screenshot_b64": shot,
                "message": f"采购取消：「{sup_full}」无匹配原料或本月库存已售罄（未扣款）",
            }

        if dry_run:
            return {
                "ok": True,
                "skill": "purchase_materials",
                "steps": steps,
                "data": {"dry_run": True, "cost_preview": cost_txt, "before_cash": before_cash, "filled": filled_list, "tol_count": tol_count, "tol_money": tol_money},
                "screenshot_b64": shot,
                "message": f"已打开「{sup_full}」并填好清单（未付款，保留画面）：应付 {cost_txt}",
            }

        before_shop_cnt = int(drv.js(
            "(() => (typeof CacheBusiness !== 'undefined' && CacheBusiness.getInstance().shopItemStoreList) ? CacheBusiness.getInstance().shopItemStoreList.length : 0)()"
        ) or 0)
        drv.js("if (typeof ShoppingPage !== 'undefined' && ShoppingPage.getInstance().dealSubmitBuy) ShoppingPage.getInstance().dealSubmitBuy();")
        time.sleep(0.55)

        confirm_meta_raw = drv.js(
            "(() => {"
            " const uiType = (typeof Global !== 'undefined') ? Number(Global.uiType || 0) : 0;"
            " if (uiType === 0 && typeof ShopPayDialog !== 'undefined') {"
            "   const spd = ShopPayDialog.getInstance();"
            "   const numDes = (spd && spd._ui && spd._ui.txt_num_des) ? String(spd._ui.txt_num_des.text || '') : '';"
            "   const tolDes = (spd && spd._ui && spd._ui.txt_tol_money) ? String(spd._ui.txt_tol_money.text || '') : '';"
            "   const hasFunc = !!(spd && spd.callFunc != null);"
            "   return JSON.stringify({uiType, hasFunc, numDes, tolDes});"
            " }"
            " if (uiType === 1 && typeof ShopMainInfo !== 'undefined') {"
            "   const smi = ShopMainInfo.getInstance();"
            "   return JSON.stringify({uiType, hasFunc: !!(smi && smi.visible), numDes: '', tolDes: ''});"
            " }"
            " return JSON.stringify({uiType, hasFunc: false, numDes: '', tolDes: ''});"
            "})()"
        )
        try:
            cmeta = _json.loads(confirm_meta_raw) if isinstance(confirm_meta_raw, str) else {}
        except Exception:
            cmeta = {}
        ui_type = int(cmeta.get("uiType", 0) or 0)
        if ui_type == 0 and (not cmeta.get("hasFunc") or "总计0单位" in str(cmeta.get("numDes", ""))):
            shot2 = _capture_safe(drv)
            drv.close_popups()
            err_msg = f"确认弹窗数量为 0（{cmeta.get('numDes') or '弹窗未正常打开'}），已拦截空采购提交"
            steps.append(err_msg)
            return {
                "ok": False,
                "skill": "purchase_materials",
                "steps": steps,
                "data": {"dry_run": False, "cost_preview": cost_txt, "before_cash": before_cash, "after_cash": before_cash, "confirm_meta": cmeta, "toasts": []},
                "screenshot_b64": shot2,
                "message": f"采购已安全取消：{err_msg}",
            }

        drv.js(
            "(() => {"
            " const uiType = (typeof Global !== 'undefined') ? Number(Global.uiType || 0) : 0;"
            " if (uiType === 0 && typeof ShopPayDialog !== 'undefined') {"
            "   const spd = ShopPayDialog.getInstance();"
            "   if (spd && spd.callFunc != null) spd.onClick({target: {name: 'btn_sure'}});"
            " } else if (uiType === 1 && typeof ShopMainInfo !== 'undefined') {"
            "   const smi = ShopMainInfo.getInstance();"
            "   if (smi && typeof smi.onClick === 'function') smi.onClick({target: {name: 'btn_sure'}});"
            "   else if (smi && typeof smi.dealSubmitBuy === 'function') smi.dealSubmitBuy();"
            " }"
            "})()"
        )

        toasts: List[str] = []
        after_state = before_state
        after_cash = before_cash
        cur_shop_cnt = before_shop_cnt
        asked_refresh = False
        extra_poll_done = False
        for _ in range(10):
            time.sleep(0.5)
            toasts.extend(drv.pop_toasts())
            cur_shop_cnt = int(drv.js(
                "(() => (typeof CacheBusiness !== 'undefined' && CacheBusiness.getInstance().shopItemStoreList) ? CacheBusiness.getInstance().shopItemStoreList.length : 0)()"
            ) or 0)
            try:
                after_state = read_live_global_state()
                after_cash = float(after_state["company"]["cash"])
            except Exception:
                pass
            if any(k in t for t in toasts for k in ("采购失败", "现金不足", "停止营业")):
                break
            buy_confirmed = any("采购成功" in t for t in toasts) or (cur_shop_cnt > before_shop_cnt)
            if after_cash < before_cash:
                break
            if buy_confirmed:
                if not asked_refresh:
                    drv.js("try { if (typeof InvokeCore !== 'undefined') InvokeCore.getInstance().askCompanyInfo(); } catch(e) {}")
                    asked_refresh = True
                    time.sleep(0.4)
                    try:
                        after_state = read_live_global_state()
                        after_cash = float(after_state["company"]["cash"])
                    except Exception:
                        pass
                    if after_cash < before_cash:
                        break
                elif extra_poll_done:
                    break
                else:
                    extra_poll_done = True

        shot2 = _capture_safe(drv)
        drv.close_popups()

        succeeded = (
            after_cash < before_cash
            or any("采购成功" in t for t in toasts)
            or cur_shop_cnt > before_shop_cnt
        )
        if succeeded:
            if after_cash < before_cash:
                steps.append(f"采购支付成功！现金 ¥{int(before_cash):,} → ¥{int(after_cash):,}（花费 ¥{int(before_cash - after_cash):,}）")
            else:
                steps.append(f"采购下单成功！采购单数量 {before_shop_cnt} → {cur_shop_cnt}（待资金同步刷新）")
            return {
                "ok": True,
                "skill": "purchase_materials",
                "steps": steps,
                "data": {
                    "dry_run": False,
                    "cost_preview": cost_txt,
                    "before_cash": before_cash,
                    "after_cash": after_cash,
                    "before_shop_cnt": before_shop_cnt,
                    "after_shop_cnt": cur_shop_cnt,
                    "toasts": toasts,
                },
                "screenshot_b64": shot2,
                "message": f"采购下单成功！支付 {cost_txt}（当前现金 ¥{int(after_cash):,}）",
            }
        reason = "；".join(toasts) if toasts else "服务器未返回确认，请检查网络、资金余额或当月供应商营业状态"
        steps.append(f"未能完成采购扣款：{reason}")
        return {
            "ok": False,
            "skill": "purchase_materials",
            "steps": steps,
            "data": {"dry_run": False, "cost_preview": cost_txt, "before_cash": before_cash, "after_cash": after_cash, "before_shop_cnt": before_shop_cnt, "after_shop_cnt": cur_shop_cnt, "toasts": toasts},
            "screenshot_b64": shot2,
            "message": f"采购未成交：{reason}",
        }


def skill_production_plan(
    product: str = "圆形外壳",
    qty: int = 1125,
    line_name: str = "生产线1",
    dry_run: bool = True,
) -> Dict[str, Any]:
    """Open ProductPlanPage (3816), add product on target workshop line, save, and optionally request material/start."""
    import json as _json
    from core.global_reader import load_rules_db

    db = load_rules_db()
    prod_id = 201
    prod_name = product
    for gid, g in db.get("goods", {}).items():
        if product in g.get("name", "") or g.get("name", "") in product:
            prod_id = int(gid)
            prod_name = g["name"]
            break
    m_line = re.search(r"(\d+)", str(line_name))
    line_idx = int(m_line.group(1)) if m_line else 1

    steps: List[str] = []
    with LayaDriver() as drv:
        drv.close_popups()
        drv.install_toast_hook()
        drv.open_action_panel(3816, wait=0.9)
        _unfreeze_dialogs(drv)
        steps.append(f"已打开「制定生产任务」界面（目标：{prod_name} × {int(qty)}，生产线{line_idx}）")

        before_task_len = int(drv.js(
            "(() => (typeof CacheBusiness !== 'undefined' && CacheBusiness.getInstance().productTaskList) ? CacheBusiness.getInstance().productTaskList.length : 0)()"
        ) or 0)

        add_res = drv.js(
            "(() => {"
            f" const gid = {prod_id}; const q = {int(qty)}; const lidx = {line_idx};"
            " if (typeof ProductPlanPage === 'undefined') return JSON.stringify({ok:false, msg:'no ProductPlanPage'});"
            " const pp = ProductPlanPage.getInstance();"
            " const beforeLen = (pp.cell_list || []).length;"
            " pp.addGoods(gid);"
            " const afterLen = (pp.cell_list || []).length;"
            " if (afterLen > beforeLen) {"
            "   const cell = pp.cell_list[afterLen - 1];"
            "   let actualLine = 0;"
            "   if (cell && cell._ui) {"
            "     cell._ui.txt_input.text = String(q);"
            "     const lids = Array.isArray(cell.lineIds) ? cell.lineIds.map(Number) : [];"
            "     const pos = lids.indexOf(Number(lidx));"
            "     const targetIdx = pos >= 0 ? (pos + 1) : (lids.length > 0 ? 1 : 0);"
            "     if (cell._ui.comBox) { cell._ui.comBox.selectedIndex = targetIdx; try { cell.onCombSelected(targetIdx); } catch(e) {} }"
            "     try { cell.updatePlanDes(); } catch(e) {}"
            "     try { actualLine = Number(cell.getCombBoxIndex() || 0); } catch(e) { actualLine = 0; }"
            "   }"
            "   return JSON.stringify({ok:true, count: afterLen, actual_line: actualLine});"
            " }"
            " return JSON.stringify({ok:false, msg:'addGoods blocked'});"
            "})()"
        )
        time.sleep(0.4)
        toasts = drv.pop_toasts()
        try:
            ares = _json.loads(add_res) if isinstance(add_res, str) else {}
        except Exception:
            ares = {}
        actual_line = int(ares.get("actual_line", 0) or 0)
        if not ares.get("ok"):
            reason = "；".join(toasts) if toasts else ares.get("msg", "无法添加排产任务")
            return {
                "ok": False, "skill": "production_plan", "steps": steps + [reason],
                "data": {"toasts": toasts}, "screenshot_b64": _capture_safe(drv),
                "message": f"排产添加失败：{reason}",
            }
        if actual_line <= 0:
            reason = f"该产品无可用匹配生产线（仅可选自定义生产线，未建或未完工配套产线）"
            drv.close_popups()
            return {
                "ok": False, "skill": "production_plan", "steps": steps + [reason],
                "data": {"toasts": toasts, "actual_line": actual_line}, "screenshot_b64": _capture_safe(drv),
                "message": f"排产失败：{reason}",
            }
        steps.append(f"已添加排产行：{prod_name} × {int(qty)}（绑定生产线{actual_line}）")

        shot = _capture_safe(drv)
        if dry_run:
            return {
                "ok": True, "skill": "production_plan", "steps": steps,
                "data": {"dry_run": True, "product": prod_name, "qty": qty, "line_name": f"生产线{actual_line}"},
                "screenshot_b64": shot,
                "message": f"已打开排产界面并填好（未保存）：{prod_name} × {int(qty)}（生产线{actual_line}）",
            }

        if not drv.click_laya_node_by_name("btn_save", exact=True, nth=-1, wait=0.7):
            drv.js("if (typeof ProductPlanPage !== 'undefined' && ProductPlanPage.getInstance().dealSavePlan) ProductPlanPage.getInstance().dealSavePlan();")

        saved_ok = False
        after_task_len = before_task_len
        for _ in range(6):
            time.sleep(0.5)
            toasts.extend(drv.pop_toasts())
            after_task_len = int(drv.js(
                "(() => (typeof CacheBusiness !== 'undefined' && CacheBusiness.getInstance().productTaskList) ? CacheBusiness.getInstance().productTaskList.length : 0)()"
            ) or 0)
            if after_task_len > before_task_len:
                saved_ok = True
                break

        drv.close_popups()
        if not saved_ok:
            reason = "；".join(toasts) if toasts else "保存排产任务未生成新任务单（请检查生产权限或是否超过限额）"
            return {
                "ok": False, "skill": "production_plan", "steps": steps + [reason],
                "data": {"dry_run": False, "toasts": toasts}, "screenshot_b64": _capture_safe(drv),
                "message": f"保存排产单失败：{reason}",
            }
        steps.append(f"已保存生产任务单（任务数 {before_task_len} → {after_task_len}）")

        # Open ProductManagerPage (3817) to check ProductTaskCell.btn_radio.selected & submit material apply
        drv.open_action_panel(3817, wait=0.9)
        _unfreeze_dialogs(drv)
        checked_cnt = int(drv.js(
            "(() => {"
            f" const lid = {actual_line};"
            " if (typeof ProductManagerPage === 'undefined') return 0;"
            " const pm = ProductManagerPage.getInstance();"
            " if (pm.setFocuseLine) pm.setFocuseLine(lid, true);"
            " if (pm._ui && pm._ui.list && pm._ui.list.refresh) { try { pm._ui.list.refresh(); } catch(e) {} }"
            " let cnt = 0;"
            " if (pm._ui && pm._ui.list) {"
            "   const len = (pm._ui.list.array || []).length;"
            "   for (let i = 0; i < len; i++) {"
            "     const c = pm._ui.list.getCell(i);"
            "     if (c && c._ui && c._ui.btn_radio && c._ui.btn_radio.visible) {"
            "       c._ui.btn_radio.selected = true;"
            "       cnt++;"
            "     }"
            "   }"
            " }"
            " return cnt;"
            "})()"
        ) or 0)

        applied_ok = False
        if checked_cnt > 0:
            drv.js("if (typeof ProductManagerPage !== 'undefined') { try { ProductManagerPage.getInstance().dealSubmitApply(); } catch(e) {} }")
            for _ in range(4):
                time.sleep(0.5)
                toasts.extend(drv.pop_toasts())
                has_applied = drv.js(
                    f"(() => (typeof CacheBusiness !== 'undefined' && CacheBusiness.getInstance().productTaskList) ?"
                    f" CacheBusiness.getInstance().productTaskList.some(t => Number(t.workshopid) === {actual_line} && Number(t.state) >= 1) : false)()"
                )
                if has_applied:
                    applied_ok = True
                    break
            steps.append(f"物料申请：{'已提交并生效' if applied_ok else '已勾选任务提交申请'}（勾选 {checked_cnt} 项）")
        drv.close_popups()

        # Check StoreOutDialog (3822) for pending material pickup ("领用")
        picked_up = 0
        has_state1 = drv.js(
            f"(() => (typeof CacheBusiness !== 'undefined' && CacheBusiness.getInstance().productTaskList) ?"
            f" CacheBusiness.getInstance().productTaskList.some(t => Number(t.workshopid) === {actual_line} && Number(t.state) === 1) : false)()"
        )
        if has_state1:
            drv.open_action_panel(3822, wait=0.9)
            _unfreeze_dialogs(drv)
            drv.js("if (typeof StoreOutDialog !== 'undefined' && StoreOutDialog.getInstance().update) StoreOutDialog.getInstance().update();")
            time.sleep(0.35)
            out_res = drv.js(
                "(() => {"
                " if (typeof StoreOutDialog === 'undefined') return 0;"
                " const sod = StoreOutDialog.getInstance();"
                " if (!sod || !sod._ui || !sod._ui.list) return 0;"
                " let taken = 0;"
                " const len = Math.min(6, (sod._ui.list.array || []).length);"
                " for (let i = 0; i < len; i++) {"
                "   const cell = sod._ui.list.getCell(i);"
                "   if (!cell) continue;"
                "   const btn = cell.getChildByName ? cell.getChildByName('btn_out') : null;"
                "   if (btn && btn.visible !== false && String(btn.label || '') === '领用') {"
                "     try { sod.dealTakeOut(btn); taken++; } catch(e) {}"
                "   }"
                " }"
                " return taken;"
                "})()"
            )
            if int(out_res or 0) > 0:
                for _ in range(4):
                    time.sleep(0.45)
                    toasts.extend(drv.pop_toasts())
                    has_state2 = drv.js(
                        f"(() => (typeof CacheBusiness !== 'undefined' && CacheBusiness.getInstance().productTaskList) ?"
                        f" CacheBusiness.getInstance().productTaskList.some(t => Number(t.workshopid) === {actual_line} && Number(t.state) >= 2) : false)()"
                    )
                    if has_state2:
                        picked_up = int(out_res or 0)
                        break
            drv.close_popups()
            steps.append(f"仓库出库领料：{'已确认领用 ' + str(picked_up) + ' 笔' if picked_up else '未能完成领用（请核对仓库原料库存是否充足）'}")

        # Switch back to ProductManagerPage (3817) to start workshop if state == 2
        drv.open_action_panel(3817, wait=0.9)
        _unfreeze_dialogs(drv)
        ws_before_start = int(drv.js(
            f"(() => {{ if (typeof ProductManagerPage !== 'undefined') ProductManagerPage.getInstance().setFocuseLine({actual_line}, true);"
            f" const r = (typeof CacheWH !== 'undefined' && CacheWH.getInstance().productionRoomlist) || [];"
            f" const w = r.find(x => Number(x.workshopId) === {actual_line}); return w ? Number(w.state) : 0; }})()"
        ) or 0)
        if ws_before_start == 2:
            drv.js("if (typeof ProductManagerPage !== 'undefined') { try { ProductManagerPage.getInstance().dealStartProduct(); } catch(e) {} }")
            for _ in range(4):
                time.sleep(0.45)
                toasts.extend(drv.pop_toasts())
                ws_cur = int(drv.js(
                    f"(() => {{ const r = (typeof CacheWH !== 'undefined' && CacheWH.getInstance().productionRoomlist) || [];"
                    f" const w = r.find(x => Number(x.workshopId) === {actual_line}); return w ? Number(w.state) : 0; }})()"
                ) or 0)
                if ws_cur == 3:
                    break
        ws_after_state = int(drv.js(
            f"(() => {{ const r = (typeof CacheWH !== 'undefined' && CacheWH.getInstance().productionRoomlist) || [];"
            f" const w = r.find(x => Number(x.workshopId) === {actual_line}); return w ? Number(w.state) : 0; }})()"
        ) or 0)
        shot2 = _capture_safe(drv)
        drv.close_popups()
        if toasts:
            steps.append(f"生产提示：{'; '.join(toasts[-3:])}")
        stage_desc = (
            "已投产运行(产线状态=3)" if ws_after_state == 3
            else ("已保存排产单待领料/开机(产线状态=" + str(ws_after_state) + ")" + (f"，未完成提示：{toasts[-1]}" if toasts else ""))
        )
        return {
            "ok": True,
            "skill": "production_plan",
            "steps": steps,
            "data": {
                "dry_run": False,
                "product": prod_name,
                "qty": qty,
                "line_name": f"生产线{actual_line}",
                "applied_ok": applied_ok,
                "picked_up": picked_up,
                "workshop_state": ws_after_state,
                "toasts": toasts,
            },
            "screenshot_b64": shot2,
            "message": f"排产已保存：{prod_name} × {int(qty)}（生产线{actual_line}，{stage_desc}）",
        }



def _unfreeze_dialogs(drv: LayaDriver) -> None:
    """Force any open *Page/*Dialog display tween to full scale=1.0 even if tab was briefly backgrounded."""
    drv.js(
        "(() => {"
        " const w = (n, d) => {"
        "   if (d > 14) return;"
        "   for (let i = 0; i < (n.numChildren || 0); i++) {"
        "     const k = n.getChildAt(i);"
        "     const cn = k.constructor ? k.constructor.name : '';"
        "     if (k.visible !== false && (cn.endsWith('Page') || cn.endsWith('Dialog')) && k.display) {"
        "       try { Laya.Tween.clearAll(k.display); } catch(e) {}"
        "       k.display.scaleX = 1; k.display.scaleY = 1; k.display.alpha = 1;"
        "     }"
        "     w(k, d + 1);"
        "   }"
        " };"
        " w(Laya.stage, 0);"
        "})()"
    )


def skill_scan_market() -> Dict[str, Any]:
    """Open B2B Orders page via ActionUtil(3832) when a market is open, or guide to Market page (3831)."""
    from core.global_reader import read_live_global_state

    steps: List[str] = []
    open_mkts: List[str] = []
    try:
        gs = read_live_global_state()
        open_mkts = [m["name"] for m in (gs.get("markets") or {}).values() if int(m.get("state", 0) or 0) == 3]
    except Exception:
        open_mkts = []

    with LayaDriver() as drv:
        drv.close_popups()
        if not open_mkts:
            drv.open_action_panel(3831, wait=0.9)
            _unfreeze_dialogs(drv)
            steps.append("当前尚未开通任何销售市场，已为你打开「市场」面板")
            shot = _capture_safe(drv)
            return {
                "ok": False,
                "skill": "scan_market",
                "steps": steps,
                "data": {"detected_candidates": [], "count": 0, "open_markets": []},
                "screenshot_b64": shot,
                "message": "当前尚未开通任何销售市场，订单页为空；已为你打开市场界面，请点击「一键开发小额外壳市场」先开通市场！",
            }
        drv.open_action_panel(3832, wait=1.0)
        _unfreeze_dialogs(drv)
        steps.append(f"已打开「订单」页面（已开通市场：{'、'.join(open_mkts)}，页面已保留）")
        items = drv.texts(strict=True)
        cands = _extract_candidates_from_rows(_cluster_rows(items))
        shot = _capture_safe(drv)
        return {
            "ok": True,
            "skill": "scan_market",
            "steps": steps,
            "data": {"detected_candidates": cands, "count": len(cands), "open_markets": open_mkts},
            "screenshot_b64": shot,
            "message": f"市场扫描完成，识别到 {len(cands)} 笔候选订单（页面已保留）" if cands else "已为你打开订单页面（页面已保留在游戏画面中，可直接查看并接单）",
        }


def skill_take_order(
    order_no: str = "",
    db_id: int = 0,
    client_name: str = "",
    dry_run: bool = True,
) -> Dict[str, Any]:
    """Open OrderListPage (3832), inspect target takeable B2B order in OrderMainInfo, and optionally accept it."""
    import json as _json
    from core.global_reader import load_rules_db, read_live_global_state
    from core.turn_planner import evaluate_live_orders

    before_state = read_live_global_state()
    before_cash = float(before_state["company"]["cash"])
    before_active = len([o for o in (before_state.get("orders") or []) if int(o.get("state", 0) or 0) == 1])

    want_db_id = int(db_id or 0)
    want_order_no = str(order_no or "").strip()
    want_client = str(client_name or "").strip()

    if not want_db_id and not want_order_no and not want_client:
        try:
            ranked = evaluate_live_orders(before_state)
            pick = next(
                (o for o in ranked if o.get("state") == 0 and not o.get("is_tender") and o.get("feasible") and float(o.get("est_net_profit", 0) or 0) > 0),
                None,
            ) or next(
                (o for o in ranked if o.get("state") == 0 and not o.get("is_tender") and o.get("market_open")),
                None,
            )
            if pick:
                want_db_id = int(pick.get("db_id", 0) or 0)
                want_order_no = str(pick.get("order_no", "") or "").strip()
                want_client = str(pick.get("client_name", "") or "").strip()
        except Exception:
            pass

    steps: List[str] = []
    with LayaDriver() as drv:
        drv.close_popups()
        drv.install_toast_hook()
        drv.open_action_panel(3832, wait=0.9)
        _unfreeze_dialogs(drv)

        target_raw = drv.js(
            "(() => {"
            f" const wantDb = {want_db_id};"
            f" const wantNo = {_json.dumps(want_order_no)};"
            f" const wantName = {_json.dumps(want_client)};"
            " if (typeof BusinessUtil === 'undefined' || !BusinessUtil.getTheOrderList) return JSON.stringify({ok:false, msg:'no BusinessUtil'});"
            " const list = BusinessUtil.getTheOrderList(-1, [0]) || [];"
            " if (!list.length) return JSON.stringify({ok:false, count:0, msg:'empty'});"
            " let tgt = null;"
            " if (wantDb > 0) tgt = list.find(o => Number(o.dbId) === wantDb);"
            " if (!tgt && wantNo) tgt = list.find(o => String(o.orderNo || '') === wantNo);"
            " if (!tgt && wantName) tgt = list.find(o => String(o.orderName || o.name || '').indexOf(wantName) >= 0 || wantName.indexOf(String(o.orderName || o.name || '')) >= 0);"
            " if (!tgt) tgt = list[0];"
            " return JSON.stringify({ok:true, count:list.length, dbId:Number(tgt.dbId||0), orderNo:String(tgt.orderNo||''), orderName:String(tgt.orderName||tgt.name||''), state:Number(tgt.state||0), marketId:Number(tgt.marketId||0)});"
            "})()"
        )
        try:
            tgt = _json.loads(target_raw) if isinstance(target_raw, str) else {}
        except Exception:
            tgt = {}
        if not tgt.get("ok") or not int(tgt.get("dbId", 0) or 0):
            shot = _capture_safe(drv)
            drv.close_popups()
            return {
                "ok": False,
                "skill": "take_order",
                "steps": ["已打开订单列表，但当前市场无待接订单"],
                "data": {"dry_run": dry_run, "before_cash": before_cash},
                "screenshot_b64": shot,
                "message": "当前市场无待接订单（请先确认对应销售市场已开发完成）",
            }

        tgt_db = int(tgt["dbId"])
        tgt_no = str(tgt.get("orderNo") or "")
        tgt_name = str(tgt.get("orderName") or "")
        steps.append(f"已打开「订单」页面，选中目标订单「{tgt_name}」({tgt_no}，DB={tgt_db})")

        drv.js(f"if (typeof OrderMainInfo !== 'undefined') OrderMainInfo.getInstance().show({tgt_db});")
        time.sleep(0.5)
        _unfreeze_dialogs(drv)
        shot = _capture_safe(drv)

        if dry_run:
            return {
                "ok": True,
                "skill": "take_order",
                "steps": steps + ["已保留订单详情界面（未提交接单）"],
                "data": {"dry_run": True, "db_id": tgt_db, "order_no": tgt_no, "client_name": tgt_name, "before_cash": before_cash},
                "screenshot_b64": shot,
                "message": f"已打开订单详情「{tgt_name}」({tgt_no})，未提交接单",
            }

        drv.js("if (typeof OrderMainInfo !== 'undefined') OrderMainInfo.getInstance().onclick({target: {name: 'btn_take'}});")
        toasts: List[str] = []
        new_state = 0
        for _ in range(8):
            time.sleep(0.5)
            toasts.extend(drv.pop_toasts())
            try:
                st_val = drv.js(f"(() => {{ const d = (typeof BusinessUtil !== 'undefined' && BusinessUtil.getOrderDTO) ? BusinessUtil.getOrderDTO({tgt_db}) : null; return d ? Number(d.state || 0) : 0; }})()")
                new_state = int(st_val or 0)
            except Exception:
                new_state = 0
            if new_state >= 1 or any("订单接取成功" in t for t in toasts) or any("失败" in t for t in toasts):
                break

        accepted = new_state >= 1 or any("订单接取成功" in t for t in toasts)
        after_state = before_state
        after_cash = before_cash
        after_active = before_active
        if accepted:
            drv.js("try { if (typeof InvokeCore !== 'undefined') InvokeCore.getInstance().askCompanyInfo(); } catch(e) {}")
            time.sleep(0.45)
            try:
                after_state = read_live_global_state()
                after_cash = float(after_state["company"]["cash"])
                after_active = len([o for o in (after_state.get("orders") or []) if int(o.get("state", 0) or 0) == 1])
            except Exception:
                pass

        shot2 = _capture_safe(drv)
        drv.close_popups()

        if accepted:
            cash_delta = after_cash - before_cash
            if cash_delta > 0:
                steps.append(f"接单成功！「{tgt_name}」({tgt_no}) 状态 0 → {new_state or 1}，现金 ¥{int(before_cash):,} → ¥{int(after_cash):,}（首付 +¥{int(cash_delta):,}）")
                msg = f"接单成功：「{tgt_name}」({tgt_no})，首付到账 +¥{int(cash_delta):,}（当前现金 ¥{int(after_cash):,}）"
            else:
                steps.append(f"接单成功！「{tgt_name}」({tgt_no}) 状态 0 → {new_state or 1}，在手订单 {before_active} → {after_active}")
                msg = f"接单成功：「{tgt_name}」({tgt_no})（当前在手订单 {after_active} 笔）"
            return {
                "ok": True,
                "skill": "take_order",
                "steps": steps,
                "data": {
                    "dry_run": False,
                    "db_id": tgt_db,
                    "order_no": tgt_no,
                    "client_name": tgt_name,
                    "state_before": 0,
                    "state_after": new_state or 1,
                    "before_cash": before_cash,
                    "after_cash": after_cash,
                    "cash_delta": cash_delta,
                    "active_orders_before": before_active,
                    "active_orders_after": after_active,
                    "toasts": toasts,
                },
                "screenshot_b64": shot2,
                "message": msg,
            }

        reason = "；".join(toasts) if toasts else "服务器未返回接单确认（请检查市场预算或订单是否已被其他企业接走）"
        steps.append(f"接单未成功：{reason}")
        return {
            "ok": False,
            "skill": "take_order",
            "steps": steps,
            "data": {"dry_run": False, "db_id": tgt_db, "order_no": tgt_no, "client_name": tgt_name, "before_cash": before_cash, "toasts": toasts},
            "screenshot_b64": shot2,
            "message": f"接单失败：{reason}",
        }


def skill_deliver_order(
    order_no: str = "",
    db_id: int = 0,
    sendtype: int = 0,
    dry_run: bool = True,
) -> Dict[str, Any]:
    """Request outbound shipping on ready B2B order(s) via OrderMainInfo/askOutStore, then complete warehouse delivery."""
    import json as _json
    from core.global_reader import read_live_global_state
    from core.turn_planner import evaluate_live_orders

    before_state = read_live_global_state()
    before_cash = float(before_state["company"]["cash"])
    period = int(before_state["company"].get("period", 1) or 1)
    rem = max(0, 12 - period)
    eff_sendtype = int(sendtype) if int(sendtype or 0) in (1, 2, 3) else (1 if rem >= 3 else (2 if rem >= 2 else 3))
    sendtype_name = {1: "铁路快运", 2: "公路快运", 3: "空运"}.get(eff_sendtype, "铁路快运")

    want_db_id = int(db_id or 0)
    want_order_no = str(order_no or "").strip()

    ranked = evaluate_live_orders(before_state)
    ready_orders = [o for o in ranked if o.get("ready_to_deliver") and not o.get("is_tender")]
    inv_map = {str(k): int(v.get("store", 0) or 0) for k, v in (before_state.get("inventory") or {}).items()}
    steps: List[str] = []

    if dry_run:
        target_db = want_db_id or (int(ready_orders[0].get("db_id", 0) or 0) if ready_orders else 0)
        with LayaDriver() as drv:
            drv.close_popups()
            drv.open_action_panel(3832, wait=0.9)
            _unfreeze_dialogs(drv)
            if target_db > 0:
                drv.js(f"if (typeof OrderMainInfo !== 'undefined') OrderMainInfo.getInstance().show({target_db});")
                time.sleep(0.5)
                _unfreeze_dialogs(drv)
                steps.append(f"已打开可交货订单详情（DB={target_db}，推荐物流：{sendtype_name}）")
            else:
                steps.append("当前暂无可立即交货的现货订单，已打开订单页供核对")
            shot = _capture_safe(drv)
        return {
            "ok": True,
            "skill": "deliver_order",
            "steps": steps,
            "data": {"dry_run": True, "ready_count": len(ready_orders), "sendtype": eff_sendtype, "before_cash": before_cash},
            "screenshot_b64": shot,
            "message": f"交单预览：当前 {len(ready_orders)} 笔现货订单可交货（推荐物流：{sendtype_name}，未提交）",
        }

    # Resolve target active orders (state == 1) in live client
    target_dbs: List[Dict[str, Any]] = []
    if want_db_id > 0 or want_order_no:
        target_dbs.append({"db_id": want_db_id, "order_no": want_order_no})
    elif ready_orders:
        for o in ready_orders:
            target_dbs.append({"db_id": int(o.get("db_id", 0) or 0), "order_no": str(o.get("order_no") or "")})

    toasts: List[str] = []
    applied_orders: List[Dict[str, Any]] = []
    failed_orders: List[Dict[str, Any]] = []
    shot = ""

    with LayaDriver() as drv:
        drv.close_popups()
        drv.install_toast_hook()
        active_raw = drv.js(
            "(() => {"
            " if (typeof BusinessUtil === 'undefined' || !BusinessUtil.getTheOrderList) return '[]';"
            " const list = BusinessUtil.getTheOrderList(-1, [1]) || [];"
            " return JSON.stringify(list.map(o => ({dbId:Number(o.dbId||0), orderNo:String(o.orderNo||''), orderName:String(o.orderName||o.name||''), state:Number(o.state||0), outbound:Number(o.outbound||0), items:o.items||[]})));"
            "})()"
        )
        try:
            active_list = _json.loads(active_raw) if isinstance(active_raw, str) else []
        except Exception:
            active_list = []

        matched: List[Dict[str, Any]] = []
        if target_dbs:
            for t in target_dbs:
                m = next(
                    (x for x in active_list if (t["db_id"] > 0 and x["dbId"] == t["db_id"]) or (t["order_no"] and x["orderNo"] == t["order_no"])),
                    None,
                )
                if m and m not in matched:
                    matched.append(m)
        else:
            # Fallback: check stock cover directly from live active order items
            for x in active_list:
                ok_cov = bool(x.get("items"))
                for it in (x.get("items") or []):
                    parts = str(it).split(",")
                    if len(parts) >= 2:
                        gid = parts[0].strip()
                        qty = int(float(parts[1] or 0))
                        if inv_map.get(gid, 0) < qty:
                            ok_cov = False
                            break
                if ok_cov:
                    matched.append(x)

        if not matched:
            steps.append("当前没有找到可申请出库的在手现货订单")
        for ord_obj in matched:
            odb = int(ord_obj["dbId"])
            ono = str(ord_obj.get("orderNo") or "")
            onm = str(ord_obj.get("orderName") or "")
            if int(ord_obj.get("outbound", 0) or 0) > 0:
                steps.append(f"订单「{onm}」({ono}) 已发起出库申请，直接前往仓库完成交货")
                applied_orders.append({"db_id": odb, "order_no": ono, "client_name": onm, "already_outbound": True})
                continue

            drv.js(f"if (typeof OrderMainInfo !== 'undefined') OrderMainInfo.getInstance().show({odb});")
            time.sleep(0.45)
            _unfreeze_dialogs(drv)
            drv.js(
                "(() => {"
                f" const dbId = {odb}; const sendType = {eff_sendtype};"
                " if (typeof CacheFMarket === 'undefined' || typeof InvokeMarket === 'undefined') return false;"
                " const comOrder = CacheFMarket.getInstance().getOrderDTOByDbId(dbId);"
                " if (!comOrder) return false;"
                " comOrder.sendtype = sendType;"
                " InvokeMarket.getInstance().askOutStore(comOrder);"
                " return true;"
                "})()"
            )
            ok_out = False
            local_toasts: List[str] = []
            for _ in range(6):
                time.sleep(0.5)
                t_now = drv.pop_toasts()
                local_toasts.extend(t_now)
                toasts.extend(t_now)
                ob_val = int(drv.js(
                    f"(() => {{ const d = (typeof CacheFMarket !== 'undefined') ? CacheFMarket.getInstance().getOrderDTOByDbId({odb}) : null; return d ? Number(d.outbound || 0) : 0; }})()"
                ) or 0)
                if ob_val > 0 or any("申请出库成功" in t for t in local_toasts):
                    ok_out = True
                    break
                if any("申请出库失败" in t for t in local_toasts):
                    break

            if ok_out:
                steps.append(f"已为订单「{onm}」({ono}) 申请出库（物流：{sendtype_name}）")
                applied_orders.append({"db_id": odb, "order_no": ono, "client_name": onm, "outbound_ok": True})
            else:
                reason = "；".join(local_toasts) if local_toasts else "未收到出库申请确认"
                steps.append(f"订单「{onm}」({ono}) 申请出库失败：{reason}")
                failed_orders.append({"db_id": odb, "order_no": ono, "client_name": onm, "reason": reason})

        drv.js("try { if (typeof InvokeBusiness !== 'undefined') InvokeBusiness.getInstance().askProductionWareHouseInOut(); } catch(e) {}")
        time.sleep(0.6)
        shot = _capture_safe(drv)
        drv.close_popups()

    # Step 2: Complete warehouse outbound delivery (StoreOutDialog -> 交货 -> 确定)
    wh_res = skill_warehouse_auto(dry_run=False)
    wh_out = int((wh_res.get("data") or {}).get("outbound_done", 0) or 0)
    steps.extend(wh_res.get("steps") or [])

    with LayaDriver() as drv:
        drv.js("try { if (typeof InvokeCore !== 'undefined') InvokeCore.getInstance().askCompanyInfo(); } catch(e) {}")
        time.sleep(0.5)
        if not wh_res.get("screenshot_b64"):
            shot = _capture_safe(drv)
        else:
            shot = wh_res.get("screenshot_b64") or shot

    after_state = read_live_global_state()
    after_cash = float(after_state["company"]["cash"])
    cash_delta = after_cash - before_cash
    ok_flag = bool(applied_orders or wh_out > 0) and (not failed_orders or wh_out > 0)
    if ok_flag:
        if cash_delta > 0:
            msg = f"交单完成！申请出库 {len(applied_orders)} 笔、仓库交货 {wh_out} 笔，回款 +¥{int(cash_delta):,}（当前现金 ¥{int(after_cash):,}）"
        else:
            msg = f"交单完成！申请出库 {len(applied_orders)} 笔、仓库交货 {wh_out} 笔（物流：{sendtype_name}，尾款按到货周期入账）"
    else:
        reason = "；".join(x.get("reason", "") for x in failed_orders) or wh_res.get("message") or "无匹配现货可交货订单"
        msg = f"未能完成交单：{reason}"

    return {
        "ok": ok_flag,
        "skill": "deliver_order",
        "steps": steps,
        "data": {
            "dry_run": False,
            "sendtype": eff_sendtype,
            "sendtype_name": sendtype_name,
            "applied_orders": applied_orders,
            "failed_orders": failed_orders,
            "warehouse_outbound_done": wh_out,
            "before_cash": before_cash,
            "after_cash": after_cash,
            "cash_delta": cash_delta,
            "toasts": toasts,
        },
        "screenshot_b64": shot,
        "message": msg,
    }


def skill_advance_round(dry_run: bool = True) -> Dict[str, Any]:
    """Check pre-settlement safety or advance to next round and verify period increment."""
    from core.global_reader import read_live_global_state

    steps: List[str] = []
    before_state = read_live_global_state()
    before_period = int(before_state["company"]["period"])
    before_cash = float(before_state["company"]["cash"])

    with LayaDriver() as drv:
        drv.close_popups(times=2)
        drv.install_toast_hook()
        steps.append(f"当前：第 {before_period} 个月，现金 ¥{int(before_cash):,}")

        if dry_run:
            return {
                "ok": True, "skill": "advance_round", "steps": steps,
                "data": {"dry_run": True, "period": before_period, "cash": before_cash},
                "screenshot_b64": _capture_safe(drv),
                "message": f"试跑校验通过：当前第 {before_period} 个月，请确认产线与仓库交货后再点推进下个月",
            }

        drv.js("if (typeof InvokeBusiness !== 'undefined' && InvokeBusiness.getInstance().askChangeTime) InvokeBusiness.getInstance().askChangeTime();")
        steps.append("已触发推进下一回合请求，等待服务器结算")
        after_state = before_state
        for _ in range(10):
            time.sleep(0.5)
            try:
                cur = read_live_global_state()
                if int(cur["company"]["period"]) > before_period:
                    after_state = cur
                    break
            except Exception:
                pass
        toasts = drv.pop_toasts()
        after_period = int(after_state["company"]["period"])
        after_cash = float(after_state["company"]["cash"])
        shot = _capture_safe(drv)
        drv.close_popups(times=2)

        if after_period > before_period:
            steps.append(f"已进入第 {after_period} 个月（现金 ¥{int(before_cash):,} → ¥{int(after_cash):,}）")
            return {
                "ok": True,
                "skill": "advance_round",
                "steps": steps,
                "data": {"dry_run": False, "before_period": before_period, "after_period": after_period, "after_cash": after_cash},
                "screenshot_b64": shot,
                "message": f"已进入第 {after_period} 个月（当前现金 ¥{int(after_cash):,}）",
            }
        reason = "；".join(toasts) if toasts else "回合尚未切换（可能仍有确认弹窗或等待中）"
        return {
            "ok": False,
            "skill": "advance_round",
            "steps": steps + [reason],
            "data": {"dry_run": False, "before_period": before_period, "after_period": after_period, "toasts": toasts},
            "screenshot_b64": shot,
            "message": f"未能推进到下个月：{reason}",
        }


def skill_r1_opening(strategy_id: str = "shell_steady", dry_run: bool = True) -> Dict[str, Any]:
    """
    R1 开局半自动/全自动协同引导：
    1) 优先零点击读取实时全局状态 + 前置校验
    2) Dry-Run 输出有序开局动作清单（贷款 -> 扩容 -> 建厂 -> 聘员）
    3) 实操模式下尝试进入对应界面打卡关键入口，遇界面变化立即中止并截图汇报
    """
    from core.global_reader import read_live_global_state
    from core.simulator import make_preset_state
    from core.turn_planner import build_turn_plan

    steps: List[str] = []
    live_state = None
    cdp_err = None
    try:
        live_state = read_live_global_state()
        steps.append(f"已零点击同步实盘全局状态（第 {live_state['company']['period']} 期，现金 ¥{int(live_state['company']['cash']):,}）")
    except Exception as exc:
        cdp_err = str(exc)[:140]
        live_state = make_preset_state("r1_standard")
        steps.append(f"未检测到实盘浏览器窗口（{cdp_err}），已改用标准 R1 沙盒预演清单")

    turn_plan = build_turn_plan(live_state, strategy_id=strategy_id, total_rounds=12)
    r1_checklist = [
        {
            "step": idx + 1,
            "title": a["title"],
            "prereq_ok": a["prereq_ok"],
            "missing": a["missing"],
            "est_cost": a["est_cost"],
        }
        for idx, a in enumerate(turn_plan["actions"])
    ]

    if dry_run or cdp_err:
        return {
            "ok": True,
            "skill": "r1_opening",
            "steps": steps + [f"生成 {len(r1_checklist)} 步开局检查单（预期下期结余安全={'是' if turn_plan['cash_safe_for_next_round'] else '否'}）"],
            "data": {
                "dry_run": True,
                "live_connected": cdp_err is None,
                "strategy_id": strategy_id,
                "checklist": r1_checklist,
            },
            "screenshot_b64": "",
            "message": f"R1 开局试跑完成（路线「{turn_plan['strategy_name']}」），共 {len(r1_checklist)} 步待按序确认",
        }

    # Live execution attempt: verify stage & navigate entry safely without blind risky clicks
    with LayaDriver() as drv:
        drv.close_popups(times=2)
        items = drv.texts(strict=True)
        top = _extract_topbar(items)
        steps.append(f"当前画布顶部栏：{top.get('month_label') or '未知'}，现金 {top.get('cash')}")
        # Try entering 公司管理 / 发展建设 tab to surface upgrade/loan entry cleanly
        nav_ok = drv.tap_text("发展建设", exact=False, wait=1.5) or drv.tap_text("工厂部门", exact=False, wait=1.5)
        if nav_ok:
            steps.append("已定位并切换至经营核心面板，请按右侧清单逐步确认贷款/扩容/开建/聘人")
        else:
            steps.append("未命中自动导航文案，已安全保留现场截图，请手动切换左侧菜单后按清单执行")
        shot = _capture_safe(drv)
        return {
            "ok": True,
            "skill": "r1_opening",
            "steps": steps,
            "data": {
                "dry_run": False,
                "live_connected": True,
                "strategy_id": strategy_id,
                "checklist": r1_checklist,
                "topbar": top,
            },
            "screenshot_b64": shot,
            "message": "R1 实盘安全导航完成（涉及贷款合同与建线资金扣款保留人工终审点击）",
        }


def skill_apply_loan(
    loan_type: str = "创业",
    amount: int = 300000,
    months: int = 15,
    dry_run: bool = True,
) -> Dict[str, Any]:
    """Open CompanyPage Loan tab (3808), fill 万元 & months cleanly, validate limit, and optionally apply."""
    import json as _json
    from core.global_reader import read_live_global_state

    # CRITICAL FIX: game UtilLoan.dealLoanSure multiplies txt_input_loan.text by 10000!
    raw_amt = int(amount or 0)
    amount_wan = max(1, int(round(raw_amt / 10000))) if raw_amt >= 1000 else max(1, raw_amt)

    idx_map = {"创业": 0, "商业": 1, "临时": 2, "救助": 3}
    loan_idx = next((v for k, v in idx_map.items() if k in str(loan_type)), 0)
    type_cn = {0: "创业", 1: "商业", 2: "临时", 3: "救助"}[loan_idx]

    steps: List[str] = []
    before_state = read_live_global_state()
    before_cash = float(before_state["company"]["cash"])

    with LayaDriver() as drv:
        drv.close_popups()
        drv.open_action_panel(3808, wait=0.9)
        _unfreeze_dialogs(drv)

        # Ensure loan tab is active via UtilLoan + check live max_loan / max_time
        meta_raw = drv.js(
            "(() => {"
            " if (typeof CompanyPage === 'undefined') return JSON.stringify({ok:false});"
            " const cp = CompanyPage.getInstance();"
            " if (!cp || !cp.util_loan) return JSON.stringify({ok:false});"
            f" const idx = {loan_idx};"
            " try { cp.setTabByUiType(UIType.BANK_LOAN); } catch(e) {}"
            " const ul = cp.util_loan;"
            " try { ul.setFocusType(0); } catch(e) {}"
            " if (ul.radio_type) { ul.radio_type.selectedIndex = idx; }"
            " try { ul.setFocusLoan(idx); } catch(e) {}"
            " return JSON.stringify({ok:true, max_loan: ul.max_loan || 0, max_time: ul.max_time || 15, period: typeof Global !== 'undefined' ? Global.cur_period : 1});"
            "})()"
        )
        try:
            meta = _json.loads(meta_raw) if isinstance(meta_raw, str) else {}
        except Exception:
            meta = {}
        if not meta.get("ok"):
            return {
                "ok": False, "skill": "apply_loan", "steps": ["未能打开银行借贷面板"],
                "data": {}, "screenshot_b64": _capture_safe(drv),
                "message": "打开贷款面板失败，请先刷新游戏或手动关闭弹窗",
            }

        max_loan_wan = int(meta.get("max_loan", 0) or 0)
        max_time = int(meta.get("max_time", 15) or 15)
        eff_months = max(1, min(int(months or max_time), max_time))
        steps.append(f"已打开「银行借贷」→ {type_cn}贷款（当前可贷上限 {max_loan_wan} 万元 / 最长 {max_time} 个月）")

        if loan_idx != 3 and amount_wan > max_loan_wan:
            shot = _capture_safe(drv)
            return {
                "ok": False,
                "skill": "apply_loan",
                "steps": steps + [f"申请金额 {amount_wan} 万元（¥{amount_wan*10000:,}）超出当前可贷上限 {max_loan_wan} 万元"],
                "data": {"before_cash": before_cash, "max_loan_wan": max_loan_wan, "max_time": max_time, "requested_wan": amount_wan, "loan_type": type_cn, "months": eff_months},
                "screenshot_b64": shot,
                "message": f"当前最多可贷 {max_loan_wan} 万元（你申请 {amount_wan} 万元超出了当前剩余可贷额度）",
            }

        fill_raw = drv.js(
            "(() => {"
            " const ul = CompanyPage.getInstance().util_loan;"
            " const il = ul.box_loan_1.getChildByName('txt_input_loan');"
            " const it = ul.box_loan_1.getChildByName('txt_input_time');"
            f" il.text = '{amount_wan}'; it.text = '{eff_months}';"
            " try { il.event(Laya.Event.INPUT, {target: il}); il.event(Laya.Event.CHANGE, {target: il}); } catch(e) {}"
            " try { it.event(Laya.Event.INPUT, {target: it}); it.event(Laya.Event.CHANGE, {target: it}); } catch(e) {}"
            " return JSON.stringify({loan_txt: il.text, time_txt: it.text});"
            "})()"
        )
        time.sleep(0.35)
        # Re-read after onEnterframe (runs every 200ms) to verify exact entered numbers
        readback_raw = drv.js(
            "(() => {"
            " const ul = CompanyPage.getInstance().util_loan;"
            " const il = ul.box_loan_1.getChildByName('txt_input_loan');"
            " const it = ul.box_loan_1.getChildByName('txt_input_time');"
            " return JSON.stringify({loan_txt: il ? il.text : '', time_txt: it ? it.text : ''});"
            "})()"
        )
        try:
            rb = _json.loads(readback_raw) if isinstance(readback_raw, str) else {}
        except Exception:
            rb = {}
        steps.append(f"已填入金额 {rb.get('loan_txt', amount_wan)} 万元（¥{amount_wan * 10000:,}）与期限 {rb.get('time_txt', eff_months)} 个月")

        if dry_run:
            return {
                "ok": True,
                "skill": "apply_loan",
                "steps": steps,
                "data": {"dry_run": True, "loan_type": type_cn, "amount_wan": amount_wan, "amount": amount_wan * 10000, "months": eff_months, "max_loan_wan": max_loan_wan, "loan_txt": rb.get("loan_txt"), "time_txt": rb.get("time_txt")},
                "screenshot_b64": _capture_safe(drv),
                "message": f"已打开借贷界面并预填好（未提交，保留画面）：{type_cn}贷 {amount_wan} 万元（¥{amount_wan*10000:,}）/ {eff_months} 个月",
            }

        clicked = drv.click_laya_node_by_name("btn_sure", exact=True, nth=0, wait=1.1)
        time.sleep(0.8)
        toasts = drv.pop_toasts()
        after_state = read_live_global_state()
        after_cash = float(after_state["company"]["cash"])
        shot = _capture_safe(drv)
        drv.close_popups()

        if after_cash > before_cash or len(after_state["loans"]["active"]) > len(before_state["loans"]["active"]):
            got = int(after_cash - before_cash) if after_cash > before_cash else amount_wan * 10000
            steps.append(f"贷款到账确认！现金 ¥{int(before_cash):,} → ¥{int(after_cash):,}")
            return {
                "ok": True,
                "skill": "apply_loan",
                "steps": steps,
                "data": {"before_cash": before_cash, "after_cash": after_cash, "amount_wan": amount_wan, "months": eff_months, "toasts": toasts},
                "screenshot_b64": shot,
                "message": f"成功申请{type_cn}贷款 {amount_wan} 万元（实际到账 ¥{got:,}，当前现金 ¥{int(after_cash):,}）",
            }
        reason = "；".join(toasts) if toasts else "可能条件未满足或当月不在开放窗口"
        steps.append(f"已点确认(clicked={clicked})但游戏现金未变化（¥{int(before_cash):,}）：{reason}")
        return {
            "ok": False,
            "skill": "apply_loan",
            "steps": steps,
            "data": {"before_cash": before_cash, "after_cash": after_cash, "max_loan_wan": max_loan_wan, "max_time": max_time, "toasts": toasts},
            "screenshot_b64": shot,
            "message": f"未能完成贷款：{reason}",
        }


def skill_company_expand(target_level: int = 2, dry_run: bool = True) -> Dict[str, Any]:
    """Open CompanyPage info tab (3808 -> COMPANY) and optionally execute company level upgrade (btn_extend)."""
    from core.global_reader import read_live_global_state

    steps: List[str] = []
    before_state = read_live_global_state()
    before_lv = int(before_state["company"]["level"])

    with LayaDriver() as drv:
        drv.close_popups()
        drv.open_action_panel(3808, wait=0.9)
        drv.js(
            "(() => {"
            " if (typeof CompanyPage !== 'undefined' && typeof UIType !== 'undefined') {"
            "   CompanyPage.getInstance().setTabByUiType(UIType.COMPANY);"
            " }"
            "})()"
        )
        time.sleep(0.45)
        _unfreeze_dialogs(drv)
        if not drv.find_nodes_by_name("btn_extend", exact=True):
            return {"ok": False, "skill": "company_expand", "steps": ["未能切换到「公司信息」升级页面"], "data": {}, "screenshot_b64": _capture_safe(drv), "message": "未检测到公司升级按钮"}
        steps.append(f"已打开「公司信息 / 升级」页（当前 Lv.{before_lv} → 目标 Lv.{target_level}）")

        if dry_run:
            return {
                "ok": True, "skill": "company_expand", "steps": steps,
                "data": {"dry_run": True, "target_level": target_level, "current_level": before_lv},
                "screenshot_b64": _capture_safe(drv),
                "message": f"已打开公司升级界面（当前 Lv.{before_lv}，保留画面未关闭）",
            }

        drv.click_laya_node_by_name("btn_extend", exact=True, wait=1.0)
        time.sleep(0.8)
        toasts = drv.pop_toasts()
        after_state = read_live_global_state()
        after_lv = int(after_state["company"]["level"])
        shot = _capture_safe(drv)
        drv.close_popups()

        if after_lv > before_lv:
            steps.append(f"公司升级成功！Lv.{before_lv} → Lv.{after_lv}（库容 {after_state['company']['warehouse_capacity']}，车间 {after_state['company']['max_workshops']} 个）")
            return {
                "ok": True, "skill": "company_expand", "steps": steps,
                "data": {"before_level": before_lv, "after_level": after_lv, "after_cash": after_state["company"]["cash"], "toasts": toasts},
                "screenshot_b64": shot,
                "message": f"已成功将公司升级至 Lv.{after_lv}（当前现金 ¥{int(after_state['company']['cash']):,}）！",
            }
        reason = "；".join(toasts) if toasts else "请核对资金/声誉/3年订单等前置条件"
        steps.append(f"未能升级：{reason}")
        return {
            "ok": False, "skill": "company_expand", "steps": steps,
            "data": {"before_level": before_lv, "after_level": after_lv, "toasts": toasts},
            "screenshot_b64": shot,
            "message": f"未能完成升级（仍为 Lv.{after_lv}）：{reason}",
        }


def skill_build_equipment(equipment_name: str = "大型外壳加工线", workshop_id: int = 1, dry_run: bool = True) -> Dict[str, Any]:
    """Open ProductManagerPage (3817) -> EquipmentBuyDialog, select equipment, and optionally buy & build."""
    import json as _json
    from core.global_reader import read_live_global_state

    steps: List[str] = []
    before_state = read_live_global_state()
    ws_before = next((w for w in before_state["workshops"] if int(w["workshop_id"]) == int(workshop_id)), {})

    with LayaDriver() as drv:
        drv.close_popups()
        drv.open_action_panel(3817, wait=0.9)
        drv.js(f"if (typeof ProductManagerPage !== 'undefined') ProductManagerPage.getInstance().setFocuseLine({int(workshop_id)}, true);")
        time.sleep(0.35)
        if not drv.click_laya_node_by_name("btn_create", exact=True, wait=0.9):
            toasts = drv.pop_toasts()
            reason = "；".join(toasts) if toasts else f"车间{workshop_id}未开放或已有设备"
            return {"ok": False, "skill": "build_equipment", "steps": [reason], "data": {"toasts": toasts}, "screenshot_b64": _capture_safe(drv), "message": f"无法打开车间{workshop_id}搭建设备弹窗：{reason}"}

        sel_name = drv.js(
            "(() => {"
            f" const want = {_json.dumps(equipment_name)};"
            " const w = (n, d) => { if (d > 14) return ''; for (let i = 0; i < (n.numChildren || 0); i++) {"
            "   const k = n.getChildAt(i);"
            "   if (k.constructor && k.constructor.name === 'EquipmentBuyDialog' && k._ui && k._ui.list) {"
            "     const arr = k._ui.list.array || [];"
            "     const idx = arr.findIndex(x => String(x.name || '').indexOf(want) >= 0);"
            "     if (idx >= 0) { k._ui.list.selectedIndex = idx; if (k.onselectHnalder) k.onselectHnalder(); return String(arr[idx].name || want); }"
            "     return arr[0] ? String(arr[0].name || '') : '';"
            "   }"
            "   const r = w(k, d + 1); if (r) return r;"
            " } return ''; }; return w(Laya.stage, 0);"
            "})()"
        )
        _unfreeze_dialogs(drv)
        steps.append(f"已打开车间{workshop_id}「搭建设备」列表并选中「{sel_name or equipment_name}」")

        if dry_run:
            return {
                "ok": True, "skill": "build_equipment", "steps": steps,
                "data": {"dry_run": True, "equipment_name": sel_name or equipment_name, "workshop_id": workshop_id},
                "screenshot_b64": _capture_safe(drv),
                "message": f"已打开搭建设备界面并选中「{sel_name or equipment_name}」（保留画面未购买）",
            }

        drv.click_laya_node_by_name("btn_buy", exact=True, wait=1.0)
        drv.js(
            "(() => {"
            " if (typeof EquipmentBuyDialog !== 'undefined') {"
            "   const d = EquipmentBuyDialog.getInstance();"
            "   if (d && d.visible) { try { d.hide(); d.dealBuyEquipmentLine(); } catch(e) {} }"
            " }"
            "})()"
        )
        time.sleep(0.9)
        toasts = drv.pop_toasts()
        after_state = read_live_global_state()
        ws_after = next((w for w in after_state["workshops"] if int(w["workshop_id"]) == int(workshop_id)), {})
        shot = _capture_safe(drv)
        drv.close_popups()

        if int(ws_after.get("state", 0) or 0) != 0 and ws_after.get("equipment_id"):
            steps.append(f"建线成功！车间{workshop_id} 状态：{ws_before.get('state_label')} → {ws_after.get('state_label')}（{ws_after.get('equipment_name')}）")
            return {
                "ok": True, "skill": "build_equipment", "steps": steps,
                "data": {"workshop_after": ws_after, "after_cash": after_state["company"]["cash"], "toasts": toasts},
                "screenshot_b64": shot,
                "message": f"成功在车间{workshop_id}开建「{ws_after.get('equipment_name')}」（余额 ¥{int(after_state['company']['cash']):,}）",
            }
        reason = "；".join(toasts) if toasts else "可能资金不足或研发前置未完成"
        steps.append(f"建线未成功：{reason}")
        return {
            "ok": False, "skill": "build_equipment", "steps": steps,
            "data": {"workshop_after": ws_after, "toasts": toasts},
            "screenshot_b64": shot,
            "message": f"未能购买「{equipment_name}」：{reason}",
        }


def skill_hire_staff(roles: Optional[Dict[str, int]] = None, dry_run: bool = True) -> Dict[str, Any]:
    """Open CompanyPage HR tab (3803) and hire each department count directly via HumanDialog."""
    from core.global_reader import read_live_global_state

    target_roles = roles or {"研发": 1}
    steps: List[str] = []
    before_state = read_live_global_state()
    before_pend = int(before_state["staff"]["total_pending"])
    before_cash = float(before_state["company"]["cash"])

    with LayaDriver() as drv:
        drv.close_popups()
        drv.open_action_panel(3803, wait=0.9)
        _unfreeze_dialogs(drv)
        steps.append(f"已打开「人力资源」招聘面板（计划聘请：{target_roles}）")

        if dry_run:
            return {
                "ok": True, "skill": "hire_staff", "steps": steps,
                "data": {"dry_run": True, "roles": target_roles},
                "screenshot_b64": _capture_safe(drv),
                "message": f"已打开人力资源界面（保留画面未提交）：建议聘请 {target_roles}",
            }

        role_id_map = {"销售": 1, "研发": 3, "电商": 4, "生产": 5}
        dept_map = {1: "销售部", 3: "研发部", 4: "电商部", 5: "生产部"}
        toasts: List[str] = []
        for rname, cnt in target_roles.items():
            cnt_i = max(1, int(cnt or 1))
            job_id = next((jid for kw, jid in role_id_map.items() if kw in str(rname)), 0)
            if not job_id:
                steps.append(f"未识别岗位类型：{rname}")
                continue
            dept_kw = dept_map[job_id]
            dlg_ok = drv.js(
                "(() => {"
                " if (typeof HumanDialog === 'undefined') return 'no_cls';"
                " const hd = HumanDialog.getInstance();"
                f" hd.setType(0, {job_id});"
                f" hd.setInputNum({cnt_i});"
                " if (!hd._ui || !hd._ui.btn_sure) return 'no_btn';"
                " hd.onClick({target: hd._ui.btn_sure});"
                " return 'ok';"
                "})()"
            )
            time.sleep(0.65)
            t_now = drv.pop_toasts()
            toasts.extend(t_now)
            if t_now:
                steps.append(f"提交招聘「{dept_kw} × {cnt_i}人」触发提示：{'; '.join(t_now)}")
            elif dlg_ok == "ok":
                steps.append(f"已提交招聘「{dept_kw} × {cnt_i}人」（下个月到岗）")
            else:
                steps.append(f"招聘弹窗异常({dlg_ok})：{dept_kw}")

        time.sleep(0.6)
        after_state = read_live_global_state()
        after_pend = int(after_state["staff"]["total_pending"])
        after_cash = float(after_state["company"]["cash"])
        shot = _capture_safe(drv)
        drv.close_popups()

        if after_pend > before_pend or after_cash < before_cash:
            return {
                "ok": True, "skill": "hire_staff", "steps": steps,
                "data": {"pending_before": before_pend, "pending_after": after_pend, "before_cash": before_cash, "after_cash": after_cash, "toasts": toasts},
                "screenshot_b64": shot,
                "message": f"招聘成功！下期到岗待命人数 {before_pend} → {after_pend}（当前现金 ¥{int(after_cash):,}）",
            }
        reason = "；".join(toasts) if toasts else f"可能超出当前公司编制上限({after_state['company']['max_staff']}人)或现金不足"
        steps.append(f"未能完成招聘：{reason}")
        return {
            "ok": False, "skill": "hire_staff", "steps": steps,
            "data": {"pending_before": before_pend, "pending_after": after_pend, "toasts": toasts},
            "screenshot_b64": shot,
            "message": f"未能完成招聘：{reason}",
        }


def skill_dev_and_market(
    skills: Optional[List[str]] = None,
    markets: Optional[List[str]] = None,
    dry_run: bool = True,
) -> Dict[str, Any]:
    """Open MarketPage (3831) and/or R&D/Certificate tab (3807) and optionally start research/market development."""
    import json as _json
    from core.global_reader import load_rules_db, read_live_global_state

    sk_list = skills or []
    mk_list = markets or []
    steps: List[str] = []
    before_state = read_live_global_state()
    db = load_rules_db()
    toasts: List[str] = []

    with LayaDriver() as drv:
        drv.close_popups()
        drv.install_toast_hook()
        if mk_list:
            drv.open_action_panel(3831, wait=0.9)
            _unfreeze_dialogs(drv)
            want_m_name = mk_list[0]
            mid = next((m["id"] for m in db.get("markets", []) if want_m_name in m["name"] or m["name"] in want_m_name), None)
            if mid:
                drv.js(f"if (typeof MarketPage !== 'undefined') MarketPage.getInstance().setFocusMarket({int(mid)});")
                time.sleep(0.4)
            steps.append(f"已打开「市场」面板并定位「{want_m_name}」")
            if not dry_run:
                btn_res = drv.js(
                    "(() => {"
                    " if (typeof MarketPage === 'undefined') return 'no_page';"
                    " const mp = MarketPage.getInstance();"
                    " if (!mp || !mp._ui || !mp._ui.btn_tool) return 'no_btn';"
                    " const lbl = String(mp._ui.btn_tool.label || '');"
                    " if (lbl === '开发市场') { mp.dealStartDevelop(); return 'triggered_develop'; }"
                    " return 'already_open:' + lbl;"
                    "})()"
                )
                if btn_res == "triggered_develop":
                    # MarketPage.dealStartDevelop uses timer.once(500ms) -> InvokeMarket.askDevelopMarket
                    for _ in range(5):
                        time.sleep(0.5)
                        toasts.extend(drv.pop_toasts())
                        if toasts:
                            break
                        try:
                            cur_s = read_live_global_state()
                            if _markets_changed(before_state.get("markets"), cur_s.get("markets")) or float(cur_s["company"]["cash"]) < float(before_state["company"]["cash"]):
                                break
                        except Exception:
                            pass
                    steps.append(f"已触发开发市场「{want_m_name}」请求（含500ms客户端校验延时）")
                else:
                    steps.append(f"该市场当前无需开发（按钮状态：{btn_res}）")
                toasts.extend(drv.pop_toasts())
                if sk_list:
                    drv.close_popups()

        if sk_list and (not mk_list or not dry_run):
            dev_tree = db.get("development_tree", {})
            for sk_name in sk_list:
                sk_meta = next((v for v in dev_tree.values() if sk_name in v.get("name", "") or v.get("name", "") in sk_name), None)
                is_cert = bool(sk_meta and (sk_meta.get("type_code") == 2 or sk_meta.get("kind") == "资质证书"))
                drv.open_action_panel(3807, wait=0.9)
                if is_cert:
                    drv.js("if (typeof CompanyPage !== 'undefined' && typeof UIType !== 'undefined') CompanyPage.getInstance().setTabByUiType(UIType.CERTIFICATE);")
                    time.sleep(0.4)
                _unfreeze_dialogs(drv)
                steps.append(f"已打开「{'资质认证' if is_cert else '新品研发'}」面板（目标：{sk_name}）")
                if not dry_run:
                    sk_id_num = int(sk_meta["id"]) if sk_meta and str(sk_meta.get("id", "")).isdigit() else 0
                    hit_dev = drv.js(
                        "(() => {"
                        f" const skId = {sk_id_num}; const want = {_json.dumps(sk_name)};"
                        " if (skId && typeof BusinessUtil !== 'undefined' && typeof InvokeBusiness !== 'undefined') {"
                        "   if (BusinessUtil.checkEnableDevelopSkill(skId)) {"
                        "     InvokeBusiness.getInstance().askDevelopStart(skId);"
                        "     return 'invoked:' + skId;"
                        "   }"
                        "   return 'blocked_by_rule';"
                        " }"
                        " const vis = (n) => { let p = n; while (p) { if (p.visible === false) return false; p = p.parent; } return true; };"
                        " let boxPos = null; const devs = [];"
                        " const walk = (n, d) => { if (d > 22) return; for (let i = 0; i < (n.numChildren || 0); i++) {"
                        "   const k = n.getChildAt(i); if (!vis(k)) continue;"
                        "   const tx = String(k.text || '');"
                        "   if (tx.indexOf(want) >= 0) { boxPos = k.localToGlobal(new Laya.Point(0, 0)); }"
                        "   if (k.name === 'btn_dev') { const gp = k.localToGlobal(new Laya.Point(0, 0)); devs.push({k, x: gp.x, y: gp.y}); }"
                        "   walk(k, d + 1);"
                        " } }; walk(Laya.stage, 0);"
                        " if (!boxPos || !devs.length) return 'not_found';"
                        " devs.sort((a,b) => Math.hypot(a.x - boxPos.x, a.y - boxPos.y) - Math.hypot(b.x - boxPos.x, b.y - boxPos.y));"
                        " const node = devs[0].k; let p = node;"
                        " while (p) { try { if (typeof p.event === 'function') p.event(Laya.Event.CLICK, {target: node, currentTarget: p}); } catch(e) {} p = p.parent; }"
                        " return 'clicked';"
                        "})()"
                    )
                    time.sleep(0.8)
                    toasts.extend(drv.pop_toasts())
                    steps.append(f"研发立项操作结果({sk_name})：{hit_dev}")

        shot = _capture_safe(drv)
        if dry_run:
            return {
                "ok": True, "skill": "dev_and_market", "steps": steps or ["已导航到研发/市场面板"],
                "data": {"dry_run": True, "skills": sk_list, "markets": mk_list},
                "screenshot_b64": shot,
                "message": f"已打开{'市场' if mk_list else '研发'}界面（保留画面未提交）",
            }

        time.sleep(0.5)
        after_state = read_live_global_state()
        drv.close_popups()
        cash_diff = float(before_state["company"]["cash"]) - float(after_state["company"]["cash"])
        mkt_changed = _markets_changed(before_state.get("markets"), after_state.get("markets"))
        rd_changed = (
            before_state.get("skills") != after_state.get("skills")
            or before_state.get("completed_skill_ids") != after_state.get("completed_skill_ids")
            or int(before_state["company"].get("completed_tech_count", 0) or 0) != int(after_state["company"].get("completed_tech_count", 0) or 0)
        )
        ok_flag = (cash_diff > 0) or mkt_changed or rd_changed
        if toasts and not ok_flag:
            steps.append(f"游戏提示：{'; '.join(toasts)}")
        msg = (
            f"研发/市场操作已执行，扣费 ¥{int(cash_diff):,}（当前现金 ¥{int(after_state['company']['cash']):,}）"
            if ok_flag
            else f"未能立项/开发：{'；'.join(toasts) if toasts else '请检查对应研发/销售人手或前置技能是否已到位'}"
        )
        return {
            "ok": ok_flag,
            "skill": "dev_and_market",
            "steps": steps,
            "data": {"dry_run": False, "skills": sk_list, "markets": mk_list, "after_cash": after_state["company"]["cash"], "toasts": toasts},
            "screenshot_b64": shot,
            "message": msg,
        }



def run_action_skill(
    skill_name: str,
    params: Optional[Dict[str, Any]] = None,
    dry_run: bool = True,
) -> Dict[str, Any]:
    """Unified safe dispatcher for executing or opening panels for any turn action skill."""
    from .laya_driver import check_cdp_status

    p = params or {}
    cdp = check_cdp_status()
    if not cdp.get("connected") or not cdp.get("sim_found"):
        mode_txt = "操作指引" if dry_run else "等待连接游戏"
        res = {
            "ok": True,
            "skill": skill_name,
            "live_connected": False,
            "steps": [
                f"当前未检测到正在运行的模拟经营网页（{cdp.get('message', '未连接')}）",
                f"本步骤技能：{skill_name}，推荐参数：{p or '默认'}",
                "请先用 start_edge_debug.bat 登录进游戏企业主画面后再试。",
            ],
            "data": {"dry_run": True, "live_connected": False, "params": p},
            "screenshot_b64": "",
            "message": f"{mode_txt}：未连上游戏网页，已列出参数（未改动界面）",
        }
        _record_action_log(skill_name, p, dry_run, res)
        return res

    if not dry_run:
        ws_disconnected = False
        try:
            with LayaDriver() as drv:
                ws_disconnected = bool(drv.js(
                    "(() => (typeof FzClient !== 'undefined' && FzClient.getInstance && FzClient.getInstance().connected === false))()"
                ))
        except Exception:
            ws_disconnected = False
        if ws_disconnected:
            res = {
                "ok": False,
                "skill": skill_name,
                "live_connected": False,
                "steps": [
                    "预检发现游戏客户端与服务器连接已断开（FzClient.connected=false）",
                    "请先在游戏窗口中刷新页面或重新登录后，再重试自动执行。",
                ],
                "data": {"dry_run": False, "live_connected": False, "ws_disconnected": True, "params": p},
                "screenshot_b64": "",
                "message": "游戏与服务器连接已断开，请先在游戏窗口中刷新或重新登录后再执行",
            }
            _record_action_log(skill_name, p, dry_run, res)
            return res

    try:
        if skill_name == "skill_warehouse_auto":
            res = {**skill_warehouse_auto(dry_run=dry_run, leave_open=dry_run), "live_connected": True}
        elif skill_name == "skill_apply_loan":
            res = {
                **skill_apply_loan(
                    loan_type=str(p.get("loan_type", "创业")),
                    amount=int(p.get("amount", 300000) or 300000),
                    months=int(p.get("months", 15) or 15),
                    dry_run=dry_run,
                ),
                "live_connected": True,
            }
        elif skill_name == "skill_company_expand":
            res = {
                **skill_company_expand(target_level=int(p.get("target_level", 2) or 2), dry_run=dry_run),
                "live_connected": True,
            }
        elif skill_name == "skill_build_equipment":
            res = {
                **skill_build_equipment(
                    equipment_name=str(p.get("equipment_name", "大型外壳加工线")),
                    workshop_id=int(p.get("workshop_id", 1) or 1),
                    dry_run=dry_run,
                ),
                "live_connected": True,
            }
        elif skill_name == "skill_hire_staff":
            res = {**skill_hire_staff(roles=p.get("roles"), dry_run=dry_run), "live_connected": True}
        elif skill_name == "skill_dev_and_market":
            res = {
                **skill_dev_and_market(skills=p.get("skills"), markets=p.get("markets"), dry_run=dry_run),
                "live_connected": True,
            }
        elif skill_name == "skill_purchase_materials":
            res = {
                **skill_purchase_materials(
                    supplier=str(p.get("supplier", "隆鑫")),
                    plastic_qty=int(p.get("plastic_qty", 0) or 0),
                    alloy_qty=int(p.get("alloy_qty", 0) or 0),
                    transport=str(p.get("transport", "铁路")),
                    items=p.get("items"),
                    dry_run=dry_run,
                ),
                "live_connected": True,
            }
        elif skill_name == "skill_production_plan":
            res = {
                **skill_production_plan(
                    product=str(p.get("product", "圆形外壳")),
                    qty=int(p.get("qty", 1125) or 1125),
                    line_name=str(p.get("line_name", "生产线1")),
                    dry_run=dry_run,
                ),
                "live_connected": True,
            }
        elif skill_name == "skill_scan_market":
            res = {**skill_scan_market(), "live_connected": True}
        elif skill_name == "skill_take_order":
            res = {
                **skill_take_order(
                    order_no=str(p.get("order_no", "") or ""),
                    db_id=int(p.get("db_id", 0) or 0),
                    client_name=str(p.get("client_name", "") or ""),
                    dry_run=dry_run,
                ),
                "live_connected": True,
            }
        elif skill_name == "skill_deliver_order":
            res = {
                **skill_deliver_order(
                    order_no=str(p.get("order_no", "") or ""),
                    db_id=int(p.get("db_id", 0) or 0),
                    sendtype=int(p.get("sendtype", 0) or 0),
                    dry_run=dry_run,
                ),
                "live_connected": True,
            }
        elif skill_name == "skill_r1_opening":
            res = {**skill_r1_opening(strategy_id=str(p.get("strategy_id", "shell_steady")), dry_run=dry_run), "live_connected": True}
        elif skill_name == "skill_advance_round":
            res = {**skill_advance_round(dry_run=dry_run), "live_connected": True}
        else:
            res = {
                "ok": False,
                "skill": skill_name,
                "live_connected": True,
                "steps": [f"未识别的自动化技能：{skill_name}"],
                "data": {"params": p},
                "screenshot_b64": "",
                "message": f"暂不支持自动执行 {skill_name}，请按动作卡提示在游戏内确认",
            }
    except Exception as exc:
        res = {
            "ok": False,
            "skill": skill_name,
            "live_connected": True,
            "steps": [f"执行 {skill_name} 时画面状态不符合预期，已安全中止：{str(exc)[:140]}"],
            "data": {"params": p},
            "screenshot_b64": "",
            "message": f"自动操作已安全中断，请先关闭游戏内多余弹窗后再试：{str(exc)[:100]}",
        }
    _record_action_log(skill_name, p, dry_run, res)
    return res


def skill_auto_turn(turn_plan: Dict[str, Any], dry_run: bool = True) -> Dict[str, Any]:
    """
    一键自动执行/预览本月所有已满足前置的动作：
    - dry_run=True：纯零点击秒级返回预览清单，绝不触发游戏画面闪现
    - dry_run=False：按顺序在实盘逐一执行并回读最新资产校验
    """
    from .laya_driver import check_cdp_status

    actions = turn_plan.get("actions") or []
    period = int(turn_plan.get("period", 1) or 1)
    exec_order = ["deliver_orders", "warehouse_ops", "loan", "company_expand", "build_equipment", "staffing", "dev_and_market", "take_order", "procurement", "production"]
    auto_cards = [
        a for cat in exec_order for a in actions
        if a.get("category") == cat
        and a.get("action_tier", "must") != "optional"
        and a.get("rpa_skill")
        and a.get("prereq_ok", True)
    ]
    optional_cards = [a for a in actions if a.get("action_tier") == "optional"]
    blocked_cards = [
        a for a in actions
        if a.get("action_tier", "must") != "optional"
        and (not a.get("prereq_ok", True) or not a.get("rpa_skill"))
    ]

    cdp = check_cdp_status()
    live_ready = bool(cdp.get("connected") and cdp.get("sim_found"))
    steps: List[str] = [
        f"第 {period} 个月执行计划：共 {len(auto_cards)} 项必做可自动执行，{len(optional_cards)} 项选做（默认跳过），{len(blocked_cards)} 项条件未满足或待确认"
    ]

    for idx, ac in enumerate(auto_cards, 1):
        steps.append(f"[可自动 #{idx}] {ac['title']} | 路径: {ac.get('guide_path') or '-'} | 参数: {ac.get('rpa_params') or '{}'}")
    for idx, oc in enumerate(optional_cards, 1):
        rw = oc.get("risk_warning") or "请评估现金流与交期风险后再手动决定"
        steps.append(f"[选做跳过 #{idx}] {oc['title']}（风险提示：{rw}；确认风险后请单独点击该卡片的 AI 自动执行）")
    for idx, bc in enumerate(blocked_cards, 1):
        miss = f"（缺前置：{'、'.join(bc.get('missing', []))}）" if bc.get("missing") else ""
        steps.append(f"[暂跳过 #{idx}] {bc['title']}{miss}")

    if dry_run or not live_ready:
        hint = "如需现在直接自动操作游戏，请点绿色「一键全自动执行本月」按钮（仅执行必做项，选做项需单独点选）。" if live_ready else "未检测到运行中的游戏页面，请先通过 start_edge_debug.bat 登录游戏。"
        steps.append(hint)
        return {
            "ok": True,
            "skill": "auto_turn",
            "live_connected": live_ready,
            "steps": steps,
            "data": {
                "dry_run": True,
                "live_connected": live_ready,
                "auto_count": len(auto_cards),
                "optional_count": len(optional_cards),
                "blocked_count": len(blocked_cards),
                "auto_cards": [a["title"] for a in auto_cards],
            },
            "screenshot_b64": "",
            "message": f"第 {period} 个月预览就绪：共 {len(auto_cards)} 项必做可自动执行、{len(optional_cards)} 项选做已默认跳过（零点击预览，未操作游戏界面）",
        }

    # Live execution: NO dummy warehouse fallback! Only execute real planned cards.
    if not auto_cards:
        return {
            "ok": True,
            "skill": "auto_turn",
            "live_connected": True,
            "steps": steps,
            "data": {"dry_run": False, "live_connected": True, "auto_count": 0, "optional_count": len(optional_cards), "results": []},
            "screenshot_b64": "",
            "message": f"第 {period} 个月暂无满足条件的必做可自动项（{len(optional_cards)} 项选做已默认跳过，如有需要请阅读风险提示后单独点击执行）",
        }

    last_shot = ""
    results_summary = []
    for idx, ac in enumerate(auto_cards, 1):
        res = run_action_skill(ac["rpa_skill"], ac.get("rpa_params"), dry_run=False)
        if res.get("screenshot_b64"):
            last_shot = res["screenshot_b64"]
        results_summary.append({"title": ac["title"], "ok": res.get("ok"), "message": res.get("message")})
        steps.append(f"[已执行 #{idx}] {ac['title']} -> {'成功' if res.get('ok') else '中断'}：{res.get('message')}")
        if not res.get("ok"):
            return {
                "ok": False,
                "skill": "auto_turn",
                "live_connected": True,
                "steps": steps,
                "data": {"dry_run": False, "results": results_summary},
                "screenshot_b64": last_shot,
                "message": f"自动执行在第 {idx} 步（{ac['title']}）暂停：{res.get('message')}",
            }

    return {
        "ok": True,
        "skill": "auto_turn",
        "live_connected": True,
        "steps": steps,
        "data": {"dry_run": False, "live_connected": True, "auto_count": len(auto_cards), "results": results_summary},
        "screenshot_b64": last_shot,
        "message": f"第 {period} 个月 {len(auto_cards)} 项动作已全部自动执行完毕，正在同步最新状态",
    }
