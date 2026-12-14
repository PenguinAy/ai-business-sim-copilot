# -*- coding: utf-8 -*-
"""Adaptive LayaAir CDP driver: viewport-independent coordinate mapping & proven UI primitives."""
import json
import os
import time
from typing import Any, Dict, List, Optional, Tuple
import requests
import websocket

CDP_ENDPOINT = os.environ.get("CDP_ENDPOINT", "http://127.0.0.1:9222")

JS_STAGE_SCAN = r"""
((strictFlag) => {
  if (typeof Laya === 'undefined' || !Laya.stage) return JSON.stringify({error: 'no_laya'});
  const canvas = document.querySelector('canvas');
  const rect = canvas ? canvas.getBoundingClientRect() : {left: 0, top: 0, width: window.innerWidth, height: window.innerHeight};
  const stageW = Laya.stage.width || 2548;
  const stageH = Laya.stage.height || 1402;

  const visChain = (node) => {
    let p = node;
    while (p) {
      try { if (p.visible === false) return false; } catch(e) { return false; }
      p = p.parent;
    }
    return true;
  };

  const items = [];
  const walk = (node, depth) => {
    if (depth > 16 || items.length > 1800) return;
    let n = 0;
    try { n = node.numChildren || 0; } catch(e) { return; }
    for (let i = 0; i < n; i++) {
      let c; try { c = node.getChildAt(i); } catch(e) { continue; }
      let txt = null;
      try {
        if (typeof c.text === 'string' && c.text.trim().length) txt = c.text.trim();
        else if (typeof c.label === 'string' && c.label.trim().length) txt = c.label.trim();
      } catch(e) {}
      const vis = strictFlag ? visChain(c) : (c.visible !== false);
      if (txt && vis) {
        let gp = {x: 0, y: 0};
        let gp2 = {x: 0, y: 0};
        try {
          gp = c.localToGlobal(new Laya.Point(0, 0));
          gp2 = c.localToGlobal(new Laya.Point(c.width || 0, c.height || 0));
        } catch(e) {}
        const x1 = Math.min(gp.x, gp2.x), y1 = Math.min(gp.y, gp2.y);
        const w = Math.round(Math.abs(gp2.x - gp.x)) || Math.round(c.width || 0);
        const h = Math.round(Math.abs(gp2.y - gp.y)) || Math.round(c.height || 0);
        items.push([
          txt,
          Math.round(x1),
          Math.round(y1),
          w,
          h,
          c.name || '',
          c.constructor ? c.constructor.name : ''
        ]);
      }
      walk(c, depth + 1);
    }
  };
  walk(Laya.stage, 0);
  return JSON.stringify({
    items,
    rect: {left: rect.left, top: rect.top, width: rect.width, height: rect.height},
    stage: {width: stageW, height: stageH},
    dpr: window.devicePixelRatio || 1.5
  });
})
"""

JS_FIND_INPUTS = r"""
(() => {
  if (typeof Laya === 'undefined' || !Laya.stage) return JSON.stringify([]);
  const out = [];
  const visChain = (node) => {
    let p = node;
    while (p) {
      try { if (p.visible === false) return false; } catch(e) { return false; }
      p = p.parent;
    }
    return true;
  };
  const walk = (n, d) => {
    if (d > 24) return;
    let c = 0; try { c = n.numChildren || 0; } catch(e) { return; }
    for (let i = 0; i < c; i++) {
      let k; try { k = n.getChildAt(i); } catch(e) { continue; }
      const cname = k.constructor ? k.constructor.name : '';
      if (cname === 'TextInput' && visChain(k)) {
        let gp = {x: 0, y: 0};
        let gp2 = {x: 0, y: 0};
        try {
          gp = k.localToGlobal(new Laya.Point(0, 0));
          gp2 = k.localToGlobal(new Laya.Point(k.width || 0, k.height || 0));
        } catch(e) {}
        const nm = k.name || '';
        const x1 = Math.min(gp.x, gp2.x), y1 = Math.min(gp.y, gp2.y);
        if (nm === 'txt_input_chat' || Math.round(y1) > 1200) continue;
        const w = Math.round(Math.abs(gp2.x - gp.x)) || Math.round(k.width || 0);
        const h = Math.round(Math.abs(gp2.y - gp.y)) || Math.round(k.height || 0);
        out.push({
          name: nm,
          cx: Math.round(x1 + w / 2),
          cy: Math.round(y1 + h / 2),
          x: Math.round(x1),
          y: Math.round(y1),
          w,
          h,
          text: String(k.text || '')
        });
      }
      walk(k, d + 1);
    }
  };
  walk(Laya.stage, 0);
  return JSON.stringify(out);
})()
"""


def stage_to_css(
    lx: float,
    ly: float,
    rect: Dict[str, float],
    stage: Dict[str, float],
) -> Tuple[float, float]:
    """Convert Laya stage logical coordinates into browser CSS viewport coordinates."""
    sw = max(1.0, float(stage.get("width", 2548.0)))
    sh = max(1.0, float(stage.get("height", 1402.0)))
    rw = max(1.0, float(rect.get("width", sw / 1.5)))
    rh = max(1.0, float(rect.get("height", sh / 1.5)))
    left = float(rect.get("left", 0.0))
    top = float(rect.get("top", 0.0))
    return (left + lx * (rw / sw), top + ly * (rh / sh))


def find_sim_tab() -> Optional[Dict[str, Any]]:
    resp = requests.get(f"{CDP_ENDPOINT}/json", timeout=2.5)
    tabs = resp.json()
    for p in tabs:
        if p.get("type") == "page" and "ent.bjtu.edu.cn" in p.get("url", ""):
            return p
    return None


def check_cdp_status() -> Dict[str, Any]:
    try:
        resp = requests.get(f"{CDP_ENDPOINT}/json", timeout=1.5)
        tabs = resp.json()
        sim = next((p for p in tabs if p.get("type") == "page" and "ent.bjtu.edu.cn" in p.get("url", "")), None)
        if sim:
            return {
                "connected": True,
                "sim_found": True,
                "title": sim.get("title", ""),
                "url": sim.get("url", ""),
                "message": "已连接运行中的虚拟仿真标签页",
            }
        return {
            "connected": True,
            "sim_found": False,
            "title": "",
            "url": "",
            "message": f"Edge 调试端口在线（{len(tabs)} 个标签），请登录并进入 ent.bjtu.edu.cn 仿真页",
        }
    except Exception:
        return {
            "connected": False,
            "sim_found": False,
            "title": "",
            "url": "",
            "message": "未检测到 9222 调试端口（请双击 start_edge_debug.bat 启动受控 Edge）",
        }


class LayaDriver:
    """High-reliability CDP driver for LayaAir Canvas game interactions."""

    NPC_OFFSETS = [(80, 68), (80, 96), (55, 76), (105, 76), (80, 48), (35, 88)]

    def __init__(self, ws_url: Optional[str] = None):
        self.tab_id: Optional[str] = None
        if ws_url is None:
            p = find_sim_tab()
            if not p:
                raise RuntimeError("未找到运行中的 ent.bjtu.edu.cn 仿真标签页")
            ws_url = p["webSocketDebuggerUrl"]
            self.tab_id = p.get("id")
        self.ws = websocket.create_connection(
            ws_url, timeout=20, max_size=64 * 1024 * 1024, suppress_origin=True
        )
        self.msg_id = 0
        self.last_rect: Dict[str, float] = {"left": 0, "top": 0, "width": 1698.6, "height": 934.6}
        self.last_stage: Dict[str, float] = {"width": 2548, "height": 1402}
        self.bring_to_front()

    def bring_to_front(self):
        """Activate tab so browser runs Laya animation frames (prevents hidden-tab 0.3 scale freeze)."""
        try:
            if self.tab_id:
                requests.get(f"{CDP_ENDPOINT}/json/activate/{self.tab_id}", timeout=1.0)
        except Exception:
            pass
        try:
            self.send("Page.bringToFront")
            time.sleep(0.18)
        except Exception:
            pass

    def install_toast_hook(self) -> None:
        """Idempotently wrap RollText.prototype.show so all game toasts are captured cleanly."""
        self.js(
            "(() => {"
            " window.__agy_toasts = [];"
            " if (typeof RollText !== 'undefined' && RollText.prototype && !window.__agy_toast_hooked) {"
            "   window.__agy_toast_hooked = true;"
            "   const orig = RollText.prototype.show;"
            "   RollText.prototype.show = function(txt) {"
            "     try {"
            "       const s = String(txt || '').trim();"
            "       if (s) { window.__agy_toasts = window.__agy_toasts || []; window.__agy_toasts.push(s); if (window.__agy_toasts.length > 20) window.__agy_toasts.shift(); }"
            "     } catch(e) {}"
            "     return orig.apply(this, arguments);"
            "   };"
            " }"
            "})()"
        )

    def pop_toasts(self) -> List[str]:
        """Return and clear captured RollText toast messages since last reset."""
        raw = self.js(
            "(() => { const a = (window.__agy_toasts || []).slice(); window.__agy_toasts = []; return JSON.stringify(a); })()"
        )
        try:
            arr = json.loads(raw) if isinstance(raw, str) else []
            return [str(x) for x in arr if str(x).strip()]
        except Exception:
            return []

    def open_action_panel(self, event_id: int, wait: float = 1.0) -> Dict[str, Any]:
        """Wake game tab, install toast hook, invoke ActionUtil.openListener(event_id), and scan stage."""
        self.bring_to_front()
        self.install_toast_hook()
        self.js(f"if (typeof ActionUtil !== 'undefined') ActionUtil.openListener({int(event_id)});")
        time.sleep(wait)
        return self.scan_stage(strict=True)

    def click_laya_node_by_name(self, needle: str, exact: bool = True, nth: int = -1, wait: float = 0.7) -> bool:
        """Bubble Laya.Event.CLICK from a visible node matched by name up through its UI container."""
        js_code = (
            "(() => {"
            " if (typeof Laya === 'undefined' || !Laya.stage) return false;"
            " const needle = " + json.dumps(needle) + ";"
            " const exact = " + ("true" if exact else "false") + ";"
            " const nth = " + str(int(nth)) + ";"
            " const vis = (n) => { let p = n; while (p) { try { if (p.visible === false) return false; } catch(e){return false;} p = p.parent; } return true; };"
            " const hits = [];"
            " const walk = (n, d) => {"
            "   if (d > 24 || hits.length > 50) return;"
            "   let c = 0; try { c = n.numChildren || 0; } catch(e) { return; }"
            "   for (let i = 0; i < c; i++) {"
            "     const k = n.getChildAt(i);"
            "     if (!vis(k)) continue;"
            "     const nm = String(k.name || '');"
            "     if (nm && (exact ? nm === needle : nm.indexOf(needle) >= 0)) hits.push(k);"
            "     walk(k, d + 1);"
            "   }"
            " };"
            " walk(Laya.stage, 0);"
            " if (!hits.length) return false;"
            " const idx = nth < 0 ? Math.max(0, hits.length + nth) : Math.min(hits.length - 1, nth);"
            " const node = hits[idx];"
            " if (!node) return false;"
            " let p = node;"
            " while (p) {"
            "   try { if (typeof p.event === 'function') p.event(Laya.Event.CLICK, {target: node, currentTarget: p}); } catch(e) {}"
            "   p = p.parent;"
            " }"
            " return true;"
            "})()"
        )
        ok = bool(self.js(js_code) is True)
        if ok and wait > 0:
            time.sleep(wait)
        return ok

    def click_laya_text(self, needle: str, exact: bool = True, nth: int = 0, wait: float = 0.7) -> bool:
        """Bubble Laya.Event.CLICK from a visible text/label node matching needle up through its UI container."""
        js_code = (
            "(() => {"
            " if (typeof Laya === 'undefined' || !Laya.stage) return false;"
            " const needle = " + json.dumps(needle) + ";"
            " const exact = " + ("true" if exact else "false") + ";"
            " const nth = " + str(int(nth)) + ";"
            " const vis = (n) => { let p = n; while (p) { try { if (p.visible === false) return false; } catch(e){return false;} p = p.parent; } return true; };"
            " const hits = [];"
            " const walk = (n, d) => {"
            "   if (d > 24 || hits.length > 50) return;"
            "   let c = 0; try { c = n.numChildren || 0; } catch(e) { return; }"
            "   for (let i = 0; i < c; i++) {"
            "     const k = n.getChildAt(i);"
            "     if (!vis(k)) continue;"
            "     let txt = '';"
            "     try { if (typeof k.text === 'string' && k.text.trim()) txt = k.text.trim(); else if (typeof k.label === 'string' && k.label.trim()) txt = k.label.trim(); } catch(e) {}"
            "     if (txt && (exact ? txt === needle : txt.indexOf(needle) >= 0)) hits.push(k);"
            "     walk(k, d + 1);"
            "   }"
            " };"
            " walk(Laya.stage, 0);"
            " if (!hits.length) return false;"
            " const idx = nth < 0 ? Math.max(0, hits.length + nth) : Math.min(hits.length - 1, nth);"
            " const node = hits[idx];"
            " if (!node) return false;"
            " let p = node;"
            " while (p) {"
            "   try { if (typeof p.event === 'function') p.event(Laya.Event.CLICK, {target: node, currentTarget: p}); } catch(e) {}"
            "   p = p.parent;"
            " }"
            " return true;"
            "})()"
        )
        ok = bool(self.js(js_code) is True)
        if ok and wait > 0:
            time.sleep(wait)
        return ok

    def set_laya_input_by_name(self, name: str, value: Any) -> bool:
        """Directly set a visible Laya TextInput's text and dispatch INPUT/CHANGE/BLUR events (never touches chat)."""
        js_code = (
            "(() => {"
            " if (typeof Laya === 'undefined' || !Laya.stage) return false;"
            " const targetName = " + json.dumps(str(name)) + ";"
            " const val = " + json.dumps(str(value)) + ";"
            " const vis = (n) => { let p = n; while (p) { try { if (p.visible === false) return false; } catch(e){return false;} p = p.parent; } return true; };"
            " const walk = (n, d) => {"
            "   if (d > 24) return null;"
            "   let c = 0; try { c = n.numChildren || 0; } catch(e) { return null; }"
            "   for (let i = 0; i < c; i++) {"
            "     const k = n.getChildAt(i);"
            "     if (!vis(k)) continue;"
            "     const nm = String(k.name || '');"
            "     const cn = k.constructor ? k.constructor.name : '';"
            "     if (cn === 'TextInput' && nm === targetName && nm !== 'txt_input_chat') {"
            "       let gp = {y: 0}; try { gp = k.localToGlobal(new Laya.Point(0, 0)); } catch(e) {}"
            "       if (Math.round(gp.y) <= 1200) return k;"
            "     }"
            "     const found = walk(k, d + 1);"
            "     if (found) return found;"
            "   }"
            "   return null;"
            " };"
            " const inp = walk(Laya.stage, 0);"
            " if (!inp) return false;"
            " inp.text = val;"
            " try { inp.event(Laya.Event.INPUT, {target: inp}); } catch(e) {}"
            " try { inp.event(Laya.Event.CHANGE, {target: inp}); } catch(e) {}"
            " try { inp.event(Laya.Event.BLUR, {target: inp}); } catch(e) {}"
            " return true;"
            "})()"
        )
        return bool(self.js(js_code) is True)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()

    def close(self):
        try:
            self.ws.close()
        except Exception:
            pass

    def send(self, method: str, timeout: float = 15.0, **params) -> Dict[str, Any]:
        self.msg_id += 1
        cid = self.msg_id
        self.ws.send(json.dumps({"id": cid, "method": method, "params": params}))
        deadline = time.time() + timeout
        while time.time() < deadline:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == cid:
                if "error" in msg:
                    raise RuntimeError(f"{method}: {msg['error']}")
                return msg.get("result", {})
        raise TimeoutError(method)

    def js(self, expr: str) -> Any:
        res = self.send("Runtime.evaluate", expression=expr, returnByValue=True, userGesture=True)
        if res.get("exceptionDetails"):
            return {"__exc": str(res["exceptionDetails"])[:300]}
        return res.get("result", {}).get("value")

    def scan_stage(self, strict: bool = True) -> Dict[str, Any]:
        flag = "true" if strict else "false"
        raw = self.js(f"({JS_STAGE_SCAN})({flag})")
        data = json.loads(raw) if isinstance(raw, str) else raw
        if not isinstance(data, dict) or "items" not in data:
            raise RuntimeError(f"无法读取 Laya 场景树: {data}")
        self.last_rect = data.get("rect", self.last_rect)
        self.last_stage = data.get("stage", self.last_stage)
        return data

    def texts(self, strict: bool = True) -> List[List[Any]]:
        return self.scan_stage(strict=strict)["items"]

    def find_inputs(self) -> List[Dict[str, Any]]:
        raw = self.js(JS_FIND_INPUTS)
        return json.loads(raw) if isinstance(raw, str) else []

    def find_nodes_by_name(self, needle: str, exact: bool = True) -> List[Dict[str, Any]]:
        """Find visible Laya nodes by node.name (handles icon/button nodes with empty text)."""
        js_code = (
            "(() => {"
            " if (typeof Laya === 'undefined' || !Laya.stage) return '[]';"
            " const needle = " + json.dumps(needle) + ";"
            " const exact = " + ("true" if exact else "false") + ";"
            " const vis = (n) => { let p = n; while (p) { try { if (p.visible === false) return false; } catch(e){return false;} p = p.parent; } return true; };"
            " const out = [];"
            " const walk = (n, d) => {"
            "   if (d > 22 || out.length > 50) return;"
            "   let c = 0; try { c = n.numChildren || 0; } catch(e) { return; }"
            "   for (let i = 0; i < c; i++) {"
            "     const k = n.getChildAt(i);"
            "     if (!vis(k)) continue;"
            "     const nm = String(k.name || '');"
            "     if (nm && (exact ? nm === needle : nm.indexOf(needle) >= 0)) {"
            "       let gp = {x: 0, y: 0}, gp2 = {x: 0, y: 0}; try { gp = k.localToGlobal(new Laya.Point(0, 0)); gp2 = k.localToGlobal(new Laya.Point(k.width || 0, k.height || 0)); } catch(e) {}"
            "       const x1 = Math.min(gp.x, gp2.x), y1 = Math.min(gp.y, gp2.y);"
            "       const w = Math.round(Math.abs(gp2.x - gp.x)) || Math.round(k.width || 0);"
            "       const h = Math.round(Math.abs(gp2.y - gp.y)) || Math.round(k.height || 0);"
            "       if (w > 4 && h > 4) out.push({name: nm, cname: k.constructor ? k.constructor.name : '', x: Math.round(x1), y: Math.round(y1), w, h, cx: Math.round(x1 + w / 2), cy: Math.round(y1 + h / 2)});"
            "     }"
            "     walk(k, d + 1);"
            "   }"
            " };"
            " walk(Laya.stage, 0);"
            " return JSON.stringify(out);"
            "})()"
        )
        raw = self.js(js_code)
        return json.loads(raw) if isinstance(raw, str) else []

    def tap_node_name(self, needle: str, exact: bool = True, nth: int = 0, wait: float = 1.6) -> Optional[Dict[str, Any]]:
        """Click a visible Laya node matched by node.name."""
        self.scan_stage(strict=True)
        hits = self.find_nodes_by_name(needle, exact=exact)
        if len(hits) <= nth:
            return None
        hit = hits[nth]
        self.click_stage(hit["cx"], hit["cy"], wait=wait)
        return hit

    def click_stage(self, lx: float, ly: float, wait: float = 1.0):
        """Click Laya stage logical coordinates using live adaptive viewport mapping."""
        x, y = stage_to_css(lx, ly, self.last_rect, self.last_stage)
        self.send("Input.dispatchMouseEvent", type="mouseMoved", x=x, y=y, buttons=0)
        time.sleep(0.06)
        self.send("Input.dispatchMouseEvent", type="mousePressed", x=x, y=y, button="left", clickCount=1, buttons=1)
        time.sleep(0.05)
        self.send("Input.dispatchMouseEvent", type="mouseReleased", x=x, y=y, button="left", clickCount=1, buttons=0)
        if wait > 0:
            time.sleep(wait)

    def tap_text(self, needle: str, exact: bool = False, nth: int = 0, wait: float = 1.2, strict: bool = True) -> Optional[List[Any]]:
        items = self.texts(strict=strict)
        sw = self.last_stage.get("width", 2548)
        sh = self.last_stage.get("height", 1402)
        hits = [r for r in items if (r[0] == needle if exact else needle in r[0])]
        if not hits:
            return None
        inside = [r for r in hits if 0 <= r[1] <= sw and 0 <= r[2] <= sh]
        pool = inside or hits
        if len(pool) <= nth:
            return None
        r = pool[nth]
        self.click_stage(r[1] + max(8, r[3] / 2), r[2] + max(8, r[4] / 2), wait=wait)
        return r

    def key(self, code: int, key_val: str, wait: float = 0.25):
        self.send("Input.dispatchKeyEvent", type="keyDown", windowsVirtualKeyCode=code,
                  nativeVirtualKeyCode=code, key=key_val, code=key_val)
        self.send("Input.dispatchKeyEvent", type="keyUp", windowsVirtualKeyCode=code,
                  nativeVirtualKeyCode=code, key=key_val, code=key_val)
        if wait > 0:
            time.sleep(wait)

    def esc(self, wait: float = 0.35):
        self.key(27, "Escape", wait=wait)

    def close_popups(self, times: int = 5):
        self.bring_to_front()
        self.js("if (typeof TalkTypeNpc !== 'undefined' && TalkTypeNpc.getInsatance && TalkTypeNpc.getInsatance().visible) TalkTypeNpc.getInsatance().hide();")
        for _ in range(times):
            if self.click_laya_node_by_name("btn_close", exact=True, nth=-1, wait=0.25):
                continue
            if self.click_laya_text("没事，你忙吧", exact=False, nth=0, wait=0.25):
                continue
            break
        # Fallback: hide any remaining open *Page/*Dialog views that have btn_close inside
        if self.find_nodes_by_name("btn_close", exact=True):
            self.js(
                "(() => {"
                " const w = (n, d) => {"
                "   if (d > 14) return;"
                "   for (let i = (n.numChildren || 0) - 1; i >= 0; i--) {"
                "     const k = n.getChildAt(i);"
                "     const cn = k.constructor ? k.constructor.name : '';"
                "     if (k.visible !== false && (cn.endsWith('Page') || cn.endsWith('Dialog')) && typeof k.hide === 'function') {"
                "       try { k.hide(); } catch(e) {}"
                "     }"
                "     w(k, d + 1);"
                "   }"
                " };"
                " w(Laya.stage, 0);"
                "})()"
            )

    def open_npc_menu(self, npc_label: str, want_keyword: Optional[str] = None, tries: int = 2) -> Tuple[List[str], Optional[Tuple[float, float]]]:
        """Locate moving 3D NPC label, click around torso offset, and verify >> menu."""
        self.scan_stage(strict=True)
        for _ in range(tries):
            ts = self.texts(strict=True)
            hits = [t for t in ts if t[0] == npc_label]
            if not hits:
                return [], None
            hits.sort(key=lambda r: r[2])
            base = hits[0]
            for dx, dy in self.NPC_OFFSETS:
                x, y = base[1] + dx, base[2] + dy
                self.click_stage(x, y, wait=1.3)
                menu = [t[0] for t in self.texts(strict=True) if ">>" in t[0]]
                if menu and (want_keyword is None or want_keyword in "".join(menu)):
                    return menu, (x, y)
                if menu:
                    self.tap_text(">> 没事，你忙吧", exact=True, wait=0.5)
            self.esc(wait=0.3)
        return [], None

    def type_number(self, lx: float, ly: float, value: Any):
        """Proven Laya TextInput entry: click -> backspace clear -> keyDown/char/keyUp -> change+blur."""
        self.click_stage(lx, ly, wait=0.55)
        for _ in range(9):
            self.send("Input.dispatchKeyEvent", type="rawKeyDown", windowsVirtualKeyCode=8, key="Backspace", code="Backspace")
            self.send("Input.dispatchKeyEvent", type="keyUp", windowsVirtualKeyCode=8, key="Backspace", code="Backspace")
            time.sleep(0.025)
        for ch in str(value):
            if not ch.isdigit():
                continue
            code = 48 + int(ch)
            self.send("Input.dispatchKeyEvent", type="keyDown", windowsVirtualKeyCode=code, key=ch, code="Digit" + ch)
            self.send("Input.dispatchKeyEvent", type="char", text=ch)
            self.send("Input.dispatchKeyEvent", type="keyUp", windowsVirtualKeyCode=code, key=ch, code="Digit" + ch)
            time.sleep(0.045)
        time.sleep(0.25)
        self.js("(() => { const e = document.activeElement; if (e) { e.dispatchEvent(new Event('change',{bubbles:true})); e.blur(); } return 1; })()")
        time.sleep(0.35)

    def capture_screenshot_b64(self) -> str:
        res = self.send("Page.captureScreenshot", format="png")
        return res.get("data", "")

    def set_download_dir(self, download_dir: str):
        abs_dir = os.path.abspath(download_dir)
        os.makedirs(abs_dir, exist_ok=True)
        try:
            self.send("Browser.setDownloadBehavior", behavior="allow", downloadPath=abs_dir)
        except Exception:
            try:
                self.send("Page.setDownloadBehavior", behavior="allow", downloadPath=abs_dir)
            except Exception:
                pass
