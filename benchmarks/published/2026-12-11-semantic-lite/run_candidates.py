"""Run ../../longmemeval_s.py with a candidate embedding backend injected (evaluation only).

    python run_candidates.py <backend> run --data longmemeval_s_cleaned.json --out rows.jsonl
    python ../../longmemeval_s.py analyze rows.jsonl

<backend> is one of:
    default                      sentence-transformers all-MiniLM-L6-v2 (``ompa[semantic]``)
    fastembed:<model>            fastembed TextEmbedding, e.g. fastembed:sentence-transformers/all-MiniLM-L6-v2
    model2vec:<model>            model2vec StaticModel, e.g. model2vec:minishlab/potion-base-8M

The shipped backend is ``ompa.semantic_lite`` (``--semantic-backend lite`` on the harness itself);
this script exists so the candidates that were not shipped can be re-run.  $EMB_THREADS caps
fastembed's ONNX Runtime threads.
"""

import importlib.util
import os
import sys
from pathlib import Path

HARNESS = Path(__file__).resolve().parents[2] / "longmemeval_s.py"


class Model2VecBackend:
    def __init__(self, name):
        from model2vec import StaticModel

        self.index_model = f"model2vec:{name}"
        self.m = StaticModel.from_pretrained(name)

    def encode(self, text):
        return self.m.encode([text])[0]

    def encode_batch(self, texts):
        return list(self.m.encode(list(texts)))


class FastEmbedBackend:
    def __init__(self, name, threads=None):
        from fastembed import TextEmbedding

        self.index_model = f"fastembed:{name}"
        self.m = TextEmbedding(name, threads=threads)

    def encode(self, text):
        return next(iter(self.m.query_embed([text])))

    def encode_batch(self, texts):
        return list(self.m.passage_embed(list(texts), batch_size=64))


def make(spec):
    kind, _, name = spec.partition(":")
    if kind == "model2vec":
        return Model2VecBackend(name)
    if kind == "fastembed":
        return FastEmbedBackend(name, threads=int(os.environ.get("EMB_THREADS", "0")) or None)
    raise SystemExit(f"unknown backend {spec!r}")


def main():
    spec = sys.argv.pop(1)
    if spec != "default":
        import ompa

        backend = make(spec)
        base = ompa.Ompa

        class WithBackend(base):
            def __init__(self, *a, **k):
                k.setdefault("embedding_backend", backend)
                super().__init__(*a, **k)

        ompa.Ompa = WithBackend
    s = importlib.util.spec_from_file_location("longmemeval_s", HARNESS)
    mod = importlib.util.module_from_spec(s)
    s.loader.exec_module(mod)
    mod.main()


if __name__ == "__main__":
    main()
