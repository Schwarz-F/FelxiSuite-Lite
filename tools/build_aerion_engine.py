"""Build the pinned Sortware Aerion transport adapter using Go 1.26.

Usage: python tools/build_aerion_engine.py [--go path/to/go] [--test]
       python tools/build_aerion_engine.py --target macos [--test]
No installation, release, upload, account access or startup.
"""
from pathlib import Path
import argparse
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core.aerion_runtime import binary_name, mac_arch, macho_matches


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--go", default=os.environ.get("GO") or shutil.which("go"))
    parser.add_argument("--test", action="store_true", help="Run tests on the build host before cross-compiling.")
    parser.add_argument("--target", choices=("host", "macos", "darwin-arm64", "darwin-amd64"), default="host")
    args = parser.parse_args()
    if not args.go:
        parser.error("Go 1.26 is required. Install official Go or supply --go.")
    root = ROOT / "integrations" / "aerion_engine"
    env = dict(os.environ, GOTOOLCHAIN="local")
    # The host smoke test must never try to execute a foreign architecture.
    env.pop("GOOS", None)
    env.pop("GOARCH", None)
    version = subprocess.check_output([args.go, "version"], text=True, env=env)
    if "go1.26" not in version and "go1.27" not in version:
        parser.error("Use a supported version of the pinned Go 1.26 toolchain.")
    if args.test:
        subprocess.run([args.go, "test", "-mod=readonly", "-count=1", "-v", "./cmd/sortware-mail"],
                       cwd=root, env=env, check=True)
    if args.target == "macos":
        targets = ("arm64", "amd64")
    elif args.target.startswith("darwin-"):
        targets = (args.target.split("-", 1)[1],)
    elif sys.platform == "darwin":
        targets = (mac_arch(),)
    else:
        targets = (None,)
    for arch in targets:
        target_env = dict(env)
        if arch:
            target_env.update(GOOS="darwin", GOARCH=arch, CGO_ENABLED="0")
        name = binary_name("darwin", arch) if arch else binary_name()
        with tempfile.TemporaryDirectory(prefix=".aerion-build-", dir=root) as work:
            output = Path(work) / name
            subprocess.run([args.go, "build", "-mod=readonly", "-trimpath", "-o", str(output), "./cmd/sortware-mail"],
                           cwd=root, env=target_env, check=True)
            if arch and not macho_matches(output, arch):
                raise RuntimeError("Cross-build did not produce the expected native Mach-O executable.")
            if arch and sys.platform == "darwin":
                output.chmod(0o755)
            os.replace(output, root / name)
        print(root / name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
