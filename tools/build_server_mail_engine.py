"""Build the separate Aerion server SMTP adapter (no release or mail activity)."""
from pathlib import Path
import argparse,os,shutil,struct,subprocess,tempfile

ROOT=Path(__file__).resolve().parents[1]/"integrations"/"aerion_engine"

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--go",default=os.environ.get("GO") or shutil.which("go"))
    parser.add_argument("--test",action="store_true")
    args=parser.parse_args()
    if not args.go:parser.error("Go 1.26 executable is required")
    base=dict(os.environ,GOTOOLCHAIN="local")
    base.pop("GOOS",None);base.pop("GOARCH",None)
    version=subprocess.check_output([args.go,"version"],env=base,text=True)
    if "go1.26" not in version and "go1.27" not in version:parser.error("Go 1.26 required")
    if args.test:
        subprocess.run([args.go,"test","-mod=readonly","-count=1","-v","./cmd/sortware-server-mail"],cwd=ROOT,env=base,check=True)
    for system,arch,name,machine in (("windows","amd64","sortware-server-mail.exe",None),("linux","amd64","sortware-server-mail-linux-amd64",62),("linux","arm64","sortware-server-mail-linux-arm64",183)):
        with tempfile.TemporaryDirectory(prefix=".server-mail-build-",dir=ROOT) as folder:
            out=Path(folder)/name
            subprocess.run([args.go,"build","-mod=readonly","-trimpath","-o",str(out),"./cmd/sortware-server-mail"],cwd=ROOT,env=dict(base,GOOS=system,GOARCH=arch,CGO_ENABLED="0"),check=True)
            with out.open("rb") as stream:header=stream.read(20)
            if machine is not None and (header[:6]!=b"\x7fELF\x02\x01" or struct.unpack_from("<H",header,18)[0]!=machine):raise RuntimeError("Wrong Linux architecture")
            if machine is None and header[:2]!=b"MZ":raise RuntimeError("Wrong Windows binary")
            if system=="linux" and os.name=="posix":out.chmod(0o755)
            os.replace(out,ROOT/name)
    return 0

if __name__=="__main__":raise SystemExit(main())
