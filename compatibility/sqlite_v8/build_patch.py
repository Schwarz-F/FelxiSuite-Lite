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

# SQLite v8 compatibility overlay. The original JSON implementation remains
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
    parser.add_argument('--output',type=Path,default=PROJECT/'output/kompatibilitaet/sqlite_v8_patch')
    args=parser.parse_args();old=args.old_project.resolve();out=args.output.resolve()
    if out.exists():raise SystemExit('Ausgabe existiert bereits: '+str(out))
    payload=out/'payload';payload.mkdir(parents=True)
    manifest={'schema':8,'files':{}}
    differences=[]
    def write(relative,text,source=None):
        target=payload/relative;target.parent.mkdir(parents=True,exist_ok=True)
        ast.parse(text,filename=relative)
        target.write_text(text,encoding='utf-8')
        manifest['files'][relative]={'before':digest(source) if source else None,'after':digest(target)}
        if source:
            differences.extend(difflib.unified_diff(source.read_text(encoding='utf-8-sig').splitlines(True),text.splitlines(True),fromfile='a/'+relative,tofile='b/'+relative))
    for name in ['relational_store.py','normalized_store.py']:
        text=(PROJECT/'core'/name).read_text(encoding='utf-8')
        text=text.replace('from core import normalized_store as normalized','from . import normalized_store as normalized')
        text=text.replace('from core.relational_store import','from .relational_store import')
        write('core/legacy_sqlite/'+name,text)
    write('core/legacy_sqlite/__init__.py',(HERE/'core/legacy_sqlite/__init__.py').read_text(encoding='utf-8'))
    storage=old/'core/storage.py'
    write('core/storage.py',storage.read_text(encoding='utf-8-sig')+STORAGE_ADAPTER,storage)
    # Explicit module-local I/O adapters. No global monkey-patching of open/os.
    modules=['core/doktypen.py','core/auftragstypen.py','core/workflow.py','core/dashboards.py',
             'core/theme.py','core/mailer.py','documents/settings.py','documents/layouts.py']
    for relative in modules:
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
    shutil.copyfile(HERE/'install_patch.py',out/'install_patch.py')
    shutil.copyfile(HERE/'README.md',out/'README.md')
    archive=out.with_suffix('.zip')
    with ZipFile(archive,'w',ZIP_DEFLATED) as z:
        for file in sorted(out.rglob('*')):
            if file.is_file():z.write(file,file.relative_to(out))
    print(archive)


if __name__=='__main__':main()
