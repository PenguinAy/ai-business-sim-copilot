# AI 经营全自动助手（企业经营虚拟仿真 Neuro-Symbolic 人机协同系统）

面向《企业经营模拟》（LayaAir HTML5 仿真平台）构建的**信息感知 + 全局统筹 + 多期蒙特卡洛规划 + 大模型协同 + 受控 RPA**一体化 AI 队友工作区。

系统原生支持**双运行模式**：
1. **公网 Web 在线展示模式（`DEPLOY_MODE=cloud`）**：部署至云服务器/域名后，提供完整的仿真沙盘推演（12/24 个月对比）、6 维健康监控、3 期滚动现金流预测、三级优先级行动清单（必做 + 选做风险提示）、自定义状态 JSON 导入、大模型对话改方案以及 OpenAPI 交互文档（`/docs`），**自动屏蔽本地浏览器进程探测与磁盘密钥落盘**。
2. **本地 Windows 实盘协同模式（`DEPLOY_MODE=local`）**：通过 Chrome/Edge 9222 调试口零点击直读真实游戏内存状态，并在人类审核确认后执行可审计的受控 RPA 操作（一键入库/生产领料/现货交货、申请贷款、招人、建产线、研发/开市场、成套买料、排产亮绿灯）。

---

## 一、目录结构与逐文件说明

```text
ai_teammate/
├── app.py                      # FastAPI 主服务端：双模式自适应、Web展示接口、规划统筹编排、对话改方案入口
├── launch_edge.py              # 本地 Windows 受控 Edge 启动器（绑定 9222 调试口与独立隔离目录 edge_profile/）
├── start_local.bat             # Windows 一键启动本地协同面板与浏览器打开入口
├── start_edge_debug.bat        # Windows 快捷启动受控 Edge（9222 调试口）
├── requirements.txt            # 最小化 Python 运行依赖清单（FastAPI / Uvicorn / Requests / WebSocket / OpenAI）
├── Dockerfile                  # 云端容器镜像构建文件（预设 DEPLOY_MODE=cloud + /health 健康检查）
├── docker-compose.yml          # Docker Compose 一键编排与域名部署配置
├── .env.example                # 环境变量配置模板（API Key 默认留空，绝不携带个人密钥）
├── .gitignore                  # 隐私与运行时产物过滤规则（屏蔽 .env、llm_config.local.json、logs/ 等）
├── README.md                   # 本技术说明与部署交接文档
├── AI经营全自动助手_使用说明书.docx # 面向使用者的中文 Word 图文使用说明书（快速上手、界面说明、FAQ）
├── core/
│   ├── __init__.py             # 核心包导出初始化
│   ├── game_rules_db.json      # 游戏全量静态规则知识库（商品BOM、产线设备、市场、科技树、贷款、季节窗口）
│   ├── global_reader.py        # LayaAir 零点击全局状态采集、标准化（GlobalState）与全前置条件校验诊断引擎
│   ├── simulator.py            # 多回合离散事件仿真引擎（6 条战略路线 + 蒙特卡洛抗波动测算 + 12/24期跑分）
│   ├── turn_planner.py         # 6 维实时监控、跨部门全局统筹、跨月生产周期评估与三级行动清单生成器
│   ├── llm_advisor.py          # 大模型联合规划官 & 自然语言指挥官（含防破产/防提前交货双硬护栏与离线回退）
│   ├── laya_driver.py          # 自适应 LayaAir Canvas 坐标映射驱动与 Chrome DevTools Protocol (CDP) 基础原语
│   └── rpa_skills.py           # 10 个受控 RPA 动作技能集（dry-run 预演、状态回读校验、可选跳过选做项、JSONL 审计日志）
├── web/
│   └── index.html              # 单页人机协同工作台（4卡指标、6维监控、全局统筹、分级清单、流式Markdown对话）
├── deploy/
│   └── nginx.conf.example      # Nginx 域名反向代理与 HTTPS + 长推理超时示例配置
└── tests/
    └── test_engine.py          # 零残留自动化测试套件（核心算法 + 防提前交货 + 选做跳过 + 全 Web 接口测试）
```

### 各核心文件代码职责与实现细节

| 文件 | 核心函数 / 类 | 职责与实现要点 |
| :--- | :--- | :--- |
| [app.py](app.py) | `_detect_deploy_mode()`, `_recompute_v3()`, `v3_demo_import_state()`, `v3_chat()` | 检测 `DEPLOY_MODE`（Linux/容器环境变量自动切换 `cloud`）；配置 CORS 中间件；管理运行态快照与 `_state_fingerprint()` 缓存避免无变更轮询重复调 LLM；提供健康检查、演示场景、规则接口、快照导入与对话自动同步清单端点。 |
| [global_reader.py](core/global_reader.py) | `JS_GLOBAL_SNAPSHOT`, `normalize_raw_snapshot()`, `check_prerequisites()`, `diagnose_global_state()` | 通过 CDP 在浏览器页面执行只读 JS，直接读取 LayaAir 单例缓存（`CacheBusiness` / `CacheWH` / `CacheFMarket` / `CacheFCompany` / `CacheUnExpected`），归一化为统一 `GlobalState`；基于 `game_rules_db.json` 校验升级、建线、市场、研发、贷款、接单等硬性前置条件。 |
| [simulator.py](core/simulator.py) | `make_preset_state()`, `simulate_strategy()`, `compare_strategies()`, `run_benchmark_suite()` | 内置 5 条经营策略（稳健外壳、创业贷中枢、季节囤料套利、双线升级整机、B2B+电商清尾货）及 1 条「游戏内置静态 AI」对照组；按月模拟固定开支、阶梯建线/招人延迟、1%/2%/3% 贷款利息与还本、原料齐套与铁路/公路/空运到货延迟，结合订单波动执行 8 轮蒙特卡洛评估预期净资产与破产率。 |
| [turn_planner.py](core/turn_planner.py) | `evaluate_live_orders()`, `_build_status_monitor()`, `plan_procurement()`, `build_global_coordination()`, `build_turn_plan()` | **1) 跨月生产周期隔离**：区分现货覆盖率（`stock_cover_pct`）与在产覆盖率（`in_prod_cover_pct`），未入库不误触客户交货；**2) 仓库拆分**：将到货入库/车间「领用」（`warehouse_ops`）与客户订单「交货」（`deliver_orders`）彻底分离；**3) 6 维监控与统筹**：计算健康评分、3 期滚动现金流、季节/还贷窗口日历与 5 组跨部门瓶颈；**4) 分级分类**：为动作注入 `action_tier`（`urgent` / `must` / `optional`）、`priority_label` 与 `risk_warning`。 |
| [llm_advisor.py](core/llm_advisor.py) | `LLMAdvisor`, `enhance_turn_plan()`, `_validate_and_merge_llm_plan()`, `ask_v3()`, `parse_user_command()` | 兼容 OpenAI SDK（预设 DeepSeek `deepseek-flash` / 智谱 / 通义 / Kimi / 硅基流动 / OpenAI）；支持大模型返回 `plan_update_json` 或 `actions_json` 联动更新左侧清单；适配推理模型 `reasoning_tokens` 超限自动无思考快速重试；无 Key 或超时自动无缝切回确定性本地引擎。 |
| [laya_driver.py](core/laya_driver.py) | `stage_to_css()`, `find_sim_tab()`, `LayaDriver` | 通过 WebSocket 连接 CDP 对 Canvas 阶段节点按 `2548x1402` 设计基准自适应换算点击坐标，支持文本/节点名查找、弹窗拦截清理与 Toast 捕获。 |
| [rpa_skills.py](core/rpa_skills.py) | `skill_warehouse_auto()`, `skill_production_plan()`, `skill_purchase_materials()`, `skill_auto_turn()`, `_record_action_log()` | 实现 10 个核心游戏自动化技能：均支持 `dry_run=True` 零点击参数预演；`skill_auto_turn` 自动跳过 `optional` 选做项；所有实盘/预演记录脱敏（剥离截图 Base64）写入结构化 JSONL 审计日志。 |
| [index.html](web/index.html) | `renderAll()`, `renderTurnActions()`, `renderOrders()`, `renderChatMarkdown()`, `quoteActionStep()` | 响应式双栏 Copilot 面板；自动适配 `cloud` 展示模式（隐藏本地 Edge 按钮、显示场景快切与 JSON 快照导入）；分级渲染 P0/P1/P2 必做区与带黄色风险框的选做区；支持一键引用整套方案或单步动作到对话框改写清单。 |

---

## 二、核心技术原理

本系统采用 **Neuro-Symbolic（神经符号融合）人机协同架构**，将大语言模型的灵活规划能力置于**确定性仿真引擎与本地硬风控护栏**的严格约束之下，从机制上解决“大模型幻觉算错账”与“纯硬编码规则不灵活”的双重痛点。

### 1. 五层闭环协同流程

```text
[层1: 状态感知] ──(本地 CDP 直读 Laya 缓存 / 云端预设与 JSON 导入)──▶ 统一 GlobalState
       │
       ▼
[层2: 符号规则与仿真] ──(前置依赖树 + 季节价格 + 12/24月蒙特卡洛)──▶ 量化策略对比 & 6维健康监控
       │
       ▼
[层3: 全局统筹与分级] ──(3期现金流 + 跨月生产周期 + 必做/选做拆分)──▶ 结构化候选行动集 TurnPlan
       │
       ▼
[层4: 大模型联合规划 & 双护栏] ──(LLM重排与对话改方案) ──▶ [防破产 + 防提前交货校验] ──▶ 最终清单
       │
       ▼
[层5: 人类审阅与受控执行] ──(必做一键托管 / 选做读风险后单点触发 / 本地 CDP 校验落盘)
```

### 2. 三项关键工程设计与风控机制

1. **跨月生产周期与「领用 vs 交货」物理隔离**
   - 仿真规则中，排产后从仓库发原料给车间称为**「生产领料（领用）」**，产品在当回合处于在产态（`in_product`），**下个月初**才完工成为可入库成品（`not_input` -> `store`）。
   - 系统在 `evaluate_live_orders()` 与 `_build_status_monitor()` 中严格区分 `store`（现货）与 `in_product`（在产）：只有现货满足 `store >= qty` 或仓库已有 `delivery` 交货单时才触发 `deliver_orders`；仅原料入库或车间领用只生成 `warehouse_ops`，并在大模型校验器 `_validate_and_merge_llm_plan()` 中设置硬拦截护栏，防止 AI 误提示“排产当月立即向客户交货”。
2. **三级优先级 + 选做风险分类（防资金链失控）**
   - 所有建议按紧迫程度分为：
     - `P0 紧急止血`（`urgent`）：破产红线救助贷、末期即将违约现货交货；
     - `P1 核心必做` / `P2 推荐推进`（`must`）：核心入库领用、首线建设、缺料采买、当前闲置线排产等；
     - `选做 · 需评估风险`（`optional`）：非紧急优惠/商业贷、公司扩建升级（提醒永久抬高固定成本）、增建第 2/3 条产线、非刚需招人、提前囤料、加接额外订单（提示生产月数与违约风险）。
   - `一键全自动执行本月`（`skill_auto_turn`）在执行时**自动跳过所有 `optional` 卡片**，必须由操作者阅读黄色风险提示后单独点击确认执行。
3. **双硬风控护栏（Guardrails）**
   - **防破产护栏**：现金低于下月刚性支出（固定费用 + 在岗/待岗工资 + 设备维护 + 到期贷款本息）`1.5x` 时，自动冻结建线与公司升级操作，强制保留或插入 Priority 0 应急融资卡片。
   - **技能白名单护栏**：大模型产出的每条指令必须命中 `ALLOWED_RPA_SKILLS` 集合，非法技能名自动置空降级为人工引导卡片。

---

## 三、Web 展示与对外 API 接口清单

服务启动后，可直接通过浏览器访问交互式 Swagger 文档 `http://<域名>/docs`。

| 方法与路径 | 用途说明 | 典型用途 |
| :--- | :--- | :--- |
| `GET /` | 返回前端人机协同控制台（`web/index.html`） | Web 展示主界面 |
| `GET /health` / `GET /api/health` | 返回服务健康状态、运行模式、LLM 是否就绪及运行秒数 | Nginx / Docker / 云平台健康探针 |
| `GET /api/info` | 返回系统版本、模式能力集（`capabilities`）、内置演练场景与战略清单 | 外部系统集成 / 状态检查 |
| `GET /api/v3/overview` | 获取当前企业状态、6 维监控、蒙特卡洛策略对比与分级行动清单 | 首屏渲染 / 外部看板拉取 |
| `GET /api/v3/demo/scenarios` | 获取内置展示场景（`r1_standard`、`demo_r2`）元数据 | 公网场景切换器 |
| `POST /api/v3/demo/import_state` | 导入任意 `GlobalState` 或原始游戏缓存 JSON 并实时重算全局统筹与方案 | 在线演示任意回合战局 |
| `POST /api/v3/sync_and_plan` | 切换演练场景（或本地模式同步实盘）并按周期/风险偏好重新规划 | 刷新规划 / 变更 12/24 个月视野 |
| `POST /api/v3/select_strategy` | 切换推荐战略路线并即时刷新本月操作清单 | 对比不同路线操作差异 |
| `POST /api/v3/chat` | 对话问答，支持识别动作指令与讨论后自动同步修改左侧操作清单 | 人机协同对话 |
| `POST /api/v3/replan_with_feedback` | 将用户自然语言限制条件直接注入大模型重新生成左侧操作清单 | 一键按建议改方案 |
| `GET /api/v3/benchmark` | 获取 12 个月 / 24 个月全策略标准化跑分对比数据（vs 系统自带 AI） | 量化验证与实验图表展示 |
| `GET /api/v3/rules` | 返回只读游戏规则数据库（商品、设备、市场、科技树、公司扩容、贷款） | 规则文档 / 前端外部查询 |
| `POST /api/v3/auto_turn` | 托管预演（公网仅支持 `dry_run=true` 零点击预览；本地支持实盘按序执行） | 托管计划预览 |
| `POST /api/llm/config` / `POST /api/llm/test` | 配置当前会话大模型参数（云端模式仅内存生效，不落盘）与连通测试 | 临时体验外部大模型 |

---

## 四、公网域名部署指南

> 隐私安全提醒：本工作区**不包含任何 API Key 或本地浏览器登录数据**。公网部署时请通过环境变量或前端「设置」面板临时填入测试 Key（`cloud` 模式下默认仅存于内存，不写盘）。

### 方式 A：Docker Compose 一键部署（推荐，适合挂接公网域名）

```bash
# 1. 复制环境变量模板（如需启用大模型联合规划，填入自己的 LLM_API_KEY；留空亦可纯本地引擎展示）
cp .env.example .env

# 2. 构建并后台启动容器（默认映射宿主机 8765 -> 容器 8000）
docker compose up -d --build

# 3. 验证服务健康
curl http://127.0.0.1:8765/health
```

### 方式 B：Linux 云服务器直接启动（Python 3.10+）

```bash
pip install -r requirements.txt
export DEPLOY_MODE=cloud
export HOST=0.0.0.0
export PORT=8765
# 可选：export LLM_API_KEY=你的密钥
uvicorn app:app --host 0.0.0.0 --port 8765
```

### 方式 C：绑定公网域名与 HTTPS（Nginx 反向代理）

参考 [deploy/nginx.conf.example](deploy/nginx.conf.example)：
1. 将域名 A 记录解析至云服务器公网 IP；
2. 配置 Nginx 将 `80/443` 端口代理至 `http://127.0.0.1:8765`（注意保留 `proxy_read_timeout 90s;` 以容纳大模型推理耗时）；
3. 使用 Certbot 签发免费 HTTPS 证书后即可通过 `https://你的域名/` 对外展示，同时可通过 `https://你的域名/docs` 直接查看并调试全部 Web API。

### 方式 D：PaaS 平台部署（Render / Railway / Zeabur / Fly.io）

仓库根目录已内置标准 [Dockerfile](Dockerfile) 与 [requirements.txt](requirements.txt)，直接导入仓库即可自动识别构建：
- 启动命令：`uvicorn app:app --host 0.0.0.0 --port $PORT`
- 健康检查路径：`/health`
- 环境变量：`DEPLOY_MODE=cloud`（系统亦会自动识别常见云平台环境变量）

---

## 五、本地 Windows 实盘协同模式运行步骤

如需连接真实《企业经营模拟》网页执行一键自动操作：
1. 确保本机已安装 Python 3.10+ 并执行 `pip install -r requirements.txt`；
2. 双击 `start_edge_debug.bat` 打开受控 Edge 浏览器窗口并登录仿真实验系统，进入企业主界面；
3. 双击 `start_local.bat` 启动本地服务并自动打开 `http://127.0.0.1:8765/`；
4. 点击右上角绿色按钮「**同步游戏状态**」，确认监控与方案无误后点击「**一键全自动执行本月**」（仅自动执行必做项，选做项需手动确认风险后触发）。

---

## 六、自动化测试

运行零残留验证套件（日志自动隔离到临时目录，不会污染仓库）：

```bash
python tests/test_engine.py
```
