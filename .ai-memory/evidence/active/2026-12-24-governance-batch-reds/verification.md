## Verification（验证）

$ .venv/Scripts/python.exe scripts/bootstrap/check_session_active.py --check
$ .venv/Scripts/python.exe scripts/hooks/check_3step_evidence.py --strict
$ .venv/Scripts/python.exe scripts/hooks/check_claimed_rules.py --no-record
$ .venv/Scripts/python.exe scripts/hooks/gaf_governance_batch.py --root . --no-fail

预期：四条均 rc=0；治理批输出 `24/24 passed`，`FAILED:` 列表消失。
