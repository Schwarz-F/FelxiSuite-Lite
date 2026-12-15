"""Check/apply the compatibility overlay, preserving all replaced code files."""
from pathlib import Path
from datetime import datetime
import argparse
import hashlib
import json
import shutil


def digest(path):return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project',type=Path,required=True)
    parser.add_argument('--apply',action='store_true')
    args=parser.parse_args();root=args.project.resolve();bundle=Path(__file__).resolve().parent
    if not (root/'core/storage.py').is_file():raise SystemExit('Kein gültiges altes Projektverzeichnis')
    manifest=json.loads((bundle/'manifest.json').read_text(encoding='utf-8'))
    pending=[]
    for relative,entry in manifest['files'].items():
        target=(root/relative).resolve();source=(bundle/'payload'/relative).resolve()
        if not target.is_relative_to(root) or not source.is_relative_to(bundle/'payload'):raise SystemExit('Ungültiger Patchpfad')
        if digest(source)!=entry['after']:raise SystemExit('Beschädigte Patchdatei: '+relative)
        actual=digest(target)
        if actual==entry['after']:continue
        if actual!=entry['before']:raise SystemExit('Abweichende Altversion, nicht überschrieben: '+relative)
        pending.append((relative,target,source))
    print(f'{len(pending)} Dateien geprüft; Datenbankdateien werden nicht verändert.')
    if not args.apply:
        print('Zum Installieren denselben Aufruf mit --apply wiederholen.');return
    backup=root/'compat_backups'/datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    changed=[]
    try:
        for relative,target,source in pending:
            saved=backup/relative
            existed=target.exists()
            if existed:saved.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(target,saved)
            changed.append((target,saved,existed))
            target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(source,target)
    except BaseException:
        for target,saved,existed in reversed(changed):
            if existed:shutil.copy2(saved,target)
            elif target.is_file():target.unlink()
        raise
    print('Installiert. Originaldateien: '+str(backup))


if __name__=='__main__':main()
