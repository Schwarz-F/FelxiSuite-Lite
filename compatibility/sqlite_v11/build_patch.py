"""Build a reviewable, hash-checked overlay for the supplied old project."""
from pathlib import Path
import argparse
import ast
import difflib
import hashlib
import json
import shutil
from zipfile import ZipFile, ZIP_DEFLATED

HERE=Path(__file__).resolve().parent
PROJECT=HERE.parents[1]

STORAGE_ADAPTER='''

# SQLite V8/V11 compatibility overlay. The original JSON implementation remains
# available when no SQLite database exists in the selected data directory.
from core import legacy_sqlite as _sqlite_compat
_legacy_json_load, _legacy_json_save = _load, _save

def _load(path, key, default=None):
    if _sqlite_compat.active(path):
        return _sqlite_compat.load(path,key,[] if default is None else default)
    return _legacy_json_load(path,key,default)

def _save(path, key, data):
    if _sqlite_compat.active(path):return _sqlite_compat.save(path,key,data)
    return _legacy_json_save(path,key,data)

_load_json, _save_json = _load, _save
load_document = _sqlite_compat.load_document
save_document = _sqlite_compat.save_document
document_exists = _sqlite_compat.exists

def _atomic_counter(function):
    from functools import wraps
    @wraps(function)
    def call(*args,**kwargs):
        if not _sqlite_compat.active():return function(*args,**kwargs)
        with _sqlite_compat.transaction(write=True):return function(*args,**kwargs)
    return call

for _counter_name in ('_next_counter','next_fortlaufend','next_bon_nr','next_bestellnr','next_gutscheinnr','next_auftragsnr'):
    if _counter_name in globals():globals()[_counter_name]=_atomic_counter(globals()[_counter_name])
'''

DOCTYPES_ADAPTER='''

# Read the current definitions without running the old version's self-heal /
# migration, which would restore obsolete system flags and Word layouts.
_json_load_doktypen, _json_save_doktypen = load_doktypen, save_doktypen
def load_doktypen():
    if not _sqlite_compat.active(_path()):return _json_load_doktypen()
    data=_sqlite_compat.load_document(_path(),{})
    return {key:value for key,value in data.items() if key!='_version'}

def save_doktypen(data):
    if not _sqlite_compat.active(_path()):return _json_save_doktypen(data)
    _sqlite_compat.save_document(_path(),data)
    cache_leeren()
'''


def digest(path):return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--old-project',required=True,type=Path)
    parser.add_argument('--output',type=Path,default=PROJECT/'output/kompatibilitaet/sqlite_v11_patch')
    args=parser.parse_args();old=args.old_project.resolve();out=args.output.resolve()
    if out.exists() or out.with_suffix('.zip').exists():raise SystemExit('Ausgabe existiert bereits: '+str(out))
    if not (old/'core/storage.py').is_file():raise SystemExit('Kein gueltiges Altprojekt')
    if out.is_relative_to(old):raise SystemExit('Patch-Ausgabe muss ausserhalb des Altprojekts liegen')
    storage=old/'core/storage.py'
    storage_text=storage.read_text(encoding='utf-8-sig')
    installed='from core import legacy_sqlite as _sqlite_compat' in storage_text
    if installed and (storage_text.count('_legacy_json_load, _legacy_json_save = _load, _save')!=1 or not (old/'core/legacy_sqlite/__init__.py').is_file()):
        raise SystemExit('Mehrdeutige vorhandene Kompatibilitaetsinstallation; nicht ueberschreiben')
    payload=out/'payload';payload.mkdir(parents=True)
    manifest={'schema':11,'supported_schemas':[8,11],'files':{}}
    differences=[]
    def write(relative,text,source=None):
        target=payload/relative;target.parent.mkdir(parents=True,exist_ok=True)
        ast.parse(text,filename=relative)
        target.write_text(text,encoding='utf-8')
        manifest['files'][relative]={'before':digest(source) if source else None,'after':digest(target)}
        if source:
            differences.extend(difflib.unified_diff(source.read_text(encoding='utf-8-sig').splitlines(True),text.splitlines(True),fromfile='a/'+relative,tofile='b/'+relative))
    known_v8={
        '__init__.py':'fcf9b27bd3410e46a0b6a9a19accb567fc603479d0c79b0aded8ff1c220f10b1',
        'relational_store.py':'4d4d962b106e8f20399645cb7242a1549ef508155281737967658a08e49fe1ef',
        'normalized_store.py':'7a0b0636f2b63e84529cbd3fd2fdf39641518b43b1a230c717c5753eda504af4',
    }
    def write_adapter(name,text):
        rel='core/legacy_sqlite/'+name
        source=old/rel
        if source.exists():
            if not source.is_file() or source.is_symlink():raise SystemExit('Ungueltige Adapterdatei: '+rel)
            # Known V8 files or the exact same current payload only. Never
            # replace an independently modified/unknown compatibility backend.
            current=source.read_text(encoding='utf-8-sig')
            if current!=text and digest(source)!=known_v8.get(name):
                raise SystemExit('Abweichender Adapter, nicht ueberschrieben: '+rel)
        write(rel,text,source if source.is_file() else None)
    for name in ['relational_store.py','normalized_store.py','compact_store.py','domain_store.py']:
        text=(PROJECT/'core'/name).read_text(encoding='utf-8')
        text=text.replace('from core import normalized_store as normalized','from . import normalized_store as normalized')
        text=text.replace('from core import compact_store as codec','from . import compact_store as codec')
        text=text.replace('from core.relational_store import','from .relational_store import')
        write_adapter(name,text)
    write_adapter('__init__.py',(HERE/'core/legacy_sqlite/__init__.py').read_text(encoding='utf-8'))
    if not installed:
        write('core/storage.py',storage_text+STORAGE_ADAPTER,storage)
    # Explicit module-local I/O adapters. No global monkey-patching of open/os.
    modules=['core/doktypen.py','core/auftragstypen.py','core/workflow.py','core/dashboards.py',
             'core/theme.py','core/mailer.py','documents/settings.py','documents/layouts.py']
    for relative in ([] if installed else modules):
        source=old/relative
        if not source.is_file():continue
        text=source.read_text(encoding='utf-8-sig');tree=ast.parse(text)
        insert=0
        for node in tree.body:
            if isinstance(node,ast.Expr) and isinstance(node.value,ast.Constant) and isinstance(node.value.value,str) or isinstance(node,ast.ImportFrom) and node.module=='__future__':insert=node.end_lineno
            else:break
        lines=text.splitlines(True)
        lines.insert(insert,'\nfrom core import legacy_sqlite as _sqlite_compat\nopen = _sqlite_compat.open_json\n')
        text=''.join(lines).replace('os.path.exists(', '_sqlite_compat.exists(')
        if relative=='core/doktypen.py':text+=DOCTYPES_ADAPTER
        write(relative,text,source)
    (out/'manifest.json').write_text(json.dumps(manifest,indent=2),encoding='utf-8')
    (out/'kompatibilitaet.patch').write_text(''.join(differences),encoding='utf-8')
    print('Vorhandener Adapter wird gezielt aktualisiert; keine doppelten I/O-Hooks.' if installed else 'Erstinstallation des Adapters.')
    shutil.copyfile(HERE/'install_patch.py',out/'install_patch.py')
    shutil.copyfile(HERE/'README.md',out/'README.md')
    archive=out.with_suffix('.zip')
    with ZipFile(archive,'w',ZIP_DEFLATED) as z:
        for file in sorted(out.rglob('*')):
            if file.is_file():z.write(file,file.relative_to(out))
    print(archive)


if __name__=='__main__':main()
