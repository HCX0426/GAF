"""调试日志分析 Celery 任务：读取 zip → 提取日志内容 → 构建 prompt → 调用 LLM → 保存结果"""

import json
import logging
import os
import zipfile

from celery import shared_task

logger = logging.getLogger(__name__)

MAX_LOG_CHARS = 30000


def _extract_log_content(zip_path: str) -> str:
    """从 zip 归档中提取日志文本内容

    提取两类内容：
    1. ``logs/*`` — 纯文本日志（原有行为）
    2. ``structured/*.jsonl`` — 结构化 JSONL 日志（spec 阶段 3.4），
       每行一个 JSON 对象，含 confidence/threshold/roi/screenshot_path
       等字段。解析后格式化为 LLM 易读文本，让 LLM 能基于精确数值推理。

    Args:
        zip_path: zip 文件路径

    Returns:
        合并后的日志文本（纯文本 + 结构化摘要），截断到 MAX_LOG_CHARS
    """
    log_parts = []

    try:
        with zipfile.ZipFile(zip_path, 'r') as zf:
            names = zf.namelist()
            # 1. Plain-text logs under logs/
            for name in names:
                if name.startswith('logs/') and not name.endswith('/'):
                    try:
                        content = zf.read(name).decode('utf-8', errors='replace')
                        log_parts.append(f"=== {name} ===\n{content}")
                    except Exception:
                        logger.warning("debug: failed to read log entry %r from zip", name, exc_info=True)
                        continue

            # 2. Structured JSONL logs under structured/ (spec 阶段 3.4)
            structured_summary = _extract_structured_jsonl(zf, names)
            if structured_summary:
                log_parts.append(structured_summary)

    except (zipfile.BadZipFile, OSError) as exc:
        logger.error("读取 zip 文件失败: %s", exc)
        return ""

    combined = "\n\n".join(log_parts)
    if len(combined) > MAX_LOG_CHARS:
        combined = combined[:MAX_LOG_CHARS] + "\n\n[日志内容已截断]"

    return combined


def _extract_structured_jsonl(zf: zipfile.ZipFile, names: list[str]) -> str:
    """Extract and summarize structured JSONL files from the zip (spec 阶段 3.4).

    Parses each .jsonl line as JSON and formats a compact summary:
    - Failed nodes: full detail (confidence/threshold/roi/screenshot_path/error)
    - Successful nodes: one-liner

    Args:
        zf: Open ZipFile handle.
        names: List of entry names in the zip.

    Returns:
        Formatted summary string, or empty string if no structured logs found.
    """
    import json

    structured_names = [
        n for n in names
        if n.startswith('structured/') and n.endswith('.jsonl') and not n.endswith('/')
    ]
    if not structured_names:
        return ''

    max_chars = 8000
    lines_out: list[str] = []
    total_chars = 0
    failed_count = 0
    success_count = 0

    for name in structured_names:
        try:
            raw = zf.read(name).decode('utf-8', errors='replace')
        except Exception:
            logger.warning("debug: failed to read structured jsonl %r from zip", name, exc_info=True)
            continue

        for line in raw.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                # 损坏行跳过，但要留痕：诊断时"少了一行"必须有据可查
                logger.warning(
                    "debug: 跳过无法解析的 structured 行 %r: %s", name, line[:200],
                )
                continue

            success = entry.get('success', False)
            if success:
                success_count += 1
                node_id = entry.get('node_id', '?')
                node_type = entry.get('node_type', '?')
                elapsed_ms = entry.get('elapsed_ms', 0)
                formatted = f"  ✅ step={entry.get('step_index', '?')} {node_type}({node_id}) {elapsed_ms}ms"
            else:
                failed_count += 1
                node_id = entry.get('node_id', '?')
                node_type = entry.get('node_type', '?')
                elapsed_ms = entry.get('elapsed_ms', 0)
                confidence = entry.get('confidence')
                threshold = entry.get('threshold')
                roi = entry.get('roi_physical')
                screenshot = entry.get('screenshot_path', '')
                error_msg = entry.get('error_msg', '')
                auto_heal = entry.get('auto_heal_attempts', [])

                formatted = f"  ❌ step={entry.get('step_index', '?')} {node_type}({node_id}) {elapsed_ms}ms"
                if confidence is not None:
                    formatted += f" confidence={confidence}"
                if threshold is not None:
                    formatted += f" threshold={threshold}"
                if roi:
                    formatted += f" roi={roi}"
                if auto_heal:
                    formatted += f" auto_heal={auto_heal}"
                if screenshot:
                    formatted += f" screenshot={screenshot}"
                if error_msg:
                    formatted += f"\n     error: {error_msg[:300]}"

            if total_chars + len(formatted) > max_chars:
                lines_out.append(
                    f"  [结构化日志已截断，已解析 {failed_count} 失败 / {success_count} 成功节点]"
                )
                break
            lines_out.append(formatted)
            total_chars += len(formatted) + 1
        else:
            continue
        break  # inner break hit, stop processing further files

    if not lines_out:
        return ''

    header = (
        f"=== structured/*.jsonl (结构化日志摘要, "
        f"{failed_count} 失败 / {success_count} 成功) ===\n"
    )
    return header + '\n'.join(lines_out)


def _build_analysis_prompt(skill_data: dict, log_content: str) -> list:
    """根据 Skill 定义构建 LLM 分析 prompt

    Args:
        skill_data: Skill 定义字典，包含 parsing_steps 和 output_template
        log_content: 提取的日志文本内容

    Returns:
            消息列表，用于 LLM chat 接口
    """
    parsing_steps = skill_data.get('parsing_steps', [])
    output_template = skill_data.get('output_template', {})
    description = skill_data.get('description', '')

    steps_text = "\n".join(
        f"{i + 1}. {step}" for i, step in enumerate(parsing_steps)
    )

    template_text = json.dumps(output_template, ensure_ascii=False, indent=2)

    system_prompt = (
        f"你是一个日志分析专家。请按照以下步骤分析日志内容。\n\n"
        f"## Skill: {skill_data.get('name', '未知')}\n"
        f"## 描述: {description}\n\n"
        f"## 分析步骤:\n{steps_text}\n\n"
        f"## 输出格式:\n{template_text}\n\n"
        f"请严格按照输出格式返回分析结果，使用 JSON 格式。"
    )

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": f"请分析以下日志内容：\n\n{log_content}"},
    ]

    return messages


@shared_task(acks_late=True, max_retries=2, retry_backoff=60)
def pack_execution_logs_task(execution_id):
    """异步打包单个 TaskExecution 的日志目录为 tar.gz (spec §8.2).

    包装 ``LogPackService.pack_execution_logs`` — 任务执行完成时由
    ``protocol/services.py`` 通过 ``transaction.on_commit`` 触发,
    确保 DB 行已落盘后才读取 ``<debug_dir>/logs/<execution_id>/``.

    Args:
        execution_id: ``TaskExecution.id`` (字符串或整数).

    Returns:
        归档文件路径, 或 None (源目录不存在时).
    """
    from debug.services import LogPackService

    return LogPackService.pack_execution_logs(execution_id)


@shared_task(bind=True, max_retries=2, acks_late=True)
def analyze_log_archive(self, analysis_result_id: int, user_id: int):
    """异步分析日志归档：提取日志内容 → 根据 Skill 构建 prompt → 调用 LLM → 保存结果

    Args:
        analysis_result_id: LLMAnalysisResult 的 ID
        user_id: 发起分析的用户 ID
    """
    from debug.models import DebugLogArchive, LLMAnalysisResult
    from qa.cost_control import CostControlService
    from qa.llm_client import LLMAPIError, LLMTimeoutError

    try:
        analysis_result = LLMAnalysisResult.objects.get(id=analysis_result_id)
    except LLMAnalysisResult.DoesNotExist:
        logger.error("LLMAnalysisResult %s 不存在", analysis_result_id)
        return

    log_archive = analysis_result.log_archive
    skill = analysis_result.skill

    try:
        zip_path = log_archive.zip_file_path
        if not os.path.isfile(zip_path):
            raise FileNotFoundError(f"日志归档文件不存在: {zip_path}")

        log_content = _extract_log_content(zip_path)
        if not log_content:
            raise ValueError("未能从归档中提取到日志内容")

        import yaml
        skill_data = yaml.safe_load(skill.yaml_content) if skill.yaml_content else {}
        if not isinstance(skill_data, dict):
            skill_data = {
                'name': skill.name,
                'description': skill.description,
                'parsing_steps': ['分析日志中的错误和异常'],
                'output_template': {
                    'errors': [],
                    'warnings': [],
                    'suggestions': [],
                },
            }

        messages = _build_analysis_prompt(skill_data, log_content)

        # Unified LLM call path: use call_llm() so the debug analysis
        # benefits from the 4-level fallback chain (preferred → backup
        # → local → offline) and cost tracking, just like all other
        # AI features. Previously this task constructed its own
        # LLMClient from LLM_API_KEY/LLM_PROVIDER/LLM_BASE_URL/LLM_MODEL
        # settings, bypassing the router entirely.
        from gaf_ai.llm_service import call_llm

        llm_result = call_llm(
            messages=messages,
            temperature=0.3,
            max_tokens=4096,
        )

        content = llm_result.get('content', '')
        model_used = llm_result.get('model', 'unknown')
        route = llm_result.get('route', '')
        input_tokens = llm_result.get('input_tokens', 0)
        output_tokens = llm_result.get('output_tokens', 0)

        try:
            parsed_result = json.loads(content)
        except json.JSONDecodeError:
            parsed_result = {"raw_content": content}

        suggestions = parsed_result.get('suggestions', [])
        if isinstance(suggestions, str):
            suggestions = [suggestions]

        analysis_result.result_data = parsed_result
        analysis_result.suggestions = suggestions
        analysis_result.model_name = model_used
        analysis_result.save(update_fields=[
            'result_data', 'suggestions', 'model_name',
        ])

        log_archive.analysis_status = DebugLogArchive.AnalysisStatus.COMPLETED
        log_archive.save(update_fields=['analysis_status'])

        CostControlService.record_usage(
            user_id=user_id,
            model_name=model_used,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            call_type='analysis',
        )

        logger.info(
            "日志分析完成: archive=%s, model=%s, route=%s, tokens=%d/%d",
            log_archive.id, model_used, route,
            input_tokens, output_tokens,
        )

    except (LLMAPIError, LLMTimeoutError) as exc:
        logger.error("日志分析 LLM 调用失败: %s", exc)
        analysis_result.result_data = {"error": str(exc)}
        analysis_result.suggestions = [f"LLM 调用失败: {exc}"]
        analysis_result.save(update_fields=['result_data', 'suggestions'])

        log_archive.analysis_status = DebugLogArchive.AnalysisStatus.PENDING
        log_archive.save(update_fields=['analysis_status'])

    except Exception as exc:
        logger.error("日志分析任务异常: %s", exc)
        analysis_result.result_data = {"error": str(exc)}
        analysis_result.suggestions = [f"分析失败: {exc}"]
        analysis_result.save(update_fields=['result_data', 'suggestions'])

        log_archive.analysis_status = DebugLogArchive.AnalysisStatus.PENDING
        log_archive.save(update_fields=['analysis_status'])
