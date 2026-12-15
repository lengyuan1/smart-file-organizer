# Smart File Organizer

基于 **Python + pywebview** 的桌面文件整理工具：暗色玻璃拟态界面、Dry-Run 预览、快速预览（Quick Look）、重复文件识别、自定义关键词规则、实时目录监控、多批次撤销。

## 功能

- **三种整理模式**：按文件类型、按修改日期（`YYYY-MM`）、按文件大小。
- **Dry-Run 安全预览**：先看目标文件夹、体积、命名冲突，确认后才真正移动。
- **冲突不覆盖**：目标位置已有同名文件时自动改名为 `name (1).ext`。
- **自定义关键词规则**：文件名命中关键词时优先归入指定文件夹（优先级高于默认分类）。
- **快速预览**：在应用内直接看图片和文本，或调用系统默认程序打开。
- **重复文件识别**：同尺寸分组 + MD5 精确比对，可疑副本可一键移入回收站（不做物理删除）。
- **实时监控**：后台监听目录，新文件落盘并稳定 2 秒后自动归类。
- **多批次撤销**：保留最近 10 次整理记录，任意批次可还原，并清理因此产生的空目录。
- **多语言**：简体中文、繁體中文、English、Français、日本語、한국어、Español、Deutsch。

## 运行

```bash
git clone https://github.com/lengyuan1/smart-file-organizer.git
cd smart-file-organizer
py -3.14 -m pip install -r requirements.txt
py -3.14 main.py
```

## 打包与代码签名

`build.py` 一条命令完成「PyInstaller 打包 → Authenticode 签名 → 验签」：

```bash
py -3.14 build.py                     # 打包；配置了证书则自动签名
py -3.14 build.py --self-sign         # 打包 + 生成/复用自签名证书并签名（自用、内测）
py -3.14 build.py --no-sign           # 只打包
py -3.14 build.py --pfx cert.pfx --pfx-password 密码    # 用购买的 OV/EV 证书（导出为 pfx）
py -3.14 build.py --thumbprint <证书指纹>               # 用证书库中的证书
py -3.14 build.py --skip-build --exe dist\SmartFileOrganizer.exe   # 只对已有 exe 签名
```

也可以用环境变量代替参数：`SFO_SIGNTOOL`、`SFO_PFX_PATH`、`SFO_PFX_PASSWORD`、`SFO_CERT_THUMBPRINT`、`SFO_CERT_SUBJECT`、`SFO_TIMESTAMP_URL`。

几点说明：

- 签名固定带 RFC 3161 时间戳（默认 DigiCert），证书过期后已签文件仍有效。
- `--self-sign` 生成的证书在 `signing/`（已加入 `.gitignore`）：`dev-self-signed.pfx` 含私钥，**不要外发**；`dev-self-signed.cer` 是公钥证书，发给使用者装进「受信任的根证书颁发机构」后即可消除「未知发布者」。
- 自签名无法消除 SmartScreen 的「Windows 已保护你的电脑」提示；要减轻它需要 OV 证书，并靠持续发布累积发布者信誉（EV 证书自 2024 年起也不再免检）。
- 签名依赖 Windows SDK 的 `signtool.exe`，脚本会自动在 `Program Files (x86)\Windows Kits` 下查找；macOS 请改用 `codesign`。

## 行为边界

- 只整理目标目录**第一层**的文件，不递归子目录。
- 自动跳过隐藏文件、系统文件（`desktop.ini`、`Thumbs.db` 等）、下载中的临时文件（`.crdownload`、`.part`、`.tmp`、`.download`、`.partial`）和符号链接。
- 撤销记录只保留最近 10 批；撤销时若原位置已有同名文件，会跳过该文件而不是覆盖。

## 项目结构

```
main.py            pywebview 入口 + JS/Python 桥接 API
organizer.py       扫描、分类、冲突处理、执行、去重、撤销、目录监控
config.py          分类映射、阈值、过滤规则、路径常量
i18n.py            8 种语言的界面文案与目录名
build.py           打包 + 签名 + 验签
web/index.html     前端界面（单文件，无外部依赖，可离线运行）
test_organizer.py  端到端单元测试
```

## 测试

```bash
py -3.14 -m unittest test_organizer -v
```

覆盖扫描预览、安全过滤、冲突递增、按日期/大小分类、实时监控、多语言目录生成与撤销还原。

## 数据文件

配置与日志写在用户目录下的 `.smart_file_organizer/`：`history.json`（整理记录）、`rules.json`（自定义规则）、`settings.json`（语言偏好）。
