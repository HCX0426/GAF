"""resources.views 子模块共用的常量与纯函数：日志器、zip-slip 防护、包根定位。"""

import logging
import zipfile
from pathlib import Path

logger = logging.getLogger(__name__)

def _safe_extract_zip(zf: zipfile.ZipFile, dest_dir: str) -> None:
    """Extract a ZIP file with path-traversal validation (zip-slip prevention).

    Validates that every member path resolves within ``dest_dir`` before
    extraction, preventing malicious archives from writing outside the
    target directory via ``../../`` sequences.
    """
    dest_path = Path(dest_dir).resolve()
    for info in zf.infolist():
        target = (dest_path / info.filename).resolve()
        if not str(target).startswith(str(dest_path)):
            raise ValueError(
                f"Refusing to extract '{info.filename}': path traversal detected "
                f"(resolves outside {dest_dir})"
            )
    zf.extractall(dest_dir)


def _find_pack_root(search_dir):
    """Locate the resource pack root inside an extracted/imported directory.

    A valid root contains manifest.json. If the top-level directory contains
    manifest.json, it is returned. Otherwise we look one level deeper for a
    single subdirectory that contains manifest.json (common ZIP layout).

    Args:
        search_dir: Directory to search (Path or string).

    Returns:
        str: Path to the pack root directory.

    Raises:
        ValueError: If no manifest.json is found.
    """
    search_path = Path(search_dir)
    if (search_path / "manifest.json").is_file():
        return str(search_path)

    subdirs = [d for d in search_path.iterdir() if d.is_dir()]
    if len(subdirs) == 1 and (subdirs[0] / "manifest.json").is_file():
        return str(subdirs[0])

    raise ValueError(f"manifest.json not found in {search_dir}")
