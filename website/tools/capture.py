"""Capture the real v2.1.1 Qt widgets with offline data and an isolated store."""

import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["QT_SCALE_FACTOR"] = "1"

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtGui import QFont, QFontDatabase, QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog

from qq_downloader.music import QUALITIES, Song
from qq_downloader.storage import Storage
from qq_downloader.window import PreferencesDialog, Window
from qq_downloader.workspace import DONE, FAILED, HistoryEntry, Options, quality_key
from qq_music_app import create_app


OUTPUT = ROOT / "website" / "public" / "interface"
SONGS = [
    Song("example-1", "海面以下", "示例歌手 A", "夜航手记", 224),
    Song("example-2", "海面以下", "示例歌手 A", "现场录音", 252),
    Song("example-3", "海面以下", "示例歌手 B", "海岸速写", 207),
    Song("example-4", "潮声慢行", "示例歌手 C", "潮汐录音室", 193),
    Song("example-5", "灯塔来信", "示例歌手 D", "夜航手记", 239),
    Song("example-6", "薄雾过境", "示例歌手 B", "海岸速写", 268),
    Song("example-7", "岸边的风", "示例歌手 C", "潮汐录音室", 215),
]
FLAC, MP3 = QUALITIES[2:4]


def capture(window, name, overlay=None):
    QTest.qWait(45)
    image = window.grab()
    if overlay:
        # Qt captures top-level dialogs separately. Place the actual dialog
        # over its parent at the same centered position used in the app.
        painter = QPainter(image)
        painter.drawPixmap(QPoint((image.width() - overlay.width()) // 2,
                                  (image.height() - overlay.height()) // 2), overlay)
        painter.end()
    if not image.save(str(OUTPUT / f"{name}.webp"), "WEBP", 100):
        raise RuntimeError(f"Could not save {name}")
    if name == "search":
        small = image.scaledToWidth(720, Qt.TransformationMode.SmoothTransformation)
        if not small.save(str(OUTPUT / "search-small.webp"), "WEBP", 90):
            raise RuntimeError("Could not save search thumbnail")
    return image


def main():
    app = create_app()
    # The offscreen Qt platform has no system font fallback on Windows.
    fonts = Path(os.environ["WINDIR"]) / "Fonts"
    for face in ("msyh.ttc", "msyhbd.ttc"):
        if QFontDatabase.addApplicationFont(str(fonts / face)) < 0:
            raise RuntimeError(f"Microsoft YaHei font not available: {face}")
    app.setFont(QFont("Microsoft YaHei UI", 10))
    with TemporaryDirectory(prefix="qqmusic-website-") as folder:
        # The service is never called. No platform requests or actual login.
        window = Window(Storage(Path(folder) / "data"), None)
        window.resize(1200, 795)
        window.folder = Path(r"D:\Music\Archive")
        window.options = Options(cover=True, lyric=True, layout="artist_album")
        window.update_folder()
        window.update_preferences()
        window.set_notice()
        window.show()
        window.query.setText("海面以下")
        window.show_songs(SONGS)
        window.show_track(SONGS[0])
        window.show_qualities([FLAC, MP3, QUALITIES[-1]])
        window.table.blockSignals(True)
        window.table.selectRow(0)
        for row in (0, 3, 4):
            window.table.item(row, 0).setCheckState(Qt.CheckState.Checked)
        window.table.blockSignals(False)
        window.sync_controls()
        capture(window, "search")

        # Open the original modal through its production handler.
        playlist_dialog = None

        def capture_playlist():
            nonlocal playlist_dialog
            dialog = QApplication.activeModalWidget()
            if isinstance(dialog, QDialog):
                playlist_dialog = dialog.grab()
                dialog.reject()

        QTimer.singleShot(75, capture_playlist)
        window.import_playlist()
        if playlist_dialog is None:
            raise RuntimeError("Could not capture the playlist dialog")
        capture(window, "playlist", playlist_dialog)

        jobs = window.workspace.add(SONGS[3:], None, window.folder, window.options)
        jobs[0].state, jobs[0].detail = DONE, "已保存 · 无损 FLAC"
        jobs[2].state, jobs[2].detail = FAILED, "所选音源暂不可用"
        window.queue_paused = True
        window.refresh_queue(jobs[2].key)
        window.tabs.setCurrentIndex(1)
        queue = capture(window, "queue")
        if not queue.copy(40, 267, 780, 248).save(str(OUTPUT / "queue-detail.webp"), "WEBP", 100):
            raise RuntimeError("Could not save queue detail")

        for index, (song, quality) in enumerate(zip(SONGS[:3], (FLAC, MP3, FLAC))):
            path = Path(folder) / f"{song.mid}{quality.file_type.e}"
            if index < 2:
                # The history view checks file presence. These placeholders are
                # temporary and never opened or distributed.
                path.touch()
            window.workspace.history.append(HistoryEntry(
                song, quality_key(quality), str(path), 0, song.seconds, 44100, 16, 0,
                "2026-10-01T10:30:00+08:00",
            ))
        window.refresh_history()
        window.tabs.setCurrentIndex(2)
        capture(window, "history")

        window.tabs.setCurrentIndex(0)
        dialog = PreferencesDialog(window.options, window)
        dialog.show()
        capture(window, "preferences", dialog.grab())
        dialog.close()
        window.close()
        app.processEvents()


if __name__ == "__main__":
    main()
