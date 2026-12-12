"""The torch-free ``lite`` semantic backend (``ompa[semantic-lite]``).

No test here downloads a model.  Selection and the model-mismatch guard run
with a fake ``fastembed`` module; the one test with the real model runs only
when ``OMPA_TEST_MODELS=1`` and the extra is installed.
"""

import os
import subprocess
import sys
import textwrap
import types

import pytest

from ompa import Ompa, semantic_lite
from ompa.semantic import META_FILE, SemanticIndex


class _Vec(list):
    def tolist(self):
        return list(self)


class _FakeTextEmbedding:
    """Stands in for ``fastembed.TextEmbedding``: bag-of-words vectors, no download."""

    loads = 0

    def __init__(self, model_name, cache_dir=None, threads=None):
        type(self).loads += 1
        self.model_name = model_name

    @staticmethod
    def _vec(text):
        v = _Vec([0.0] * 32)
        for w in text.lower().split():
            v[sum(map(ord, w)) % 32] += 1.0
        return v

    def query_embed(self, texts):
        return (self._vec(t) for t in texts)

    def passage_embed(self, texts, batch_size=64):
        return (self._vec(t) for t in texts)


@pytest.fixture
def fake_fastembed(monkeypatch):
    mod = types.ModuleType("fastembed")
    mod.TextEmbedding = _FakeTextEmbedding
    monkeypatch.setitem(sys.modules, "fastembed", mod)
    monkeypatch.setattr(semantic_lite, "_BACKENDS", {})
    monkeypatch.delenv(semantic_lite.ENV_BACKEND, raising=False)
    _FakeTextEmbedding.loads = 0
    return mod


@pytest.fixture
def no_fastembed(monkeypatch):
    monkeypatch.setitem(sys.modules, "fastembed", None)  # makes ``import fastembed`` fail
    monkeypatch.setattr(semantic_lite, "_BACKENDS", {})
    monkeypatch.delenv(semantic_lite.ENV_BACKEND, raising=False)


@pytest.fixture
def no_sentence_transformers(monkeypatch):
    monkeypatch.setitem(sys.modules, "sentence_transformers", None)


@pytest.fixture
def fake_sentence_transformers(monkeypatch):
    monkeypatch.setitem(
        sys.modules, "sentence_transformers", types.ModuleType("sentence_transformers")
    )


class TestSelection:
    def test_default_without_fastembed_is_unchanged(self, no_fastembed, tmp_path):
        ao = Ompa(vault_path=tmp_path)
        assert ao._embedding_backend is None

    def test_auto_is_the_default(self, no_fastembed, tmp_path):
        assert Ompa(vault_path=tmp_path, semantic_backend="auto")._embedding_backend is None

    def test_auto_uses_lite_when_only_fastembed_is_installed(
        self, fake_fastembed, no_sentence_transformers, tmp_path
    ):
        # 2026-12-11 smoke test: ompa[semantic-lite] alone stayed keyword-only.
        for ao in (Ompa(vault_path=tmp_path), Ompa(vault_path=tmp_path, semantic_backend="auto")):
            assert isinstance(ao._embedding_backend, semantic_lite.LiteEmbeddingBackend)
        assert _FakeTextEmbedding.loads == 0  # nothing loads until the first search

    def test_auto_prefers_sentence_transformers(
        self, fake_fastembed, fake_sentence_transformers, tmp_path
    ):
        assert Ompa(vault_path=tmp_path)._embedding_backend is None
        lite = Ompa(vault_path=tmp_path, semantic_backend="lite")._embedding_backend
        assert isinstance(lite, semantic_lite.LiteEmbeddingBackend)  # explicit choice stays

    def test_auto_with_neither_installed(self, no_fastembed, no_sentence_transformers, tmp_path):
        ao = Ompa(vault_path=tmp_path)
        assert ao._embedding_backend is None
        assert ao.semantic_unavailable_reason() == "not_installed"

    def test_lite_selected(self, fake_fastembed, tmp_path):
        ao = Ompa(vault_path=tmp_path, semantic_backend="lite")
        backend = ao._embedding_backend
        assert isinstance(backend, semantic_lite.LiteEmbeddingBackend)
        assert backend.index_model == "fastembed:" + semantic_lite.DEFAULT_LITE_MODEL
        assert _FakeTextEmbedding.loads == 0  # the model loads on first use, not at construction

    def test_lite_selected_by_env(self, fake_fastembed, monkeypatch, tmp_path):
        monkeypatch.setenv(semantic_lite.ENV_BACKEND, "lite")
        ao = Ompa(vault_path=tmp_path)
        assert isinstance(ao._embedding_backend, semantic_lite.LiteEmbeddingBackend)

    def test_argument_wins_over_env(
        self, fake_fastembed, fake_sentence_transformers, monkeypatch, tmp_path
    ):
        monkeypatch.setenv(semantic_lite.ENV_BACKEND, "lite")
        assert Ompa(vault_path=tmp_path, semantic_backend="auto")._embedding_backend is None

    def test_backend_is_shared_between_instances(self, fake_fastembed, tmp_path):
        a = Ompa(vault_path=tmp_path, semantic_backend="lite")
        b = Ompa(vault_path=tmp_path, semantic_backend="lite")
        assert a._embedding_backend is b._embedding_backend

    def test_lite_selected_but_not_installed(self, no_fastembed, tmp_path):
        with pytest.raises(ImportError, match=r'pip install "ompa\[semantic-lite\]"'):
            Ompa(vault_path=tmp_path, semantic_backend="lite")

    def test_env_lite_but_not_installed(self, no_fastembed, monkeypatch, tmp_path):
        monkeypatch.setenv(semantic_lite.ENV_BACKEND, "lite")
        with pytest.raises(ImportError, match="semantic-lite"):
            Ompa(vault_path=tmp_path)

    def test_not_resolved_when_semantic_is_off(self, no_fastembed, tmp_path):
        ao = Ompa(vault_path=tmp_path, semantic_backend="lite", enable_semantic=False)
        assert ao._embedding_backend is None

    def test_unknown_backend(self, tmp_path):
        with pytest.raises(ValueError, match="semantic_backend"):
            Ompa(vault_path=tmp_path, semantic_backend="torch")

    def test_both_backends_given(self, tmp_path):
        with pytest.raises(ValueError, match="not both"):
            Ompa(
                vault_path=tmp_path,
                embedding_backend=_FakeTextEmbedding("x"),
                semantic_backend="lite",
            )


class TestLiteSearch:
    def test_write_and_search(self, fake_fastembed, tmp_path):
        ao = Ompa(vault_path=tmp_path, semantic_backend="lite")
        ao.write("We picked Stripe as the payment provider.", file_path="work/pay.md")
        ao.write("Postgres connection pool settings.", file_path="work/db.md")
        ao.rebuild_index()
        hits = ao.search("payment provider stripe", limit=2, hybrid=False)
        assert hits and hits[0].path.endswith("pay.md")
        assert _FakeTextEmbedding.loads == 1
        meta = (tmp_path / ".palace" / "semantic_index" / META_FILE).read_text()
        assert '"model":"fastembed:' in meta


class TestModelMismatch:
    def test_index_from_another_model_is_not_loaded(self, fake_fastembed, tmp_path):
        vault = tmp_path / "v"
        (vault / "work").mkdir(parents=True)
        (vault / "work" / "a.md").write_text("Stripe is our payment provider for invoices.")
        si = tmp_path / "si"
        lite = semantic_lite.get_lite_backend()
        built = SemanticIndex(si, embedding_backend=lite)
        built.index_vault(vault)
        built.save_index()
        assert len(built.chunks) == 1

        other = SemanticIndex(si, embedding_backend=_FakeTextEmbedding("other"))  # no index_model
        assert other.model_name == "all-MiniLM-L6-v2"
        assert other.load_index() is False
        assert other.chunks == [] and other.file_mtimes == {}

        same = SemanticIndex(si, embedding_backend=lite)
        assert same.load_index() is True and len(same.chunks) == 1

    def test_ompa_rebuilds_with_the_new_model(self, fake_fastembed, tmp_path):
        class Plain:  # a backend that does not name its model -> default tag
            def encode(self, text):
                return _FakeTextEmbedding._vec(text)

        ao = Ompa(vault_path=tmp_path, embedding_backend=Plain())
        ao.write("Stripe is our payment provider for invoices.", file_path="work/a.md")
        ao.rebuild_index()
        meta_file = tmp_path / ".palace" / "semantic_index" / META_FILE
        assert '"model":"all-MiniLM-L6-v2"' in meta_file.read_text()

        lite = Ompa(vault_path=tmp_path, semantic_backend="lite")
        assert lite.search("payment provider", limit=1)
        assert '"model":"fastembed:' in meta_file.read_text()


def test_auto_lite_does_not_import_fastembed_before_the_first_search(tmp_path):
    pytest.importorskip("fastembed")
    code = textwrap.dedent(
        f"""
        import sys
        sys.modules["sentence_transformers"] = None  # as if not installed
        from ompa import Ompa
        from ompa.semantic_lite import LiteEmbeddingBackend
        ao = Ompa(vault_path={str(tmp_path)!r})
        assert isinstance(ao._embedding_backend, LiteEmbeddingBackend)
        assert "fastembed" not in sys.modules, "fastembed imported"
        """
    )
    env = {k: v for k, v in os.environ.items() if k != semantic_lite.ENV_BACKEND}
    subprocess.run([sys.executable, "-c", code], check=True, env=env)


def test_failed_model_load_falls_back_to_keyword_once(fake_fastembed, tmp_path):
    class Broken(_FakeTextEmbedding):
        def __init__(self, *args, **kwargs):
            type(self).loads += 1
            raise OSError("no network")

    fake_fastembed.TextEmbedding = Broken
    Broken.loads = 0
    ao = Ompa(vault_path=tmp_path, semantic_backend="lite")
    ao.write("a note about lanterns", file_path="work/n.md")
    assert [r.match_type for r in ao.search("lanterns")] == ["keyword"]
    assert ao.semantic_unavailable_reason() == "model_failed"
    ao.search("lanterns")
    assert Broken.loads == 1  # not retried on every search


def test_default_import_does_not_pull_torch_or_fastembed():
    code = textwrap.dedent(
        """
        import sys, tempfile
        from ompa import Ompa
        Ompa(vault_path=tempfile.mkdtemp(), enable_semantic=False).search("x")
        assert "fastembed" not in sys.modules, "fastembed imported"
        assert "torch" not in sys.modules, "torch imported"
        """
    )
    env = {k: v for k, v in os.environ.items() if k != semantic_lite.ENV_BACKEND}
    subprocess.run([sys.executable, "-c", code], check=True, env=env)


@pytest.mark.skipif(
    os.environ.get("OMPA_TEST_MODELS") != "1", reason="set OMPA_TEST_MODELS=1 to download a model"
)
def test_real_model_embeds_and_searches_without_torch(tmp_path):
    pytest.importorskip("fastembed")
    code = textwrap.dedent(
        f"""
        import sys
        from ompa import Ompa
        ao = Ompa(vault_path={str(tmp_path)!r}, semantic_backend="lite")
        ao.write("We chose Stripe to take card payments.", file_path="work/pay.md")
        ao.write("Postgres needs a bigger connection pool.", file_path="work/db.md")
        ao.rebuild_index()
        hits = ao.search("which payment provider did we choose", limit=1, hybrid=False)
        assert hits[0].path.endswith("pay.md"), hits
        assert "torch" not in sys.modules, "torch imported"
        """
    )
    subprocess.run([sys.executable, "-c", code], check=True)
