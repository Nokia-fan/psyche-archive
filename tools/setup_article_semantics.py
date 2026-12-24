"""Install the pinned article embeddings model for the Windows x64 Python 3.12 runtime."""

import hashlib
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1] / "runtime_data" / "article-semantics"
REVISION = "75c43b069aac4d136ba6bc1122f995fedcfd2781"
MODEL_SOURCE = f"https://huggingface.co/Xenova/bge-small-zh-v1.5/resolve/{REVISION}"
ASSETS = (
    (
        "model.onnx",
        f"{MODEL_SOURCE}/onnx/model_quantized.onnx",
        "15b717c382bcb518ba457b93ea6850ede7f4f1cd8937454aa06972366cd19bcc",
    ),
    (
        "tokenizer.json",
        f"{MODEL_SOURCE}/tokenizer.json",
        "48cea5d44424912a6fd1ea647bf4fe50b55ab8b1e5879c3275f80e339e8fae26",
    ),
)
WHEEL_SOURCE = "https://files.pythonhosted.org/packages"
WHEELS = (
    (
        "onnxruntime-1.23.2-cp312-cp312-win_amd64.whl",
        f"{WHEEL_SOURCE}/c0/b4/569d298f9fc4d286c11c45e85d9ffa9e877af12ace98af8cab52396e8f46",
        "25de5214923ce941a3523739d34a520aac30f21e631de53bba9174dc9c004435",
    ),
    (
        "tokenizers-0.22.2-cp39-abi3-win_amd64.whl",
        f"{WHEEL_SOURCE}/65/71/0670843133a43d43070abeb1949abfdef12a86d490bea9cd9e18e37c5ff7",
        "c9ea31edff2968b44a88f97d784c2f16dc0729b8b143ed004699ebca91f05c48",
    ),
)
SMOKE_TEST = """
from pathlib import Path
import sys

site, model, tokenizer_file = map(Path, sys.argv[1:])
sys.path.insert(0, str(site))
import numpy as np
import onnxruntime as ort
import tokenizers
from tokenizers import Tokenizer

if ort.__version__ != "1.23.2" or tokenizers.__version__ != "0.22.2":
    raise RuntimeError("Unexpected runtime versions")
for module in (ort, tokenizers):
    if not Path(module.__file__).resolve().is_relative_to(site.resolve()):
        raise RuntimeError(f"Expected a local installation of {module.__name__}")

session = ort.InferenceSession(str(model), providers=["CPUExecutionProvider"])
encoded = Tokenizer.from_file(str(tokenizer_file)).encode("清晨的窗玻璃上有水珠。")
values = {
    "input_ids": encoded.ids,
    "attention_mask": encoded.attention_mask,
    "token_type_ids": encoded.type_ids,
}
inputs = {entry.name: np.asarray([values[entry.name]], dtype=np.int64)
          for entry in session.get_inputs()}
hidden = session.run(None, inputs)[0]
if hidden.shape != (1, len(encoded.ids), 512) or not np.isfinite(hidden).all():
    raise RuntimeError(f"Unexpected embedding output: {hidden.shape}")
print(f"Verified CPU embedding output {hidden.shape}", flush=True)
"""


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def download(url: str, target: Path, expected: str, staging: Path) -> None:
    if target.is_file() and sha256(target) == expected:
        return
    temporary = staging / f"{target.name}.part"
    subprocess.run(
        [
            "curl.exe", "--fail", "--silent", "--show-error", "--location",
            "--retry", "2", "--connect-timeout", "20", "--max-time", "300",
            "--output", str(temporary), url,
        ],
        check=True,
    )
    actual = sha256(temporary)
    if actual != expected:
        raise ValueError(f"SHA-256 mismatch for {target.name}: expected {expected}, got {actual}")
    temporary.replace(target)


def verify(site: Path, *, quiet: bool = False) -> bool:
    if not site.is_dir():
        return False
    result = subprocess.run(
        [
            sys.executable, "-I", "-B", "-c", SMOKE_TEST, str(site),
            str(ROOT / "model.onnx"), str(ROOT / "tokenizer.json"),
        ],
        capture_output=quiet,
    )
    return result.returncode == 0


def install_wheels(staging: Path, site: Path) -> None:
    paths = []
    for name, source, digest in WHEELS:
        path = staging / name
        download(f"{source}/{name}", path, digest, staging)
        paths.append(str(path))

    candidate = staging / "python"
    subprocess.run(
        [
            sys.executable, "-I", "-m", "pip", "--isolated", "install",
            "--no-index", "--no-cache-dir", "--no-deps", "--no-compile",
            "--target", str(candidate), *paths,
        ],
        env={**os.environ, "TEMP": str(staging), "TMP": str(staging)},
        check=True,
    )
    if not verify(candidate):
        raise RuntimeError("The installed wheels failed the CPU smoke test.")
    previous = staging / "previous-python"
    if site.exists():
        site.rename(previous)
    try:
        candidate.rename(site)
    except OSError:
        if previous.exists():
            previous.rename(site)
        raise


def main() -> None:
    if sys.platform != "win32" or platform.machine().upper() != "AMD64" or sys.version_info[:2] != (3, 12):
        raise SystemExit("Run this installer with the project's Windows x64 Python 3.12 runtime.")
    import numpy  # pylint: disable=import-outside-toplevel,unused-import

    ROOT.mkdir(parents=True, exist_ok=True)
    ignore = ROOT / ".gitignore"
    if not ignore.exists():
        ignore.write_text("*\n", encoding="utf-8")
    site = ROOT / "python"
    with tempfile.TemporaryDirectory(prefix=".install-", dir=ROOT) as directory:
        staging = Path(directory)
        for name, url, digest in ASSETS:
            target = ROOT / name
            download(url, target, digest, staging)
            print(f"{digest}  {target}", flush=True)
        if not verify(site, quiet=True):
            install_wheels(staging, site)
        if not verify(site):
            raise RuntimeError("The local article embeddings runtime failed verification.")
    print(f"Python dependencies: {site}", flush=True)


if __name__ == "__main__":
    main()
