from __future__ import annotations

from pathlib import Path

from PIL import Image


def main() -> None:
    project_root = Path(__file__).resolve().parents[1]
    src = project_root / "assets" / "icon.png"
    dst = project_root / "assets" / "icon.ico"
    img = Image.open(src)
    img.save(dst, sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])


if __name__ == "__main__":
    main()

