"""Run local music stem separation from the isolated inference environment."""
import argparse
import hashlib
import importlib.util
import json
import math
from pathlib import Path
from time import perf_counter

import numpy as np
import soundfile as sf
import soxr
import torch

RATE = 44100
RUNTIME = Path(__file__).resolve().parents[1] / "runtime" / "separation"
MODELS = RUNTIME / "models"


def load_mix(path, start, seconds):
    with sf.SoundFile(path) as audio:
        audio.seek(round(start * audio.samplerate))
        frames = -1 if seconds is None else round(seconds * audio.samplerate)
        mix = audio.read(frames, dtype="float32", always_2d=True).T
        rate = audio.samplerate
    if mix.shape[1] == 0 or mix.shape[0] not in (1, 2):
        raise ValueError("Expected nonempty mono or stereo audio")
    if mix.shape[0] == 1:
        mix = np.repeat(mix, 2, axis=0)
    if rate != RATE:
        mix = soxr.resample(mix.T, rate, RATE, quality="HQ").T
    return np.ascontiguousarray(mix)


def verified_checkpoint(folder, name, expected):
    path = MODELS / folder / name
    if not path.is_file():
        path = MODELS / name
    with path.open("rb") as stream:
        actual = hashlib.file_digest(stream, "sha256").hexdigest()
    if actual != expected:
        raise ValueError(f"Unexpected SHA-256 for {path}")
    return path


def separate_deux(mix, device):
    from msst import Separator

    folder = MODELS / "deux"
    with Separator(model_type="mel_band_roformer", config_path=folder / "config.yaml",
                   checkpoint_path=verified_checkpoint(
                       "deux", "becruily_deux.ckpt",
                       "10255c02295bf3e3865d4ee50ff752d7b19b124ed5fd93b147babc4333eda3aa",
                   ),
                   force_cpu=device == "cpu") as separator:
        stems = separator.separate(mix, sample_rate=RATE)
    return stems["Vocals"], stems["Instrumental"]


HYPERACE = {
    "hyperace-vocals": (
        "bs_roformer_voc_hyperacev2.ckpt",
        "54cf516f621f2f460bf660ed137e244b8931bf7a2ce85ddceecff816dbc4d668",
    ),
    "hyperace-instrumental": (
        "bs_roformer_inst_hyperacev2.ckpt",
        "4d61178ef966d2b4e9ad456ffbbc6fd5b2828df07a7af32931142c1a5ff1fe6f",
    ),
}


def separate_hyperace(mix, device, model_name, chunk_seconds):
    import yaml
    from ml_collections import ConfigDict
    from msst.utils.model_utils import demix

    class TupleLoader(yaml.SafeLoader):
        pass

    TupleLoader.add_constructor(
        "tag:yaml.org,2002:python/tuple",
        lambda loader, node: tuple(loader.construct_sequence(node)),
    )
    folder = MODELS / model_name
    with (folder / "config.yaml").open(encoding="utf-8") as stream:
        config = ConfigDict(yaml.load(stream, Loader=TupleLoader))
    config.inference.batch_size = 1
    if chunk_seconds:
        config.inference.chunk_size = round(chunk_seconds * RATE)
    config.model.use_torch_checkpoint = False

    source = folder / "local_bs_roformer.py"
    spec = importlib.util.spec_from_file_location("local_bs_roformer", source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    checkpoint = verified_checkpoint(model_name, *HYPERACE[model_name])
    model = module.BSRoformer(**config.model)
    model.load_state_dict(torch.load(checkpoint, map_location="cpu", weights_only=True))
    model.eval().to(device)
    stems = demix(config, model, mix, torch.device(device), "bs_roformer", pbar=True)
    return stems[config.training.target_instrument]


DEMUCS_FILES = {
    "f7e0c4bc-ba3fe64a.th": "ba3fe64ae8ef66ac9a4857222ce48efbdc5eb3ad375cb79dd13debee5aaa4066",
    "d12395a8-e57c48e6.th": "e57c48e6b0e38af4f7118d7bd08c49f0a0c0edf7d09143bdd902ea0d237303e6",
    "92cfc3b6-ef3bcb9c.th": "ef3bcb9c8b40d14ae5d51b6db2587339cc12c6b77c0be151ce6d69002e087bf2",
    "04573f0d-f3cf25b2.th": "f3cf25b222c4eed7cd49dd8b2c9597d50c18bd154090f7b919cfa5f93cf22c49",
}


def separate_demucs(mix, device):
    import random
    from fractions import Fraction
    from demucs.apply import BagOfModels, apply_model
    from demucs.htdemucs import HTDemucs
    from demucs.states import load_model

    allowed = [HTDemucs, Fraction, np.dtype, np.dtypes.Float64DType,
               (np._core.multiarray.scalar, "numpy.core.multiarray.scalar")]
    models = []
    with torch.serialization.safe_globals(allowed):
        for name, digest in DEMUCS_FILES.items():
            path = verified_checkpoint("demucs", name, digest)
            state = torch.load(path, map_location="cpu", weights_only=True)
            models.append(load_model(state, strict=True).eval())
    bag = BagOfModels(models, np.eye(len(models)).tolist())
    waveform = torch.from_numpy(mix)
    reference = waveform.mean(0)
    offset = reference.mean()
    scale = reference.std().clamp_min(1e-6)
    random.seed(0)
    with torch.inference_mode():
        estimates = apply_model(
            bag, ((waveform - offset) / scale)[None], device=device, progress=True,
        )[0]
    estimates = (estimates * scale + offset).numpy()
    voice_index = bag.sources.index("vocals")
    instrumental = estimates[np.arange(len(estimates)) != voice_index].sum(0)
    return estimates[voice_index], instrumental


def save_stems(output, recordings, mix_shape):
    for name, audio in recordings.items():
        if audio.shape != mix_shape or not np.isfinite(audio).all():
            raise ValueError(f"Invalid waveform: {name}")
    peak = max(float(np.max(np.abs(audio))) for audio in recordings.values())
    gain = min(1.0, 0.999 / peak) if peak else 1.0
    output.mkdir(parents=True, exist_ok=True)
    for name, audio in recordings.items():
        sf.write(output / f"{name}.wav", (audio * gain).T, RATE, subtype="PCM_24")
    return gain


def main():
    global MODELS
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--start", type=float, default=0)
    parser.add_argument("--seconds", type=float)
    parser.add_argument("--device", choices=("cuda", "cpu"), default="cuda")
    parser.add_argument("--model", choices=("deux", "hyperace-dual", "demucs-ft", *HYPERACE), default="deux")
    parser.add_argument("--chunk-seconds", type=float)
    parser.add_argument("--models-dir", type=Path, default=MODELS)
    parser.add_argument("--export-dual", action="store_true")
    args = parser.parse_args()
    MODELS = args.models_dir
    if args.export_dual and args.model not in {"deux", "hyperace-dual"}:
        parser.error("--export-dual requires a direct two-track recipe.")
    if not math.isfinite(args.start) or args.start < 0 or (
        args.seconds is not None and (not math.isfinite(args.seconds) or args.seconds <= 0)
    ):
        parser.error("The start must be nonnegative and the duration positive.")
    if args.chunk_seconds is not None and (
        args.model not in {*HYPERACE, "hyperace-dual"}
        or not math.isfinite(args.chunk_seconds)
        or args.chunk_seconds <= 0
    ):
        parser.error("--chunk-seconds is a positive override for HyperACE models.")
    if args.output.exists() and any(args.output.iterdir()):
        parser.error("Choose an empty output directory.")
    if args.device == "cuda" and not torch.cuda.is_available():
        parser.error("CUDA is unavailable. Check the runtime or pass --device cpu.")

    mix = load_mix(args.source, args.start, args.seconds)
    if args.device == "cuda":
        torch.cuda.reset_peak_memory_stats()
    started = perf_counter()
    print("正在分离人声和伴奏…", flush=True)
    recordings = {"原曲": mix}
    if args.model == "deux":
        vocals, instrumental = separate_deux(mix, args.device)
        if args.export_dual:
            recordings = {"人声": vocals, "伴奏": instrumental}
        else:
            recordings.update({"人声": vocals, "伴奏-模型直出": instrumental,
                               "伴奏-原曲减人声": mix - vocals})
    elif args.model == "hyperace-dual":
        print("正在提取人声…", flush=True)
        vocals = separate_hyperace(mix, args.device, "hyperace-vocals", args.chunk_seconds)
        print("正在提取伴奏…", flush=True)
        instrumental = separate_hyperace(mix, args.device, "hyperace-instrumental", args.chunk_seconds)
        recordings = {"人声": vocals, "伴奏": instrumental}
    elif args.model == "demucs-ft":
        vocals, instrumental = separate_demucs(mix, args.device)
        recordings.update({"人声": vocals, "伴奏-其他三轨合成": instrumental,
                           "伴奏-原曲减人声": mix - vocals})
    else:
        stem = separate_hyperace(mix, args.device, args.model, args.chunk_seconds)
        if args.model == "hyperace-vocals":
            recordings.update({"人声": stem, "伴奏-原曲减人声": mix - stem})
        else:
            recordings.update({"伴奏-模型直出": stem, "人声-原曲减伴奏": mix - stem})
    elapsed = perf_counter() - started
    print("正在保存分轨…", flush=True)
    gain = save_stems(args.output, recordings, mix.shape)
    summary = {
        "source": args.source.name,
        "start_seconds": args.start,
        "duration_seconds": mix.shape[1] / RATE,
        "model": args.model,
        "chunk_seconds_override": args.chunk_seconds,
        "device": args.device,
        "inference_seconds": round(elapsed, 2),
        "torch_peak_allocated_mib": round(torch.cuda.max_memory_allocated() / 2**20, 1)
        if args.device == "cuda" else None,
        "output_gain": gain,
    }
    (args.output / "result.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
