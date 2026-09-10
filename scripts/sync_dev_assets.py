import argparse
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
FONT_DIR = REPO_ROOT / "server" / "assets" / "fonts"
IMAGE = "kindle-homelab-dashboard-dashboard"
CONTAINER_FONT_DIR = "/usr/share/fonts/truetype/dejavu"
FONT_FILES = [
    "DejaVuSans.ttf",
    "DejaVuSans-Bold.ttf",
    "DejaVuSansMono.ttf",
    "DejaVuSansMono-Bold.ttf",
]


def run(*args: str) -> str:
    result = subprocess.run(args, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"command failed: {' '.join(args)}\n{result.stderr}")
    return result.stdout.strip()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--force", action="store_true", help="re-extract even if files already exist")
    args = parser.parse_args()

    FONT_DIR.mkdir(parents=True, exist_ok=True)

    missing = [name for name in FONT_FILES if not (FONT_DIR / name).is_file()]
    if not missing and not args.force:
        print(f"[sync_dev_assets] fonts already present in {FONT_DIR}")
        return 0

    try:
        run("docker", "image", "inspect", IMAGE)
    except RuntimeError:
        print(
            f"[sync_dev_assets] image '{IMAGE}' not found. "
            "Build it first: docker compose build",
            file=sys.stderr,
        )
        return 1

    container_id = run("docker", "create", IMAGE)
    try:
        for name in FONT_FILES:
            dest = FONT_DIR / name
            if dest.is_file() and not args.force:
                continue
            run("docker", "cp", f"{container_id}:{CONTAINER_FONT_DIR}/{name}", str(dest))
            print(f"[sync_dev_assets] extracted {name}")
    finally:
        subprocess.run(["docker", "rm", container_id], capture_output=True)

    print(f"[sync_dev_assets] done -> {FONT_DIR}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
