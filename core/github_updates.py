"""Private GitHub releases; source packages only, no user data."""
import hashlib
import json
import re
import zipfile
from pathlib import Path
import httpx

ROOT = Path(__file__).resolve().parents[1]
REPO = 'Schwarz-F/FelxiSuite-Lite'
API = 'https://api.github.com/repos/' + REPO
VERSION = '0.2.9'
DIRS = set('application assets bon compatibility core documents domain integrations pdfs pos repositories services tabs ui wws'.split())

def pending_notes():
    from PySide6.QtCore import QSettings
    prefs = QSettings('FelxiSuite','Updates')
    entries = prefs.value('pending_patch_notes', [], type=list)
    if not prefs.value('notes_022_published', False, type=bool):
        base = '0.2.2: Versionsanzeige in Startbildschirm und Anmeldung; Patch Notes vor Installation und Release-Vorbelegung; gemeinsame Stammdaten-Rahmen; Bearbeiter im Dokumenteditor und Standard-Druckkopf. Altstruktur wird gesichert statt gelöscht. Positionsdatum und vollständige Designer-Parität noch offen.'
        if base not in entries: entries.insert(0,base)
    return '\n\n'.join(entries)

def mark_notes_published():
    from PySide6.QtCore import QSettings
    prefs = QSettings('FelxiSuite','Updates')
    prefs.setValue('pending_patch_notes', [])
    prefs.setValue('notes_022_published', True)
    prefs.sync()

def version(value):
    m = re.fullmatch(r'v?(\d+)\.(\d+)\.(\d+)(?:-beta\.(\d+))?', value)
    if not m:
        raise ValueError('Version: X.Y.Z oder X.Y.Z-beta.N')
    a,b,c,d = m.groups()
    return int(a),int(b),int(c),int(d) if d else float('inf')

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
    return (len(p.parts)==1 and (p.suffix=='.py' or p.name=='requirements.txt')) or (p.parts[0] in DIRS and not any(x.startswith('.') or x=='__pycache__' for x in p.parts) and p.suffix.lower() in {'.py','.png','.ico','.svg','.jpg','.jpeg','.json','.html','.css','.js','.ttf','.otf','.docx','.md','.txt','.sql','.qss','.xml','.pdf','.woff','.woff2','.gif','.webp','.yaml','.yml'})

def package(target, tag, progress=lambda *a: None, notes=''):
    version(tag)
    with zipfile.ZipFile(target,'w',zipfile.ZIP_DEFLATED) as z:
        candidates = [p for p in ROOT.rglob('*') if p.is_file() and not p.is_symlink() and allowed(p.relative_to(ROOT))]
        for i,p in enumerate(candidates,1):
            progress('Paket erstellen', i, len(candidates), p.relative_to(ROOT).as_posix())
            rel=p.relative_to(ROOT)
            if p.is_file() and not p.is_symlink() and allowed(rel):
                if rel.as_posix()=='core/github_updates.py':
                    z.writestr(str(rel),p.read_text().replace(f"VERSION = '{VERSION}'",f"VERSION = '{tag.lstrip('v')}'",1))
                else: z.write(p,rel.as_posix())
    with zipfile.ZipFile(target,'a') as z:
        files={n:hashlib.sha256(z.read(n)).hexdigest() for n in z.namelist()}
        z.writestr('felxisuite-update.json',json.dumps(dict(product='FelxiSuite-Lite',version=tag.lstrip('v'),minimum_version='0.2.1',files=files,notes=notes)))
    return hashlib.sha256(Path(target).read_bytes()).hexdigest()

def publish(token, tag, notes, target, draft=False, progress=lambda *a: None):
    if not token: raise ValueError('Persönlicher GitHub-Schreibtoken fehlt')
    digest=package(target,tag,progress,notes)
    progress("GitHub verbinden",0,0,"")
    with client(token) as c:
        repo=checked(c.get(API)).json()
        branch=repo['default_branch']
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
        checked(c.patch(API+'/git/refs/heads/'+branch,json={'sha':commit,'force':False}))
        progress('Release erstellen',0,0,'')
        r=checked(c.post(API+'/releases',json={'tag_name':'v'+tag.lstrip('v'),'name':tag,'target_commitish':commit,'body':notes,'draft':True,'prerelease':'-beta.' in tag})).json()
        url=r['upload_url'].split('{')[0]
        if not url.startswith('https://uploads.github.com/'): raise ValueError('Ungültige Uploadadresse')
        for name,data,typ in [('FelxiSuite-source.zip',Path(target).read_bytes(),'application/zip'),('FelxiSuite-source.sha256',digest.encode(),'text/plain')]:
            def chunks():
                for offset in range(0,len(data),65536):
                    yield data[offset:offset+65536]
                    progress('Release-Datei übertragen',min(offset+65536,len(data)),len(data),name)
            checked(c.post(url,params={'name':name},content=chunks(),headers={'Content-Type':typ,'Content-Length':str(len(data))}))
        progress('Veröffentlichung abschließen',0,0,'')
        if not draft: r=checked(c.patch(API+'/releases/'+str(r['id']),json={'draft':False})).json()
        return r

def download(token, release, target, progress=lambda *a: None):
    assets={a['name']:a for a in release['assets']}
    with client(token) as c:
        def get(name):
            a=assets[name]
            return checked(c.get(API+'/releases/assets/'+str(int(a['id'])),headers={'Accept':'application/octet-stream'})).content
        digest=get('FelxiSuite-source.sha256').decode().strip()
        a=assets['FelxiSuite-source.zip']; data=bytearray()
        with c.stream('GET',API+'/releases/assets/'+str(int(a['id'])),headers={'Accept':'application/octet-stream'}) as response:
            checked(response)
            for chunk in response.iter_bytes():
                data.extend(chunk); progress('Update herunterladen',len(data),a.get('size',0),'FelxiSuite-source.zip')
    progress('Prüfsumme überprüfen',0,0,'')
    if hashlib.sha256(data).hexdigest()!=digest: raise ValueError('SHA-256 stimmt nicht überein')
    Path(target).write_bytes(data)
