"""Build the Blender 5.2 extension ZIP for Rename to Bake."""

from __future__ import annotations

import pathlib
import tomllib
import zipfile

ROOT = pathlib.Path(__file__).resolve().parent
SRC = ROOT / "rename_to_bake"
DIST = ROOT / "dist"


def build() -> pathlib.Path:
    manifest = tomllib.loads((SRC / "blender_manifest.toml").read_text(encoding="utf-8"))
    pkg_id = manifest["id"]
    version = manifest["version"]
    DIST.mkdir(parents=True, exist_ok=True)
    out = DIST / f"{pkg_id}-{version}.zip"
    if out.exists():
        out.unlink()

    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(SRC.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(SRC)
            if "__pycache__" in rel.parts or path.suffix in {".pyc", ".pyo"}:
                continue
            zf.write(path, rel.as_posix())
    return out


if __name__ == "__main__":
    zip_path = build()
    print(f"Built extension ZIP: {zip_path}")
