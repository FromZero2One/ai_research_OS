---
name: ai-research-os-session-2026-10-snapshot
description: 2026-10 及更早的完成度/下一步/复盘/环境快照（已过时，仅供回溯）
metadata:
  type: project
---

# AI Research OS — 历史快照（2026-10，已过时）

> 2026-12-22 从 `memory/ai-research-os-session.md` 移出；其中 AI 中心/研究中心已删、知识库 0 文档、head/覆盖率等均不代表现状。

## 完成度（按模块）

| 模块 | 完成度 | 现状 |
|------|:---:|------|
| 公司中心 | ~90% | CRUD/搜索/标签/Thesis/自选全可用；搜索范围为自建公司库（PG） |
| 市场中心 | ~90% | A股行情/财务/估值 akshare 直连全链路 + 数据覆盖矩阵（含量性维度）+ 比率层 + PE/PB 历史分位；美股 yfinance 备选 |
| 文档中心 | ~90% | 上传→后台索引→表格结构化→关联公司全链路；OCR 明确 V1 不做 |
| 知识中心 | ~90% | 混合 RAG + Reranker + 中文检索优化 + 文档问答 + 评估集 |
| AI 中心 | ~75% | 模板/摘要/提取/Token 用量统计；AI 工作流已移除（单用户用不上） |
| 研究中心 | ~92% | 全链路 + plan_type 四模板 + LLM 证据分类 + 多周期/同业比对 + 报告可视化 |
| 投资组合 | ~40% | 自选已并入公司；持仓/日志仅后端，前端待做 |
| 智能选股 | ~97% | 42 指标（TTM 估值 + 现金流质量 + 因子深度 + 银行/保险专属）+ 8 内置预设；股票池卫生 + 行业隔离/相对排名；深判知识库/证据守卫 + 三态结论 + 评测器；预设回测；定时筛选 + 变化日报/失败告警 Webhook + 推荐后表现 + 组合构建 + 组合保存 + 回测分段稳健性 + 表现快照 + 组合再平衡 + 送入研究 + 运行取消 + CSV 导出 + 近似命中；财务数据工作日定时更新（2026-10-24） |
| 系统/调度 | ~85% | 调度/观察/任务/事件/新鲜度/覆盖矩阵/Token 用量卡片 |

总体：V1.1 达成，V2 按分析师优先级推进中（见下）。

## 核心数据分工原则（2026-10-14 定稿：接口管"数"，PDF 管"事"）
- **定量层** = Market 中心是数字唯一事实源：所有下游（报告上下文/图表/比率层）引用财务数字只能走 Market 接口数据，禁止从文档/证据文本抽数
- **定性层** = Document/Knowledge 管"事"：MD&A、风险、公告、附注等正文内容；财报 PDF 表格降级为验证用途
- **structured_facts = 质检器**：与 Market 接口值交叉比对，口径差异生成观察事件，不进报告数字链路
- 报告双轨：数字论断引用 Market 区块禁止改写；定性论断内联 `[ev:id]` 回跳证据

## 下一步优先级（2026-10-24 更新）

### 当前阻塞 / 待办
1. **知识库文档**：0 文档/0 切片；含定性标准的预设会稳定 0 推荐。需要上传年报/公告/研报并完成索引（文档中心已有上传与索引链路）。
2. **回测实时数据**：`backend/.env` 缺 `BACKTEST_MYSQL_URL`，回测任务报“无法拉取历史日线”；代码、UI、分段稳健性均已完成。
3. **行情覆盖**：约 781/2111 主板股票具备 ≥200 根日线（507 万行），推荐后表现/回测样本仍偏少；后台每批 10 只继续采集。
4. **估值历史分位**：`market.valuation_history` 为 0 行，本机 `stock_a_indicator_lg` 返回 no_data，暂未接入选股。
5. **深判评测常态化**：目前 10 个标注用例 + 脚本，无 CI 回归/评测历史面板。
6. **调度配置 UI**：cron/预设/Webhook 仍为环境变量，前端只读展示；如需可视化编辑需新增持久化配置表。

### 已完成（历史，勿重做）
- ✅ 文档 chunk content_type 打标（classifier 纯函数 + 检索过滤）
- ✅ 报告双轨 + 引用回溯（content_nature + [ev:id] 内联 + 前端回跳）
- ✅ structured_facts 交叉验证（fact_validator 纯函数 → Observation 口径差异）
- ✅ 定量唯一事实源规则（报告 prompt 数字只走已核实事实/Market 区块）

1. ✅ **比率层 + 历史分位**（2026-10-15 完成，迁移 head `f3a8c2e1b7d9`）
   - 基于标准枚举指标计算派生比率：毛利率/净利率/ROE/资产负债率/周转率
   - PE/PB 历史分位：akshare `stock_a_indicator_lg` 历史序列入 PG 后算分位
   - 产出：`market/ratio_service.py`（纯函数可单测）+ 报告上下文区块 + 前端展示
2. ✅ **覆盖矩阵加定性维度**（2026-10-15 完成）
   - coverage 矩阵扩展"定性覆盖"：该公司是否有已索引年报正文（mda/risk 章节存在）
3. ✅ **跨会话证据继承**（2026-10-16 完成，迁移 head `a9c4d7e2f1b8`）
   - 新 session 带入同公司历史已核实证据，标 `inherited`（gather_service + Evidence 来源标记）
4. **差异日报**（未开始，方案不变）
   - 晨报只报变化（新公告/财报日临近/价格异动/证据冲突），brief_generator + observation_engine

### 收尾小项（2026-10-15 最终 review 挂账，非阻塞）
- Market.vue 覆盖网格列数动态化（当前硬编码 `repeat(5, 90px)`，tracked_types 恒为 4+定性 才显示正确）
- test_finalize_session 补 LLM mock（finalize 走真实 LLM 无 mock/超时，测试挂起，现被 deselect）
- qualColor/qualLabel 硬编码色值 → 统一 CSS 变量
- akshare_executor subprocess 输出统一 `encoding='utf-8'`（消 Windows GBK 解码 warning）
- akshare_mcp venv 本机路径未配好 → A 股采集（含估值历史首次拉取）在本机不可用，分位端点降级 available:false

### 环境待修（本机）
- ~~jieba 残缺 0.34~~ 已修（2026-10-14 force-reinstall jieba 0.42.1，BM25 恢复）
- Embedding 指向未安装的 Ollama → 文档索引稠密向量不可用，4 项测试失败（预存，装 Ollama 或配 sentence-transformers 即消）

### 已完成（本轮，勿重做）
- ✅ 数据覆盖矩阵 — `GET /market/freshness/coverage` + Market 页卡片（缺口标 missing）

## 已明确放弃（勿再提议）
- multi-agent / trading agents / LangGraph DAG 工作流（单用户工具过度设计）
- akshare MySQL 中间层（子进程直连替代）
- 合成行情数据（研究工具宁缺毋假）

## 环境要点（本机 Windows）
- docker compose 栈：postgres/qdrant/redis（`docker/docker-compose.yml`）；一键启动 `start-dev.cmd`（依赖栈+后端:8000+前端:5173）
- LLM：DeepSeek 云端（.env OPENAI_* 已配，key 已 gitignore）；light tier 同走云端；本机无 ollama
- Embedding 仍指向本机 Ollama（未安装）→ 文档上传/知识检索的稠密向量不可用，BM25 兜底；pytest 有 5 项因此失败
- akshare 走独立 `akshare_mcp` venv 子进程（`AKSHARE_MCP_DIR` 指向旧机器路径，**本机需改 .env 并确认 venv 存在**，否则 A 股采集失败但不崩）
- 迁移 head：`e9f0a1b2c3d4`（组合持久化 + 表现快照；此前含银行/保险指标与预设）
- 当前数据（2026-10-24 采集暂停）：行情 5,122,204 行，790/2111 主板股票具备 ≥200 根日线；剩余 1,321 只 ≈ 133 批；财务期 2026Q2；知识库 0 文档；采集进度文件 747 条记录
- pytest 需先起 docker postgres；测试库 airesearch_test 由 conftest 用 create_all 重建（**改模型后旧测试库不会自动加列，需 DROP DATABASE airesearch_test 重建**）；`tests/test_session` fixture 为服务级测试专用（勿用 managed_session，会写进开发库）

## 智能选股复盘（2026-10-25，最新）

### 知识库
- 103 份年报全部索引完成，55,135 切片（修复前 25,481）；覆盖高成长/深度价值/金融价值三套预设的候选
- 并行索引工具 `tools/index_pending_parallel.py`（6 并发 + 批 64 + `OLLAMA_NUM_PARALLEL=4`），实测 ~3.8 份/分钟（串行 0.8）
- 修复：PDF 解析线程化、重索引幂等（先删旧切片+向量）、NUL 字节清洗、独立脚本需显式导入全部模型

### 5 年回测结论（15 期，基准 -4.56%）
- 金融价值 +6.89%（超额 +11.45%，3 年/5 年两段一致）→ 唯一稳健跑赢
- 深度价值 +5.60%、周期反转 -0.87%、高成长 -6.90%、核心资产 -14.92%、GARP -23.61%
- 阈值敏感性：`roic` 规则完全无效果；放宽 `roe` 最有效但救不活核心资产/GARP

### 实时深判（修复跨公司证据污染后，2026-10-25 最终结果）
- 高成长 46 候选：**15 推荐 / 0 拒绝 / 31 数据不足**（旧版 3/0/43）；推荐里 `000792 盐湖` 是软证据（“战略意图”），需人工剔除
- 深度价值 50 候选：**0 推荐 / 10 拒绝 / 40 数据不足**（旧版 2 推荐）→ 不可用
- 金融价值 10 候选：**2 推荐**（600926 杭州银行 0.95、002948 青岛银行 0.92），证据为不良率/拨备/资本充足率硬指标；上月同预设 0 推荐
- 根因演进：先是「标准不可验证」（细分行业排名前二），改写标准后变成「事实性标准 LLM 判不了」——逐条检索已能取到内控审计报告原文，模型仍答“未提及”，且算现金覆盖率用总负债当短期负债
- 结论：深价的审计意见/诉讼/现金覆盖应改成确定性检查（文本匹配 + 财务指标），LLM 只判叙事类（行业景气、竞争地位）
- 已修：检索按标准逐条（`_retrieve_per_criterion`，2 条/标准、并发、交错合并、上限 8）、片段 500 字、prompt 允许方向性证据但必须引用 `[n]`、`num_ctx=8192`、
  重跑前清旧判定（曾 46 候选落 92 条）、reranker 仅在装了 sentence-transformers 时启用（本机未装，之前每次检索白等一次加载失败）
- 5 套预设定性标准已改写为可验证表述，备份 `backend/data/presets_qualitative_backup.json`，脚本 `backend/tools/rewrite_presets_qualitative.py`（核心资产无定性标准，未动）
- 深判用的是 **DeepSeek（`LLM_PROVIDER=openai`）**，不是本地 Ollama；46 只约 9–10 分钟。Ollama 只负责 embedding（bge-m3）

### 运行环境（更正上方旧记录）
- 本机 Ollama 可用：`bge-m3:latest`（1024 维 embedding）+ `qwen3.5-q4`（深判 LLM）；`OLLAMA_NUM_PARALLEL=4`
- 后端必须用 `--reload` 启动：Windows 下 uvicorn 用 Proactor 事件循环会偶发 `WinError 64` accept 崩溃；
  `--reload` 走筛选器循环可规避（代价：改 backend/ 下任何文件都会重启，跑批期间别改代码）
- 卡死运行清理：`tools/reset_stuck_runs.py --apply`（同时把 screener_run 任务置 failed，避免重启自动重跑）

## 相关文档
- **启动命令** → [`USAGE.md`](../USAGE.md)「服务启动与停止」
- **架构与配置** → [`backend/README.md`](../backend/README.md)
- **下一步方案细节** → [`README.md`](../README.md)「Roadmap」
