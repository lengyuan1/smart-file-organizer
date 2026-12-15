"""跨平台一键打包脚本（基于 PyInstaller 生成单文件独立可执行程序）。"""

from __future__ import annotations

import importlib.util
import os
import platform
import subprocess
import sys
from pathlib import Path

from config import APP_EXECUTABLE_NAME

ROOT_DIR = Path(__file__).resolve().parent
ENTRY_FILE = ROOT_DIR / "main.py"
WEB_DIR = ROOT_DIR / "web"


def build() -> int:
    if importlib.util.find_spec("PyInstaller") is None:
        print("错误: 未检测到 PyInstaller，请先运行: pip install -r requirements.txt")
        return 1

    if not WEB_DIR.is_dir():
        print(f"错误: 未找到前端资源目录: {WEB_DIR}")
        return 1

    add_data_arg = f"{WEB_DIR}{os.pathsep}web"

    cmd: list[str] = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--windowed",
        "--name",
        APP_EXECUTABLE_NAME,
        "--add-data",
        add_data_arg,
        "--distpath",
        str(ROOT_DIR / "dist"),
        "--workpath",
        str(ROOT_DIR / "build"),
        "--specpath",
        str(ROOT_DIR),
        str(ENTRY_FILE),
    ]

    print("开始打包，执行命令:")
    print(" ".join(cmd))

    result = subprocess.run(cmd, cwd=str(ROOT_DIR))
    if result.returncode != 0:
        print(f"打包失败，退出码: {result.returncode}")
        return result.returncode

    suffix = ".exe" if platform.system() == "Windows" else ""
    output_bin = ROOT_DIR / "dist" / f"{APP_EXECUTABLE_NAME}{suffix}"
    print(f"\n打包成功！独立可执行文件位置:\n  {output_bin}")
    return 0


if __name__ == "__main__":
    raise SystemExit(build())
