"""自动化测试脚本：验证扫描预览、安全过滤、执行移动、冲突重命名与一键撤销还原全流程。"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from config import (
    MODE_DATE,
    MODE_SIZE,
    MODE_TYPE,
    SIZE_LABEL_LARGE,
    SIZE_LABEL_MEDIUM,
    SIZE_LABEL_SMALL,
    SIZE_LARGE_LIMIT,
    SIZE_SMALL_LIMIT,
)
from organizer import FileOrganizer


class TestSmartFileOrganizer(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory(prefix="sfo_test_")
        self.root = Path(self.temp_dir.name)
        self.work_dir = self.root / "downloads"
        self.work_dir.mkdir()
        self.history_file = self.root / "logs" / "history.json"
        self.organizer = FileOrganizer(history_file=self.history_file)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _write_file(self, rel_path: str, content: bytes = b"sample") -> Path:
        target = self.work_dir / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        return target

    def test_full_workflow_preview_move_conflict_and_undo(self) -> None:
        """验证：扫描预览 -> 过滤安全文件 -> 选择性移动 -> 冲突重命名 -> 一键撤销还原。"""
        # 1. 准备各类待整理文件
        self._write_file("photo.png", b"new-photo-bytes")
        self._write_file("manual.pdf", b"pdf-content")
        self._write_file("clip.mp4", b"video-content")
        self._write_file("song.mp3", b"audio-content")
        self._write_file("archive.zip", b"zip-content")
        self._write_file("installer.exe", b"exe-content")
        self._write_file("app.py", b"print('hello')")
        self._write_file("keep_in_root.xyz", b"other-content")

        # 2. 准备冲突文件（目标文件夹中已存在同名 photo.png）
        self._write_file("图片/photo.png", b"old-photo-bytes")
        self._write_file("图片/existing.png", b"existing-image")

        # 3. 准备必须被安全过滤的文件
        self._write_file(".hidden_env", b"secret")
        self._write_file("desktop.ini", b"[.ShellClassInfo]")
        self._write_file(".DS_Store", b"mac-meta")
        self._write_file("movie.crdownload", b"partial")
        self._write_file("iso.part", b"partial")
        self._write_file("cache.tmp", b"temp")

        # === 步骤 1：Dry-Run 扫描预览 ===
        scan_result = self.organizer.scan(self.work_dir, MODE_TYPE)
        self.assertEqual(scan_result.skipped_count, 6)
        self.assertEqual(len(scan_result.items), 8)

        # Dry-Run 期间不应移动任何文件
        self.assertTrue((self.work_dir / "photo.png").exists())
        self.assertFalse((self.work_dir / "文档").exists())

        by_name = {item.original_name: item for item in scan_result.items}
        self.assertEqual(by_name["photo.png"].target_folder, "图片")
        self.assertTrue(by_name["photo.png"].has_conflict)
        self.assertEqual(by_name["photo.png"].target_name, "photo (1).png")
        self.assertEqual(by_name["manual.pdf"].target_folder, "文档")
        self.assertEqual(by_name["clip.mp4"].target_folder, "视频")
        self.assertEqual(by_name["song.mp3"].target_folder, "音频")
        self.assertEqual(by_name["archive.zip"].target_folder, "压缩包")
        self.assertEqual(by_name["installer.exe"].target_folder, "安装包与程序")
        self.assertEqual(by_name["app.py"].target_folder, "代码与数据")
        self.assertEqual(by_name["keep_in_root.xyz"].target_folder, "其他")

        # 取消勾选 keep_in_root.xyz，验证局部执行能力
        by_name["keep_in_root.xyz"].selected = False

        # === 步骤 2：执行整理与冲突重命名 ===
        exec_result = self.organizer.execute(scan_result)
        self.assertEqual(exec_result.moved_count, 7)
        self.assertEqual(exec_result.failed, [])
        self.assertTrue(self.history_file.exists())

        # 校验未勾选文件与安全过滤文件保留在原位
        self.assertTrue((self.work_dir / "keep_in_root.xyz").exists())
        self.assertFalse((self.work_dir / "其他").exists())
        for ignored in (
            ".hidden_env",
            "desktop.ini",
            ".DS_Store",
            "movie.crdownload",
            "iso.part",
            "cache.tmp",
        ):
            self.assertTrue((self.work_dir / ignored).exists(), f"{ignored} 不应被移动")

        # 校验同名冲突不覆盖且正确重命名
        self.assertEqual((self.work_dir / "图片/photo.png").read_bytes(), b"old-photo-bytes")
        self.assertEqual((self.work_dir / "图片/photo (1).png").read_bytes(), b"new-photo-bytes")
        self.assertEqual((self.work_dir / "图片/existing.png").read_bytes(), b"existing-image")

        # 校验其余文件已归位
        self.assertEqual((self.work_dir / "文档/manual.pdf").read_bytes(), b"pdf-content")
        self.assertEqual((self.work_dir / "视频/clip.mp4").read_bytes(), b"video-content")
        self.assertEqual((self.work_dir / "音频/song.mp3").read_bytes(), b"audio-content")
        self.assertEqual((self.work_dir / "压缩包/archive.zip").read_bytes(), b"zip-content")
        self.assertEqual((self.work_dir / "安装包与程序/installer.exe").read_bytes(), b"exe-content")
        self.assertEqual((self.work_dir / "代码与数据/app.py").read_bytes(), b"print('hello')")

        # 校验 JSON 日志记录
        log_data = json.loads(self.history_file.read_text(encoding="utf-8"))
        self.assertEqual(len(log_data), 1)
        self.assertEqual(len(log_data[0]["moves"]), 7)

        # === 步骤 3：一键撤销还原与空文件夹清理 ===
        self.assertTrue(self.organizer.has_undo_history())
        undo_result = self.organizer.undo_last()
        self.assertEqual(undo_result.restored_count, 7)
        self.assertEqual(undo_result.failed, [])
        self.assertEqual(undo_result.removed_dirs_count, 6)
        self.assertFalse(self.organizer.has_undo_history())

        # 所有被移动文件原封不动回到根目录
        self.assertEqual((self.work_dir / "photo.png").read_bytes(), b"new-photo-bytes")
        self.assertEqual((self.work_dir / "manual.pdf").read_bytes(), b"pdf-content")
        self.assertEqual((self.work_dir / "clip.mp4").read_bytes(), b"video-content")
        self.assertEqual((self.work_dir / "song.mp3").read_bytes(), b"audio-content")
        self.assertEqual((self.work_dir / "archive.zip").read_bytes(), b"zip-content")
        self.assertEqual((self.work_dir / "installer.exe").read_bytes(), b"exe-content")
        self.assertEqual((self.work_dir / "app.py").read_bytes(), b"print('hello')")

        # 新建的空文件夹已被清理，原有非空目录 图片/ 及其原有文件完好无损
        for empty_dir in ("文档", "视频", "音频", "压缩包", "安装包与程序", "代码与数据"):
            self.assertFalse((self.work_dir / empty_dir).exists())
        self.assertTrue((self.work_dir / "图片").is_dir())
        self.assertEqual((self.work_dir / "图片/photo.png").read_bytes(), b"old-photo-bytes")
        self.assertEqual((self.work_dir / "图片/existing.png").read_bytes(), b"existing-image")

    def test_multiple_conflicts_increment(self) -> None:
        """验证连续多次同名冲突递增编号（(1), (2)）。"""
        self._write_file("文档/report.pdf", b"v0")
        self._write_file("文档/report (1).pdf", b"v1")
        self._write_file("report.pdf", b"v2")

        scan_result = self.organizer.scan(self.work_dir, MODE_TYPE)
        self.assertEqual(len(scan_result.items), 1)
        self.assertEqual(scan_result.items[0].target_name, "report (2).pdf")

        exec_result = self.organizer.execute(scan_result)
        self.assertEqual(exec_result.moved_count, 1)
        self.assertEqual((self.work_dir / "文档/report (2).pdf").read_bytes(), b"v2")

    def test_date_and_size_classification_modes(self) -> None:
        """验证按修改日期 (YYYY-MM) 与按文件大小分类逻辑。"""
        dated_file = self._write_file("notes.txt", b"hello")
        ts = datetime(2025, 8, 15, 12, 0, 0).timestamp()
        os.utime(dated_file, (ts, ts))

        date_scan = self.organizer.scan(self.work_dir, MODE_DATE)
        self.assertEqual(len(date_scan.items), 1)
        self.assertEqual(date_scan.items[0].target_folder, "2025-08")

        size_scan = self.organizer.scan(self.work_dir, MODE_SIZE)
        self.assertEqual(size_scan.items[0].target_folder, SIZE_LABEL_SMALL)

        # 验证边界字节阈值分类
        self.assertEqual(self.organizer.classify_by_size_bytes(0), SIZE_LABEL_SMALL)
        self.assertEqual(
            self.organizer.classify_by_size_bytes(SIZE_SMALL_LIMIT - 1),
            SIZE_LABEL_SMALL,
        )
        self.assertEqual(
            self.organizer.classify_by_size_bytes(SIZE_SMALL_LIMIT),
            SIZE_LABEL_MEDIUM,
        )
        self.assertEqual(
            self.organizer.classify_by_size_bytes(SIZE_LARGE_LIMIT),
            SIZE_LABEL_MEDIUM,
        )
        self.assertEqual(
            self.organizer.classify_by_size_bytes(SIZE_LARGE_LIMIT + 1),
            SIZE_LABEL_LARGE,
        )

    def test_monitor_single_file_stability_and_undo(self) -> None:
        """验证实时监控单文件稳定等待、自动归类与可撤销记录。"""
        from organizer import FolderMonitor

        organized_events = []
        monitor = FolderMonitor(
            organizer=self.organizer,
            get_mode=lambda: MODE_TYPE,
            on_organized=organized_events.append,
            stability_seconds=0.15,
            poll_interval=0.05,
        )
        monitor._watch_dir = self.work_dir
        new_file = self._write_file("downloaded_slide.pptx", b"slides-data")
        monitor.schedule_candidate(new_file)

        # 等待后台稳定线程完成归类
        import time

        deadline = time.monotonic() + 3.0
        while not organized_events and time.monotonic() < deadline:
            time.sleep(0.05)

        monitor.stop()
        self.assertEqual(len(organized_events), 1)
        self.assertEqual(organized_events[0].target_folder, "文档")
        self.assertTrue((self.work_dir / "文档/downloaded_slide.pptx").exists())
        self.assertFalse(new_file.exists())

        # 自动归类的文件同样支持一键撤销
        undo_res = self.organizer.undo_last()
        self.assertEqual(undo_res.restored_count, 1)
        self.assertTrue(new_file.exists())

    def test_i18n_completeness_and_preferences(self) -> None:
        """验证 8 种语言包完整性、Windows 合法目录名以及语言偏好持久化。"""
        from i18n import (
            CATEGORY_FOLDER_NAMES,
            SUPPORTED_LANGUAGES,
            UI_TRANSLATIONS,
            load_language_preference,
            normalize_language_code,
            save_language_preference,
        )

        self.assertGreaterEqual(len(SUPPORTED_LANGUAGES), 8)
        base_ui_keys = set(UI_TRANSLATIONS["zh-CN"].keys())
        base_cat_keys = set(CATEGORY_FOLDER_NAMES["zh-CN"].keys())
        illegal_chars = set('<>:"/\\|?*')

        for item in SUPPORTED_LANGUAGES:
            code = item["code"]
            self.assertIn(code, UI_TRANSLATIONS)
            self.assertIn(code, CATEGORY_FOLDER_NAMES)
            self.assertEqual(set(UI_TRANSLATIONS[code].keys()), base_ui_keys)
            self.assertEqual(set(CATEGORY_FOLDER_NAMES[code].keys()), base_cat_keys)
            for folder_name in CATEGORY_FOLDER_NAMES[code].values():
                self.assertFalse(
                    any(ch in illegal_chars for ch in folder_name),
                    f"{code} 目录名包含非法字符: {folder_name}",
                )

        # 语言规范化映射与 fallback
        self.assertEqual(normalize_language_code("zh_TW"), "zh-TW")
        self.assertEqual(normalize_language_code("zh_CN"), "zh-CN")
        self.assertEqual(normalize_language_code("fr_FR"), "fr")
        self.assertEqual(normalize_language_code("ja_JP"), "ja")
        self.assertEqual(normalize_language_code("ko_KR"), "ko")
        self.assertEqual(normalize_language_code("es_ES"), "es")
        self.assertEqual(normalize_language_code("de_DE"), "de")
        self.assertEqual(normalize_language_code("pt_BR"), "en")

        # settings.json 持久化
        settings_path = self.root / "prefs" / "settings.json"
        save_language_preference("ja", settings_path)
        self.assertEqual(load_language_preference(settings_path), "ja")

    def test_multilingual_organize_conflict_and_undo(self) -> None:
        """验证多语言动态目标文件夹分类、冲突重命名与跨语言撤销还原。"""
        from i18n import CATEGORY_FOLDER_NAMES

        # 分别测试 en, ja, fr, de 下的目录生成与撤销
        for lang in ("en", "ja", "fr", "de"):
            sub_work = self.root / f"work_{lang}"
            sub_work.mkdir(exist_ok=True)
            img_folder = CATEGORY_FOLDER_NAMES[lang]["images"]
            doc_folder = CATEGORY_FOLDER_NAMES[lang]["documents"]
            small_folder = CATEGORY_FOLDER_NAMES[lang]["size_small"]

            (sub_work / "pic.png").write_bytes(b"new-img")
            (sub_work / "notes.pdf").write_bytes(b"pdf-data")
            (sub_work / img_folder).mkdir(exist_ok=True)
            (sub_work / img_folder / "pic.png").write_bytes(b"existing-img")

            org = FileOrganizer(history_file=self.root / f"hist_{lang}.json", language=lang)
            scan_res = org.scan(sub_work, MODE_TYPE)
            by_name = {it.original_name: it for it in scan_res.items}

            self.assertEqual(by_name["pic.png"].target_folder, img_folder)
            self.assertEqual(by_name["pic.png"].target_name, "pic (1).png")
            self.assertTrue(by_name["pic.png"].has_conflict)
            self.assertEqual(by_name["notes.pdf"].target_folder, doc_folder)

            # 按文件大小模式预览
            size_scan = org.scan(sub_work, MODE_SIZE)
            self.assertEqual(size_scan.items[0].target_folder, small_folder)

            # 执行移动
            exec_res = org.execute(scan_res)
            self.assertEqual(exec_res.moved_count, 2)
            self.assertEqual((sub_work / img_folder / "pic (1).png").read_bytes(), b"new-img")
            self.assertEqual((sub_work / img_folder / "pic.png").read_bytes(), b"existing-img")
            self.assertTrue((sub_work / doc_folder / "notes.pdf").exists())

            # 切换成另一种语言后再执行撤销，验证撤销逻辑不受语言切换影响
            org.set_language("ko")
            undo_res = org.undo_last()
            self.assertEqual(undo_res.restored_count, 2)
            self.assertEqual(undo_res.failed, [])
            self.assertEqual((sub_work / "pic.png").read_bytes(), b"new-img")
            self.assertEqual((sub_work / "notes.pdf").read_bytes(), b"pdf-data")
            self.assertFalse((sub_work / doc_folder).exists())
            self.assertEqual((sub_work / img_folder / "pic.png").read_bytes(), b"existing-img")


if __name__ == "__main__":
    unittest.main(verbosity=2)
