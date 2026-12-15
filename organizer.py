"""核心文件分类、预览、去重、自定义规则、执行、多批次撤销与实时监控引擎。"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from config import (
    DEFAULT_CATEGORY_KEY,
    DEFAULT_HISTORY_FILE,
    DEFAULT_RULES_FILE,
    EXTENSION_TO_CATEGORY_KEY,
    IGNORED_EXACT_NAMES,
    IGNORED_TEMP_SUFFIXES,
    MODE_DATE,
    MODE_SIZE,
    MODE_TYPE,
    SIZE_LARGE_LIMIT,
    SIZE_SMALL_LIMIT,
    WATCH_POLL_INTERVAL,
    WATCH_STABILITY_SECONDS,
)
from i18n import DEFAULT_LANGUAGE, get_category_folder_name

try:
    from send2trash import send2trash

    SEND2TRASH_AVAILABLE = True
except ImportError:
    SEND2TRASH_AVAILABLE = False
    send2trash = None  # type: ignore[assignment]

try:
    from watchdog.events import FileSystemEvent, FileSystemEventHandler
    from watchdog.observers import Observer
    from watchdog.observers.polling import PollingObserver

    WATCHDOG_AVAILABLE = True
except ImportError:
    WATCHDOG_AVAILABLE = False
    FileSystemEvent = object  # type: ignore[assignment,misc]
    FileSystemEventHandler = object  # type: ignore[assignment,misc]
    Observer = None  # type: ignore[assignment,misc]
    PollingObserver = None  # type: ignore[assignment,misc]


def format_size(size_bytes: int) -> str:
    if size_bytes < 1024:
        return f"{size_bytes} B"
    size = float(size_bytes)
    for unit in ("KB", "MB", "GB", "TB"):
        size /= 1024.0
        if size < 1024.0 or unit == "TB":
            return f"{size:.2f} {unit}" if unit != "KB" else f"{size:.1f} KB"
    return f"{size_bytes} B"


def get_default_downloads_dir() -> Path:
    downloads = Path.home() / "Downloads"
    return downloads if downloads.is_dir() else Path.home()


def _normalize_path_key(path: Path) -> str:
    resolved = str(path.resolve(strict=False))
    return resolved.lower() if os.name == "nt" else resolved


def _sanitize_folder_name(name: str) -> str:
    cleaned = "".join("_" if ch in '<>:"/\\|?*' else ch for ch in name.strip())
    return cleaned.strip(". ") or "Custom"


def is_hidden_file(path: Path) -> bool:
    if path.name.startswith("."):
        return True
    if os.name == "nt":
        try:
            attrs = os.stat(path).st_file_attributes
            if attrs & stat.FILE_ATTRIBUTE_HIDDEN:
                return True
        except (OSError, AttributeError):
            pass
    return False


def should_ignore_file(path: Path, history_file: Path | None = None) -> tuple[bool, str]:
    if path.is_symlink():
        return True, "符号链接"
    if not path.is_file():
        return True, "非普通文件或目录"

    if history_file is not None:
        try:
            if path.resolve() == history_file.resolve():
                return True, "操作日志文件"
        except OSError:
            pass

    lower_name = path.name.lower()
    if lower_name in IGNORED_EXACT_NAMES:
        return True, "系统文件"

    if path.suffix.lower() in IGNORED_TEMP_SUFFIXES:
        return True, "正在下载的临时文件"

    if is_hidden_file(path):
        return True, "隐藏文件"

    return False, ""


def compute_file_md5(file_path: Path) -> str:
    """计算文件 MD5 哈希值，用于精确识别重复文件。"""
    hasher = hashlib.md5()
    with file_path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            hasher.update(chunk)
    return hasher.hexdigest()


@dataclass
class PreviewItem:
    source_path: Path
    original_name: str
    target_folder: str
    target_name: str
    target_path: Path
    size_bytes: int
    has_conflict: bool
    selected: bool = True
    category_key: str = ""
    matched_rule: str = ""
    is_duplicate: bool = False


@dataclass
class ScanResult:
    target_dir: Path
    mode: str
    items: list[PreviewItem] = field(default_factory=list)
    skipped_count: int = 0
    total_size_bytes: int = 0


@dataclass
class ExecuteResult:
    moved_count: int
    failed: list[tuple[str, str]] = field(default_factory=list)
    log_id: str = ""


@dataclass
class UndoResult:
    restored_count: int
    removed_dirs_count: int
    failed: list[tuple[str, str]] = field(default_factory=list)


class FileOrganizer:
    """智能文件分类、自定义规则、去重与多批次安全撤销引擎。"""

    def __init__(
        self,
        history_file: Path | None = None,
        rules_file: Path | None = None,
        language: str = DEFAULT_LANGUAGE,
    ) -> None:
        self.history_file: Path = Path(history_file) if history_file else DEFAULT_HISTORY_FILE
        self.rules_file: Path = Path(rules_file) if rules_file else DEFAULT_RULES_FILE
        self.language: str = language
        self._lock = threading.Lock()

    def set_language(self, language: str) -> None:
        self.language = language

    # --- 自定义关键词规则管理 ---
    def load_custom_rules(self) -> list[dict[str, Any]]:
        if not self.rules_file.is_file():
            return []
        try:
            data = json.loads(self.rules_file.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return [r for r in data if isinstance(r, dict) and r.get("keyword") and r.get("folder")]
        except (OSError, json.JSONDecodeError):
            pass
        return []

    def save_custom_rules(self, rules: list[dict[str, Any]]) -> list[dict[str, Any]]:
        self.rules_file.parent.mkdir(parents=True, exist_ok=True)
        self.rules_file.write_text(json.dumps(rules, ensure_ascii=False, indent=2), encoding="utf-8")
        return rules

    def add_custom_rule(self, keyword: str, folder: str) -> list[dict[str, Any]]:
        kw = keyword.strip()
        fld = _sanitize_folder_name(folder)
        if not kw or not fld:
            return self.load_custom_rules()
        rules = self.load_custom_rules()
        rules.append(
            {
                "id": uuid.uuid4().hex[:10],
                "keyword": kw,
                "folder": fld,
                "enabled": True,
            }
        )
        return self.save_custom_rules(rules)

    def toggle_custom_rule(self, rule_id: str) -> list[dict[str, Any]]:
        rules = self.load_custom_rules()
        for r in rules:
            if r.get("id") == rule_id:
                r["enabled"] = not bool(r.get("enabled", True))
        return self.save_custom_rules(rules)

    def delete_custom_rule(self, rule_id: str) -> list[dict[str, Any]]:
        rules = [r for r in self.load_custom_rules() if r.get("id") != rule_id]
        return self.save_custom_rules(rules)

    def match_custom_rule(self, filename: str) -> dict[str, Any] | None:
        lower_name = filename.lower()
        for rule in self.load_custom_rules():
            if not rule.get("enabled", True):
                continue
            kw = str(rule.get("keyword", "")).strip().lower()
            if kw and kw in lower_name:
                return rule
        return None

    # --- 分类核心 ---
    def classify_size_key(self, size_bytes: int) -> str:
        if size_bytes < SIZE_SMALL_LIMIT:
            return "size_small"
        if size_bytes <= SIZE_LARGE_LIMIT:
            return "size_medium"
        return "size_large"

    def classify_by_size_bytes(self, size_bytes: int, language: str | None = None) -> str:
        lang = language or self.language
        return get_category_folder_name(self.classify_size_key(size_bytes), lang)

    def classify_key(self, file_path: Path, mode: str) -> str:
        if mode == MODE_TYPE:
            return EXTENSION_TO_CATEGORY_KEY.get(file_path.suffix.lower(), DEFAULT_CATEGORY_KEY)

        stat_info = file_path.stat()
        if mode == MODE_DATE:
            return datetime.fromtimestamp(stat_info.st_mtime).strftime("%Y-%m")
        if mode == MODE_SIZE:
            return self.classify_size_key(stat_info.st_size)

        raise ValueError(f"不支持的分类模式: {mode}")

    def classify_file(
        self, file_path: Path, mode: str, language: str | None = None
    ) -> str:
        matched = self.match_custom_rule(file_path.name)
        if matched:
            return _sanitize_folder_name(str(matched["folder"]))
        key = self.classify_key(file_path, mode)
        if mode == MODE_DATE:
            return key
        return get_category_folder_name(key, language or self.language)

    def resolve_conflict_path(
        self,
        dest_dir: Path,
        filename: str,
        reserved_keys: set[str] | None = None,
    ) -> tuple[Path, bool]:
        stem = Path(filename).stem
        suffix = Path(filename).suffix
        candidate = dest_dir / filename
        key = _normalize_path_key(candidate)

        has_conflict = False
        counter = 1
        while candidate.exists() or (reserved_keys is not None and key in reserved_keys):
            has_conflict = True
            candidate = dest_dir / f"{stem} ({counter}){suffix}"
            key = _normalize_path_key(candidate)
            counter += 1

        if reserved_keys is not None:
            reserved_keys.add(key)

        return candidate, has_conflict

    def scan(
        self,
        target_dir: Path,
        mode: str = MODE_TYPE,
        language: str | None = None,
    ) -> ScanResult:
        target_dir = Path(target_dir)
        if not target_dir.exists() or not target_dir.is_dir():
            raise FileNotFoundError(f"目标文件夹不存在或不可访问: {target_dir}")

        lang = language or self.language
        items: list[PreviewItem] = []
        skipped_count = 0
        total_size_bytes = 0
        reserved_keys: set[str] = set()

        entries = sorted(target_dir.iterdir(), key=lambda p: p.name.lower())
        for entry in entries:
            if entry.is_dir():
                continue

            ignore, _reason = should_ignore_file(entry, self.history_file)
            if ignore:
                skipped_count += 1
                continue

            try:
                size_bytes = entry.stat().st_size
                matched = self.match_custom_rule(entry.name)
                if matched:
                    cat_key = "custom"
                    matched_kw = str(matched["keyword"])
                    target_folder = _sanitize_folder_name(str(matched["folder"]))
                else:
                    matched_kw = ""
                    raw_key = self.classify_key(entry, mode)
                    cat_key = "date" if mode == MODE_DATE else raw_key
                    target_folder = (
                        raw_key if mode == MODE_DATE else get_category_folder_name(raw_key, lang)
                    )
            except OSError:
                skipped_count += 1
                continue

            dest_dir = target_dir / target_folder
            target_path, has_conflict = self.resolve_conflict_path(
                dest_dir, entry.name, reserved_keys
            )

            items.append(
                PreviewItem(
                    source_path=entry,
                    original_name=entry.name,
                    target_folder=target_folder,
                    target_name=target_path.name,
                    target_path=target_path,
                    size_bytes=size_bytes,
                    has_conflict=has_conflict,
                    selected=True,
                    category_key=cat_key,
                    matched_rule=matched_kw,
                )
            )
            total_size_bytes += size_bytes

        # 重复文件检测：先按文件大小分组，仅对同大小文件计算 MD5
        size_groups: dict[int, list[PreviewItem]] = {}
        for item in items:
            size_groups.setdefault(item.size_bytes, []).append(item)

        for group in size_groups.values():
            if len(group) < 2:
                continue
            seen_hashes: set[str] = set()
            for item in group:
                try:
                    digest = compute_file_md5(item.source_path)
                    if digest in seen_hashes:
                        item.is_duplicate = True
                    else:
                        seen_hashes.add(digest)
                except OSError:
                    pass

        return ScanResult(
            target_dir=target_dir,
            mode=mode,
            items=items,
            skipped_count=skipped_count,
            total_size_bytes=total_size_bytes,
        )

    def execute(self, scan_result: ScanResult) -> ExecuteResult:
        with self._lock:
            moved_records: list[dict[str, str]] = []
            created_dirs: list[str] = []
            created_dir_keys: set[str] = set()
            failed: list[tuple[str, str]] = []

            for item in scan_result.items:
                if not item.selected:
                    continue

                src = item.source_path
                if not src.exists() or not src.is_file():
                    failed.append((item.original_name, "源文件已不存在"))
                    continue

                dest_dir = scan_result.target_dir / item.target_folder
                try:
                    if not dest_dir.exists():
                        dest_dir.mkdir(parents=True, exist_ok=True)
                        dir_key = _normalize_path_key(dest_dir)
                        if dir_key not in created_dir_keys:
                            created_dir_keys.add(dir_key)
                            created_dirs.append(str(dest_dir))

                    final_dst, _ = self.resolve_conflict_path(dest_dir, item.original_name)
                    shutil.move(str(src), str(final_dst))
                    moved_records.append({"src": str(src), "dst": str(final_dst)})
                except OSError as exc:
                    failed.append((item.original_name, str(exc)))

            log_id = ""
            if moved_records:
                log_id = self._append_history(
                    source_dir=scan_result.target_dir,
                    mode=scan_result.mode,
                    moves=moved_records,
                    created_dirs=created_dirs,
                )

            return ExecuteResult(
                moved_count=len(moved_records),
                failed=failed,
                log_id=log_id,
            )

    def trash_selected(self, scan_result: ScanResult) -> ExecuteResult:
        """将选中的文件安全移入系统回收站（绝不物理硬删除）。"""
        with self._lock:
            if not SEND2TRASH_AVAILABLE or send2trash is None:
                return ExecuteResult(moved_count=0, failed=[("", "未安装 send2trash 库")])

            trashed_count = 0
            failed: list[tuple[str, str]] = []
            for item in scan_result.items:
                if not item.selected:
                    continue
                src = item.source_path
                if not src.exists():
                    failed.append((item.original_name, "文件已不存在"))
                    continue
                try:
                    send2trash(str(src))
                    trashed_count += 1
                except Exception as exc:
                    failed.append((item.original_name, str(exc)))
            return ExecuteResult(moved_count=trashed_count, failed=failed)

    def organize_single_file(
        self,
        file_path: Path,
        target_dir: Path,
        mode: str,
        language: str | None = None,
    ) -> PreviewItem | None:
        with self._lock:
            file_path = Path(file_path)
            target_dir = Path(target_dir)

            try:
                if file_path.parent.resolve() != target_dir.resolve():
                    return None
            except OSError:
                return None

            ignore, _reason = should_ignore_file(file_path, self.history_file)
            if ignore:
                return None

            lang = language or self.language
            size_bytes = file_path.stat().st_size
            matched = self.match_custom_rule(file_path.name)
            if matched:
                cat_key = "custom"
                matched_kw = str(matched["keyword"])
                target_folder = _sanitize_folder_name(str(matched["folder"]))
            else:
                matched_kw = ""
                raw_key = self.classify_key(file_path, mode)
                cat_key = "date" if mode == MODE_DATE else raw_key
                target_folder = (
                    raw_key if mode == MODE_DATE else get_category_folder_name(raw_key, lang)
                )

            dest_dir = target_dir / target_folder
            created_dirs: list[str] = []
            if not dest_dir.exists():
                dest_dir.mkdir(parents=True, exist_ok=True)
                created_dirs.append(str(dest_dir))

            final_dst, has_conflict = self.resolve_conflict_path(dest_dir, file_path.name)
            shutil.move(str(file_path), str(final_dst))

            self._append_history(
                source_dir=target_dir,
                mode=mode,
                moves=[{"src": str(file_path), "dst": str(final_dst)}],
                created_dirs=created_dirs,
            )

            return PreviewItem(
                source_path=file_path,
                original_name=file_path.name,
                target_folder=target_folder,
                target_name=final_dst.name,
                target_path=final_dst,
                size_bytes=size_bytes,
                has_conflict=has_conflict,
                selected=True,
                category_key=cat_key,
                matched_rule=matched_kw,
            )

    # --- 多批次历史日志与还原 ---
    def _load_history(self) -> list[dict]:
        if not self.history_file.exists():
            return []
        try:
            with self.history_file.open("r", encoding="utf-8") as fh:
                data = json.load(fh)
            return data if isinstance(data, list) else []
        except (OSError, json.JSONDecodeError):
            return []

    def _save_history(self, records: list[dict]) -> None:
        self.history_file.parent.mkdir(parents=True, exist_ok=True)
        with self.history_file.open("w", encoding="utf-8") as fh:
            json.dump(records, fh, ensure_ascii=False, indent=2)

    def _append_history(
        self,
        source_dir: Path,
        mode: str,
        moves: list[dict[str, str]],
        created_dirs: list[str],
    ) -> str:
        records = self._load_history()
        log_id = uuid.uuid4().hex[:12]
        records.append(
            {
                "id": log_id,
                "timestamp": datetime.now().isoformat(timespec="seconds"),
                "source_dir": str(source_dir),
                "mode": mode,
                "moves": moves,
                "created_dirs": created_dirs,
            }
        )
        # 保留最近 10 次整理批次记录
        if len(records) > 10:
            records = records[-10:]
        self._save_history(records)
        return log_id

    def has_undo_history(self) -> bool:
        return len(self._load_history()) > 0

    def get_last_undo_summary(self) -> dict | None:
        records = self._load_history()
        if not records:
            return None
        last = records[-1]
        return {
            "id": last.get("id", ""),
            "timestamp": last.get("timestamp", ""),
            "source_dir": last.get("source_dir", ""),
            "count": len(last.get("moves", [])),
        }

    def get_history_batches(self) -> list[dict[str, Any]]:
        """返回最近 10 批次历史记录（倒序，最新在前）。"""
        records = self._load_history()
        batches: list[dict[str, Any]] = []
        for rec in reversed(records):
            moves = rec.get("moves", [])
            preview_files = [
                f"{Path(m['src']).name} → {Path(m['dst']).parent.name}/{Path(m['dst']).name}"
                for m in moves[:5]
            ]
            batches.append(
                {
                    "id": rec.get("id", ""),
                    "timestamp": rec.get("timestamp", ""),
                    "source_dir": rec.get("source_dir", ""),
                    "mode": rec.get("mode", ""),
                    "count": len(moves),
                    "preview_files": preview_files,
                }
            )
        return batches

    def undo_by_id(self, log_id: str | None = None) -> UndoResult:
        """按批次 ID 撤销整理（若未指定则撤销最近一次），还原文件并清理空目录。"""
        with self._lock:
            records = self._load_history()
            if not records:
                return UndoResult(restored_count=0, removed_dirs_count=0)

            target_idx = len(records) - 1
            if log_id:
                found = next((i for i, r in enumerate(records) if r.get("id") == log_id), None)
                if found is None:
                    return UndoResult(restored_count=0, removed_dirs_count=0)
                target_idx = found

            target_record = records.pop(target_idx)
            moves = target_record.get("moves", [])
            source_dir = Path(target_record.get("source_dir", ""))

            restored_count = 0
            failed: list[tuple[str, str]] = []
            candidate_dirs: list[Path] = [Path(d) for d in target_record.get("created_dirs", [])]

            for move in reversed(moves):
                src = Path(move["src"])
                dst = Path(move["dst"])
                candidate_dirs.append(dst.parent)

                if not dst.exists():
                    failed.append((dst.name, "目标文件已不存在或被手动移动"))
                    continue

                if src.exists():
                    failed.append((src.name, "原位置已存在同名文件，已跳过以防覆盖"))
                    continue

                try:
                    src.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(dst), str(src))
                    restored_count += 1
                except OSError as exc:
                    failed.append((dst.name, str(exc)))

            removed_dirs_count = 0
            seen_dir_keys: set[str] = set()
            for folder in candidate_dirs:
                key = _normalize_path_key(folder)
                if key in seen_dir_keys:
                    continue
                seen_dir_keys.add(key)

                if not folder.exists() or not folder.is_dir():
                    continue
                try:
                    if source_dir.exists() and folder.resolve() == source_dir.resolve():
                        continue
                    if not any(folder.iterdir()):
                        folder.rmdir()
                        removed_dirs_count += 1
                except OSError:
                    pass

            self._save_history(records)
            return UndoResult(
                restored_count=restored_count,
                removed_dirs_count=removed_dirs_count,
                failed=failed,
            )

    def undo_last(self) -> UndoResult:
        return self.undo_by_id(None)


class _WatchHandler(FileSystemEventHandler):  # type: ignore[misc]
    def __init__(self, monitor: FolderMonitor) -> None:
        super().__init__()
        self._monitor = monitor

    def on_created(self, event: FileSystemEvent) -> None:
        if getattr(event, "is_directory", False):
            return
        self._monitor.schedule_candidate(Path(event.src_path))

    def on_moved(self, event: FileSystemEvent) -> None:
        if getattr(event, "is_directory", False):
            return
        dest_path = getattr(event, "dest_path", "")
        if dest_path:
            self._monitor.schedule_candidate(Path(dest_path))


class FolderMonitor:
    """基于 watchdog 的后台实时监控器（文件大小稳定 2 秒后自动归类）。"""

    def __init__(
        self,
        organizer: FileOrganizer,
        get_mode: Callable[[], str],
        on_organized: Callable[[PreviewItem], None] | None = None,
        on_error: Callable[[str], None] | None = None,
        stability_seconds: float = WATCH_STABILITY_SECONDS,
        poll_interval: float = WATCH_POLL_INTERVAL,
    ) -> None:
        self.organizer = organizer
        self.get_mode = get_mode
        self.on_organized = on_organized
        self.on_error = on_error
        self.stability_seconds = stability_seconds
        self.poll_interval = poll_interval

        self._observer: Observer | None = None  # type: ignore[valid-type]
        self._watch_dir: Path | None = None
        self._stop_event = threading.Event()
        self._pending_keys: set[str] = set()
        self._pending_lock = threading.Lock()

    @property
    def is_running(self) -> bool:
        return self._observer is not None and self._observer.is_alive()

    def start(self, watch_dir: Path) -> None:
        if not WATCHDOG_AVAILABLE or Observer is None:
            raise RuntimeError("未安装 watchdog 库，请先执行: pip install watchdog")

        self.stop()
        watch_dir = Path(watch_dir)
        if not watch_dir.is_dir():
            raise FileNotFoundError(f"监控目录不存在: {watch_dir}")

        self._watch_dir = watch_dir
        self._stop_event.clear()

        handler = _WatchHandler(self)
        last_exc: Exception | None = None
        for observer_cls in (Observer, PollingObserver):
            if observer_cls is None:
                continue
            observer = observer_cls()
            try:
                observer.schedule(handler, str(watch_dir), recursive=False)
                observer.start()
                self._observer = observer
                return
            except Exception as exc:
                last_exc = exc
                try:
                    observer.stop()
                    observer.join(timeout=1.0)
                except Exception:
                    pass

        err_detail = str(last_exc) if (last_exc and str(last_exc)) else "目录访问权限受限或底层监听初始化失败"
        raise RuntimeError(f"无法启动目录监控 ({watch_dir}): {err_detail}") from last_exc

    def stop(self) -> None:
        self._stop_event.set()
        if self._observer is not None:
            try:
                self._observer.stop()
                self._observer.join(timeout=3.0)
            except Exception:
                pass
            self._observer = None
        with self._pending_lock:
            self._pending_keys.clear()

    def schedule_candidate(self, file_path: Path) -> None:
        if self._stop_event.is_set() or self._watch_dir is None:
            return

        try:
            if file_path.parent.resolve() != self._watch_dir.resolve():
                return
        except OSError:
            return

        lower_name = file_path.name.lower()
        if (
            file_path.name.startswith(".")
            or lower_name in IGNORED_EXACT_NAMES
            or file_path.suffix.lower() in IGNORED_TEMP_SUFFIXES
        ):
            return

        key = _normalize_path_key(file_path)
        with self._pending_lock:
            if key in self._pending_keys:
                return
            self._pending_keys.add(key)

        worker = threading.Thread(
            target=self._wait_and_organize,
            args=(file_path, key),
            daemon=True,
        )
        worker.start()

    def _wait_and_organize(self, file_path: Path, key: str) -> None:
        try:
            last_size: int | None = None
            stable_elapsed = 0.0

            while not self._stop_event.is_set():
                if not file_path.exists() or not file_path.is_file():
                    return

                ignore, _ = should_ignore_file(file_path, self.organizer.history_file)
                if ignore:
                    return

                try:
                    current_size = file_path.stat().st_size
                except OSError:
                    current_size = -1

                if current_size >= 0 and current_size == last_size:
                    stable_elapsed += self.poll_interval
                else:
                    last_size = current_size
                    stable_elapsed = 0.0

                if stable_elapsed >= self.stability_seconds:
                    try:
                        with file_path.open("rb"):
                            pass
                    except OSError:
                        stable_elapsed = 0.0
                        time.sleep(self.poll_interval)
                        continue
                    break

                time.sleep(self.poll_interval)

            if self._stop_event.is_set() or self._watch_dir is None:
                return

            mode = self.get_mode()
            item = self.organizer.organize_single_file(file_path, self._watch_dir, mode)
            if item is not None and self.on_organized is not None:
                self.on_organized(item)
        except Exception as exc:
            if self.on_error is not None and not self._stop_event.is_set():
                self.on_error(str(exc))
        finally:
            with self._pending_lock:
                self._pending_keys.discard(key)