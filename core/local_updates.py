"""Validated source updates. No archive is executed directly."""
import hashlib, json, os, shutil, subprocess, sys, tempfile, time, zipfile
from pathlib import Path, PurePosixPath
from core import github_updates as gh

MANIFEST='felxisuite-update.json'

def downloads():
    if sys.platform=='win32':
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,r'Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders') as k:
                return Path(os.path.expandvars(winreg.QueryValueEx(k,'{374DE290-123F-4565-9164-39C4925E467B}')[0]))
        except OSError: pass
    return Path.home()/'Downloads'

def inspect(path):
    with zipfile.ZipFile(path) as z:
        m=json.loads(z.read(MANIFEST))
        if m['product']!='FelxiSuite-Lite' or gh.version(m['version'])<=gh.version(gh.VERSION): raise ValueError('Keine neuere FelxiSuite-Version')
        if gh.version(gh.VERSION)<gh.version(m['minimum_version']): raise ValueError('Basisversion zu alt')
        names=z.namelist(); files=m['files']
        if len(names)!=len(set(names)) or set(names)!=set(files)|{MANIFEST}: raise ValueError('Ungültiger Paketinhalt')
        if sum(i.file_size for i in z.infolist())>300*1024*1024: raise ValueError('Paket zu groß')
        for name,digest in files.items():
            p=PurePosixPath(name)
            if p.is_absolute() or '..' in p.parts or '\\' in name or ':' in name or not gh.allowed(p): raise ValueError('Unzulässiger Pfad')
            if hashlib.sha256(z.read(name)).hexdigest()!=digest: raise ValueError('Prüfsumme ungültig')
        return m

def discover():
    found=[]
    for p in downloads().glob('*.zip'):
        try: found.append((inspect(p),p))
        except (OSError,ValueError,KeyError,TypeError,zipfile.BadZipFile): pass
    return max(found,key=lambda x:gh.version(x[0]['version']),default=None)

def prepare(path):
    m=inspect(path); work=Path(tempfile.mkdtemp(prefix='felxi-update-'))
    with zipfile.ZipFile(path) as z:
        for name in m['files']:
            p=work/'payload'/name; p.parent.mkdir(parents=True,exist_ok=True); p.write_bytes(z.read(name))
    shutil.copy2(Path(__file__).with_name('update_worker.py'),work/'worker.py')
    (work/'plan.json').write_text(json.dumps({'root':str(gh.ROOT),'files':list(m['files']),'pid':os.getpid(),'python':sys.executable,'version':m['version'],'notes':m.get('notes',''),'archive':str(Path(path).absolute()),'archive_hash':hashlib.sha256(Path(path).read_bytes()).hexdigest()}))
    return work

def launch(work):
    subprocess.Popen([sys.executable,str(work/'worker.py'),str(work)],cwd=str(work),start_new_session=True)


def cleanup_started_patch(work):
    """Only remove the verified installed archive after a healthy restart."""
    plan=json.loads((work/'plan.json').read_text())
    if plan['version'] != gh.VERSION or not (work/'started').exists(): return
    # Older updater plans do not identify the source archive; never guess.
    if not plan.get('archive'): return
    path=Path(plan['archive'])
    if path.parent.resolve()!=downloads().resolve() or path.is_symlink(): return
    if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest()==plan.get('archive_hash'):
        path.unlink()
