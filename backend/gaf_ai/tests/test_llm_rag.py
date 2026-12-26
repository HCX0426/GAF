"""RAG retriever 测试（P-035）: 检索 / 回退 / 索引 / 单例 / Celery 索引任务。

从 ``test_llm.py`` 按被测单元拆出（TD-437）: 只搬代码, 断言未改。

Strategy:
- For chromadb-available paths: mock self._collection with a fake that
  records add() calls and returns canned query() results.
- For fallback paths: force self._collection = None and create real
  QASession fixtures (Django TestCase with DB).
- For CHROMADB_AVAILABLE=False: patch the module flag.
"""
import os
import shutil
import tempfile
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase, TestCase, override_settings

from gaf_ai.models import QASession
from gaf_ai.rag import RAGRetriever, get_rag_retriever
from gaf_ai.tasks_rag import auto_index_rag


class FakeChromaCollection:
    """Fake ChromaDB collection for testing.

    Records add() calls in self.docs and returns canned query() results.
    """

    def __init__(self):
        self.docs = []  # list of {id, content, metadata}
        self._query_result = None

    def add(self, documents, ids, metadatas):
        for doc, doc_id, meta in zip(documents, ids, metadatas, strict=False):
            self.docs.append({'id': doc_id, 'content': doc, 'metadata': meta})

    def upsert(self, documents, ids, metadatas):
        # TD-396: replace-by-id semantics. First writes append, later
        # rewrites keep the existing record (fake only cares about count
        # and hash diff behavior).
        existing = {d['id'] for d in self.docs}
        for doc, doc_id, meta in zip(documents, ids, metadatas, strict=False):
            if doc_id in existing:
                continue
            self.docs.append({'id': doc_id, 'content': doc, 'metadata': meta})

    def get(self, ids, include=None):
        by_id = {d['id']: d for d in self.docs}
        ids_out, metas = [], []
        for doc_id in ids:
            ids_out.append(doc_id)
            metas.append(by_id[doc_id]['metadata'] if doc_id in by_id else None)
        return {'ids': ids_out, 'metadatas': metas}

    def query(self, query_texts, n_results):
        if self._query_result:
            return self._query_result
        # Default: return whatever we have, up to n_results
        n = min(n_results, len(self.docs))
        return {
            'documents': [[d['content'] for d in self.docs[:n]]],
            'metadatas': [[d['metadata'] for d in self.docs[:n]]],
            'distances': [[0.1 * i for i in range(n)]],
            'ids': [[d['id'] for d in self.docs[:n]]],
        }

    def set_query_result(self, result):
        self._query_result = result


# ── RAGRetriever with mocked chromadb collection ───────────────
class RAGRetrieverWithChromaTest(SimpleTestCase):
    """Tests for RAGRetriever when chromadb is available and collection is initialized."""

    def _make_retriever_with_fake_collection(self):
        """Create a RAGRetriever and replace its _collection with a fake."""
        with patch('gaf_ai.rag.CHROMADB_AVAILABLE', True), \
             patch('gaf_ai.rag.chromadb') as mock_chromadb:
            fake_collection = FakeChromaCollection()
            mock_chromadb.PersistentClient.return_value.get_or_create_collection.return_value = fake_collection
            mock_chromadb.Settings = MagicMock()
            retriever = RAGRetriever(persist_dir=tempfile.mkdtemp())
            retriever._collection = fake_collection
            return retriever, fake_collection

    def test_index_document_returns_true(self):
        retriever, _ = self._make_retriever_with_fake_collection()

        result = retriever.index_document('doc1', 'hello world', {'type': 'test'})

        self.assertTrue(result)

    def test_index_document_stores_in_collection(self):
        retriever, fake = self._make_retriever_with_fake_collection()

        retriever.index_document('doc1', 'hello world', {'type': 'test'})
        retriever.index_document('doc2', 'another doc', {'type': 'code'})

        self.assertEqual(len(fake.docs), 2)
        self.assertEqual(fake.docs[0]['id'], 'doc1')
        self.assertEqual(fake.docs[0]['content'], 'hello world')
        self.assertEqual(fake.docs[1]['id'], 'doc2')

    def test_index_document_no_collection_returns_false(self):
        """If _collection is None (chromadb unavailable), index returns False."""
        retriever, _ = self._make_retriever_with_fake_collection()
        retriever._collection = None

        result = retriever.index_document('doc1', 'hello')

        self.assertFalse(result)

    def test_search_returns_results_from_collection(self):
        retriever, fake = self._make_retriever_with_fake_collection()
        retriever.index_document('doc1', 'Template match failed', {'filepath': '/a.py', 'filename': 'a.py', 'type': 'code'})

        results = retriever.search('template match', top_k=3)

        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]['content'], 'Template match failed')
        self.assertEqual(results[0]['filepath'], '/a.py')
        self.assertEqual(results[0]['filename'], 'a.py')
        self.assertEqual(results[0]['type'], 'code')
        self.assertIn('score', results[0])

    def test_search_truncates_content_to_500_chars(self):
        retriever, fake = self._make_retriever_with_fake_collection()
        long_content = 'x' * 1000
        retriever.index_document('doc1', long_content, {})

        results = retriever.search('query', top_k=1)

        self.assertEqual(len(results[0]['content']), 500)

    def test_search_empty_collection_returns_empty_list(self):
        retriever, fake = self._make_retriever_with_fake_collection()

        results = retriever.search('anything', top_k=5)

        self.assertEqual(results, [])

    # ── RAGRetriever fallback (chromadb unavailable) ────────────────
class RAGRetrieverFallbackTest(TestCase):
    """Tests for RAGRetriever when chromadb is NOT available.

    In this mode, _collection is None and search() delegates to
    _fallback_search() which queries QASession knowledge entries.
    """

    def _make_retriever_without_chroma(self):
        """Create a RAGRetriever with chromadb unavailable."""
        with patch('gaf_ai.rag.CHROMADB_AVAILABLE', False):
            retriever = RAGRetriever(persist_dir=tempfile.mkdtemp())
            return retriever

    def test_init_without_chroma_leaves_collection_none(self):
        retriever = self._make_retriever_without_chroma()

        self.assertIsNone(retriever._collection)

    def test_search_without_chroma_uses_fallback(self):
        retriever = self._make_retriever_without_chroma()
        QASession.objects.create(
            question='How to debug agent?',
            answer='Use the diagnostic tool.',
            is_knowledge_entry=True,
        )

        results = retriever.search('debug agent', top_k=5)

        self.assertTrue(len(results) > 0)
        self.assertEqual(results[0]['type'], 'qa_history')
        self.assertIn('debug', results[0]['content'].lower())

    def test_fallback_search_keyword_matching(self):
        """Fallback search scores by keyword overlap."""
        retriever = self._make_retriever_without_chroma()
        # Higher overlap → higher score → ranked first
        QASession.objects.create(
            question='How to configure LLM provider?',
            answer='Use the AI Config page to set provider and API key.',
            is_knowledge_entry=True,
        )
        QASession.objects.create(
            question='Random unrelated question',
            answer='Random answer about something else entirely.',
            is_knowledge_entry=True,
        )

        results = retriever.search('configure LLM', top_k=5)

        # The first result should be the LLM config one (higher keyword overlap)
        self.assertTrue(len(results) >= 1)
        self.assertIn('LLM', results[0]['content'])

    def test_fallback_search_ignores_non_knowledge_entries(self):
        """Only is_knowledge_entry=True QASessions are searched."""
        retriever = self._make_retriever_without_chroma()
        QASession.objects.create(
            question='How to configure LLM?',
            answer='Use the AI Config page.',
            is_knowledge_entry=False,  # Not a knowledge entry
        )

        results = retriever.search('configure LLM', top_k=5)

        self.assertEqual(results, [])

    def test_fallback_search_no_matches_returns_empty(self):
        retriever = self._make_retriever_without_chroma()

        results = retriever.search('nonexistent_xyz_123', top_k=5)

        self.assertEqual(results, [])

    def test_fallback_search_respects_top_k(self):
        retriever = self._make_retriever_without_chroma()
        for i in range(7):
            QASession.objects.create(
                question=f'How to configure LLM part {i}?',
                answer=f'Use the LLM config page. Option {i}.',
                is_knowledge_entry=True,
            )

        results = retriever.search('LLM configure', top_k=3)

        self.assertLessEqual(len(results), 3)

    def test_search_exception_falls_back_to_keyword(self):
        """If collection.query() raises, should fall back to _fallback_search."""
        retriever = self._make_retriever_without_chroma()
        # Create a QASession knowledge entry for the fallback to find
        QASession.objects.create(
            question='How to configure LLM?',
            answer='Use the AI Config page.',
            is_knowledge_entry=True,
        )
        # Give the retriever a fake collection that throws on query()
        fake_collection = MagicMock()
        fake_collection.query.side_effect = RuntimeError('boom')
        retriever._collection = fake_collection

        results = retriever.search('LLM configure', top_k=5)

        # Should have fallen back to keyword search
        self.assertTrue(len(results) > 0)
        self.assertEqual(results[0]['type'], 'qa_history')

    def test_index_document_without_chroma_returns_false(self):
        retriever = self._make_retriever_without_chroma()

        result = retriever.index_document('doc1', 'hello')

        self.assertFalse(result)

    def test_index_code_files_without_chroma_returns_0(self):
        retriever = self._make_retriever_without_chroma()

        count = retriever.index_code_files('/tmp/nonexistent_dir')

        self.assertEqual(count, 0)


# ── index_code_files tests ──────────────────────────────────────
class IndexCodeFilesTest(SimpleTestCase):
    """Tests for index_code_files() with a real temp directory."""

    def test_indexes_python_and_md_files(self):
        retriever, fake = self._make_retriever_with_fake_collection()
        with tempfile.TemporaryDirectory() as tmpdir:
            # Create test files
            with open(os.path.join(tmpdir, 'test.py'), 'w') as f:
                f.write('print("hello")')
            with open(os.path.join(tmpdir, 'README.md'), 'w') as f:
                f.write('# Test')
            with open(os.path.join(tmpdir, 'ignore.txt'), 'w') as f:
                f.write('should be ignored')

            count = retriever.index_code_files(tmpdir)

        self.assertEqual(count, 2)  # .py and .md, not .txt
        self.assertEqual(len(fake.docs), 2)

    def test_ignores_node_modules_and_pycache(self):
        retriever, fake = self._make_retriever_with_fake_collection()
        with tempfile.TemporaryDirectory() as tmpdir:
            os.makedirs(os.path.join(tmpdir, 'node_modules'))
            os.makedirs(os.path.join(tmpdir, '__pycache__'))
            with open(os.path.join(tmpdir, 'main.py'), 'w') as f:
                f.write('print("main")')
            with open(os.path.join(tmpdir, 'node_modules', 'dep.py'), 'w') as f:
                f.write('print("dep")')
            with open(os.path.join(tmpdir, '__pycache__', 'cached.py'), 'w') as f:
                f.write('print("cached")')

            count = retriever.index_code_files(tmpdir)

        self.assertEqual(count, 1)  # only main.py

    def test_indexes_ts_and_tsx_files(self):
        retriever, fake = self._make_retriever_with_fake_collection()
        with tempfile.TemporaryDirectory() as tmpdir:
            with open(os.path.join(tmpdir, 'app.ts'), 'w') as f:
                f.write('const x = 1;')
            with open(os.path.join(tmpdir, 'Component.tsx'), 'w') as f:
                f.write('export const C = () => null;')

            count = retriever.index_code_files(tmpdir)

        self.assertEqual(count, 2)

    def test_indexes_python_by_function(self):
        """Python files are split into module + function + class chunks via AST."""
        retriever, fake = self._make_retriever_with_fake_collection()
        with tempfile.TemporaryDirectory() as tmpdir:
            with open(os.path.join(tmpdir, 'sample.py'), 'w') as f:
                f.write(
                    'def foo():\n'
                    '    return 1\n'
                    '\n'
                    'def bar():\n'
                    '    return 2\n'
                    '\n'
                    'class Baz:\n'
                    '    def method_one(self):\n'
                    '        pass\n'
                    '    def method_two(self):\n'
                    '        pass\n'
                )
            count = retriever.index_code_files(tmpdir)

        # module + foo + bar + Baz + method_one + method_two = 6 chunks
        self.assertGreaterEqual(count, 4)
        doc_ids = [d['id'] for d in fake.docs]
        self.assertTrue(any('::module' in did for did in doc_ids))
        self.assertTrue(any('::foo' in did for did in doc_ids))
        self.assertTrue(any('::bar' in did for did in doc_ids))
        self.assertTrue(any('::Baz' in did for did in doc_ids))
        # Verify metadata has symbol_type
        for doc in fake.docs:
            if '::module' in doc['id']:
                self.assertEqual(doc['metadata']['symbol_type'], 'module')
            elif '::foo' in doc['id']:
                self.assertEqual(doc['metadata']['symbol_type'], 'function')
                self.assertEqual(doc['metadata']['symbol_name'], 'foo')
            elif '::Baz' in doc['id']:
                self.assertEqual(doc['metadata']['symbol_type'], 'class')
                self.assertEqual(doc['metadata']['symbol_name'], 'Baz')

    def test_indexes_typescript_by_line_window(self):
        """TypeScript files are split into ~80-line windows with 10-line overlap."""
        retriever, fake = self._make_retriever_with_fake_collection()
        with tempfile.TemporaryDirectory() as tmpdir:
            ts_path = os.path.join(tmpdir, 'big.ts')
            lines = [f'const x{i} = {i};' for i in range(200)]
            with open(ts_path, 'w') as f:
                f.write('\n'.join(lines))
            count = retriever.index_code_files(tmpdir)

        # 200 lines, window=80, overlap=10 → 3 chunks
        # (1-80, 71-150, 141-200)
        self.assertEqual(count, 3)
        # Verify chunk metadata
        for doc in fake.docs:
            self.assertIn('chunk_start', doc['metadata'])
            self.assertIn('chunk_end', doc['metadata'])

    def test_indexes_markdown_by_header(self):
        """Markdown files are split by ## headers."""
        retriever, fake = self._make_retriever_with_fake_collection()
        with tempfile.TemporaryDirectory() as tmpdir:
            with open(os.path.join(tmpdir, 'doc.md'), 'w') as f:
                f.write(
                    '# Title\n'
                    '\n'
                    '## Section One\n'
                    'content one\n'
                    '\n'
                    '## Section Two\n'
                    'content two\n'
                    '\n'
                    '## Section Three\n'
                    'content three\n'
                )
            count = retriever.index_code_files(tmpdir)

        self.assertEqual(count, 3)
        doc_ids = [d['id'] for d in fake.docs]
        # Slug: "Section One" → "section-one", doc_id suffix = "section_section-one"
        self.assertTrue(any('section-one' in did for did in doc_ids))
        self.assertTrue(any('section-two' in did for did in doc_ids))
        self.assertTrue(any('section-three' in did for did in doc_ids))
        # Verify metadata has section_title
        titles = [doc['metadata'].get('section_title') for doc in fake.docs]
        self.assertIn('Section One', titles)
        self.assertIn('Section Two', titles)
        self.assertIn('Section Three', titles)

    def test_python_syntax_error_falls_back_to_whole_file(self):
        """Invalid Python is indexed as a single module chunk."""
        retriever, fake = self._make_retriever_with_fake_collection()
        with tempfile.TemporaryDirectory() as tmpdir:
            with open(os.path.join(tmpdir, 'bad.py'), 'w') as f:
                f.write('def broken(\n')  # SyntaxError: unterminated
            count = retriever.index_code_files(tmpdir)

        self.assertEqual(count, 1)
        self.assertEqual(len(fake.docs), 1)
        self.assertEqual(fake.docs[0]['metadata']['symbol_type'], 'module')
        self.assertEqual(fake.docs[0]['metadata']['type'], 'code')

    def test_reindex_same_content_is_no_op(self):
        """TD-396: unchanged source is NOT re-embedded on the next scan."""
        retriever, fake = self._make_retriever_with_fake_collection()
        tmpdir = tempfile.mkdtemp()
        try:
            py_path = os.path.join(tmpdir, 'sample.py')
            with open(py_path, 'w') as f:
                f.write('def foo():\n    return 1\n')
            first = retriever.index_code_files(tmpdir)
            self.assertGreater(first, 0)
            self.assertEqual(len(fake.docs), first)

            # Second scan with identical content → nothing re-embedded
            second = retriever.index_code_files(tmpdir)
            self.assertEqual(second, 0)
            self.assertEqual(len(fake.docs), first)
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)

    def test_reindex_only_changed_files(self):
        """TD-396: only chunks whose content changed are re-embedded."""
        retriever, fake = self._make_retriever_with_fake_collection()
        tmpdir = tempfile.mkdtemp()
        try:
            other_path = os.path.join(tmpdir, 'other.py')
            with open(other_path, 'w') as f:
                f.write('def foo():\n    return 1\n')
            first = retriever.index_code_files(tmpdir)

            # Modify other.py only
            with open(other_path, 'w') as f:
                f.write('def foo():\n    return 2\n')
            second = retriever.index_code_files(tmpdir)
            self.assertEqual(second, first)  # changed module+function chunks
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)

    def _make_retriever_with_fake_collection(self):
        """Helper shared with the chroma test class above."""
        with patch('gaf_ai.rag.CHROMADB_AVAILABLE', True), \
             patch('gaf_ai.rag.chromadb') as mock_chromadb:
            fake_collection = FakeChromaCollection()
            mock_chromadb.PersistentClient.return_value.get_or_create_collection.return_value = fake_collection
            mock_chromadb.Settings = MagicMock()
            retriever = RAGRetriever(persist_dir=tempfile.mkdtemp())
            retriever._collection = fake_collection
            return retriever, fake_collection


# ── get_rag_retriever singleton tests ───────────────────────────
class GetRagRetrieverTest(SimpleTestCase):
    """Tests for the get_rag_retriever() singleton factory."""

    def setUp(self):
        # Reset the singleton between tests
        import gaf_ai.rag as rag_module
        rag_module._rag_instance = None

    def test_returns_rag_retriever_instance(self):
        retriever = get_rag_retriever()

        self.assertIsInstance(retriever, RAGRetriever)

    def test_returns_same_instance_on_second_call(self):
        r1 = get_rag_retriever()
        r2 = get_rag_retriever()

        self.assertIs(r1, r2)

    def test_uses_data_dir_for_persist_dir(self):
        """persist_dir 必须落在数据根 (DATA_DIR), 不是安装目录。

        安装包形态下 DATA_DIR = %APPDATA%\\GAF, 覆盖安装会把 resources/ 整目录
        换掉 —— 索引落安装目录就会跟着丢。
        """
        from django.conf import settings
        retriever = get_rag_retriever()

        self.assertIn('data', retriever.persist_dir)
        self.assertTrue(retriever.persist_dir.startswith(str(settings.DATA_DIR)))


@override_settings(CELERY_TASK_ALWAYS_EAGER=True)
class AutoIndexRagTaskTest(SimpleTestCase):
    """Tests for the periodic RAG auto-index Celery task (merged from test_rag_auto_index.py)."""

    @patch('gaf_ai.tasks_rag.get_rag_retriever')
    def test_auto_index_rag_calls_index_code_files(self, mock_get_retriever):
        """Task calls index_code_files for worker/src and backend/gaf_ai."""
        mock_retriever = MagicMock()
        mock_retriever.index_code_files.side_effect = [5, 3]
        mock_get_retriever.return_value = mock_retriever

        auto_index_rag.apply()

        # Should call index_code_files twice (agent + backend)
        self.assertEqual(mock_retriever.index_code_files.call_count, 2)
        # Verify the paths end with the expected directories
        calls = mock_retriever.index_code_files.call_args_list
        paths = [call.args[0] for call in calls]
        self.assertTrue(
            any(p.endswith(('worker/src', 'worker\\src')) for p in paths),
            f'Expected one path ending with worker/src, got {paths}',
        )
        # TD-116 (2026-07-15): app renamed backend/ai → backend/gaf_ai.
        self.assertTrue(
            any(p.endswith(('backend/gaf_ai', 'backend\\gaf_ai')) for p in paths),
            f'Expected one path ending with backend/gaf_ai, got {paths}',
        )

    @patch('gaf_ai.tasks_rag.get_rag_retriever')
    def test_auto_index_rag_returns_counts(self, mock_get_retriever):
        """Task returns a dict with agent_chunks and backend_chunks."""
        mock_retriever = MagicMock()
        mock_retriever.index_code_files.side_effect = [10, 7]
        mock_get_retriever.return_value = mock_retriever

        result = auto_index_rag.apply()

        self.assertTrue(result.successful())
        self.assertEqual(
            result.result,
            {'agent_chunks': 10, 'backend_chunks': 7},
        )

    @patch('gaf_ai.tasks_rag.get_rag_retriever')
    def test_auto_index_rag_retries_on_failure(self, mock_get_retriever):
        """Task calls self.retry when index_code_files raises."""
        mock_retriever = MagicMock()
        mock_retriever.index_code_files.side_effect = RuntimeError('boom')
        mock_get_retriever.return_value = mock_retriever

        # Patch retry on the task instance so we can verify it was called
        # without actually scheduling a retry.
        with patch.object(
            auto_index_rag, 'retry', side_effect=Exception('retry dispatched')
        ) as mock_retry:
            result = auto_index_rag.apply()

        # Task did not succeed (retry raised)
        self.assertFalse(result.successful())
        # self.retry was called with the original exception + countdown
        mock_retry.assert_called_once()
        call_kwargs = mock_retry.call_args.kwargs
        self.assertEqual(call_kwargs.get('countdown'), 60)
        self.assertIsInstance(call_kwargs.get('exc'), RuntimeError)

    @patch('gaf_ai.tasks_rag.get_rag_retriever')
    def test_auto_index_rag_warns_when_backend_dir_missing(self, mock_get_retriever):
        """Missing backend/gaf_ai dir warns and indexes agent only."""
        mock_retriever = MagicMock()
        mock_retriever.index_code_files.side_effect = [7]
        mock_get_retriever.return_value = mock_retriever

        with patch('pathlib.Path.is_dir', return_value=False), \
             patch('gaf_ai.tasks_rag.logger') as mock_logger:
            result = auto_index_rag.apply()

        self.assertEqual(mock_retriever.index_code_files.call_count, 1)
        self.assertTrue(result.successful())
        self.assertEqual(result.result, {'agent_chunks': 7, 'backend_chunks': 0})
        mock_logger.warning.assert_called_once()
