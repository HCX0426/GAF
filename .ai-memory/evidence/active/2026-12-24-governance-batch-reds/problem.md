## Problem（症状 / 触发条件）

governance-batch 的 24 项检查中有 3 项持续失败，且已经连续多轮失败：

1. `session active`：会话文件 `.trash/.gaf_session_active` 过期于 2026-09-13，期间没有会话续期。
2. `3-step evidence`：`.ai-memory/evidence/` 下没有当日（2026-12-24）的 `<date>-<task>` 目录。
3. `M2 review-closure`：`.ai-memory/ops/claimed-activation.md` 末尾的 `REVIEW_TRIGGERED (trigger b445699f)` 之后没有 `📋 复盘` 写回。

触发条件：`python scripts/hooks/gaf_governance_batch.py --root . --no-fail`。

影响范围：治理批是事后巡检，不是阻断式门禁（`gate.py` 只跑 syntax-check 与三个 pytest 步骤），所以这三项红不拦提交；但「24 checks 全绿」这条基线长期不可用，红项退化成噪声，会掩盖新引入的真问题。
