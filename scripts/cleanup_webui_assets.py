"""按 Vite 清单保留最近几个完整前端版本并清理更早的资源。"""

import hashlib
import json
import re
import time
from pathlib import Path
from typing import Any


def _asset_references(value: Any) -> set[str]:
    found: set[str] = set()
    if isinstance(value, str):
        for match in re.findall(r"assets/[A-Za-z0-9_./-]+", value):
            found.add(match)
    elif isinstance(value, dict):
        for item in value.values():
            found.update(_asset_references(item))
    elif isinstance(value, list):
        for item in value:
            found.update(_asset_references(item))
    return found


def cleanup_webui_assets(out: Path, dist: Path, keep: int = 3) -> int:
    keep = max(2, keep)
    releases = out / ".webui-releases"
    releases.mkdir(parents=True, exist_ok=True)
    previous = list(releases.glob("*.json"))
    if not previous and (out / "assets").is_dir():
        legacy = {
            "legacy": [
                {"file": str(path.relative_to(out))}
                for path in (out / "assets").rglob("*") if path.is_file()
            ],
        }
        (releases / "00000000000000000000-legacy.json").write_text(
            json.dumps(legacy), encoding="utf-8",
        )

    manifest_path = dist / ".vite" / "manifest.json"
    manifest_bytes = manifest_path.read_bytes()
    digest = hashlib.sha256(manifest_bytes).hexdigest()[:16]
    release = releases / f"{time.time_ns()}-{digest}.json"
    release.write_bytes(manifest_bytes)

    manifests = sorted(
        releases.glob("*.json"), key=lambda path: path.name, reverse=True,
    )
    retained = manifests[:keep]
    protected = {
        str(path.relative_to(dist))
        for path in dist.rglob("*") if path.is_file()
    }
    for manifest in retained:
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            protected.update(
                str(path.relative_to(out))
                for path in (out / "assets").rglob("*") if path.is_file()
            )
            break
        protected.update(_asset_references(data))

    index = out / "index.html"
    if index.exists():
        protected.update(_asset_references(index.read_text(encoding="utf-8")))

    removed = 0
    for manifest in manifests[keep:]:
        manifest.unlink()
    for path in (out / "assets").rglob("*"):
        if path.is_file() and str(path.relative_to(out)) not in protected:
            path.unlink()
            removed += 1
    return removed


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    parser.add_argument("dist", type=Path)
    parser.add_argument("--keep", type=int, default=3)
    args = parser.parse_args()
    count = cleanup_webui_assets(args.out, args.dist, args.keep)
    print(f"已保留最近 {max(2, args.keep)} 个前端版本，清理 {count} 个旧资源文件")
