"""核心配置与分类映射规则。"""

from __future__ import annotations

import re
from pathlib import Path

APP_NAME = "智能文件自动整理工具"
APP_EXECUTABLE_NAME = "SmartFileOrganizer"
VERSION = "2.0.0"

# 分类模式常量
MODE_TYPE = "type"
MODE_DATE = "date"
MODE_SIZE = "size"

MODE_LABELS: dict[str, str] = {
    MODE_TYPE: "按文件类型",
    MODE_DATE: "按修改日期",
    MODE_SIZE: "按文件大小",
}

# 支持生成缩略图与 Quick Look 图片预览的后缀
PREVIEW_IMAGE_SUFFIXES: set[str] = {
    ".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".ico", ".tiff", ".tif",
}

# 支持 Quick Look 纯文本/代码预览的后缀
PREVIEW_TEXT_SUFFIXES: set[str] = {
    ".txt", ".md", ".json", ".py", ".js", ".ts", ".jsx", ".tsx",
    ".html", ".htm", ".css", ".scss", ".xml", ".yaml", ".yml",
    ".sql", ".java", ".c", ".cpp", ".h", ".hpp", ".go", ".rs",
    ".php", ".rb", ".sh", ".bat", ".cmd", ".toml", ".ini",
    ".cfg", ".conf", ".log", ".csv", ".env",
}

# 按文件类型归类映射
CATEGORY_KEY_RULES: dict[str, tuple[str, ...]] = {
    "images": (
        ".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".svg",
        ".ico", ".tiff", ".tif", ".heic", ".heif", ".raw", ".psd", ".avif",
    ),
    "documents": (
        ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
        ".txt", ".md", ".rtf", ".csv", ".odt", ".ods", ".odp",
        ".epub", ".wps", ".pages", ".numbers", ".key",
    ),
    "videos": (
        ".mp4", ".mkv", ".avi", ".mov", ".wmv", ".flv", ".webm",
        ".m4v", ".mpeg", ".mpg", ".3gp", ".ts",
    ),
    "audio": (
        ".mp3", ".wav", ".flac", ".aac", ".ogg", ".wma", ".m4a",
        ".opus", ".mid", ".midi", ".aiff",
    ),
    "archives": (
        ".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz",
        ".tgz", ".iso", ".cab",
    ),
    "installers": (
        ".exe", ".msi", ".dmg", ".pkg", ".deb", ".rpm", ".appimage",
        ".apk", ".bat", ".sh", ".cmd", ".msix",
    ),
    "code_data": (
        ".py", ".js", ".ts", ".jsx", ".tsx", ".html", ".htm", ".css",
        ".scss", ".json", ".xml", ".yaml", ".yml", ".sql", ".db",
        ".sqlite", ".sqlite3", ".java", ".c", ".cpp", ".h", ".hpp",
        ".go", ".rs", ".php", ".rb", ".ipynb", ".toml", ".ini",
        ".cfg", ".conf", ".log", ".parquet",
    ),
}

DEFAULT_CATEGORY_KEY = "others"

EXTENSION_TO_CATEGORY_KEY: dict[str, str] = {
    ext.lower(): cat_key
    for cat_key, extensions in CATEGORY_KEY_RULES.items()
    for ext in extensions
}

CATEGORY_RULES: dict[str, tuple[str, ...]] = {
    "图片": CATEGORY_KEY_RULES["images"],
    "文档": CATEGORY_KEY_RULES["documents"],
    "视频": CATEGORY_KEY_RULES["videos"],
    "音频": CATEGORY_KEY_RULES["audio"],
    "压缩包": CATEGORY_KEY_RULES["archives"],
    "安装包与程序": CATEGORY_KEY_RULES["installers"],
    "代码与数据": CATEGORY_KEY_RULES["code_data"],
}

DEFAULT_CATEGORY = "其他"

EXTENSION_TO_CATEGORY: dict[str, str] = {
    ext.lower(): category
    for category, extensions in CATEGORY_RULES.items()
    for ext in extensions
}

# 按文件大小分类阈值与目录名
SIZE_SMALL_LIMIT = 10 * 1024 * 1024        # 10 MB
SIZE_LARGE_LIMIT = 500 * 1024 * 1024       # 500 MB

SIZE_LABEL_SMALL = "小文件 (小于10MB)"
SIZE_LABEL_MEDIUM = "中等文件 (10MB-500MB)"
SIZE_LABEL_LARGE = "大文件 (大于500MB)"

KNOWN_CATEGORY_DIRS: set[str] = (
    set(CATEGORY_RULES.keys())
    | {DEFAULT_CATEGORY, SIZE_LABEL_SMALL, SIZE_LABEL_MEDIUM, SIZE_LABEL_LARGE}
)
DATE_DIR_PATTERN = re.compile(r"^\d{4}-\d{2}$")

# 安全过滤规则
IGNORED_EXACT_NAMES: set[str] = {
    "desktop.ini",
    ".ds_store",
    "thumbs.db",
}

IGNORED_TEMP_SUFFIXES: set[str] = {
    ".crdownload",
    ".part",
    ".tmp",
    ".download",
    ".partial",
}

# 默认操作日志、用户配置与自定义规则路径
DEFAULT_HISTORY_DIR = Path.home() / ".smart_file_organizer"
DEFAULT_HISTORY_FILE = DEFAULT_HISTORY_DIR / "history.json"
DEFAULT_SETTINGS_FILE = DEFAULT_HISTORY_DIR / "settings.json"
DEFAULT_RULES_FILE = DEFAULT_HISTORY_DIR / "rules.json"

# 实时监控参数
WATCH_STABILITY_SECONDS = 2.0
WATCH_POLL_INTERVAL = 0.5