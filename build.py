"""跨平台一键打包脚本：PyInstaller 打包 + Authenticode 代码签名 + 签名校验。

用法示例：
    py -3.14 build.py                    # 打包；若已配置证书则自动签名
    py -3.14 build.py --self-sign        # 打包 + 生成/复用自签名证书并签名（自用/内测）
    py -3.14 build.py --thumbprint ABCD  # 打包 + 用指定证书指纹签名
    py -3.14 build.py --pfx cert.pfx     # 打包 + 用 pfx 文件签名
    py -3.14 build.py --no-sign          # 只打包，不签名
    py -3.14 build.py --skip-build --exe dist\\SmartFileOrganizer.exe   # 只签名已有 exe

证书配置也可通过环境变量提供：
    SFO_CERT_THUMBPRINT / SFO_CERT_SUBJECT / SFO_PFX_PATH / SFO_PFX_PASSWORD
    SFO_SIGNTOOL / SFO_TIMESTAMP_URL
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

from config import APP_EXECUTABLE_NAME

ROOT_DIR = Path(__file__).resolve().parent
ENTRY_FILE = ROOT_DIR / "main.py"
WEB_DIR = ROOT_DIR / "web"

# RFC 3161 时间戳服务：签名后即使证书过期，已签文件仍然有效
TIMESTAMP_URL_DEFAULT = "http://timestamp.digicert.com"
# 自签名证书主体（可用 --subject 覆盖）
SELF_SIGNED_SUBJECT_DEFAULT = "CN=Smart File Organizer Dev, O=Smart File Organizer, C=FR"
# 自签名证书与私钥的存放位置（已在 .gitignore 中排除）
SIGNING_DIR = ROOT_DIR / "signing"
SELF_SIGNED_PFX = SIGNING_DIR / "dev-self-signed.pfx"
SELF_SIGNED_CER = SIGNING_DIR / "dev-self-signed.cer"
SELF_SIGNED_PASSWORD = "sfo-dev"
# signtool 返回「证书链根不受信任」时的错误片段，自签名场景属预期
UNTRUSTED_ROOT_HINT = (
    "0x800b0109",
    "not trusted",
    "不受信任",
    "terminated in a root",
)


def log(message: str = "") -> None:
    print(message, flush=True)


def run(cmd: list[str], **kwargs) -> subprocess.CompletedProcess:
    log("执行命令:")
    log("  " + " ".join(str(part) for part in cmd))
    return subprocess.run(cmd, **kwargs)


# ---------------------------------------------------------------- 打包


def build_app() -> int:
    if importlib.util.find_spec("PyInstaller") is None:
        log("错误: 未检测到 PyInstaller，请先运行: py -3.14 -m pip install -r requirements.txt")
        return 1

    if not WEB_DIR.is_dir():
        log(f"错误: 未找到前端资源目录: {WEB_DIR}")
        return 1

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
        f"{WEB_DIR}{os.pathsep}web",
        "--distpath",
        str(ROOT_DIR / "dist"),
        "--workpath",
        str(ROOT_DIR / "build"),
        "--specpath",
        str(ROOT_DIR),
        str(ENTRY_FILE),
    ]

    result = run(cmd, cwd=str(ROOT_DIR))
    if result.returncode != 0:
        log(f"打包失败，退出码: {result.returncode}")
        return result.returncode
    return 0


def executable_path() -> Path:
    suffix = ".exe" if platform.system() == "Windows" else ""
    return ROOT_DIR / "dist" / f"{APP_EXECUTABLE_NAME}{suffix}"


# ---------------------------------------------------------------- 查找 signtool


def _version_key(path: Path) -> tuple[int, ...]:
    """从 .../Windows Kits/10/bin/10.0.26100.0/x64/signtool.exe 中提取版本号用于排序。"""
    parts = path.parts
    if "bin" in parts:
        idx = parts.index("bin") + 1
        if idx < len(parts):
            digits = [int(p) for p in parts[idx].split(".") if p.isdigit()]
            if digits:
                return tuple(digits)
    return ()


def find_signtool(explicit: str | None = None) -> Path | None:
    if explicit:
        candidate = Path(explicit).expanduser()
        return candidate if candidate.is_file() else None

    env_value = os.environ.get("SFO_SIGNTOOL")
    if env_value and Path(env_value).is_file():
        return Path(env_value)

    which = shutil.which("signtool") or shutil.which("signtool.exe")
    if which:
        return Path(which)

    if platform.system() != "Windows":
        return None

    candidates: list[Path] = []
    for base in (
        os.environ.get("ProgramFiles(x86)"),
        os.environ.get("ProgramFiles"),
    ):
        if not base:
            continue
        kits = Path(base) / "Windows Kits"
        if not kits.is_dir():
            continue
        candidates.extend(kits.glob("*/bin/*/x64/signtool.exe"))

    if not candidates:
        return None
    return sorted(candidates, key=_version_key)[-1]


# ---------------------------------------------------------------- 证书


def _windows_powershell_env() -> dict[str, str]:
    """保证子进程能加载 Windows PowerShell 自带模块。

    若环境变量 PSModulePath 缺失或只有 PowerShell 7 的路径，
    powershell.exe 将找不到「Certificate/PKI」模块，Cert: 驱动器不可用，
    表现为 Get-ChildItem Cert:\\CurrentUser\\My 报「驱动器不存在」。
    """
    env = os.environ.copy()
    system_root = os.environ.get("SystemRoot", r"C:\Windows")
    default_modules = Path(system_root) / "System32" / "WindowsPowerShell" / "v1.0" / "Modules"
    entries = [part for part in (env.get("PSModulePath") or "").split(os.pathsep) if part]
    if default_modules.is_dir() and str(default_modules) not in entries:
        entries.insert(0, str(default_modules))
    env["PSModulePath"] = os.pathsep.join(entries)
    return env


def ensure_self_signed_pfx(subject: str) -> dict[str, str] | None:
    """生成（或复用）自签名代码签名证书 pfx，返回 signtool 的身份参数。

    不使用 New-SelfSignedCertificate：部分机器上它依赖的加密服务提供程序注册异常，
    会报 NTE_PROV_TYPE_NOT_DEF。这里直接用 .NET 的 CertificateRequest 在进程内生成，
    不依赖证书服务，也不需要管理员权限。
    """
    if SELF_SIGNED_PFX.is_file():
        log(f"复用已有自签名证书: {SELF_SIGNED_PFX}")
        return {"mode": "pfx", "path": str(SELF_SIGNED_PFX), "password": SELF_SIGNED_PASSWORD}

    SIGNING_DIR.mkdir(parents=True, exist_ok=True)
    script = (
        "$ErrorActionPreference='Stop';"
        f"$subject='{subject}';"
        f"$pfxPath='{SELF_SIGNED_PFX}';"
        f"$cerPath='{SELF_SIGNED_CER}';"
        f"$pwd='{SELF_SIGNED_PASSWORD}';"
        "$rsa=[System.Security.Cryptography.RSA]::Create(2048);"
        "$req=[System.Security.Cryptography.X509Certificates.CertificateRequest]::new("
        " $subject,$rsa,[System.Security.Cryptography.HashAlgorithmName]::SHA256,"
        " [System.Security.Cryptography.RSASignaturePadding]::Pkcs1);"
        "$req.CertificateExtensions.Add("
        " [System.Security.Cryptography.X509Certificates.X509BasicConstraintsExtension]::new($false,$false,0,$true));"
        "$req.CertificateExtensions.Add("
        " [System.Security.Cryptography.X509Certificates.X509KeyUsageExtension]::new("
        "  [System.Security.Cryptography.X509Certificates.X509KeyUsageFlags]::DigitalSignature,$true));"
        "$oids=[System.Security.Cryptography.OidCollection]::new();"
        "$oids.Add([System.Security.Cryptography.Oid]::new('1.3.6.1.5.5.7.3.3')) | Out-Null;"
        "$req.CertificateExtensions.Add("
        " [System.Security.Cryptography.X509Certificates.X509EnhancedKeyUsageExtension]::new($oids,$false));"
        "$cert=$req.CreateSelfSigned((Get-Date).AddDays(-1),(Get-Date).AddYears(3));"
        "[System.IO.File]::WriteAllBytes($pfxPath,$cert.Export("
        " [System.Security.Cryptography.X509Certificates.X509ContentType]::Pfx,$pwd));"
        "[System.IO.File]::WriteAllBytes($cerPath,$cert.Export("
        " [System.Security.Cryptography.X509Certificates.X509ContentType]::Cert));"
        "'OK'"
    )
    result = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True,
        text=True,
        env=_windows_powershell_env(),
    )
    if result.returncode != 0 or "OK" not in (result.stdout or ""):
        log("错误: 生成自签名证书失败")
        for line in (result.stderr or "").strip().splitlines()[:6]:
            log("  " + line.strip())
        return None

    log(f"已生成自签名证书: {SELF_SIGNED_PFX}")
    log(f"公钥证书（发给他人安装用）: {SELF_SIGNED_CER}")
    return {"mode": "pfx", "path": str(SELF_SIGNED_PFX), "password": SELF_SIGNED_PASSWORD}


def resolve_identity(args: argparse.Namespace) -> dict[str, str] | None:
    """解析本次签名使用哪个证书，返回 signtool 需要的身份参数。"""
    password = args.pfx_password or os.environ.get("SFO_PFX_PASSWORD", "")

    pfx = args.pfx or os.environ.get("SFO_PFX_PATH")
    if pfx:
        path = Path(pfx).expanduser()
        if not path.is_file():
            log(f"错误: 找不到 pfx 证书文件: {path}")
            return None
        if not password:
            log("错误: 使用 pfx 签名需要密码，请用 --pfx-password 或环境变量 SFO_PFX_PASSWORD 提供")
            return None
        return {"mode": "pfx", "path": str(path), "password": password}

    thumbprint = args.thumbprint or os.environ.get("SFO_CERT_THUMBPRINT")
    if thumbprint:
        return {"mode": "thumbprint", "value": thumbprint.replace(" ", "").upper()}

    subject = args.subject or os.environ.get("SFO_CERT_SUBJECT")
    if args.self_sign:
        return ensure_self_signed_pfx(subject or SELF_SIGNED_SUBJECT_DEFAULT)

    if subject:
        return {"mode": "subject", "value": subject}

    return None


# ---------------------------------------------------------------- 签名 / 验签


def sign_executable(signtool: Path, exe: Path, identity: dict[str, str], timestamp_url: str) -> bool:
    cmd: list[str] = [
        str(signtool),
        "sign",
        "/fd",
        "SHA256",
        "/tr",
        timestamp_url,
        "/td",
        "SHA256",
        "/d",
        "Smart File Organizer",
    ]

    mode = identity["mode"]
    if mode == "pfx":
        cmd += ["/f", identity["path"], "/p", identity["password"]]
    elif mode == "thumbprint":
        cmd += ["/sha1", identity["value"]]
    elif mode == "subject":
        cmd += ["/n", identity["value"]]
    else:
        log(f"错误: 未知的签名方式: {mode}")
        return False

    cmd.append(str(exe))
    result = run(cmd)
    if result.returncode != 0:
        log(f"签名失败，退出码: {result.returncode}")
        return False
    return True


def verify_executable(signtool: Path, exe: Path) -> bool:
    result = run([str(signtool), "verify", "/pa", "/v", str(exe)], capture_output=True, text=True)
    output = f"{result.stdout or ''}\n{result.stderr or ''}"

    if result.returncode == 0:
        log("验签通过：签名有效且证书链受信任")
        return True

    if any(hint.lower() in output.lower() for hint in UNTRUSTED_ROOT_HINT):
        log("已签名，但证书链根不受信任（自签名证书的正常表现）")
        log("  → 自己这台机器可以正常用；要发给别人，对方需把公钥证书装进「受信任的根证书颁发机构」")
        return True

    log("验签失败:")
    for line in output.strip().splitlines():
        if line.strip():
            log("  " + line.strip())
    return False


# ---------------------------------------------------------------- 主流程


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="打包 Smart File Organizer 并进行代码签名")
    parser.add_argument("--no-sign", action="store_true", help="只打包，不进行签名")
    parser.add_argument("--self-sign", action="store_true", help="生成/复用自签名证书并签名")
    parser.add_argument("--thumbprint", help="用于签名的证书指纹")
    parser.add_argument("--subject", help="按证书主体名称查找证书，或指定自签名证书主体")
    parser.add_argument("--pfx", help="pfx/p12 证书文件路径")
    parser.add_argument("--pfx-password", help="pfx 证书密码（也可用 SFO_PFX_PASSWORD）")
    parser.add_argument("--timestamp-url", default=os.environ.get("SFO_TIMESTAMP_URL", TIMESTAMP_URL_DEFAULT))
    parser.add_argument("--signtool", help="signtool.exe 路径（默认自动查找）")
    parser.add_argument("--skip-build", action="store_true", help="跳过打包，直接对已有 exe 签名")
    parser.add_argument("--exe", help="指定要签名的可执行文件路径")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)

    if not args.skip_build:
        code = build_app()
        if code != 0:
            return code

    exe = Path(args.exe).expanduser() if args.exe else executable_path()
    if not exe.is_file():
        log(f"错误: 未找到可执行文件: {exe}")
        return 1
    log(f"\n打包产物: {exe}  ({exe.stat().st_size / 1024 / 1024:.1f} MB)")

    if args.no_sign:
        log("已按 --no-sign 跳过签名")
        return 0

    if platform.system() != "Windows":
        log("当前不是 Windows，跳过 Authenticode 签名（macOS 请用 codesign）")
        return 0

    signtool = find_signtool(args.signtool)
    if signtool is None:
        log("错误: 未找到 signtool.exe，请安装 Windows SDK 或用 --signtool 指定路径")
        log("      （未签名的包已生成在 dist 目录，但对外分发会被 SmartScreen 拦截）")
        return 1
    log(f"signtool: {signtool}")

    identity = resolve_identity(args)
    if identity is None:
        log("\n未配置签名证书，已跳过签名。可选方式：")
        log("  --self-sign                      生成自签名证书并签名（自用/内测）")
        log("  --thumbprint <指纹>              用证书库中指定证书")
        log("  --pfx cert.pfx --pfx-password x  用 pfx 文件（OV/EV 证书导出后）")
        return 0

    log("")
    if not sign_executable(signtool, exe, identity, args.timestamp_url):
        return 1
    if not verify_executable(signtool, exe):
        return 1

    log(f"\n完成，最终产物:\n  {exe}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
