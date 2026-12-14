"""Select pages of public manager reports for review using pinned local embeddings."""

import argparse
import hashlib
import json
import tempfile
from collections import defaultdict
from pathlib import Path

from src.pipeline.filing_benchmark_score import check_corpus, native_pages

MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
REVISION = "e8f8c211226b894fcb81acc59f3b34ba3efd5f42"
FILES = {
    "tokenizer.json": "2c3387be76557bd40970cec13153b3bbf80407865484b209e655e5e4729076b8",
    "model_quint8_avx2.onnx": "98a01d88b7de996cdea58c32ca71208c09968d143798814b2ea09d3439dc334f",
}
QUERIES = (
    "Quais títulos integram o patrimônio deste fundo e quanto representa cada posição?",
    "Os titulares votaram para conceder uma dispensa ou alterar as condições da dívida.",
    "O emissor deixou de cumprir uma obrigação e foram estabelecidos novos prazos ou garantias.",
)


def verify_weights(directory):
    for name, expected in FILES.items():
        with (directory / name).open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != expected:
                raise ValueError(f"embedding model checksum mismatch for {name}")


def select_pages(scores, per_query):
    """Take the highest-scoring distinct physical pages for each query."""
    selected = set()
    for by_page in scores:
        ranked = sorted(by_page, key=lambda p: (-by_page[p], p))
        selected.update(ranked[:per_query])
    return sorted(selected)


class PageRouter:
    def __init__(self, directory):
        import numpy as np
        import onnxruntime as ort
        from tokenizers import Tokenizer

        verify_weights(directory)
        self.np = np
        self.tokenizer = Tokenizer.from_file(str(directory / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=128, stride=24)
        self.tokenizer.no_padding()
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 2
        self.model = ort.InferenceSession(
            str(directory / "model_quint8_avx2.onnx"),
            opts,
            providers=["CPUExecutionProvider"],
        )
        self.queries = self.embed([self.tokenizer.encode(q).ids for q in QUERIES])

    def embed(self, batch):
        np = self.np
        pad_id = self.tokenizer.token_to_id("<pad>")
        ids = np.full((len(batch), max(map(len, batch))), pad_id, dtype=np.int64)
        mask = np.zeros_like(ids)
        for i, tokens in enumerate(batch):
            ids[i, : len(tokens)] = tokens
            mask[i, : len(tokens)] = 1
        tensors = {
            "input_ids": ids,
            "token_type_ids": np.zeros_like(ids),
            "attention_mask": mask,
        }
        (hidden,) = self.model.run(
            None, {t.name: tensors[t.name] for t in self.model.get_inputs()}
        )
        vectors = (hidden * mask[:, :, None]).sum(axis=1) / mask.sum(axis=1)[:, None]
        return vectors / np.linalg.norm(vectors, axis=1, keepdims=True)

    def pages(self, text_pages):
        chunks = []
        for number, text in enumerate(text_pages, 1):
            if text.strip():
                encoded = self.tokenizer.encode(text)
                chunks.extend(
                    (number, block.ids) for block in (encoded, *encoded.overflowing)
                )
        scores = [defaultdict(lambda: -float("inf")) for _ in QUERIES]
        for start in range(0, len(chunks), 8):
            batch = chunks[start : start + 8]
            similarities = self.queries @ self.embed([ids for _, ids in batch]).T
            for i, (page, _) in enumerate(batch):
                for query, by_page in enumerate(scores):
                    by_page[page] = max(by_page[page], float(similarities[query, i]))
        return select_pages(scores, 2)


def write_json(path, obj):
    path.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as f:
        json.dump(obj, f, indent=2, sort_keys=True)
        f.write("\n")
    Path(f.name).replace(path)


def build(corpus, weights, cache, output):
    import onnxruntime
    import tokenizers

    documents = check_corpus(corpus)
    router = PageRouter(weights)
    config = {
        "model": MODEL,
        "model_revision": REVISION,
        "queries": QUERIES,
        "onnxruntime": onnxruntime.__version__,
        "tokenizers": tokenizers.__version__,
        "reader_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
    }
    version = hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()
    routes = {}
    for doc in documents.values():
        if doc["type"] != "report":
            continue
        digest = doc["sha256"]
        text = native_pages(doc["path"])
        page_digest = hashlib.sha256(
            json.dumps(text, ensure_ascii=False).encode()
        ).hexdigest()
        saved = cache / version / digest / (page_digest + ".json")
        if not saved.exists():
            write_json(saved, router.pages(text))
        routes[digest] = json.loads(saved.read_text())
    write_json(output, {**config, "documents": routes})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("corpus", "weights", "cache", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    build(args.corpus, args.weights, args.cache, args.output)


if __name__ == "__main__":
    main()
