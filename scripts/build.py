"""PyInstaller 打包脚本：python scripts/build.py（需先 pip install pyinstaller）。

数据目录在 %APPDATA%/LobsterBook，不写安装目录；plaza 示例与可选字体随包分发。
"""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main() -> int:
    try:
        import PyInstaller.__main__ as pyinstaller
    except ImportError:
        print("未安装 PyInstaller：pip install pyinstaller", file=sys.stderr)
        return 1

    sep = ";" if os.name == "nt" else ":"
    args = [
        os.path.join(ROOT, "lobster_book.py"),
        "--noconfirm",
        "--clean",
        "--windowed",
        "--name", "LobsterBook",
        "--distpath", os.path.join(ROOT, "dist"),
        "--workpath", os.path.join(ROOT, "build"),
        "--specpath", os.path.join(ROOT, "build"),
        "--add-data", os.path.join(ROOT, "plaza.example.json") + sep + ".",
    ]
    fonts = os.path.join(ROOT, "assets", "fonts")
    if os.path.isdir(fonts):
        args += ["--add-data", fonts + sep + os.path.join("assets", "fonts")]
    icon = os.path.join(ROOT, "assets", "icon.ico")
    if os.path.exists(icon):
        args += ["--icon", icon]
    pyinstaller.run(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())