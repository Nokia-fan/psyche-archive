"""Offline Chinese article vectors. Course labels never enter the text encoder."""
from functools import lru_cache
from pathlib import Path
import sys


ASSETS = Path(__file__).resolve().parents[1] / "runtime_data" / "article-semantics"
MODEL_REVISION = "75c43b069aac4d136ba6bc1122f995fedcfd2781"


class ArticleEncoder:
    def __init__(self, session, tokenizer, np):
        self.session = session
        self.tokenizer = tokenizer
        self.np = np
        self.cls = tokenizer.token_to_id("[CLS]")
        self.sep = tokenizer.token_to_id("[SEP]")
        self.inputs = {arg.name for arg in session.get_inputs()}

    def _encode(self, text):
        np = self.np
        ids = self.tokenizer.encode(text, add_special_tokens=False).ids
        # A long story contributes all its windows. The tail counts in proportion to its size.
        aggregate = None
        for start in range(0, max(1, len(ids)), 240):
            window = ids[start:start + 240]
            tokens = np.array([[self.cls, *window, self.sep]], dtype=np.int64)
            inputs = {"input_ids": tokens, "attention_mask": np.ones_like(tokens)}
            if "token_type_ids" in self.inputs:
                inputs["token_type_ids"] = np.zeros_like(tokens)
            hidden = self.session.run(None, inputs)[0]
            cls = hidden[0, 0].astype(np.float64)
            weighted = cls * (max(1, len(window)) / max(np.linalg.norm(cls), 1e-12))
            aggregate = weighted if aggregate is None else aggregate + weighted
        return tuple((aggregate / max(np.linalg.norm(aggregate), 1e-12)).tolist())

    @lru_cache(maxsize=512)
    def _short_document(self, text):
        return self._encode(text)

    def encode_many(self, texts):
        return [self._short_document(text) if len(text) <= 6000 else self._encode(text) for text in texts]


@lru_cache(maxsize=1)
def get_article_encoder():
    if not all((ASSETS / name).is_file() for name in ("model.onnx", "tokenizer.json")):
        return None
    local_packages = str(ASSETS / "python")
    if local_packages not in sys.path:
        sys.path.append(local_packages)
    try:
        import numpy as np
        import onnxruntime as ort
        from tokenizers import Tokenizer
    except ImportError:
        return None
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    options.inter_op_num_threads = 1
    session = ort.InferenceSession(str(ASSETS / "model.onnx"), sess_options=options,
                                   providers=["CPUExecutionProvider"])
    tokenizer = Tokenizer.from_file(str(ASSETS / "tokenizer.json"))
    tokenizer.no_truncation()
    tokenizer.no_padding()
    return ArticleEncoder(session, tokenizer, np)
