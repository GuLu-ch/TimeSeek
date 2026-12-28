"""从源 PNG 生成 assets/icon.png（512×512）与多尺寸 assets/icon.ico。

用法：
    python scripts/make_icon.py                 # 从 assets/icon.png 重新生成多尺寸 ico
    python scripts/make_icon.py path/to/src.png # 从新的源图生成 assets/icon.png 与 icon.ico
"""

from __future__ import annotations

import argparse
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
ASSETS_DIR = ROOT / "assets"
ICON_SIZES = [(16, 16), (20, 20), (24, 24), (32, 32), (40, 40), (48, 48), (64, 64), (128, 128), (256, 256)]


def build_icons(source: Path, out_dir: Path = ASSETS_DIR) -> tuple[Path, Path]:
    """把源图缩放为 512px 的 PNG，并导出包含多尺寸的 ICO。返回 (png, ico)。"""
    out_dir.mkdir(parents=True, exist_ok=True)
    with Image.open(source) as raw:
        image = raw.convert("RGBA").resize((512, 512), Image.LANCZOS)
    png_path = out_dir / "icon.png"
    ico_path = out_dir / "icon.ico"
    image.save(png_path, format="PNG", optimize=True)
    image.save(ico_path, format="ICO", sizes=ICON_SIZES)
    return png_path, ico_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate TimeSeek icon assets")
    parser.add_argument("source", nargs="?", default=str(ASSETS_DIR / "icon.png"), help="源 PNG 路径")
    args = parser.parse_args()
    source = Path(args.source)
    if not source.exists():
        raise SystemExit(f"源图不存在: {source}")
    png_path, ico_path = build_icons(source)
    # 控制台输出保持纯 ASCII，避免英文 Windows 控制台（cp1252）编码错误
    print(f"Generated: {png_path} ({png_path.stat().st_size} bytes)")
    print(f"Generated: {ico_path} ({ico_path.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
