"""Install model assets and an isolated Windows inference runtime on demand."""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


RUNTIME_VERSION = "torch-2.9.1"
INDEXES = {"cpu": "cpu", "cuda": "cu128"}
MODEL_HOST = "https://huggingface.co/"
MODELS = {
    "deux": (
        ("deux", "becruily/mel-band-roformer-deux", "aec2fffff2ee03d7c0cbde2593276b3172a64757",
         "", "becruily_deux.ckpt", 435006815,
         "10255c02295bf3e3865d4ee50ff752d7b19b124ed5fd93b147babc4333eda3aa",
         "config_deux_becruily.yaml", "bb3ea9bce37ca96d63568490d5a92d7e41df3d7726788b6970c10d89eb62d902"),
    ),
    "hyperace-dual": (
        ("hyperace-vocals", "pcunwa/BS-Roformer-HyperACE", "76d35e479166ceb7dc07a457a37760de4f7091c1",
         "v2_voc/", "bs_roformer_voc_hyperacev2.ckpt", 288724430,
         "54cf516f621f2f460bf660ed137e244b8931bf7a2ce85ddceecff816dbc4d668",
         "config.yaml", "033e57abee226a480ef410e0631b9fe00e8b7bc9a3bb5fe55659d0b43a238701"),
        ("hyperace-instrumental", "pcunwa/BS-Roformer-HyperACE", "f50fe0332f6ee2235474646535c1658d039337df",
         "v2_inst/", "bs_roformer_inst_hyperacev2.ckpt", 288725646,
         "4d61178ef966d2b4e9ad456ffbbc6fd5b2828df07a7af32931142c1a5ff1fe6f",
         "config.yaml", "85d10906007df21ee48dbb86faa09205609274eb38ea224dce767e2844d0a934"),
    ),
}
MODEL_CODE_HASH = "48571e20d70ea8f245cffc6afbfa279f62042e7ba16fbaa3fe43dd2cbc25e1db"


def say(message):
    print(message, flush=True)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verified(path, sha256, size):
    return path.is_file() and (size is None or path.stat().st_size == size) and digest(path) == sha256


def transfer(url, target, sha256, *, size=None, source=None):
    if source is not None and not verified(source, sha256, size):
        raise ValueError(f"文件校验失败，请检查 · {source.name}")
    if verified(target, sha256, size):
        return
    partial = target.with_suffix(target.suffix + ".part")
    if source is not None:
        if source.resolve() == partial.resolve():
            partial.replace(target)
            return
        partial.unlink(missing_ok=True)
        try:
            os.link(source, partial)
        except OSError:
            shutil.copyfile(source, partial)
        if not verified(partial, sha256, size):
            partial.unlink(missing_ok=True)
            raise OSError(f"复制后校验失败 · {target.name}")
        partial.replace(target)
        return
    for attempt in range(4):
        offset = partial.stat().st_size if partial.is_file() else 0
        if offset and verified(partial, sha256, size):
            partial.replace(target)
            return
        if size is None or offset >= size:
            offset = 0
        headers = {"User-Agent": "QQMusicDownloader/2.3", "Accept-Encoding": "identity"}
        if offset:
            headers["Range"] = f"bytes={offset}-"
        try:
            with urlopen(Request(url, headers=headers), timeout=25) as response:
                if offset and response.status == 206:
                    if not response.headers.get("Content-Range", "").startswith(f"bytes {offset}-"):
                        raise OSError("下载服务器返回了错误的续传位置")
                else:
                    offset = 0
                with partial.open("ab" if offset else "wb") as stream:
                    progress_at = 0
                    while chunk := response.read(512 * 1024):
                        offset += len(chunk)
                        if offset > (size or 1024 * 1024):
                            raise OSError("下载内容超过预期大小")
                        stream.write(chunk)
                        now = time.monotonic()
                        if size and now >= progress_at:
                            say(f"正在下载 {target.name} · {offset / 10**6:.1f} / {size / 10**6:.1f} MB")
                            progress_at = now + 0.5
            if verified(partial, sha256, size):
                partial.replace(target)
                return
            if size is None or offset >= size:
                partial.unlink(missing_ok=True)
            raise OSError(f"文件未下载完整或校验失败 · {target.name}")
        except (HTTPError, URLError, HTTPException, OSError) as error:
            if attempt == 3:
                raise OSError(f"下载失败 · {target.name} · {error}") from error
            say(f"正在重试下载 · {target.name}（{attempt + 1}/3）")
            time.sleep(1 + attempt)


def model_imports(recipe, directory):
    if directory is None:
        return {}
    result = {}
    for folder, _, _, _, name, size, sha, *_ in MODELS[recipe]:
        path = directory / folder / name
        if not path.is_file():
            path = directory / name
        if not verified(path, sha, size):
            raise ValueError(f"未找到可验证的原始权重 · {name}")
        result[name] = path
    return result


def install_models(root, recipe, local):
    for folder, repo, revision, prefix, name, size, sha, config, config_sha in MODELS[recipe]:
        destination = root / "models" / folder
        destination.mkdir(parents=True, exist_ok=True)
        source = f"{MODEL_HOST}{repo}/resolve/{revision}/{prefix}"
        cached = local.get(name)
        transfer(source + name + "?download=true", destination / name, sha, size=size, source=cached)
        config_path = cached.with_name("config.yaml") if cached else None
        if config_path is not None and not verified(config_path, config_sha, None):
            config_path = None
        transfer(source + config, destination / "config.yaml", config_sha, source=config_path)
        if folder != "deux":
            upstream = destination / "bs_roformer.py"
            cached_code = cached.with_name("bs_roformer.py") if cached else None
            if cached_code is not None and not verified(cached_code, MODEL_CODE_HASH, None):
                cached_code = None
            raw = f"{MODEL_HOST}{repo}/raw/{revision}/{prefix}bs_roformer.py"
            transfer(raw, upstream, MODEL_CODE_HASH, source=cached_code)
            code = upstream.read_bytes().replace(
                b"from models.bs_roformer.attend import Attend",
                b"from msst.models.bs_roformer.attend import Attend",
            )
            patch = destination / "local_bs_roformer.py.part"
            patch.write_bytes(code)
            patch.replace(destination / "local_bs_roformer.py")
    (root / f"{recipe}.ready").touch()


def install_runtime(root, device, wheel, pypi_index, torch_host, work_dir=None):
    target = root / f"{RUNTIME_VERSION}-{device}"
    if (target / "ready").is_file():
        return
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".install-", dir=work_dir or root, ignore_cleanup_errors=True) as temporary:
        scratch = Path(temporary) / "temp"
        scratch.mkdir()
        os.environ["TEMP"] = os.environ["TMP"] = str(scratch)
        tempfile.tempdir = str(scratch)
        stage = Path(temporary) / "packages"
        stage.mkdir()
        say(f"正在下载并安装 {'NVIDIA CUDA' if device == 'cuda' else 'CPU'} 推理组件")
        sys.path.insert(0, str(wheel))
        from pip._internal.cli.main import main as pip_main

        # Ignore machine and user package indexes. Only binary wheels are installed.
        os.environ["PIP_CONFIG_FILE"] = os.devnull
        flavor = INDEXES[device]
        status = pip_main([
            "--isolated", "--disable-pip-version-check", "--no-color", "install",
            "--timeout", "35", "--retries", "4", "--resume-retries", "4",
            "--progress-bar", "raw", "--only-binary", ":all:", "--no-compile",
            "--target", str(stage), "--index-url", pypi_index,
            "--extra-index-url", f"{torch_host.rstrip('/')}/{flavor}",
            f"torch==2.9.1+{flavor}", f"torchaudio==2.9.1+{flavor}",
            "msst[mel-band-roformer]==0.1.0", "soundfile==0.14.0", "soxr==1.1.0",
            "omegaconf==2.4.0", "librosa==1.0.1", "beartype==0.23.1",
            "einops==0.8.2", "rotary-embedding-torch==0.9.2",
        ])
        if status:
            raise OSError("推理组件安装失败，请检查网络后重试。")
        say("正在检查推理组件")
        probe = (
            "import sys; sys.path.insert(0, sys.argv[1]); "
            "import torch, torchaudio, soundfile, soxr; "
            "from msst.models.bs_roformer import MelBandRoformer; "
            "print(torch.ones(1, device=sys.argv[2]).item())"
        )
        check = subprocess.run([sys.executable, "-X", "utf8", "-c", probe, str(stage), device],
                               capture_output=True, text=True, encoding="utf-8", errors="replace",
                               timeout=55, creationflags=subprocess.CREATE_NO_WINDOW)
        if check.returncode or check.stdout.strip().splitlines()[-1:] != ["1.0"]:
            detail = check.stderr.strip().splitlines()
            raise OSError("推理组件检查失败 · " + (detail[-1] if detail else "设备不可用"))
        (stage / "ready").touch()
        stage.rename(target)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("device", choices=INDEXES)
    parser.add_argument("recipe", choices=MODELS)
    parser.add_argument("--import-folder", type=Path)
    parser.add_argument("--work-dir", type=Path)
    parser.add_argument("--models-only", action="store_true")
    parser.add_argument("--runtime-only", action="store_true")
    parser.add_argument("--index-url", default="https://pypi.org/simple")
    parser.add_argument("--torch-index", default="https://download.pytorch.org/whl")
    args = parser.parse_args()
    args.root = args.root.resolve()
    try:
        local = model_imports(args.recipe, args.import_folder)
        if not args.models_only:
            wheel = Path(sys.executable).parent / "pip-25.3-py3-none-any.whl"
            install_runtime(args.root, args.device, wheel, args.index_url, args.torch_index, args.work_dir)
        if not args.runtime_only:
            install_models(args.root, args.recipe, local)
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        say(f"错误 · {error}")
        return 1
    say("安装完成")
    return 0


if __name__ == "__main__":
    sys.exit(main())
