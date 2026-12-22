# enterprise-skill：业务场景示例交付物

本目录与 [README.md](../README.md)、[PRODUCT_README.md](../PRODUCT_README.md) 中的业务场景一一对应，提供可直接打开查阅的最新完整交付物组合。

| 场景标题 | 模式 | 示例对象 | 快速查看交付物 |
| --- | --- | --- | --- |
| [宁德时代新能源科技股份有限公司 企业大数据报告](equity_catl/README.md) | `enterprise` | 宁德时代新能源科技股份有限公司 | [Word](equity_catl/多级股权穿透分析专报_宁德时代新能源科技股份有限公司.docx) · [Excel](equity_catl/多级股权穿透与关联台账_宁德时代新能源科技股份有限公司.xlsx) · [JSON](equity_catl/data.json) |
| [宁德时代新能源科技股份有限公司 企业大数据报告](equity_catl_partner_byd/README.md) | `enterprise` | 宁德时代新能源科技股份有限公司 | [Word](equity_catl_partner_byd/多级股权穿透分析专报_宁德时代新能源科技股份有限公司.docx) · [Excel](equity_catl_partner_byd/多级股权穿透与关联台账_宁德时代新能源科技股份有限公司.xlsx) · [JSON](equity_catl_partner_byd/data.json) |
| [比亚迪 vs 弗迪电池 vs 宁德时代 — 多主体围串标与隐性利益冲突核查报告](equity_conflict_3peers/README.md) | `conflict_check` | 比亚迪 vs 弗迪电池 vs 宁德时代 | [Word](equity_conflict_3peers/多主体围串标与利益冲突核查专报_比亚迪_vs_弗迪电池_vs_宁德时代.docx) · [Excel](equity_conflict_3peers/多主体关联冲突核查台账_比亚迪_vs_弗迪电池_vs_宁德时代.xlsx) · [JSON](equity_conflict_3peers/data.json) |
| [比亚迪股份有限公司 — 集团对外投资版图与分支机构健康度审计报告](equity_portfolio_byd/README.md) | `portfolio` | 比亚迪股份有限公司 | [Word](equity_portfolio_byd/集团对外投资与分支健康度审计专报_比亚迪股份有限公司.docx) · [Excel](equity_portfolio_byd/集团对外投资与分支审计台账_比亚迪股份有限公司.xlsx) · [JSON](equity_portfolio_byd/data.json) |

## 说明与归档

- 场景元数据清单：[scenarios.json](scenarios.json)
- 以上示例均由实测数据按当前规范离线复编而成；各项指标口径、样本边界及局限详见各场景子目录 `README.md` 与报告文末「口径与边界」。
- 早期历史验收批次（2026-10-27）原始记录保留在本地 `test-records/live-replaced-20261027/`（仅本地审计留档，不随远端仓库发布）。
- 若场景包含 HTML 交互看板/报告，支持在浏览器中直接打开、离线交互筛选以及通过打印功能导出 PDF。
