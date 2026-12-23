## Solution（解决步骤）

1. 续期会话：`python scripts/bootstrap/check_session_active.py --create`，TTL 24h，产物落 `.trash/`（已 gitignore），仓库树保持干净。
2. 建当日证据目录 `.ai-memory/evidence/active/2026-12-24-governance-batch-reds/`，三个文件写实跑读数，不留占位符。
3. 按 Q1-Q4 写回 M2 复盘块到 `.ai-memory/ops/claimed-activation.md` 末尾，紧跟最后一个 `REVIEW_TRIGGERED` 标记行。
4. 重跑治理批，确认 24/24。
