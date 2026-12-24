"""build_memory_index.py — C1 治本机制: .ai-memory/ 语义索引构建

Build a ChromaDB collection from .ai-memory/ 4 directories for semantic
search fallback when fuzzy keyword matching returns 0 results.

Reuses FastembedMultilingualEF from backend/gaf_ai/rag.py (no new deps).
Uses mtime-based incremental update (only re-index changed files).

Usage:
    python scripts/bootstrap/build_memory_index.py           # build/update
    python scripts/bootstrap/build_memory_index.py --rebuild  # full rebuild
    python scripts/bootstrap/build_memory_index.py --stats    # show stats

治本机制 (C1, 2026-07-16):
- 旧机制: B3 fuzzy 4 源覆盖精确关键词, 但自然语言查询有盲区
- 新机制: fuzzy 优先 + embedding 补位, 复用现有 RAG 基础设施
- 不引入新依赖: chromadb + fastembed 已在 pyproject.toml
"""
from __future__ import annotations

# Bootstrap: make scripts/ importable + add backend/ for rag.py import.
import sys as _sys
from pathlib import Path as _Path
_SCRIPTS_DIR = _Path(__file__).resolve().parents[1]
_BACKEND_DIR = _Path(__file__).resolve().parents[2] / "backend"
for _p in (str(_SCRIPTS_DIR), str(_BACKEND_DIR)):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)

import argparse
import datetime as _dt
import hashlib
import json
import logging
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

REPO_ROOT = _Path(__file__).resolve().parents[2]
AI_MEMORY = REPO_ROOT / ".ai-memory"
PERSIST_DIR = REPO_ROOT / ".cache" / "chroma_memory"
STATE_FILE = REPO_ROOT / ".cache" / "chroma_memory_state.json"
COLLECTION_NAME = "gaf_memory"

# 4 source directories (same as B3 query_all_sources)
SCAN_DIRS: List[Tuple[str, Path]] = [
    ("lessons", AI_MEMORY / "lessons"),
    ("failure-modes", AI_MEMORY / "meta" / "failure-modes.md"),
    ("yn-matrices", AI_MEMORY / "meta" / "yn-matrices"),
    ("summaries", AI_MEMORY / "summaries"),
]


def _load_embedding_fn():
    """Load FastembedMultilingualEF from backend/gaf_ai/rag.py."""
    try:
        from gaf_ai.rag import FastembedMultilingualEF  # type: ignore
        return FastembedMultilingualEF()
    except Exception as e:
        logger.warning("FastembedMultilingualEF init failed: %s", e)
        return None


def _init_chroma():
    """Init ChromaDB PersistentClient + collection. Returns (client, collection) or (None, None)."""
    try:
        import chromadb
        from chromadb.config import Settings as ChromaSettings
    except ImportError:
        logger.warning("chromadb not installed, semantic index unavailable")
        return None, None
    PERSIST_DIR.mkdir(parents=True, exist_ok=True)
    client = chromadb.PersistentClient(
        path=str(PERSIST_DIR),
        settings=ChromaSettings(anonymized_telemetry=False),
    )
    # 不挂 embedding_function：本脚本一律自己算好向量再以 `embeddings=` 写入
    # （见 `_embed_texts`），挂了反而让每次 add/count 都去重建一次 ONNX 模型。
    collection = client.get_or_create_collection(
        name=COLLECTION_NAME,
        metadata={"hnsw:space": "cosine"},
    )
    return client, collection


def _embed_texts(texts: List[str]) -> List[Any]:
    """Embed a batch once, so ChromaDB never re-instantiates the model.

    ChromaDB 每次 `add(documents=...)` 都会重建 embedding function；模型加载是
    秒级的固定开销（见 `_build_or_update` 里一次性写入处的说明）。这里自己调一次，
    把向量以 `embeddings=` 传进 `add`。

    返回 numpy float32 数组而非 list：`list(np.float32)` 是 `list[np.float32]`，
    ChromaDB 的校验只认 `list[float]` / `ndarray`，会直接报
    "Expected embeddings to be a list of floats or ints"。
    """
    import numpy as np

    ef = _load_embedding_fn()
    if ef is None:
        raise RuntimeError("embedding function unavailable")
    return [np.asarray(vec, dtype=np.float32) for vec in ef(texts)]


def _load_state() -> Dict[str, Dict[str, Any]]:
    """Load mtime state: {file_path: {mtime, hash, doc_ids}}."""
    if not STATE_FILE.exists():
        return {}
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}


def _save_state(state: Dict[str, Dict[str, Any]]) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def _file_hash(path: Path) -> str:
    """MD5 hash of file content (for change detection beyond mtime)."""
    try:
        return hashlib.md5(path.read_bytes()).hexdigest()
    except OSError:
        return ""


def _collect_files() -> List[Tuple[str, Path]]:
    """Collect all .md files from 4 source directories.

    Returns list of (source_label, file_path).
    """
    files: List[Tuple[str, Path]] = []
    for label, path in SCAN_DIRS:
        if path.is_file() and path.suffix == ".md":
            files.append((label, path))
        elif path.is_dir():
            for f in sorted(path.rglob("*.md")):
                files.append((label, f))
    return files


def _split_markdown_sections(text: str) -> List[Tuple[str, str]]:
    """Split markdown by '## ' headers. Returns list of (section_title, content).

    Falls back to [('full', text)] if no ## headers.
    """
    lines = text.split("\n")
    sections: List[Tuple[str, str]] = []
    current_title: Optional[str] = None
    current_lines: List[str] = []

    for line in lines:
        if line.startswith("## "):
            if current_title is not None:
                sections.append((current_title, "\n".join(current_lines)))
            current_title = line[3:].strip()
            current_lines = [line]
        elif current_title is not None:
            current_lines.append(line)

    if current_title is not None:
        sections.append((current_title, "\n".join(current_lines)))

    if not sections:
        return [("full", text)]
    return sections


def _doc_id(file_path: Path, section_slug: str) -> str:
    """Build stable doc_id from file path + section slug."""
    rel = str(file_path.relative_to(REPO_ROOT)).replace("\\", "/")
    return f"{rel}::{section_slug}"


def _build_or_update(rebuild: bool = False) -> Dict[str, int]:
    """Build or incrementally update the ChromaDB collection.

    Returns stats dict: {total_files, indexed_files, skipped_files, total_chunks, errors}.
    """
    client, collection = _init_chroma()
    if collection is None:
        return {"total_files": 0, "indexed_files": 0, "skipped_files": 0, "total_chunks": 0, "errors": 1}

    state = {} if rebuild else _load_state()
    new_state: Dict[str, Dict[str, Any]] = {}
    files = _collect_files()

    stats = {"total_files": len(files), "indexed_files": 0, "skipped_files": 0, "total_chunks": 0, "errors": 0}

    pending_docs: List[str] = []
    pending_ids: List[str] = []
    pending_metas: List[Dict[str, str]] = []

    for label, file_path in files:
        try:
            rel = str(file_path.relative_to(REPO_ROOT))
            mtime = file_path.stat().st_mtime
            content_hash = _file_hash(file_path)

            # Check if unchanged (skip)
            prev = state.get(rel)
            if prev and prev.get("hash") == content_hash:
                new_state[rel] = prev
                stats["skipped_files"] += 1
                continue

            # Delete old doc_ids for this file
            if prev and prev.get("doc_ids"):
                try:
                    collection.delete(ids=prev["doc_ids"])
                except Exception as e:
                    logger.warning("Failed to delete old docs for %s: %s", rel, e)

            # Read + split into sections
            text = file_path.read_text(encoding="utf-8")
            sections = _split_markdown_sections(text)

            # 只攒数据，embedding 与写入在循环外一次性做完 —— 见下方 pending 说明。
            batch_docs: List[str] = []
            batch_ids: List[str] = []
            batch_metas: List[Dict[str, str]] = []
            seen_ids: set[str] = set()
            for title, section_content in sections:
                slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-") or "untitled"
                doc_id = _doc_id(file_path, slug)
                # Skip near-empty sections (pollute cosine search)
                if len(section_content.strip()) < 20:
                    continue
                # 同一文件里重名标题（或无标题的 untitled）会撞同一个 doc_id；
                # 批量 add 会整批被拒（Expected IDs to be unique），所以先加后缀去重。
                if doc_id in seen_ids:
                    suffix = 2
                    while f"{doc_id}--{suffix}" in seen_ids:
                        suffix += 1
                    doc_id = f"{doc_id}--{suffix}"
                seen_ids.add(doc_id)
                batch_docs.append(section_content)
                batch_ids.append(doc_id)
                batch_metas.append({
                    "filepath": rel,
                    "filename": file_path.name,
                    "source": label,
                    "section": title,
                })

            doc_ids = batch_ids
            new_state[rel] = {
                "mtime": mtime,
                "hash": content_hash,
                "doc_ids": doc_ids,
                "indexed_at": _dt.datetime.now().isoformat(timespec="seconds"),
            }
            stats["indexed_files"] += 1
            if batch_ids:
                pending_docs.extend(batch_docs)
                pending_ids.extend(batch_ids)
                pending_metas.extend(batch_metas)

        except Exception as e:
            logger.warning("Failed to process %s: %s", file_path, e)
            stats["errors"] += 1

    # 一次性 embed + 一次性写入。
    #
    # 慢在哪：ChromaDB 每次 `collection.add(documents=...)` 都会把 embedding function
    # 重新实例化，而 Fastembed 的构造要重新加载 ONNX 模型与 tokenizer。逐节 add 是
    # 588 次构造（实测 33 分钟未跑完）；按文件 add 是 100 次构造（实测 263s，其中
    # 176s 花在 `onnx_embedding.__init__`）。向量自己算好再以 `embeddings=` 传进去，
    # ChromaDB 就不进 embedding 路径，全库只构造一次模型。
    #
    # 失败粒度：整批失败会丢本轮的增量写入，但 state 只在成功后才落盘，下次重跑会
    # 重新索引这些文件，不会留下「state 说已索引、库里却没有」的假象。
    if pending_ids:
        try:
            embeddings = _embed_texts(pending_docs)
            collection.add(
                ids=pending_ids,
                embeddings=embeddings,
                metadatas=pending_metas,
                documents=pending_docs,
            )
            stats["total_chunks"] = len(pending_ids)
        except Exception as e:
            logger.warning("Failed to index %d sections: %s", len(pending_ids), e)
            stats["errors"] += 1
            return {**stats, "indexed_files": 0, "aborted": True}

    _save_state(new_state)
    return stats


def _show_stats() -> int:
    """Print collection stats."""
    client, collection = _init_chroma()
    if collection is None:
        print("❌ chromadb 不可用")
        return 1
    try:
        count = collection.count()
    except Exception as e:
        print(f"❌ 获取 count 失败: {e}")
        return 1
    state = _load_state()
    print(f"# C1 语义索引统计")
    print(f"  Collection: {COLLECTION_NAME}")
    print(f"  Persist dir: {PERSIST_DIR.relative_to(REPO_ROOT)}")
    print(f"  Chunks: {count}")
    print(f"  Files in state: {len(state)}")
    print(f"  State file: {STATE_FILE.relative_to(REPO_ROOT)}")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="C1 治本机制: .ai-memory/ 语义索引构建")
    parser.add_argument("--rebuild", action="store_true", help="Full rebuild (ignore mtime state)")
    parser.add_argument("--stats", action="store_true", help="Show collection stats only")
    args = parser.parse_args(argv)

    if args.stats:
        return _show_stats()

    print(f"🚀 C1 语义索引构建 ({'rebuild' if args.rebuild else 'incremental'})")
    stats = _build_or_update(rebuild=args.rebuild)
    print(f"✅ 索引完成:")
    print(f"  总文件: {stats['total_files']}")
    print(f"  新索引: {stats['indexed_files']}")
    print(f"  跳过 (未变): {stats['skipped_files']}")
    print(f"  总 chunks: {stats['total_chunks']}")
    if stats["errors"]:
        print(f"  ⚠️ 错误: {stats['errors']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
