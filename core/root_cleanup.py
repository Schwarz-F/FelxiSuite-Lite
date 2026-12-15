"""Move legacy documentation and duplicate source tree to a local archive."""
from pathlib import Path
import shutil

def clean(root):
    root=Path(root)
    archive=root/'docs'/'legacy-root'
    candidates=[p for p in root.iterdir() if not p.is_symlink() and ((p.is_file() and p.suffix.lower() in {'.txt','.md'} and not p.name.startswith('requirements')) or (p.is_dir() and p.name=='Sortware_NEW_UI_Full'))]
    for p in candidates:
        archive.mkdir(parents=True,exist_ok=True)
        target=archive/p.name
        if target.exists(): continue
        shutil.move(str(p),str(target))
