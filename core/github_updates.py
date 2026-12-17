"""Private GitHub releases; source packages only, no user data."""
import hashlib
import json
import os
import re
import tempfile
import zipfile
from pathlib import Path
import httpx

ROOT = Path(__file__).resolve().parents[1]
REPO = 'Schwarz-F/FelxiSuite-Lite'
API = 'https://api.github.com/repos/' + REPO
VERSION = '0.3.1'
DIRS = set('application assets bon compatibility core documents domain integrations pdfs pos repositories services tabs ui wws'.split())
TEXTFORMATE = {'.py', '.md', '.txt', '.json', '.xml', '.svg', '.html', '.css',
               '.js', '.sql', '.qss', '.yml', '.yaml'}
PATCH_DOKUMENTATION = {
    'README.md': 'core/release_payload/README.md',
    'requirements-browser.txt': 'core/release_payload/requirements-browser.txt',
}
BOOTSTRAP_WERKZEUG = 'tools/install_signed_update.py'
_INHALTSPRUEFUNGEN = (
    ('privater Schlüssel', re.compile(r'(?m)^-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----\s*$')),
    ('GitHub-Zugangsdaten', re.compile(r'\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,})\b')),
    ('AWS-Zugangsdaten', re.compile(r'\b(?:AKIA|ASIA)[A-Z0-9]{16}\b')),
    ('Zugangsdaten in URL', re.compile(r'(?i)https?://[^\s/@:"\x27]+:[^\s/@"\x27]+@')),
    ('persönlicher Dateipfad', re.compile(r'(?i)(?:[A-Z]:[\\/]+Users[\\/]+|/Users/|/home/)'
                                        r'[a-z0-9._-]+[\\/]')),
    ('fest hinterlegte Zugangsdaten', re.compile(
        r'(?im)^\s*["\x27]?(?:api[_-]?key|client[_-]?secret|access[_-]?token|'
        r'github[_-]?token|password)["\x27]?\s*[:=]\s*["\x27]'
        r'(?!example|dummy|placeholder|your[_-]|test[_-]|change[_-])'
        r'[A-Za-z0-9_.$+=/@!%~-]{12,}["\x27]')),
)

def pending_notes():
    from PySide6.QtCore import QSettings
    from core.storage import data_dir
    alte = QSettings('FelxiSuite', 'Updates').value('pending_patch_notes', [], type=list)
    prefs = QSettings(str(Path(data_dir()) / 'update_notes.ini'), QSettings.Format.IniFormat)
    entries = dict.fromkeys([*alte, *prefs.value('pending_patch_notes', [], type=list)])
    changelog = ROOT / 'core' / 'release_payload' / f'patchnotes-{VERSION}.md'
    version_notizen = changelog.read_text(encoding='utf-8').strip() if changelog.is_file() else ''
    return '\n\n'.join(dict.fromkeys(x for x in (version_notizen, *entries) if x))

def mark_notes_published():
    from PySide6.QtCore import QSettings
    from core.storage import data_dir
    settings = (
        QSettings(str(Path(data_dir()) / 'update_notes.ini'), QSettings.Format.IniFormat),
        QSettings('FelxiSuite', 'Updates'),
    )
    for prefs in settings:
        prefs.setValue('pending_patch_notes', [])
        prefs.sync()

def version(value):
    m = re.fullmatch(r'v?(\d+)\.(\d+)\.(\d+)(?:-(beta|rc)\.(\d+))?',
                     value if isinstance(value, str) else '')
    if not m:
        raise ValueError('Erwartete Version im Format X.Y.Z, X.Y.Z-beta.N oder X.Y.Z-rc.N')
    a, b, c, typ, nummer = m.groups()
    return int(a), int(b), int(c), {'beta': 0, 'rc': 1, None: 2}[typ], int(nummer or 0)

def client(token):
    return httpx.Client(headers={**({'Authorization': 'Bearer '+token} if token else {}), 'Accept':'application/vnd.github+json', 'X-GitHub-Api-Version':'2022-11-28'}, timeout=60, follow_redirects=True)

def checked(response):
    if response.is_error:
        raise RuntimeError(f'GitHub HTTP {response.status_code}')
    return response

def latest(token, beta=False):
    with client(token) as c:
        releases = checked(c.get(API+'/releases', params={'per_page':100})).json()
    valid = []
    for r in releases:
        if r['draft'] or (r['prerelease'] and not beta): continue
        try: v = version(r['tag_name'])
        except ValueError: continue
        if v > version(VERSION): valid.append((v,r))
    return max(valid,key=lambda x:x[0])[1] if valid else None

def allowed(p):
    if not p.parts or any(x.startswith('.') or x == '__pycache__' for x in p.parts):
        return False
    return (p.as_posix() == BOOTSTRAP_WERKZEUG
            or (len(p.parts)==1 and (p.suffix=='.py' or p.name in {'requirements.txt','README.md','requirements-browser.txt'}))
            or (p.parts[0] in DIRS and p.suffix.lower() in {'.py','.png','.ico','.svg','.jpg','.jpeg','.json','.html','.css','.js','.ttf','.otf','.docx','.md','.txt','.sql','.qss','.xml','.pdf','.woff','.woff2','.gif','.webp','.yaml','.yml'}))

def publish_allowed(p):
    if not allowed(p): return False
    if any(x.lower() in {'secrets','private','backups','userdata','uploads','exports'} for x in p.parts): return False
    if p.suffix == '.py' or p.as_posix() in {'README.md','requirements.txt','requirements-browser.txt','core/release_assets.json'}: return True
    approved=json.loads((ROOT/'core/release_assets.json').read_text(encoding='utf-8'))
    expected=approved.get(p.as_posix())
    return bool(expected and hashlib.sha256((ROOT/p).read_bytes()).hexdigest()==expected)

def _inhalt_pruefen(name, text):
    for grund, muster in _INHALTSPRUEFUNGEN:
        treffer = muster.search(text)
        if treffer:
            zeile = text.count('\n', 0, treffer.start()) + 1
            raise ValueError(f'Veröffentlichungsprüfung: {grund} in {name}, Zeile {zeile}')


def package(target, tag, progress=lambda *a: None, notes='', *, altinstaller_patch=False,
            signierschluessel=None):
    version(tag)
    from core.release_readme import render
    tag = tag.lstrip('v')
    _inhalt_pruefen('Patch Notes', notes)
    inhalte = [p for p in ROOT.iterdir() if p.is_file()]
    if not altinstaller_patch:
        inhalte.append(ROOT / BOOTSTRAP_WERKZEUG)
    for teil in DIRS:
        inhalte.extend((ROOT / teil).rglob('*'))
    candidates = sorted(p for p in inhalte if p.is_file() and not p.is_symlink()
                        and p.resolve().is_relative_to(ROOT.resolve())
                        and publish_allowed(p.relative_to(ROOT)))
    target = Path(target)
    files = {}
    with tempfile.TemporaryDirectory(prefix='.felxi-package-', dir=target.parent) as temp:
        paket = Path(temp) / 'release.zip'
        with zipfile.ZipFile(paket, 'w', zipfile.ZIP_DEFLATED) as archiv:
            for i, p in enumerate(candidates, 1):
                rel = p.relative_to(ROOT).as_posix()
                progress('Paket erstellen', i, len(candidates), rel)
                daten = p.read_bytes()
                if p.suffix.lower() in TEXTFORMATE:
                    inhalt = daten.decode('utf-8-sig')
                    if rel == 'README.md':
                        inhalt = render(inhalt, tag)
                        daten = inhalt.encode('utf-8')
                    elif rel == 'core/github_updates.py':
                        inhalt = inhalt.replace(f"VERSION = '{VERSION}'", f"VERSION = '{tag}'", 1)
                        daten = inhalt.encode('utf-8')
                    _inhalt_pruefen(rel, inhalt)
                pfad = PATCH_DOKUMENTATION.get(rel, rel) if altinstaller_patch else rel
                if pfad in files:
                    raise ValueError(f'Doppelter Paketpfad: {pfad}')
                files[pfad] = hashlib.sha256(daten).hexdigest()
                archiv.writestr(zipfile.ZipInfo(pfad), daten, compress_type=zipfile.ZIP_DEFLATED)
            manifest = dict(
                product='FelxiSuite-Lite', version=tag, minimum_version='0.2.9',
                files=files, notes=notes)
            if signierschluessel is not None:
                from core.update_signatur import manifest_signieren
                manifest = manifest_signieren(manifest, signierschluessel)
            archiv.writestr('felxisuite-update.json', json.dumps(manifest))
        with zipfile.ZipFile(paket) as archiv:
            if archiv.testzip() is not None:
                raise ValueError('Das erzeugte Releasepaket ist beschädigt')
        with paket.open('rb') as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        os.replace(paket, target)
    return digest

def publish(token, tag, notes, target, draft=False, progress=lambda *a: None, *,
            signierschluessel=None):
    with tempfile.TemporaryDirectory(prefix='felxi-release-') as ordner:
        patch = Path(ordner) / 'FelxiSuite-source.zip'
        return _publish(token, tag, notes, target, patch, draft, progress,
                        signierschluessel=signierschluessel)


def _publish(token, tag, notes, target, patch, draft, progress, *, signierschluessel=None):
    if not token: raise ValueError('Persönlicher GitHub-Schreibtoken fehlt')
    if signierschluessel is None:
        from core.update_signatur import signierschluessel_laden
        signierschluessel = signierschluessel_laden()
    package(target, tag, progress, notes, signierschluessel=signierschluessel)
    digest = package(patch, tag, progress, notes, altinstaller_patch=True,
                     signierschluessel=signierschluessel)
    progress("GitHub verbinden",0,0,"")
    with client(token) as c:
        repo=checked(c.get(API)).json()
        branch=repo['default_branch']
        tag_name = 'v' + tag.lstrip('v')
        release = _release_mit_tag(c, tag_name)
        if release is None:
            release = _release_entwurf(c, branch, tag_name, tag, notes, target, progress)
        elif release.get('body') != notes:
            raise RuntimeError(f"Release {release['id']} hat andere Patch Notes.")
        return _release_fertigstellen(c, release, branch, target, patch, digest, draft, progress)


def _release_mit_tag(client, tag):
    seite = 1
    while True:
        releases = checked(client.get(API + '/releases',
                                      params={'per_page': 100, 'page': seite})).json()
        treffer = next((release for release in releases if release['tag_name'] == tag), None)
        if treffer is not None or len(releases) < 100:
            return treffer
        seite += 1


def _release_entwurf(c, branch, tag_name, tag, notes, target, progress):
    head=c.get(API+'/branches/'+branch)
    if head.status_code in (404,409):
        checked(c.put(API+'/contents/README.md',json={'message':'Initialize release repository','content':'IyBGZWx4aVN1aXRlLUxpdGUK'}))
    else: checked(head)
    # Commit the validated source snapshot via GitHub Git Data API.
    head=checked(c.get(API+'/git/ref/heads/'+branch)).json()['object']['sha']
    parent=checked(c.get(API+'/git/commits/'+head)).json()
    import base64
    tree=[]
    with zipfile.ZipFile(target) as archive:
        for i,name in enumerate(archive.namelist(),1):
            progress("Quelldateien hochladen",i-1,len(archive.namelist()),name)
            blob=checked(c.post(API+'/git/blobs',json={'content':base64.b64encode(archive.read(name)).decode(),'encoding':'base64'})).json()
            tree.append(dict(path=name,mode='100644',type='blob',sha=blob['sha']))
    progress('Git-Commit erstellen',0,0,'')
    tree_sha=checked(c.post(API+'/git/trees',json={'base_tree':parent['tree']['sha'],'tree':tree})).json()['sha']
    commit=checked(c.post(API+'/git/commits',json={'message':'FelxiSuite '+tag,'tree':tree_sha,'parents':[head]})).json()['sha']
    progress('Release erstellen',0,0,'')
    return checked(c.post(API+'/releases', json={
        'tag_name': tag_name, 'name': tag, 'target_commitish': commit,
        'body': notes, 'draft': True, 'prerelease': '-' in tag,
    })).json()


def _release_fertigstellen(c, release, branch, target, patch, digest, draft, progress):
    release_api = API + '/releases/' + str(int(release['id']))
    url = release['upload_url'].split('{', 1)[0]
    if not url.startswith('https://uploads.github.com/'):
        raise ValueError('Ungültige Uploadadresse')
    with Path(target).open('rb') as stream:
        quell_hash = hashlib.file_digest(stream, 'sha256').hexdigest()
    checksum = digest.encode('ascii')
    soll = {
        'FelxiSuite-source.zip': (patch, digest),
        'FelxiSuite-Quellcode.zip': (Path(target), quell_hash),
        'FelxiSuite-source.sha256': (None, hashlib.sha256(checksum).hexdigest()),
    }
    try:
        vorhandene = {asset['name']: asset for asset in release.get('assets', [])}
        for name, (datei, hashwert) in soll.items():
            asset = vorhandene.get(name)
            if asset is not None:
                if release['draft'] and asset.get('state') == 'starter':
                    checked(c.delete(API + '/releases/assets/' + str(int(asset['id']))))
                elif asset.get('digest') == 'sha256:' + hashwert:
                    continue
                else:
                    raise ValueError(f"{name} im vorhandenen Release weicht vom lokalen Paket ab.")
            if not release['draft']:
                raise ValueError(f"{name} fehlt im veröffentlichten Release.")
            if datei is None:
                checked(c.post(url, params={'name': name}, content=checksum,
                               headers={'Content-Type': 'text/plain'}))
            else:
                _zip_hochladen(c, url, name, datei, progress)
        if draft:
            return release

        progress('Veröffentlichung abschließen', 0, 0, '')
        commit = release['target_commitish']
        if not re.fullmatch(r'[0-9a-f]{40}', commit):
            raise ValueError("Der Release-Entwurf verweist nicht auf einen eindeutigen Commit.")
        if release['draft']:
            release = checked(c.patch(release_api, json={'draft': False})).json()
        # Ein Fehlschlag des Branch-Abgleichs lässt das signierte Release
        # über seinen Tag verwendbar. Bei Wiederholung wird es wiedergefunden.
        ref = '/git/refs/heads/' + branch
        aktueller_commit = checked(c.get(API + '/git/ref/heads/' + branch)).json()['object']['sha']
        if aktueller_commit != commit:
            status = checked(c.get(API + f'/compare/{commit}...{aktueller_commit}')).json()['status']
            if status != 'ahead':
                checked(c.patch(API + ref, json={'sha': commit, 'force': False}))
        return release
    except Exception as exc:
        raise RuntimeError(f"Release {release['id']} bleibt für die Wiederaufnahme erhalten. "
                           f"Bitte mit derselben Version und denselben Paketinhalten erneut ausführen. {exc}") from exc


def _zip_hochladen(client, url, name, datei, progress):
    size = datei.stat().st_size
    with datei.open('rb') as stream:
        def chunks():
            sent = 0
            for chunk in iter(lambda: stream.read(65536), b''):
                yield chunk
                sent += len(chunk)
                progress('Release-Datei übertragen', sent, size, name)
        checked(client.post(url, params={'name': name}, content=chunks(),
                            headers={'Content-Type': 'application/zip',
                                     'Content-Length': str(size)}))

def download(token, release, target, progress=lambda *a: None):
    from core.local_updates import MAX_PAKET, inspect
    assets={a['name']:a for a in release['assets']}
    target=Path(target)
    with client(token) as c:
        a=assets['FelxiSuite-source.sha256']
        digest=checked(c.get(API+'/releases/assets/'+str(int(a['id'])),headers={'Accept':'application/octet-stream'})).text.strip()
        if not re.fullmatch(r'[0-9a-fA-F]{64}',digest): raise ValueError('Ungültige SHA-256')
        a=assets['FelxiSuite-source.zip']; h=hashlib.sha256(); size=0
        fd,tmp=tempfile.mkstemp(dir=target.parent,prefix='.felxi-download-')
        try:
            with os.fdopen(fd,'wb') as out, c.stream('GET',API+'/releases/assets/'+str(int(a['id'])),headers={'Accept':'application/octet-stream'}) as response:
                checked(response)
                for chunk in response.iter_bytes():
                    size+=len(chunk)
                    if size>MAX_PAKET: raise ValueError('Update zu groß')
                    h.update(chunk); out.write(chunk); progress('Update herunterladen',size,a.get('size',0),'FelxiSuite-source.zip')
            if h.hexdigest()!=digest.lower(): raise ValueError('SHA-256 stimmt nicht überein')
            manifest = inspect(tmp)
            if version(manifest['version']) != version(release['tag_name']):
                raise ValueError('Paketversion stimmt nicht mit dem GitHub-Release überein')
            os.replace(tmp,target)
        finally:
            Path(tmp).unlink(missing_ok=True)
