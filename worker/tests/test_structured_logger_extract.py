"""extract_result_fields 按 node_type 抽取结果字段。

从 ``test_structured_logger.py`` 按被测单元拆出（TD-437）: 只搬代码, 断言未改。
"""
from __future__ import annotations

from utils.structured_logger import extract_result_fields

# ============================================================
# extract_result_fields
# ============================================================

class TestExtractResultFields:
    def test_template_match_extracts_all_fields(self):
        data = {
            "confidence": 0.95,
            "x": 100,
            "y": 200,
            "match_loc": {"x": 50, "y": 60},
            "screenshot_path": "debug/match.png",
            "auto_heal_method": "WGC",
        }
        config = {"threshold": 0.8, "roi": [10, 20, 30, 40]}
        out = extract_result_fields("template_match", data, config)
        assert out["confidence"] == 0.95
        assert out["threshold"] == 0.8
        assert out["match_location"] == {"x": 50, "y": 60}  # match_loc wins
        assert out["roi_base"] == [10, 20, 30, 40]
        assert out["screenshot_path"] == "debug/match.png"
        assert out["auto_heal_attempts"] == ["WGC"]

    def test_template_match_falls_back_to_xy_when_no_match_loc(self):
        data = {"confidence": 0.95, "x": 100, "y": 200}
        config = {"threshold": 0.8}
        out = extract_result_fields("template_match", data, config)
        assert out["match_location"] == {"x": 100, "y": 200}

    def test_click_extracts_only_screenshot_path(self):
        data = {"x": 100, "y": 200, "screenshot_path": "debug/click.png"}
        config = {}
        out = extract_result_fields("click", data, config)
        # click nodes have no confidence/threshold/roi
        assert "confidence" not in out
        assert "threshold" not in out
        assert "roi_base" not in out
        assert out["screenshot_path"] == "debug/click.png"

    def test_non_dict_result_returns_empty(self):
        out = extract_result_fields("template_match", None, {})
        assert out == {}
        out = extract_result_fields("template_match", "string_result", {})
        assert out == {}

    def test_empty_screenshot_path_omitted(self):
        data = {"screenshot_path": ""}
        out = extract_result_fields("click", data, {})
        assert "screenshot_path" not in out


# ============================================================
# extract_result_fields — 新增节点分支 (spec 阶段 3.1 — 任务 1.3)
# ============================================================

class TestExtractResultFieldsClickBranch:
    """click 分支：提取坐标、点击参数、竞态防护结果字段。"""

    def test_click_extracts_match_location_from_xy(self):
        data = {"x": 960, "y": 540}
        out = extract_result_fields("click", data, {})
        assert out["match_location"] == {"x": 960, "y": 540}

    def test_click_extracts_click_input_when_present(self):
        """点击坐标可能与输出坐标不同（经过坐标变换），需独立保留。"""
        data = {"x": 960, "y": 540, "x_in": 100, "y_in": 200}
        out = extract_result_fields("click", data, {})
        assert out["match_location"] == {"x": 960, "y": 540}
        assert out["click_input"] == {"x": 100, "y": 200}

    def test_click_extracts_optional_click_params(self):
        """button/clicks/interval/coord_type/normalization_applied 应原样保留。"""
        data = {
            "x": 100, "y": 200,
            "button": "right",
            "clicks": 2,
            "interval": 0.1,
            "coord_type": "normalized",
            "normalization_applied": True,
        }
        out = extract_result_fields("click", data, {})
        assert out["button"] == "right"
        assert out["clicks"] == 2
        assert out["interval"] == 0.1
        assert out["coord_type"] == "normalized"
        assert out["normalization_applied"] is True

    def test_click_omits_optional_params_when_absent(self):
        """未提供的可选字段不应出现在输出中。"""
        data = {"x": 100, "y": 200}
        out = extract_result_fields("click", data, {})
        assert "button" not in out
        assert "click_input" not in out

    def test_click_extracts_race_protection_fields(self):
        """竞态防护结果（spec 阶段 4.2）应进 JSONL 便于 AI 诊断。"""
        data = {
            "x": 100, "y": 200,
            "expect_screen_change": True,
            "screen_change_outcome": "CHANGED",
        }
        out = extract_result_fields("click", data, {})
        assert out["expect_screen_change"] is True
        assert out["screen_change_outcome"] == "CHANGED"

    def test_click_without_coordinates_returns_only_common_fields(self):
        """无坐标的 click 结果（罕见但需兼容）只返回公共字段。"""
        data = {"screenshot_path": "debug/click.png"}
        out = extract_result_fields("click", data, {})
        assert "match_location" not in out
        assert out["screenshot_path"] == "debug/click.png"


class TestExtractResultFieldsOcrBranch:
    """ocr 分支：提取识别文本、置信度、box、期望文本。"""

    def test_ocr_extracts_first_10_texts_truncated(self):
        texts = [f"text_{i}" for i in range(15)]
        data = {"texts": texts, "text_count": 15}
        out = extract_result_fields("ocr", data, {})
        assert len(out["texts"]) == 10
        assert out["texts"] == [f"text_{i}" for i in range(10)]
        assert out["text_count"] == 15

    def test_ocr_truncates_long_text_to_200_chars(self):
        long_text = "x" * 300
        data = {"texts": [long_text]}
        out = extract_result_fields("ocr", data, {})
        assert len(out["texts"][0]) == 200

    def test_ocr_extracts_confidences_and_boxes_top10(self):
        data = {
            "texts": ["a", "b", "c"],
            "confidences": [0.95, 0.88, 0.72],
            "boxes": [[1, 2, 3, 4], [5, 6, 7, 8], [9, 10, 11, 12]],
        }
        out = extract_result_fields("ocr", data, {})
        assert out["confidences_top10"] == [0.95, 0.88, 0.72]
        assert out["boxes_top10"] == [[1, 2, 3, 4], [5, 6, 7, 8], [9, 10, 11, 12]]

    def test_ocr_extracts_expected_text_for_failure_diagnosis(self):
        data = {"texts": [], "expected_text": "确定"}
        out = extract_result_fields("ocr", data, {})
        assert out["expected_text"] == "确定"

    def test_ocr_with_empty_texts_omits_text_fields(self):
        data = {"texts": []}
        out = extract_result_fields("ocr", data, {})
        assert "texts" not in out
        assert "text_count" not in out


class TestExtractResultFieldsWaitBranch:
    """wait 分支：提取 mode/max_wait + check_history 最近 3 条。"""

    def test_wait_extracts_mode_and_max_wait(self):
        data = {"mode": "fixed", "max_wait": 10.0}
        out = extract_result_fields("wait", data, {})
        assert out["mode"] == "fixed"
        assert out["max_wait"] == 10.0

    def test_wait_extracts_last_3_check_history_entries(self):
        history = [
            {"check_index": i, "elapsed_s": 0.5 * i, "confidence": 0.1 * i, "screenshot": f"s{i}.png"}
            for i in range(5)
        ]
        data = {"check_history": history}
        out = extract_result_fields("wait", data, {})
        assert len(out["check_history"]) == 3
        # 应保留最后 3 条 (index 2,3,4)
        assert out["check_history"][0]["check_index"] == 2
        assert out["check_history"][-1]["check_index"] == 4
        # 字段精简：保留 check_index/elapsed_s/confidence/screenshot
        assert "elapsed_s" in out["check_history"][0]
        assert "confidence" in out["check_history"][0]

    def test_wait_with_no_check_history_omits_field(self):
        data = {"mode": "fixed"}
        out = extract_result_fields("wait", data, {})
        assert "check_history" not in out


class TestExtractResultFieldsSwipeUntilBranch:
    """swipe_until 分支：提取 attempts/swipes_performed。"""

    def test_swipe_until_extracts_attempts_and_swipes_performed(self):
        data = {"attempts": 5, "swipes_performed": 4}
        out = extract_result_fields("swipe_until", data, {})
        assert out["attempts"] == 5
        assert out["swipes_performed"] == 4

    def test_swipe_until_with_only_one_field(self):
        data = {"attempts": 3}
        out = extract_result_fields("swipe_until", data, {})
        assert out["attempts"] == 3
        assert "swipes_performed" not in out
