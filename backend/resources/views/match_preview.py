"""真实模板匹配预览：解码 b64 图、NMS 去重、cv2.matchTemplate 实跑。"""

from drf_spectacular.utils import OpenApiTypes, extend_schema
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

# ---------------------------------------------------------------------------
# R37-P2 真实模板匹配预览 — 后端 cv2.matchTemplate（替换标注页硬编码 mock）
# ---------------------------------------------------------------------------

def _decode_image_b64(b64: str):
    """解码裸 base64 或 data URL 图片，失败返回 None。"""
    import base64 as _b64

    import cv2  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415

    if "," in b64 and b64.startswith("data:"):
        b64 = b64.split(",", 1)[1]
    try:
        raw = _b64.b64decode(b64)
    except Exception:  # noqa: BLE001
        return None
    arr = np.frombuffer(raw, dtype=np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    return img if img is not None else None


def _nms_boxes(boxes: list[dict], iou_threshold: float = 0.3) -> list[dict]:
    """按置信度排序 + 贪心 NMS 去重叠框。"""
    ordered = sorted(boxes, key=lambda b: b["confidence"], reverse=True)
    kept: list[dict] = []
    for cand in ordered:
        overlap = False
        for k in kept:
            ax1, ay1 = cand["x"], cand["y"]
            ax2, ay2 = cand["x"] + cand["w"], cand["y"] + cand["h"]
            bx1, by1 = k["x"], k["y"]
            bx2, by2 = k["x"] + k["w"], k["y"] + k["h"]
            inter_w = max(0, min(ax2, bx2) - max(ax1, bx1))
            inter_h = max(0, min(ay2, by2) - max(ay1, by1))
            inter = inter_w * inter_h
            union = cand["w"] * cand["h"] + k["w"] * k["h"] - inter
            if union > 0 and inter / union > iou_threshold:
                overlap = True
                break
        if not overlap:
            kept.append(cand)
    return kept


@extend_schema(
    tags=["resources"],
    summary="Real-time template match preview (R37-P2, cv2)",
    request=OpenApiTypes.OBJECT,
    responses={200: OpenApiTypes.OBJECT, 400: OpenApiTypes.OBJECT},
)
@api_view(["POST"])
@permission_classes([IsAuthenticated])
def template_match_preview_view(request):
    """对给定截图执行真实模板匹配（cv2.matchTemplate）。

    body::

        {
          "image_base64": "<裸 base64 或 data URL>",   # 设备实时截图帧
          "template_base64": "<裸 base64 或 data URL>", # 标注裁剪/资源包模板
          "threshold": 0.8                              # 可选，默认 0.8
        }

    返回 ``{"matches": [{"x","y","w","h","confidence"}...]}``（图片像素
    坐标系，最多 5 个，已 NMS 去重叠）。R37-P2 占位升级：标注页"匹配预览"
    从此调真实 cv2 而非硬编码 mock。
    """
    try:
        image_b64 = str(request.data.get("image_base64") or "").strip()
        template_b64 = str(request.data.get("template_base64") or "").strip()
    except (AttributeError, KeyError):
        return Response({"matches": [], "error": "invalid body"}, status=status.HTTP_400_BAD_REQUEST)
    try:
        threshold = float(request.data.get("threshold", 0.8))
    except (TypeError, ValueError):
        threshold = 0.8

    if not image_b64 or not template_b64:
        return Response({"matches": [], "error": "image_base64 and template_base64 are required"},
                        status=status.HTTP_400_BAD_REQUEST)

    image = _decode_image_b64(image_b64)
    template = _decode_image_b64(template_b64)
    if image is None or template is None:
        return Response({"matches": [], "error": "failed to decode image or template"},
                        status=status.HTTP_400_BAD_REQUEST)

    img_h, img_w = image.shape[:2]
    tmpl_h, tmpl_w = template.shape[:2]
    if tmpl_w > img_w or tmpl_h > img_h:
        return Response({"matches": [], "error": "template larger than image"},
                        status=status.HTTP_400_BAD_REQUEST)

    import cv2  # noqa: PLC0415

    result = cv2.matchTemplate(image, template, cv2.TM_CCOEFF_NORMED)

    matches: list[dict] = []
    ys, xs = result.shape[:2]
    for ty in range(ys):
        for tx in range(xs):
            conf = float(result[ty, tx])
            if conf >= threshold:
                matches.append({"x": tx, "y": ty, "w": tmpl_w, "h": tmpl_h, "confidence": round(conf, 4)})

    matches = _nms_boxes(matches)[:5]
    return Response({"matches": matches, "error": None})
