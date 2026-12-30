"""Check/apply the compatibility overlay, preserving all replaced code files."""
from pathlib import Path
from datetime import datetime
import argparse
import hashlib
import json
import os
import shutil
import tempfile


def digest(path):return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def atomic_copy(source,target):
    target.parent.mkdir(parents=True,exist_ok=True)
    fd,name=tempfile.mkstemp(prefix='.sqlite-compat-',dir=target.parent)
    os.close(fd);tmp=Path(name)
    try:
        shutil.copy2(source,tmp)
        with tmp.open('r+b') as f:os.fsync(f.fileno())
        os.replace(tmp,target)
    finally:
        if tmp.is_file():tmp.unlink()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project',type=Path,required=True)
    parser.add_argument('--apply',action='store_true')
    args=parser.parse_args();root=args.project.resolve();bundle=Path(__file__).resolve().parent
    if not (root/'core/storage.py').is_file():raise SystemExit('Kein gültiges altes Projektverzeichnis')
    manifest=json.loads((bundle/'manifest.json').read_text(encoding='utf-8'))
    if type(manifest) is not dict or manifest.get('schema') not in (8,11) or type(manifest.get('files')) is not dict or not manifest['files']:
        raise SystemExit('Ungueltiges Kompatibilitaetsmanifest')
    pending=[]
    for relative,entry in manifest['files'].items():
        if not isinstance(relative,str) or not relative or Path(relative).is_absolute() or any(x in ('.','..') for x in Path(relative).parts):raise SystemExit('Ungueltiger Patchpfad')
        if type(entry) is not dict or set(entry)!={'before','after'}:raise SystemExit('Ungueltiger Hash-Eintrag')
        unresolved_target=root/relative;unresolved_source=bundle/'payload'/relative
        if unresolved_target.is_symlink() or unresolved_source.is_symlink():raise SystemExit('Verknuepfung als Patchdatei unzulaessig')
        target=unresolved_target.resolve();source=unresolved_source.resolve()
        if not target.is_relative_to(root) or not source.is_relative_to(bundle/'payload'):raise SystemExit('Ungültiger Patchpfad')
        if digest(source)!=entry['after']:raise SystemExit('Beschädigte Patchdatei: '+relative)
        actual=digest(target)
        if actual==entry['after']:continue
        if actual!=entry['before']:raise SystemExit('Abweichende Altversion, nicht überschrieben: '+relative)
        pending.append((relative,target,source,entry))
    print(f'{len(pending)} Dateien geprüft; Datenbankdateien werden nicht verändert.')
    if not args.apply:
        print('Zum Installieren denselben Aufruf mit --apply wiederholen.');return
    if not pending:print('Patch bereits vollstaendig installiert.');return
    backup=root/'compat_backups'/datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    backup.mkdir(parents=True,exist_ok=False)
    (backup/'manifest.json').write_text(json.dumps(manifest,indent=2),encoding='utf-8')
    changed=[]
    try:
        for relative,target,source,entry in pending:
            if digest(target)!=entry['before'] or digest(source)!=entry['after']:raise RuntimeError('Datei waehrend Patch veraendert: '+relative)
            saved=backup/relative
            existed=target.exists()
            if existed:
                saved.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(target,saved)
                if digest(saved)!=entry['before']:raise RuntimeError('Sicherung unvollstaendig: '+relative)
            atomic_copy(source,target)
            changed.append((target,saved,existed,entry))
            if digest(target)!=entry['after']:raise RuntimeError('Patchdatei nicht verifiziert: '+relative)
    except BaseException:
        for target,saved,existed,entry in reversed(changed):
            if digest(target)!=entry['after']:
                print('Datei zwischenzeitlich geaendert; Sicherung manuell pruefen: '+str(target));continue
            if existed:atomic_copy(saved,target)
            elif target.is_file():target.unlink()
        raise
    print('Installiert. Originaldateien: '+str(backup))


if __name__=='__main__':main()
