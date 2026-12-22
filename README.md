# 工商照面、多级股权穿透、围串标核查与投资版图审计（`enterprise-skill`）

面向尽调、风控、反洗钱、审计与招投标合规审核团队，提供**单企业多级股权穿透**、**双主体隐性关联排查（`--partner`）**、**多主体围串标与利益冲突核查（`--mode conflict_check`）**以及**集团对外投资版图与分支健康度审计（`--mode portfolio`）**四大专项能力，并内置多页公开招投标采集与司法风险近12个月/历史已结时效双轨分层。全场景统一交付**可编辑 Word 专报（`.docx`，含高清矢量光栅图表）+ 多工作表 Excel 台账（`.xlsx`）+ 结构化 `data.json`**。

## 一句话安装

### 给智能体的一句话安装指引（旷湖 SKILL 平台）

将下方整段复制给你的 AI 智能体，仅替换最后一行的 Token 即可完成安装、配置并按需正式执行真实查询：

```text
请帮我安装并配置 enterprise-skill：
1. 阅读并遵循本 Skill 的 SKILL.md 与 README.md，仓库地址按网络环境二选一：
   国外环境：https://github.com/handaas/enterprise-skill
   国内环境：https://gitee.com/handaas/enterprise-skill
   按当前环境规范安装到实际包含 SKILL.md 的目录；保留已有配置，不默认全局注册。
2. 使用旷湖 SKILL 平台在线 MCP：配置 ENTERPRISE_MCP_URL（默认地址 https://mcp.handaas.com/enterprise/enterprise_bigdata，平台返回地址优先）；不部署本地 MCP，不索要 INTEGRATOR_ID / SECRET_ID / SECRET_KEY。
3. 将下方提供的完整 ENTERPRISE_MCP_TOKEN 仅作为本 Skill 专属环境变量 ENTERPRISE_MCP_TOKEN 注入运行 Python 的进程，不要配置或复用其他共享或跨 Skill 令牌变量；环境变量必须真正到达该进程，原样保留逗号等字符，不拆分、不解码、不放进 URL、不手动加 Bearer，不写入仓库、README、SKILL.md、示例配置、报告或终端历史，也不回显 Token 或原始鉴权错误。
4. 按本指引正式执行真实查询：使用 collect_data.py --build 按业务场景生成 Word 专报（.docx）、Excel 台账（.xlsx）、结构化 data.json，并通过 verify_gate.py 完成交付质量验收。安装依赖后在 Skill 目录运行 scripts/install_charts.py 校验离线 ECharts（隔离网络可用 --from-dir 指定本地资源目录），生成离线图表需要 Node.js，Word 高清图谱嵌入需本机可用 Chromium / Chrome / Edge。
5. 仅返回脱敏结果：安装目录、服务连接与工具元数据状态、真实查询数据范围与交付文件路径；缺少地址或 Token 时明确指出缺失项。

ENTERPRISE_MCP_TOKEN：<在此粘贴本人在旷湖 SKILL 平台获取的 enterprise-skill 专属完整 Token>
```

### 命令行手动安装与环境变量配置

```bash
python3 -m pip install -r enterprise-skill/requirements.txt
python3 enterprise-skill/scripts/install_charts.py

# （可选）配置远程在线 MCP 服务地址与专属令牌；未配置时自动连接本地 handaas-mcp-server
export ENTERPRISE_MCP_URL="https://mcp.handaas.com/enterprise/enterprise_bigdata"
export ENTERPRISE_MCP_TOKEN="<你的专属令牌>"
```

独立检出时从 Skill 根目录运行同一组命令，路径去掉前面的 `enterprise-skill/` 前缀即可。隔离网络可用 `python3 scripts/install_charts.py --from-dir <本地图表资源目录>` 校验并安装 ECharts 及许可证；图表生成和成品查看均支持离线。

> **令牌安全提示**：专属 `ENTERPRISE_MCP_TOKEN` 由你妥善保管，仅通过受控环境变量或客户端密钥设置注入，**切勿提交到 Git 代码仓库、写入 URL、日志或对话记录中**；如发生泄露请立即轮换。

## 运行环境与接入说明

- **运行依赖**：Python 3.10+（核心依赖见 [requirements.txt](requirements.txt)）；Node.js（推荐当前 LTS，用于本地 ECharts 静态 SVG 预渲染及 HTML 内联脚本校验；查看已生成成品无需 Node.js）；Word 专报依赖 `python-docx` 与 `Pillow`（本地生成 A4 场景封面插图），2x 高清图表通过 Playwright Chromium 或本机 Chrome / Edge 确定性软件渲染；若尚未安装浏览器，可执行 `python3 -m playwright install chromium`。
- **远程在线接入（推荐）**：在运行 Python 的进程中注入 `ENTERPRISE_MCP_URL` 与 `ENTERPRISE_MCP_TOKEN`；客户端直接读取进程环境变量，不从 Skill 目录配置文件读取密钥。接入后可运行 `python3 scripts/validate_config.py --allow-placeholders` 与 `python3 scripts/mcp_client.py ping` 核验连通与工具元数据。
- **本地 STDIO 联调（可选）**：未配置远程 URL 时，通过 `scripts/mcp_server_wrapper.py` 自动拉起相邻仓库 `handaas-mcp-server` 下的专属服务；网关凭据保留在服务端 `.env` 中（可用 `HANDAAS_MCP_SERVER_ROOT` 与 `HANDAAS_UNIFIED_ENV` 指定路径），本 Skill 不读取、不复制、不打印密钥。
- **查询边界与质量口径**：传入 `--dry-run` 仅使用离线样例验证链路、不消耗接口额度；省略 `--dry-run` 且连接配置就绪时将发起真实业务查询。所有示例命令中的 `output/` 路径均为本机输出目录，不包含在远端 Git 仓库中；`data.json` 在 `data_source.quality_report` 中分列章节覆盖率（`section_coverage_pct`）、各范围明细覆盖（`detail_coverage`）与字段完整率（`field_completeness`），并在 `data_source.call_usage` 记录调用统计与 `BILLING_UNKNOWN` 保护状态。
- **Word 跨平台版式与零截断门禁**：Word 专报采用场景化 A4 全出血封面、跨平台无衬线字体回退链（`微软雅黑` → `PingFang SC` / `Noto Sans CJK SC`，避免 macOS/Linux 字体变形）与分句完整性保护；每次构建由 `scripts/verify_gate.py` 自动核验文件组合、图文一致、括号闭合、无截断残尾与零内部工程术语泄露。

## 使用方法

### 1. 离线样例快速验证

```bash
python3 enterprise-skill/scripts/collect_data.py \
  --enterprise "示例科技股份有限公司" --dry-run \
  --output-dir enterprise-skill/output/dry_demo --build
```

### 2. 单企业多级股权穿透与实控人核查

```bash
python3 enterprise-skill/scripts/collect_data.py \
  --enterprise "宁德时代新能源科技股份有限公司" \
  --output-dir enterprise-skill/output/equity_catl \
  --build
```

### 3. 双主体隐性关联路径核查

```bash
python3 enterprise-skill/scripts/collect_data.py \
  --enterprise "宁德时代新能源科技股份有限公司" \
  --partner "比亚迪股份有限公司" \
  --output-dir enterprise-skill/output/equity_catl_partner_byd \
  --build
```

### 4. 多主体围串标与隐性利益冲突核查（3+ 主体）

自动交叉核验实际控制人标识（`entityId`）、直接/四级股东重叠（自动隔离公众证券托管席位）、高管与法代交叉（`humanId`/同名及子公司联动）、全量共同对外投资、总部与分支片区地址重合及司法时效双轨，输出 Word 报告、多表 Excel 台账与 `data.json`：

```bash
python3 enterprise-skill/scripts/collect_data.py \
  --mode conflict_check \
  --entities "比亚迪股份有限公司,弗迪电池有限公司,宁德时代新能源科技股份有限公司" \
  --output-dir enterprise-skill/output/equity_conflict_3peers \
  --build
```

### 5. 集团对外投资版图与分支机构健康度审计

融合四级穿透全量投资清单与对外投资工商详情，盘点全量存续 vs 注销/吊销异常主体、全资/控股/参股层级（保留接口原值精度）、省份布局、成立年份波次、上市/挂牌系企业、二级平台枢纽、分支治理与司法时效双轨：

```bash
python3 enterprise-skill/scripts/collect_data.py \
  --mode portfolio \
  --enterprise "比亚迪股份有限公司" \
  --output-dir enterprise-skill/output/equity_portfolio_byd \
  --build
```

### 6. 按需补采投资和公开标讯

`--invest-max-pages` 支持按企业全称分页采集对外投资明细，每页 50 条，最多 100 页。`--deep-bid-pages` 支持采集主要主体的公开标讯，每页 50 条，最多 20 页。围串标场景按各参评主体分别采集，双主体场景的扩展范围适用于主企业。默认采集和深采遇到 1,000 条的来源上限时会提示，报告列出已采条数、样本统计及代表公告，整体总量和覆盖率待核实。省略这两个参数时沿用默认采集范围。

### 7. 重编译与交付质量检查

```bash
python3 enterprise-skill/scripts/build_deliverables.py \
  --input enterprise-skill/output/equity_catl/data.json \
  --output-dir enterprise-skill/output/equity_catl

python3 enterprise-skill/scripts/verify_gate.py enterprise-skill/output/equity_catl
```

## 交付物清单

全场景统一仅输出 **可编辑 Word 专报（`.docx`）+ 多工作表 Excel 台账（`.xlsx`）+ 结构化 `data.json`**。Word 专报采用以下报告格式：A4 独立封面（首页隐藏页眉、页脚）、正文使用微软雅黑、报告开头的「数据洞察」、2x Retina 高清嵌入图表与文末附录（`附录一：口径与边界` + `附录二：指标口径与专业术语注释`），并由 `verify_gate.py` 检查文件格式、章节、图表和数据一致性。

| 场景模式 | Word 专报（`.docx`） | Excel 台账（`.xlsx`） | 结构化数据 |
| --- | --- | --- | --- |
| 单企业 / 双主体关联（默认） | `多级股权穿透分析专报_<主体>.docx`（含双向穿透拓扑、股东/投资/双主体核查高清图表、工商照面、司法双轨与两个附录） | `多级股权穿透与关联台账_<主体>.xlsx`（6–7 表） | `data.json` |
| 多主体围串标核查（`conflict_check`） | `多主体围串标与利益冲突核查专报_<主题>.docx`（含冲突拓扑与 5 张高清图表） | `多主体关联冲突核查台账_<主题>.xlsx`（5 表） | `data.json` |
| 集团对外投资审计（`portfolio`） | `集团对外投资与分支健康度审计专报_<主体>.docx`（含 4 张高清结构图表） | `集团对外投资与分支审计台账_<主体>.xlsx`（7 表） | `data.json` |

### 快速查看示例交付物

全部业务场景示例成品已整理在 [examples/README.md](examples/README.md)，点击下方链接可直接快速查看：

| 示例场景 | 模式 | 快速查看 |
| --- | --- | --- |
| 宁德时代新能源科技股份有限公司 企业大数据报告 | `enterprise` | [Word](examples/equity_catl/多级股权穿透分析专报_宁德时代新能源科技股份有限公司.docx) · [Excel](examples/equity_catl/多级股权穿透与关联台账_宁德时代新能源科技股份有限公司.xlsx) · [JSON](examples/equity_catl/data.json) · [说明](examples/equity_catl/README.md) |
| 宁德时代新能源科技股份有限公司 企业大数据报告 | `enterprise` | [Word](examples/equity_catl_partner_byd/多级股权穿透分析专报_宁德时代新能源科技股份有限公司.docx) · [Excel](examples/equity_catl_partner_byd/多级股权穿透与关联台账_宁德时代新能源科技股份有限公司.xlsx) · [JSON](examples/equity_catl_partner_byd/data.json) · [说明](examples/equity_catl_partner_byd/README.md) |
| 比亚迪 vs 弗迪电池 vs 宁德时代 — 多主体围串标与隐性利益冲突核查报告 | `conflict_check` | [Word](examples/equity_conflict_3peers/多主体围串标与利益冲突核查专报_比亚迪_vs_弗迪电池_vs_宁德时代.docx) · [Excel](examples/equity_conflict_3peers/多主体关联冲突核查台账_比亚迪_vs_弗迪电池_vs_宁德时代.xlsx) · [JSON](examples/equity_conflict_3peers/data.json) · [说明](examples/equity_conflict_3peers/README.md) |
| 比亚迪股份有限公司 — 集团对外投资版图与分支机构健康度审计报告 | `portfolio` | [Word](examples/equity_portfolio_byd/集团对外投资与分支健康度审计专报_比亚迪股份有限公司.docx) · [Excel](examples/equity_portfolio_byd/集团对外投资与分支审计台账_比亚迪股份有限公司.xlsx) · [JSON](examples/equity_portfolio_byd/data.json) · [说明](examples/equity_portfolio_byd/README.md) |

## 目录结构与延伸阅读

```text
enterprise-skill/
├── README.md                      # 安装、配置与使用指南
├── PRODUCT_README.md              # 面向业务用户的产品介绍与场景说明
├── SKILL.md                       # 智能体使用契约、场景路由与写作规范
├── requirements.txt               # 本 Skill 独立运行依赖
├── agents/openai.yaml             # 智能体元数据定义
├── assets/config.example.json     # 脱敏示例配置
├── examples/                      # 业务场景示例交付物与说明（见 examples/README.md）
├── references/
│   ├── deliverable-spec.md        # 交付物规格说明
│   └── mcp-tools-reference.md     # MCP 工具参考 — enterprise-mcp-server
└── scripts/
    ├── collect_data.py            # 数据采集、清洗、建模与 data.json 生成
    ├── build_deliverables.py      # 按场景清单离线编译交付物
    ├── verify_gate.py             # 交付物结构、图文、零截断与防泄露门禁
    ├── install_charts.py          # 离线 ECharts 校验与安装
    ├── mcp_client.py              # 专属单域 MCP 客户端
    ├── validate_config.py         # 环境与配置自检
    └── mcp_server_wrapper.py      # 本地 STDIO 服务安全启动器
```

- [使用流程、意图路由与执行契约（SKILL.md）](SKILL.md)
- [产品介绍与业务场景说明（PRODUCT_README.md）](PRODUCT_README.md)
- [业务场景示例交付物总览（examples/README.md）](examples/README.md)
- [交付物规格说明（`enterprise-skill`）](references/deliverable-spec.md)
- [MCP 工具参考 — enterprise-mcp-server](references/mcp-tools-reference.md)
