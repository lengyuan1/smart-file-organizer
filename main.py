"""智能文件自动整理工具 — pywebview + Liquid Glass 旗舰版桌面入口。"""

from __future__ import annotations

import base64
import io
import json
import mimetypes
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

import webview

from config import (
    MODE_TYPE,
    PREVIEW_IMAGE_SUFFIXES,
    PREVIEW_TEXT_SUFFIXES,
    VERSION,
)
from i18n import (
    UI_TRANSLATIONS,
    get_i18n_bundle,
    load_language_preference,
    save_language_preference,
)
from organizer import (
    WATCHDOG_AVAILABLE,
    FileOrganizer,
    FolderMonitor,
    PreviewItem,
    ScanResult,
    format_size,
    get_default_downloads_dir,
)

try:
    from PIL import Image

    PIL_AVAILABLE = True
except ImportError:
    PIL_AVAILABLE = False
    Image = None  # type: ignore[assignment]


def get_resource_path(relative_path: str) -> Path:
    base_dir = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base_dir / relative_path


def build_image_thumbnail_data_url(file_path: Path, max_dim: int = 64) -> str:
    """生成轻量级 Base64 缩略图（64x64），确保列表滑动流畅。"""
    suffix = file_path.suffix.lower()
    if suffix not in PREVIEW_IMAGE_SUFFIXES:
        return ""
    try:
        if PIL_AVAILABLE and Image is not None:
            with Image.open(file_path) as img:
                img.thumbnail((max_dim, max_dim))
                if img.mode not in ("RGB", "RGBA"):
                    img = img.convert("RGBA")
                buf = io.BytesIO()
                img.save(buf, format="PNG")
                encoded = base64.b64encode(buf.getvalue()).decode("ascii")
                return f"data:image/png;base64,{encoded}"
        # 未装 Pillow 时，对小于 300KB 的图片直接回退编码
        if file_path.stat().st_size <= 300 * 1024:
            mime, _ = mimetypes.guess_type(str(file_path))
            encoded = base64.b64encode(file_path.read_bytes()).decode("ascii")
            return f"data:{mime or 'image/png'};base64,{encoded}"
    except Exception:
        pass
    return ""


class OrganizerBridge:
    """JS-Python 桥接 API。"""

    def __init__(self, settings_file: Path | None = None) -> None:
        self.settings_file = settings_file
        self.language: str = (
            load_language_preference(settings_file)
            if settings_file is not None
            else load_language_preference()
        )
        self.organizer = FileOrganizer(language=self.language)
        self.current_scan: ScanResult | None = None
        self.current_mode: str = MODE_TYPE
        self._window: webview.Window | None = None

        self.monitor = FolderMonitor(
            organizer=self.organizer,
            get_mode=lambda: self.current_mode,
            on_organized=self._on_monitor_file_organized,
            on_error=self._on_monitor_error,
        )

    def bind_window(self, window: webview.Window) -> None:
        self._window = window

    def get_initial_state(self) -> dict[str, Any]:
        return {
            "language": self.language,
            "i18n": get_i18n_bundle(),
            "default_dir": str(get_default_downloads_dir()),
            "undo_summary": self.organizer.get_last_undo_summary(),
            "rules": self.organizer.load_custom_rules(),
            "watchdog_available": WATCHDOG_AVAILABLE,
        }

    def set_language(self, language: str) -> dict[str, Any]:
        saved = (
            save_language_preference(language, self.settings_file)
            if self.settings_file is not None
            else save_language_preference(language)
        )
        self.language = saved
        self.organizer.set_language(saved)
        if self._window is not None:
            app_title = UI_TRANSLATIONS.get(saved, UI_TRANSLATIONS["en"])["app_title"]
            try:
                self._window.set_title(f"{app_title} v{VERSION}")
            except Exception:
                pass
        return {"ok": True, "language": saved}

    def choose_directory(self, current_dir: str = "") -> dict[str, Any]:
        if self._window is None:
            return {"selected_dir": ""}
        start_dir = Path(current_dir) if current_dir else get_default_downloads_dir()
        if not start_dir.is_dir():
            start_dir = Path.home()

        result = self._window.create_file_dialog(
            webview.FileDialog.FOLDER,
            directory=str(start_dir),
            allow_multiple=False,
        )
        selected = str(result[0]) if result else ""
        return {"selected_dir": selected}

    def open_directory(self, dir_path: str) -> dict[str, Any]:
        target = Path(dir_path) if dir_path else get_default_downloads_dir()
        if not target.exists():
            return {"ok": False, "error": f"{target}"}
        try:
            if sys.platform.startswith("win"):
                os.startfile(str(target))  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(target)])
            else:
                subprocess.Popen(["xdg-open", str(target)])
            return {"ok": True}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def open_file_default(self, index: int) -> dict[str, Any]:
        """使用操作系统默认程序打开预览列表中的指定文件。"""
        if self.current_scan is None or not (0 <= index < len(self.current_scan.items)):
            return {"ok": False, "error": "File not found"}
        target = self.current_scan.items[index].source_path
        return self.open_directory(str(target))

    def get_file_quicklook(self, index: int) -> dict[str, Any]:
        """读取 Quick Look 预览弹窗所需的高清图片/文本内容与元数据。"""
        if self.current_scan is None or not (0 <= index < len(self.current_scan.items)):
            return {"ok": False, "error": "Item not found"}

        item = self.current_scan.items[index]
        path = item.source_path
        if not path.is_file():
            return {"ok": False, "error": "File does not exist"}

        stat_info = path.stat()
        modified_str = datetime.fromtimestamp(stat_info.st_mtime).strftime("%Y-%m-%d %H:%M")
        suffix = path.suffix.lower()

        base_info: dict[str, Any] = {
            "ok": True,
            "name": item.original_name,
            "size_text": format_size(item.size_bytes),
            "modified": modified_str,
            "target_folder": item.target_folder,
            "kind": "unsupported",
        }

        if suffix in PREVIEW_IMAGE_SUFFIXES:
            try:
                width, height = 0, 0
                data_url = ""
                if PIL_AVAILABLE and Image is not None:
                    with Image.open(path) as img:
                        width, height = img.size
                        # 限制最大预览边长 1400px 兼顾清晰度与瞬时加载
                        if max(width, height) > 1400:
                            img.thumbnail((1400, 1400))
                        if img.mode not in ("RGB", "RGBA"):
                            img = img.convert("RGBA")
                        buf = io.BytesIO()
                        img.save(buf, format="PNG")
                        encoded = base64.b64encode(buf.getvalue()).decode("ascii")
                        data_url = f"data:image/png;base64,{encoded}"
                else:
                    mime, _ = mimetypes.guess_type(str(path))
                    encoded = base64.b64encode(path.read_bytes()).decode("ascii")
                    data_url = f"data:{mime or 'image/png'};base64,{encoded}"

                base_info["kind"] = "image"
                base_info["data_url"] = data_url
                base_info["resolution"] = f"{width} × {height} px" if width and height else ""
                return base_info
            except Exception as exc:
                base_info["error"] = str(exc)
                return base_info

        if suffix in PREVIEW_TEXT_SUFFIXES:
            try:
                raw_bytes = path.read_bytes()[:65536]
                text_content = raw_bytes.decode("utf-8", errors="replace")
                lines = text_content.splitlines()[:200]
                base_info["kind"] = "text"
                base_info["text"] = "\n".join(lines)
                return base_info
            except Exception as exc:
                base_info["error"] = str(exc)
                return base_info

        return base_info

    def scan_directory(
        self, dir_path: str, mode: str = MODE_TYPE, language: str | None = None
    ) -> dict[str, Any]:
        cleaned = (dir_path or "").strip().strip('"')
        target_dir = Path(cleaned) if cleaned else get_default_downloads_dir()
        self.current_mode = mode
        if language:
            self.language = language
            self.organizer.set_language(language)

        try:
            scan_result = self.organizer.scan(target_dir, mode, self.language)
        except Exception as exc:
            self.current_scan = None
            return {
                "ok": False,
                "error": str(exc) or f"{target_dir}",
                "undo_summary": self.organizer.get_last_undo_summary(),
            }

        self.current_scan = scan_result
        serialized_items = []
        for item in scan_result.items:
            thumb_url = (
                build_image_thumbnail_data_url(item.source_path)
                if item.source_path.suffix.lower() in PREVIEW_IMAGE_SUFFIXES
                else ""
            )
            serialized_items.append(
                {
                    "original_name": item.original_name,
                    "target_folder": item.target_folder,
                    "target_name": item.target_name,
                    "category_key": item.category_key,
                    "matched_rule": item.matched_rule,
                    "is_duplicate": item.is_duplicate,
                    "thumbnail": thumb_url,
                    "size_bytes": item.size_bytes,
                    "size_text": format_size(item.size_bytes),
                    "has_conflict": item.has_conflict,
                    "selected": item.selected,
                }
            )
        return {
            "ok": True,
            "target_dir": str(scan_result.target_dir),
            "mode": scan_result.mode,
            "items": serialized_items,
            "skipped_count": scan_result.skipped_count,
            "total_size_bytes": scan_result.total_size_bytes,
            "total_size_text": format_size(scan_result.total_size_bytes),
            "undo_summary": self.organizer.get_last_undo_summary(),
        }

    def execute_organize(self, selected_indices: list[int]) -> dict[str, Any]:
        if self.current_scan is None:
            return {
                "moved_count": 0,
                "failed": [["", "No scan result"]],
                "undo_summary": self.organizer.get_last_undo_summary(),
            }

        selected_set = set(selected_indices)
        for idx, item in enumerate(self.current_scan.items):
            item.selected = idx in selected_set

        result = self.organizer.execute(self.current_scan)
        return {
            "moved_count": result.moved_count,
            "failed": [list(entry) for entry in result.failed],
            "log_id": result.log_id,
            "undo_summary": self.organizer.get_last_undo_summary(),
        }

    def trash_selected(self, selected_indices: list[int]) -> dict[str, Any]:
        if self.current_scan is None:
            return {"moved_count": 0, "failed": [["", "No scan result"]]}
        selected_set = set(selected_indices)
        for idx, item in enumerate(self.current_scan.items):
            item.selected = idx in selected_set
        res = self.organizer.trash_selected(self.current_scan)
        return {
            "moved_count": res.moved_count,
            "failed": [list(entry) for entry in res.failed],
        }

    # --- 自定义规则 API ---
    def get_rules(self) -> list[dict[str, Any]]:
        return self.organizer.load_custom_rules()

    def add_rule(self, keyword: str, folder: str) -> list[dict[str, Any]]:
        return self.organizer.add_custom_rule(keyword, folder)

    def toggle_rule(self, rule_id: str) -> list[dict[str, Any]]:
        return self.organizer.toggle_custom_rule(rule_id)

    def delete_rule(self, rule_id: str) -> list[dict[str, Any]]:
        return self.organizer.delete_custom_rule(rule_id)

    # --- 多批次历史抽屉 API ---
    def get_history_batches(self) -> list[dict[str, Any]]:
        return self.organizer.get_history_batches()

    def undo_batch(self, log_id: str | None = None) -> dict[str, Any]:
        result = self.organizer.undo_by_id(log_id)
        return {
            "restored_count": result.restored_count,
            "removed_dirs_count": result.removed_dirs_count,
            "failed": [list(entry) for entry in result.failed],
            "undo_summary": self.organizer.get_last_undo_summary(),
            "batches": self.organizer.get_history_batches(),
        }

    def undo_last(self) -> dict[str, Any]:
        return self.undo_batch(None)

    def update_monitor_mode(self, mode: str) -> dict[str, Any]:
        self.current_mode = mode
        return {"ok": True, "mode": self.current_mode}

    def set_monitoring(self, enabled: bool, watch_dir: str, mode: str) -> dict[str, Any]:
        self.current_mode = mode
        if not enabled:
            self.monitor.stop()
            return {"ok": True, "watching": False}

        if not WATCHDOG_AVAILABLE:
            return {
                "ok": False,
                "watching": False,
                "error": "watchdog is not installed",
            }

        try:
            self.monitor.start(Path(watch_dir))
            return {"ok": True, "watching": self.monitor.is_running}
        except Exception as exc:
            self.monitor.stop()
            err_msg = str(exc) or exc.__class__.__name__
            return {"ok": False, "watching": False, "error": err_msg}

    def shutdown(self) -> None:
        self.monitor.stop()

    def _on_monitor_file_organized(self, item: PreviewItem) -> None:
        if self._window is None:
            return
        payload = {
            "original_name": item.original_name,
            "target_folder": item.target_folder,
            "target_name": item.target_name,
            "undo_summary": self.organizer.get_last_undo_summary(),
        }
        js_call = f"window.onMonitorFileOrganized && window.onMonitorFileOrganized({json.dumps(payload, ensure_ascii=False)})"
        try:
            self._window.evaluate_js(js_call)
        except Exception:
            pass

    def _on_monitor_error(self, message: str) -> None:
        if self._window is None:
            return
        js_call = f"window.onMonitorError && window.onMonitorError({json.dumps(message, ensure_ascii=False)})"
        try:
            self._window.evaluate_js(js_call)
        except Exception:
            pass


def main() -> None:
    html_path = get_resource_path("web/index.html")
    if not html_path.is_file():
        raise FileNotFoundError(f"前端页面文件不存在: {html_path}")

    api = OrganizerBridge()
    initial_title = UI_TRANSLATIONS.get(api.language, UI_TRANSLATIONS["en"])["app_title"]
    window = webview.create_window(
        title=f"{initial_title} v{VERSION}",
        url=html_path.as_uri(),
        js_api=api,
        width=1200,
        height=800,
        min_size=(980, 640),
        background_color="#050711",
        text_select=False,
    )
    assert window is not None
    api.bind_window(window)
    window.events.closing += api.shutdown

    webview.start(debug=False)


if __name__ == "__main__":
    main()