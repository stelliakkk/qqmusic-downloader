"""Manage a single local inference process and its pending jobs."""

import ctypes
import os
import re
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6.QtCore import QObject, QProcess, QTimer, Signal

from .storage import PROJECT, ROOT, atomic_write


RECIPES = {"deux": "RoFormer 双轨直出", "hyperace-dual": "HyperACE 专用模型"}
MODEL_SIZE = {"deux": "435 MB", "hyperace-dual": "577 MB"}
MODEL_FILES = {
    "deux": (("deux", "becruily_deux.ckpt", 435006815),),
    "hyperace-dual": (
        ("hyperace-vocals", "bs_roformer_voc_hyperacev2.ckpt", 288724430),
        ("hyperace-instrumental", "bs_roformer_inst_hyperacev2.ckpt", 288725646),
    ),
}
RUNTIME_VERSION = "torch-2.9.1"
MANAGED_BOOTSTRAP = (
    "import runpy, sys; sys.path.insert(0, sys.argv[1]); "
    "sys.argv = sys.argv[2:]; runpy.run_path(sys.argv[0], run_name='__main__')"
)
AUDIO_TYPES = {".mp3", ".flac", ".wav"}
BOOTSTRAP = (
    "import runpy, sys; from pathlib import Path; root = Path(sys.argv[1]); "
    "sys.path[:0] = [str(root / name) for name in ('py313-extra', 'py313-packages')]; "
    "sys.argv = sys.argv[2:]; runpy.run_path(sys.argv[0], run_name='__main__')"
)


@dataclass(eq=False)
class SeparationJob:
    source: Path | None
    recipe: str
    device: str = "cuda"
    import_folder: Path | None = None
    use_mirror: bool = False
    state: str = "等待"
    detail: str = ""
    result: Path | None = None


class SeparationQueue(QObject):
    changed = Signal()
    idle = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.runtime = ROOT / "runtime" / "separation"
        self.setup = self.runtime / "separation_setup.py"
        self.bootstrap = self.runtime / "bootstrap" / "python.exe"
        self.managed = self.setup.is_file() and self.bootstrap.is_file()
        self.configured = self.managed or PROJECT is not None or (self.runtime / "assets.txt").is_file()
        self.assets = parent.storage.data / "separation" if self.managed else self.runtime
        self.device = self.saved_device() if self.managed else "cuda"
        self.use_mirror = False
        self.jobs = []
        self.pending = deque()
        self.process = None
        self.active = None
        self.stopping = False

    def saved_device(self):
        try:
            selected = (self.assets / "device.txt").read_text(encoding="ascii").strip()
            if selected in {"cpu", "cuda"}:
                return selected
        except (OSError, ValueError):
            pass
        drive = Path(os.environ.get("SystemRoot", "C:/Windows"))
        return "cuda" if (drive / "System32" / "nvcuda.dll").is_file() else "cpu"

    def select_device(self, device):
        atomic_write(self.assets / "device.txt", device.encode("ascii"))
        self.device = device
        self.changed.emit()

    def packages(self, device):
        return self.assets / f"{RUNTIME_VERSION}-{device}"

    def missing_runtime(self, device):
        return self.managed and not (self.packages(device) / "ready").is_file()

    def missing_model(self, recipe):
        if not self.managed:
            return False
        if not (self.assets / f"{recipe}.ready").is_file():
            return True
        try:
            for folder, weight, size in MODEL_FILES[recipe]:
                directory = self.assets / "models" / folder
                if (directory / weight).stat().st_size != size or not (directory / "config.yaml").is_file():
                    return True
                if folder != "deux" and not (directory / "local_bs_roformer.py").is_file():
                    return True
        except OSError:
            return True
        return False

    def prepare(self, recipe, folder=None):
        if not self.managed or self.stopping:
            return
        if any(job.source is None and job.recipe == recipe and job.device == self.device
               for job in (*self.pending, self.active) if job):
            return
        job = SeparationJob(None, recipe, self.device, Path(folder) if folder else None, self.use_mirror)
        self.jobs.append(job)
        self.pending.append(job)
        self.changed.emit()
        self.start_next()

    def add(self, paths, recipe, *, device=None):
        if recipe not in RECIPES or self.stopping or not self.configured:
            return 0
        device = device or self.device
        active_keys = {(job.source, job.recipe, job.device) for job in self.pending}
        if self.active:
            active_keys.add((self.active.source, self.active.recipe, self.active.device))
        added = 0
        for path in paths:
            source = Path(path).resolve()
            key = source, recipe, device
            if source.suffix.lower() in AUDIO_TYPES and key not in active_keys:
                job = SeparationJob(source, recipe, device, use_mirror=self.use_mirror)
                self.jobs.append(job)
                self.pending.append(job)
                active_keys.add(key)
                added += 1
        if added:
            self.changed.emit()
            self.start_next()
        return added

    def cancel(self, job):
        if job is self.active and self.process:
            job.state = "正在取消"
            self.process.kill()
        elif job in self.pending:
            self.pending.remove(job)
            job.state = "已取消"
        self.changed.emit()

    def shutdown(self):
        self.stopping = True
        while self.pending:
            self.pending.popleft().state = "已取消"
        if self.active:
            self.cancel(self.active)

    def start_next(self):
        if self.stopping or self.process or not self.pending:
            return
        job = self.pending.popleft()
        if job.source is not None and not job.source.is_file():
            self.failed(job, "找不到源音频。")
            return
        if self.managed and (job.source is None or self.missing_runtime(job.device) or self.missing_model(job.recipe)):
            try:
                self.assets.mkdir(parents=True, exist_ok=True)
                temp = TemporaryDirectory(prefix=".setup-", dir=self.assets, ignore_cleanup_errors=True)
            except OSError as error:
                self.failed(job, str(error))
                return
            args = [str(self.setup), str(self.assets), job.device, job.recipe, "--work-dir", temp.name]
            if job.import_folder:
                args += ["--import-folder", str(job.import_folder)]
            if job.use_mirror:
                args += ["--index-url", "https://mirrors.tuna.tsinghua.edu.cn/pypi/web/simple",
                         "--torch-index", "https://mirrors.nju.edu.cn/pytorch/whl"]
            self.launch(job, self.bootstrap, args, "正在准备分离组件", temp=temp, installing=True)
        else:
            self.run_inference(job)

    def failed(self, job, detail):
        job.state, job.detail = "失败", detail
        self.changed.emit()
        QTimer.singleShot(0, self.start_next)

    def run_inference(self, job):
        if job.source is None:
            job.state = "已安装"
            self.changed.emit()
            QTimer.singleShot(0, self.start_next)
            return
        try:
            if self.managed:
                python = self.bootstrap
                worker = self.runtime / "separate_audio.py"
                assets = self.assets
                args = ["-c", MANAGED_BOOTSTRAP, str(self.packages(job.device)), str(worker)]
            else:
                assets = self.runtime
                if PROJECT is None:
                    assets = Path((self.runtime / "assets.txt").read_text(encoding="utf-8-sig").strip())
                python = Path((assets / "python.txt").read_text(encoding="utf-8-sig").strip())
                worker = PROJECT / "scripts" / "separate_audio.py" if PROJECT else self.runtime / "separate_audio.py"
                args = ["-c", BOOTSTRAP, str(assets), str(worker)]
            if not assets.is_absolute() or not python.is_absolute() or not python.is_file() or not worker.is_file():
                raise OSError("本地推理环境不可用。")
            temp = TemporaryDirectory(prefix=".分轨-", dir=job.source.parent, ignore_cleanup_errors=True)
        except (OSError, ValueError) as error:
            self.failed(job, str(error))
            return

        staging = Path(temp.name) / "result"
        args += [str(job.source), str(staging), "--models-dir", str(assets / "models"),
                 "--device", job.device, "--model", job.recipe, "--export-dual"]
        self.launch(job, python, args, "正在加载模型", temp=temp)

    def launch(self, job, python, args, state, *, temp, installing=False):
        process = self.process = QProcess(self)
        self.active = job
        self.temp = temp
        self.installing = installing
        job.state = state
        process.readyReadStandardOutput.connect(lambda: self.read_progress(process))
        process.finished.connect(lambda code, status: self.finish(
            process, code == 0 and status == QProcess.ExitStatus.NormalExit))
        process.errorOccurred.connect(lambda error: self.finish(process, False)
                                      if error == QProcess.ProcessError.FailedToStart else None)
        self.changed.emit()
        process.setProgram(str(python))
        process.setArguments(["-X", "utf8", "-u", *args])
        # PyInstaller changes the Windows DLL search directory for its own process.
        # Start the external Python with its normal search path.
        if PROJECT is None:
            set_dll_directory = ctypes.windll.kernel32.SetDllDirectoryW
            set_dll_directory.argtypes = [ctypes.c_wchar_p]
            set_dll_directory(None)
            try:
                process.start()
            finally:
                from sys import _MEIPASS
                set_dll_directory(str(_MEIPASS))
        else:
            process.start()

    def read_progress(self, process):
        while process.canReadLine():
            line = bytes(process.readLine()).decode("utf-8", errors="replace").strip()
            if self.process is not process or self.active.state == "正在取消":
                continue
            if match := re.fullmatch(r"Progress (\d+) of (\d+)", line):
                done, total = map(int, match.groups())
                line = f"正在下载推理组件 · {done / 10**6:.1f} / {total / 10**6:.1f} MB"
            if line.startswith("正在"):
                self.active.state = line.rstrip("…")
                self.changed.emit()
            elif line.startswith("错误 · "):
                self.active.detail = line.removeprefix("错误 · ")

    def finish(self, process, success):
        if self.process is not process:
            return
        self.read_progress(process)
        job = self.active
        self.active = self.process = None
        temp, self.temp = self.temp, None
        if self.installing:
            temp.cleanup()
            process.deleteLater()
            if job.state == "正在取消":
                job.state = "已取消"
            elif success and not self.missing_runtime(job.device) and not self.missing_model(job.recipe):
                self.run_inference(job)
                return
            else:
                job.state = "失败"
                errors = bytes(process.readAllStandardError()).decode("utf-8", errors="replace").strip().splitlines()
                job.detail = job.detail or (errors[-1] if errors else "无法安装分离组件。")
            self.advance()
            return
        staging = Path(temp.name) / "result"
        try:
            if job.state == "正在取消":
                job.state = "已取消"
            elif success and all((staging / name).is_file() for name in ("人声.wav", "伴奏.wav")):
                base = f"{job.source.stem[:100]} - 分轨"
                number = 1
                while True:
                    destination = job.source.with_name(base if number == 1 else f"{base} ({number})")
                    try:
                        staging.rename(destination)
                    except FileExistsError:
                        number += 1
                        continue
                    break
                job.result = destination
                job.state = "完成"
            else:
                errors = bytes(process.readAllStandardError()).decode("utf-8", errors="replace").splitlines()
                job.state, job.detail = "失败", errors[-1] if errors else process.errorString()
        except OSError as error:
            job.state, job.detail = "失败", str(error)
        finally:
            temp.cleanup()
            process.deleteLater()
            self.advance()

    def advance(self):
        self.changed.emit()
        if self.stopping:
            self.idle.emit()
        else:
            QTimer.singleShot(0, self.start_next)
