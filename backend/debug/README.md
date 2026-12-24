# debug

排障工具：执行日志打包成 tar.gz、LLM 辅助分析、崩溃报告、备份记录。

## 入口

`urls.py` → `/api/v2/debug/`。`services.py::pack_logs` / `pack_execution_logs` 由
`protocol/services.py` 异步触发；`tasks.py` 是打包与分析两个异步任务。

## 职责

- `pack_execution_logs(execution_id)`：按执行 ID 打 tar.gz。
- `pack_execution_logs_task`：异步版；`analyze_log_archive`：抽日志 → 组 prompt → 调 LLM → 存结果。
- `CrashReport`：前端崩溃上报；`BackupRecord`（表 `debug_backuprecord`）：备份留痕。
- 注意：`backend/debug/` 下还混着 16 个日期目录（`20260816`…`20261224`）的运行时产物，
  与代码同目录，清理前先确认无引用。

## 依赖

依赖：`gaf_core` 3、`gaf_ai` 1、`tasks` 1、`skills` 1、`accounts` 1。
被依赖：`gaf_core` 2、`protocol`。

## 接口

- REST `/api/v2/debug/`：`crash-reports/`、`debug-logs/`、`analysis-results/`。
- 异步任务：`debug.tasks.pack_execution_logs_task`、`debug.tasks.analyze_log_archive`
  （均未进 `beat_schedule`，按调用触发）。

## 数据模型

`DebugLogArchive`、`LLMAnalysisResult`、`BackupRecord`(debug_backuprecord)、`CrashReport`。迁移 3 个。

## 不管什么

- 日志采集与检索本身（`gaf_core/handlers.py`、`gaf_core/log_files.py`）。
- 运行期性能指标与看门狗（`gaf_core/perf_monitor.py`）。
- 崩溃堆栈的自动修复，只做打包与人工/LLM 分析。

## 测试

`backend/debug/tests/`（3 个文件）：

    uv run --no-sync pytest backend/debug/tests -q
