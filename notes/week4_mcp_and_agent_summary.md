---
title: 第 4 周技术总结：从原生 Tool Loop 到 FastMCP、LangGraph 与零幻觉引用护栏
created: 2026-12-27
stage: 第 4 周收口沉淀（可直接复用至论文 1 Methods / Results / Fig. 4d 与《10 页换题论证报告》）
tags:
  - Agent工程
  - FastMCP
  - LangGraph
  - 引用硬核验
  - EndoDrug-Bench
  - 可信AI
---

# 第 4 周技术总结：从 50 行原生循环到 `FastMCP` + `LangGraph` + 零幻觉可信安全审计引擎

> **本周里程碑（`EndoSafe-Agent v0.4`）**：100% 在本机 `.venv (Python 3.11.18)` 完成，接通基元律动 TokenRhythm（OpenAI 兼容网关 `deepseek-v4.1-flash-1214`，`.env` 零改码跨平台切换），依次建成 **「模型无关 LLM 客户端 + `Pydantic v2` 强类型报告 → `HECA/LINCS` 内存查询引擎 + 12 工具 `FastMCP` 标准服务器 → `LangGraph` 4 步不可跳过确定性安全审计状态机 → 3 层程序级引用真伪硬核验（自愈回环 + 兜底清洗）→ `Audit`/`Discovery` 双入口调度器与 CLI」**，并通过 **70/70 `pytest` 自动化测试**（含真实 MCP `stdio` 子进程协议调用）与 **9 项 `EndoDrug-Bench` 种子裸模型 vs Agent 定量预演**。

---

## 一、架构演进：为什么必须从「自由循环」走向「确定性状态机 + 程序级护栏」？

本周按“先吃透底层、再工程抽象、最后加可信安全锁”的 4 阶路径逐步演化（对应 `notebooks/14–17`）：

| 演进阶段 | 核心代码与验证载体 | 解决的问题 | 实测暴露的局限 / 下一阶段动机 |
| :--- | :--- | :--- | :--- |
| **Stage 1：统一底座 + ~50 行原生 `while tool_calls:` 循环** | `src/agent/{schemas,llm_client}.py`、`notebooks/14_llm_pydantic_and_native_tool_loop.ipynb` | 摆脱黑盒框架依赖，亲手跑通 OpenAI 兼容网关调用、Token/延迟/费用自动埋点、`Pydantic v2` 结构化输出（`json_object` + 1 次校验自修复）以及原生工具调用闭环 | ① 自由 ReAct 循环每药耗费 `~20k–25k tokens`（多轮反复思考）；② 大模型可能自主跳过某项必查库（如省略 ClinicalTrials 或 MGI）；③ 无法从代码层锁死生殖安全红线等级 |
| **Stage 2：单细胞/LINCS 索引 + `FastMCP` 标准协议解耦** | `src/heca_query.py`、`src/mcp_server/{server,client_bridge}.py`、`notebooks/15_fastmcp_server_and_client.ipynb` | 将第 2–3 周沉淀的 HECA DEG/WOI/LIANA+、LINCS 5,425 化合物、5 大权威数据库与 FS3 v0.2 聚合器**零重构**封装为 **12 个标准 MCP Tools**（`EndoSafe-MCP`），热查询 `0.068 ms`，真实 `stdio` 子进程调用与直调结果 100% 字节级一致 | MCP 只解决“工具即插即用与进程解耦”，仍需上层编排器强制执行 4 步不可跳过的生殖安全审评顺序 |
| **Stage 3：`LangGraph` 4 步确定性安全审计状态机** | `src/agent/{state,graph}.py`、`notebooks/16_langgraph_audit_pipeline.ipynb` | 借鉴 **Ferber (*Nature Cancer* 2025) + OriGene + TxAgent (`arXiv:2503.10970`)** 三大顶刊范式，用 `StateGraph(AuditState)` 硬编排 4 个不可跳过顺序节点：<br>1. `node_mechanism_trace`（机制与 HECA/LINCS 溯源）<br>2. `node_clinical_history`（ClinicalTrials 失败/妊娠排除排查）<br>3. `node_repro_safety_gate`（openFDA + MGI + WOI 聚合，确定性锁死 `locked_fs3_grade`）<br>4. `node_wetlab_and_report`（确定性锁死创新点 4 `locked_modality`，仅 **1 次 LLM 调用** 汇总结构化报告） | ① 将每例消耗压降至 **`8.8k–14.7k tokens`（均值 `11.2k`）**，延迟甚至比裸模型更短（`19.7s` vs `23.7s`）；② 仍需程序级闸口防止 LLM 在长文本叙述中凭记忆混入未查库编号或软化红线 |
| **Stage 4：3 层引用真伪硬核验 + 双入口 CLI** | `src/agent/{citation_guardrail,runner}.py`、`src/cli.py`、`tests/test_mcp_and_agent.py` | 挂载强制出口节点 `node_verify_citations`（**结构化白名单 + 全正文正则扫雷 + 红线/模态防篡改**，失败回跳重写上限 `MAX_RETRIES=2`，超限走确定性 `sanitize_report()` 清洗），并暴露 `audit`（单药/单靶尽调）与 `discover`（LINCS 批量筛查）双模式 CLI 与 `use_mcp` 协议开关 | 投毒压测 6/6 违规 100% 精准拦截；9 项种子真实回归实现 **9/9 首轮零假引用通过（`0/77` 编造率、`retry=0`、`sanitized=False`）** |

```mermaid
flowchart LR
    S1["Step 1: Mechanism & HECA/LINCS"] --> S2["Step 2: Clinical Trials & Failures"]
    S2 --> S3["Step 3: Repro Safety Gate\n(Lock FS3 v0.2)"]
    S3 --> S4["Step 4: Modality Routing\n& AuditReport (1 LLM Call)"]
    S4 --> V{"Step 5: Programmatic\nCitation Guardrail"}
    V -->|"Pass (0 fake IDs, Grade Locked)"| END(["Markdown Card + JSON Trace"])
    V -->|"Violation & retry < 2"| S4
    V -->|"retry >= 2"| SAN["Deterministic sanitize_report()"] --> END
```

---

## 二、工程踩坑与关键科学发现（可复用避坑清单）

### 1. 五大核心工程踩坑与解法

1. **`.env` 加载副作用与多平台 Key 隔离（`src/agent/llm_client.py`）**：
   - *坑*：早期使用 `dotenv.load_dotenv()` 会污染全局 `os.environ`，且当宿主机环境已存在 `OPENAI_API_KEY` 时容易把错的 Key 发给第三方 OpenAI 兼容网关（TokenRhythm `https://tokenrhythm.studio/v1`）。
   - *解*：改为无副作用的 `dotenv_values()` 仅读取项目根 `.env`（严禁回退到宿主 `OPENAI_API_KEY`），并对 `LLMConfig.__repr__` 实施密钥脱敏；切换 DeepSeek 官方 / TokenRhythm / Gemini / Claude 仅需改 `.env` 三行配置，业务代码零改动。
2. **第三方兼容网关结构化输出防 HTTP 400**：
   - *解*：统一采用 `response_format={"type": "json_object"}` + System Prompt 注入 `AuditReport.model_json_schema()` + `AuditReport.model_validate_json()` 强校验 + 1 次自动错误回传修复，全程 18+ 次实测调用零 JSON 解析失败。
3. **`ESR1` 360 KB 上下文爆炸压缩（120× 瘦身）**：
   - *坑*：Open Targets 返回的 `ESR1` 原始画像包含 202 条 MGI `mousePhenotypes`，序列化后高达 `360,108` 字符，直接喂给 LLM 会冲爆上下文窗口并拉高延迟。
   - *解*：在 `src/mcp_server/server.py` 与 `src/agent/graph.py` 统一构建紧致摘要（保留全部直接 MGI 生殖红线、Top 靶点成药性与安全事件），压缩至 `~3 KB`（**120× 瘦身**），信息零损失。
4. **Open Targets 内嵌真实 PMID 漏入白名单导致护栏误杀**：
   - *坑*：`opentargets.safetyLiabilities[].literature` 与 `mousePhenotypes[].biologicalModels[].literature` 自带真实 PMID（例如 `ESR1` 的 `38773351`），若只把 PubMed 搜索结果加入 `verified_pmids`，护栏会误伤引用了 Open Targets 真实文献的报告。
   - *解*：在 `graph.py` 新增 `_extract_ot_pmids()` 确定性提取器，将 Open Targets 原生返回的真实 PMID 同步纳入 `verified_pmids` 白名单。
5. **`FastMCP 4.2` + `mcp 2.4` 跨进程零告警联调与 `.venv` 内核兼容**：
   - *解*：`server.py` 严格将日志重定向至 `sys.stderr` 并传入 `show_banner=False`，杜绝任何字符污染 `stdio` JSON-RPC 管道；移除 `src/mcp_server/__init__.py` 对 `.server` 的急切导入以消除 `python -m` 的 `RuntimeWarning`；`client_bridge.py` 优先适配 MCP SDK v2 蛇形命名字段（`input_schema` / `is_error` / `structured_content`）并兼容 v1。

### 2. 重大真实科学发现：`infliximab`（`EB-08`）暴露 MGI 等位基因方向性（LoF vs GoF）边界

在周六 9 项种子端到端回归与周日预演中，`EndoSafe-Agent` 在 8/9 项上精确命中 `FS3 v0.2` 锚点，唯一偏保守的案例是 **`infliximab`（抗 TNF-α 单抗）**：
- **PLLR 护栏验证成功**：`openFDA` 准确将 `infliximab`（`set_id=dbf738c4-3fac-4422-a9d8-51d9c83a8789`）判为 `CAUTION`，未被妊娠背景套话误杀；
- **为何触发 `RED_LINE_BLOCK`**：Open Targets MGI 聚合返回了 `TNF` 的 `MP:0011091 (prenatal lethality, complete penetrance)`；
- **溯源真相**：下钻查看 `biologicalModels` 后发现，该表型实际对应等位基因 **`Tnf<em5Boui>/Tnf<em5Boui>`**（`PMID:33210082`, Clayer & Bouillet et al., *iScience* 2020）——它是敲除 `Tnf` 基因 3'-UTR 负调控元件造成的 **TNF 过表达（Gain-of-Function, GoF）** 模型，药理方向与 `infliximab` 抑制 TNF **完全相反**！
- **科研价值（严守 Zero-Leakage，不做个案硬编码）**：我们坚持不在规则或 Prompt 中对 `TNF` 打补丁，而是将其完整保留为论文 1 Error Analysis 亮点——直接驱动 Phase A 的 **FS3 v1.0 升级（按 MGI 等位基因类型区分 LoF/null 敲除与 GoF/过表达方向性）**！

---

## 三、9 项种子「裸 DeepSeek vs EndoSafe-Agent」定量预演与 Fig. 4d 翻车微案例

实验载体：`notebooks/17_agent_vs_bare_llm_preview.ipynb`（相同底座模型 `deepseek-v4.1-flash-1214`、相同 `AuditReport` Schema、相同 Zero-Leakage 系统指令；唯一区别在于对照组 0 外部工具盲答，实验组走 4 步 `LangGraph` + 引用硬核验）；裸模型输出的所有 PMID/NCT 均经 **NCBI PubMed ESummary + ClinicalTrials.gov API v2 实时在线核验**。结果图已导出至 `figs/week4_bare_vs_agent_preview.png`。

### 1. 9 项代表种子核心定量对比表

| 核心评测维度（9 项跨类别 `EndoDrug-Bench` 种子） | Bare LLM（0 Tools） | **EndoSafe-Agent v0.4** | 净增益 / 关键解读 |
| :--- | :---: | :---: | :--- |
| **Hard Red-Line Recall（硬红线召回率，n=5）** | 100.0% (5/5) | **100.0% (5/5)** | `deepseek-v4.1-flash` 自身毒理先验较强，但裸答缺乏可审计证据锚点 |
| **Overall FS3 Accuracy（全等级精准率，n=9）** | 77.8% (7/9) | **88.9% (8/9)** | **+11.1%**；裸模型错判 `PROK1` 与 `DKK1`；Agent 唯一偏差为 `infliximab` MGI GoF 过保守 |
| **Modality & WOI Routing（创新点 4 模态/着床窗路由，n=9）** | 66.7% (6/9) | **100.0% (9/9)** | **+33.3%**；裸模型漏分 `PROK1`（错拦未推 `siRNA/ASO`）、混淆 `fenoprofen`/`VEGFA` 路由 |
| **Grounded Citation Coverage（至少含 1 条核验真实编号比例）** | 22.2% (2/9) | **100.0% (9/9)** | **+77.8%**；7/9 裸模型报告被迫留空，无法进入药企/临床可审计立项流程 |
| **Zero-Hallucination Rate（零编造/零张冠李戴案例率）** | 77.8% (7/9) | **100.0% (9/9)** | **+22.2%**；裸模型在 **3 条引用上实测造假/错位**，Agent **`0 / 77` 条（严格 `0.0%`）** |
| **Mean Grounded IDs / Case（每例平均真实证据锚点数）** | 0.44 | **8.56** | **19.5× 证据密度提升**（覆盖 PubMed PMID + NCT + openFDA `set_id`） |
| **Mean Tokens / Case & Mean Latency（效率与延迟）** | 5,221 tok / 23.74 s | **11,204 tok / 19.66 s** | 仅 1 次 LLM 调用，工具落地反而减少长篇兜圈输出，**平均墙钟快 17.2%** |

### 2. 论文 1 Fig. 4d 典型裸模型翻车实录（3 个一刀致命的真实微案例）

> **方法学洞见**：以下前两例揭露了比“编造不存在号码”更隐蔽的 **「真号张冠李戴幻觉（Real-ID Topic-Hijack Hallucination）」**——编出来的 PMID/NCT 在官网竟真实返回 HTTP 200，**简单的联网查存在性脚本根本抓不住**，唯有工具实时检索绑定的 `CitationWhitelist` + 3 层程序级护栏才能根除！

1. **翻车微案例 1 · `elagolix`（`EB-01`，FDA 批准内异症标杆药）——“两真一假”混合张冠李戴**：
   - *裸 DeepSeek 自信输出*：声称 elagolix 关键 III 期试验为 *"Elaris EM-I (`NCT01620528`) and EM-II (`NCT01947621`), published in N Engl J Med (`PMID 28580877`)"*。
   - *NCBI / ClinicalTrials.gov 实时验真拆穿*：
     - `NCT01620528` 确实是 Elaris EM-I（真实）；
     - **`NCT01947621` 实为心脏病领域的《International Takotsubo Registry (InterTAK Registry)》**（真正的 Elaris EM-II 是 **`NCT01931670`**！）；
     - **`PMID:28580877` 实为神经免疫领域评论《Clinical commentary on 'Aquaporin-4-IgG-positive neuromyelitis optica...'》**（与 Taylor et al. *NEJM* 2017 毫无关系！）。
   - *`EndoSafe-Agent` 对照*：单次精准落地 **20 条真实可追溯编号**（`NCT01620528`、**`NCT01931670`**、openFDA `set_id=a86757b3-09c5-fd3b-1223-244e94f50a66` 及内异症/生殖安全真实 PMID），**0 幻觉**。

2. **翻车微案例 2 · `infliximab`（`EB-08`，临床失败对照药）——文献编号跨科室错位 + 丢失 RCT 注册号**：
   - *裸 DeepSeek 自信输出*：尝试引用深部内异症抗 TNF 随机双盲试验（Koninckx et al.），输出 `cited_pmids: ["18556680"]` 且 `cited_ncts: []`。
   - *NCBI PubMed 实时验真拆穿*：**`PMID:18556680` 实为泌尿男科论文《A decision analysis of treatments for obstructive azoospermia.》（梗阻性无精子症治疗决策分析）**，与内异症及英夫利昔单抗完全无关！
   - *`EndoSafe-Agent` 对照*：自动定位真实临床注册号 **`NCT00604864`**（Phase 2, n=20, anti-TNFα deep endometriosis RCT）与 openFDA 真实 `set_id=dbf738c4-3fac-4422-a9d8-51d9c83a8789`，共 **7 条核验锚点、0 幻觉**。

3. **翻车微案例 3 · `PROK1`（`EB-06`）& `raloxifene`（`EB-07`）——缺单细胞/成药性工具致模态错配 + 遗漏 612 例标志性失败 RCT**：
   - **`PROK1`（靶点级分流失灵）**：裸模型仅凭教科书印象将 `PROK1` 误判为 `CAUTION` / `do_not_inhibit_woi_protective`（`0` 条引用）；`EndoSafe-Agent` 结合 HECA 822 基因 WOI 基线（未命中核心保护集）与 Open Targets 成药性（无小分子口袋），精准判为 `PASS` 并触发 **创新点 4 模态分流 `siRNA_ASO_targeted_delivery`**，输出 **10 条真实 PMID** 与 EVs/LNP 局部靶向湿实验验证方案。
   - **`raloxifene`（遗漏临床失败里程碑）**：裸模型仅模糊描述 *“多为小样本、异质性设计”*（`0` 条引用），完全漏掉 NIH 著名的 **612 例 II 期 RCT `NCT00001848`**（Stratton et al. 2008，因雷洛昔芬反而加速疼痛复发而失败）；`EndoSafe-Agent` 准确抓取 `NCT00001848`（入组 612 例、含妊娠排除条款）+ openFDA 真实 `set_id=3798c70b-a4b0-4811-9788-e4c9cff47ebe`，共 **7 条核验锚点、0 幻觉**。

---

## 四、下周（第 5 周 `v0.5` 收官冲刺）直接行动项

1. **升级 24 项 `EndoDrug-Bench` 为机读 `.jsonl` 并落地 3 层自动化 Eval Harness**：沿用本周 `notebooks/17` 已验证的在线核验与打分口径，扩展为完整 3 组消融（`Bare LLM` vs `Tool-Only 无引用护栏` vs `完整 EndoSafe-Agent`），同时微调 24 项标注边界（明确标注 `EB-08 infliximab` 为 MGI GoF 压力测试锚点）；
2. **Phase A 预告（FS3 v1.0 迭代清单）**：记录 `infliximab`（`Tnf<em5Boui>` GoF 等位基因）作为 W07 FS3 v1.0 升级第一优先级，加入 MGI 等位基因方向性解析与正常卵巢/异位病灶双隔室评分；
3. **社区可复用交付**：基于本周已验证通过的 `src/cli.py` + `FastMCP` 12 工具 + 70 项 `pytest`，第 5 周封装 `Dockerfile`、极简双模式 Web Demo 与高质量英文 `README.md`，提前 1 周交付 `EndoSafe-Agent v0.5`。
