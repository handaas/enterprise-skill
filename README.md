# 工商照面、多级股权穿透与双主体关联核查（`enterprise-skill`）

面向尽调、风控、反洗钱与招投标合规审核团队，查询目标企业的工商照面、实际控制人及控制链路、向上多级股东、向下对外投资版图与董监高任职，并支持通过 `--partner` 核查两家企业之间的隐性股权与高管交叉关联，输出交互股权图谱网页、A4 PDF 报告、Excel 关联台账、文字速报与 `data.json`。

## 一句话安装

```bash
pip install -r enterprise-skill/requirements.txt

# （可选）配置远端工商 MCP 服务地址与令牌；未配置时自动连接本地 handaas-mcp-server
export ENTERPRISE_MCP_URL="https://mcp.handaas.com/enterprise/enterprise_bigdata"
export ENTERPRISE_MCP_TOKEN="<你的专属令牌>"
```

> **令牌安全提示**：专属 `ENTERPRISE_MCP_TOKEN` 由你妥善保管，仅通过受控环境变量或客户端密钥设置注入，请勿写入 URL、代码仓库、日志或对话记录中，如发生泄露请立即轮换。

## 使用方法

### 1. 离线样例快速验证

```bash
python3 enterprise-skill/scripts/collect_data.py \
  --enterprise "示例科技股份有限公司" --dry-run \
  --output-dir enterprise-skill/output/v2/dry_demo --build
```

### 2. 单企业多级股权穿透与实控人核查

```bash
python3 enterprise-skill/scripts/collect_data.py \
  --enterprise "宁德时代新能源科技股份有限公司" \
  --output-dir enterprise-skill/output/v2/equity_case \
  --build --pdf
```

### 3. 双主体隐性关联路径核查（围串标/关联方审查）

```bash
python3 enterprise-skill/scripts/collect_data.py \
  --enterprise "宁德时代新能源科技股份有限公司" \
  --partner "比亚迪股份有限公司" \
  --output-dir enterprise-skill/output/v2/equity_partner_check \
  --build --pdf
```

### 4. 交付质量检查

```bash
python3 enterprise-skill/scripts/verify_gate.py --dir enterprise-skill/output/v2/equity_case
```
