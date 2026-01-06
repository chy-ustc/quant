# 收盘复盘（15:30）——持仓/成交/AI

目标：每个交易日收盘后（默认 15:30）自动拉取 **当前持仓** + **当日成交**，并生成：
- 结构化数据：`summary.json`、`positions.csv`、`trades.csv`
- 人类可读报告：`review.md`、`review.xlsx`
- AI 复盘（可选）：`ai_prompt.txt`、`ai_review.md`

## 1) 一次性准备

确保 `.env` 里有 miniQMT 配置（示例见 `.env.example`）：
- `XTQUANT_PATH`
- `QMT_USERDATA`
- `QMT_ACCOUNT`
- `QMT_ACCOUNT_TYPE`
- `QMT_SESSION`

如需 AI 复盘，再补充（建议放 `.env.local` 或系统环境变量）：
- `OPENAI_API_KEY`
- `OPENAI_BASE_URL`（可选，默认 `https://api.openai.com/v1`）
- `OPENAI_MODEL`（默认 `gpt-4o-mini`）
  
如使用 Claude/Anthropic（或你的 Claude Code 中转），再补充：
- `REVIEW_LLM_PROVIDER=anthropic`（可选）
- `ANTHROPIC_AUTH_TOKEN`（或 `ANTHROPIC_API_KEY` 二选一）
- `ANTHROPIC_BASE_URL`（例如你的中转地址）
- `ANTHROPIC_MODEL`（或设置 `ANTHROPIC_DEFAULT_OPUS_MODEL`）
  
如更推荐用 CLI 方式（避免中转 API 协议差异）：
- Claude Code：`REVIEW_LLM_PROVIDER=claude_cli`（底层调用 `claude -p`）
- Codex：`REVIEW_LLM_PROVIDER=codex_cli`（底层调用 `codex exec`）

## 2) 手动运行

- 仅生成结构化数据 + Markdown/Excel：
  - `quant-review`
- 等待到 15:30 再执行：
  - `quant-review --wait --review-time 15:30`
- 启用 AI 复盘：
  - OpenAI 兼容：`quant-review --llm --llm-provider openai_chat`
  - Codex 中转（responses API）：`quant-review --llm --llm-provider openai_responses`
  - Claude/Anthropic：`quant-review --llm --llm-provider anthropic`
  - Claude CLI：`quant-review --llm --llm-provider claude_cli`
  - Codex CLI：`quant-review --llm --llm-provider codex_cli`

也可以直接双击运行：
- `trading-review.bat`

## 3) 自动运行（推荐：Windows 任务计划）

仓库已提供：`auto-review.bat`（会写日志到 `logs/review.log`）。

示例：每个工作日 15:30 运行一次：
```powershell
schtasks /create /tn "ETF收盘复盘" /tr "D:\howiecheng\quant\auto-review.bat" /sc weekly /d MON,TUE,WED,THU,FRI /st 15:30 /f
```

查看/删除任务：
```powershell
schtasks /query /tn "ETF收盘复盘"
schtasks /delete /tn "ETF收盘复盘" /f
```

## 4) 输出目录

默认输出到 `docs/output/review/<YYYY-MM-DD>/`：
- `review.md`：当天复盘报告
- `review.xlsx`：Summary/Positions/Trades/AI 多 sheet
- `summary.json`：完整结构化汇总（用于后续分析/回测对账）
- `positions.csv`、`trades.csv`
- `ai_prompt.txt`、`ai_review.md`（开启 LLM 才会有）
