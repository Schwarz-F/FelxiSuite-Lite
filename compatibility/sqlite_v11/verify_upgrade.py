"""Verify already-patched legacy installations on synthetic V8/V11 profiles only."""
from contextlib import closing
from pathlib import Path
import argparse,hashlib,json,os,shutil,sqlite3,subprocess,sys,tempfile

PROJECT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(PROJECT))
from core import relational_store,normalized_store,domain_store

SEED={
    'kunden':{'kunden':[{'id':'k1','kundennr':'K-TEST','name':'Fictitious','new_field':{'future':True}}],'new_section':17},
    'belege':{'belege':[{'id':'b1','typ':'Angebot','rechnungsnummer':'A-0001','betrag':119,'future':'keep'}],
              'fortlaufend_R':1,'gutscheine':[{'id':'g1','code':'TEST'}]},
    'artikel':{'artikel':[{'id':'a1','artikelnr':'TEST-A','name':'Fictitious product','future':42}]},
    'personal':{'mitarbeiter':[{'id':'p1','name':'Fictitious person','future':42}],'benutzer':[{'id':'u1'}]},
    'settings':{'option':{'enabled':True,'future':9}},
    'dokumenttypen':{'_version':99,'Rechnung':{'aktiv':True,'native_new':{'engine':'reportlab'}}},
}
def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

def fixture(root,version):
    root.mkdir()
    with closing(sqlite3.connect(root/'sortware.sqlite3')) as c,c:
        c.execute('PRAGMA foreign_keys=ON')
        if version==8:
            relational_store.create_schema(c);normalized_store.create_schema(c);backend=relational_store
        else:
            domain_store.create_schema(c);domain_store.enable_invoice_number_guard(c);backend=domain_store
        c.execute("INSERT INTO meta(name,value) VALUES('relational_schema_version',?) ON CONFLICT(name) DO UPDATE SET value=excluded.value",(str(version),))
        for name,value in SEED.items():backend.write_document(c,name,value,'fixture')
        return c.execute("SELECT type,name,sql FROM sqlite_master ORDER BY type,name").fetchall()

CHILD=r'''
import sys,os,json,sqlite3
from pathlib import Path
from core import storage as S,legacy_sqlite as A
data=Path(sys.argv[1]);version=int(sys.argv[2]);S.setze_datenverzeichnis(data)
assert S.load_kunden()[0]['new_field']=={'future':True}
S.save_kunden([{'id':'k1','kundennr':'K-TEST','name':'Changed'}])
assert S.load_kunden()[0]['new_field']=={'future':True}
assert S.load_document(S.KUNDEN_PATH)['new_section']==17
assert S.load_belege()[0]['betrag']==119
assert S.load_document(S.BELEGE_PATH)['gutscheine'][0]['code']=='TEST'
assert S.load_artikelstamm()[0]['future']==42
assert S._load(S.PERSONAL_PATH,'mitarbeiter')[0]['future']==42
assert S.next_fortlaufend('R','Rechnung')=='R-0002'
S.load_document(S.DOKTYPEN_PATH)
S.save_document(S.DOKTYPEN_PATH,{'_version':1,'Rechnung':{'aktiv':False}})
assert S.load_document(S.DOKTYPEN_PATH)=={'_version':99,'Rechnung':{'aktiv':False,'native_new':{'engine':'reportlab'}}}
with A.open_json(S.SETTINGS_PATH) as f:assert json.load(f)['option']['future']==9
with A.open_json(S.SETTINGS_PATH,'w',encoding='utf-8') as f:json.dump({'option':{'enabled':False}},f)
assert S.load_document(S.SETTINGS_PATH)['option']=={'enabled':False,'future':9}
stale=S.load_kunden()
backend=__import__('core.legacy_sqlite.relational_store' if version==8 else 'core.legacy_sqlite.domain_store',fromlist=['read_document'])
with sqlite3.connect(data/A.DB_NAME) as c:
    c.execute('PRAGMA foreign_keys=ON');backend.write_collection(c,'kunden','kunden',[{'id':'k1','kundennr':'K-TEST','name':'External change','future':10}],'fixture')
try:S.save_kunden(stale)
except A.CompatibilityError:pass
else:raise AssertionError('stale write accepted')
assert S.load_kunden()[0]['name']=='External change'
os.environ['SORTWARE_SQLITE_READONLY']='1'
try:S.save_kunden(S.load_kunden())
except A.CompatibilityError:pass
else:raise AssertionError('readonly write accepted')
os.environ.pop('SORTWARE_SQLITE_READONLY')
assert not list(data.glob('*.json'))
S.setze_datenverzeichnis(data/'json-fallback')
S.save_kunden([{'name':'Fictitious JSON fallback'}]);assert S.load_kunden()==[{'name':'Fictitious JSON fallback'}]
assert Path(S.KUNDEN_PATH).is_file()
S.setze_datenverzeichnis(data);assert S.load_kunden()[0]['name']=='External change'
with sqlite3.connect(data/A.DB_NAME) as c:c.execute("UPDATE meta SET value='999' WHERE name='relational_schema_version'")
try:S.load_kunden()
except A.CompatibilityError:pass
else:raise AssertionError('unknown schema accepted')
with sqlite3.connect(data/A.DB_NAME) as c:c.execute("UPDATE meta SET value=? WHERE name='relational_schema_version'",(str(version),))
print('PASS schema',version)
'''
COUNTER="import sys;from core import storage as S;S.setze_datenverzeichnis(sys.argv[1]);print(','.join(S.next_fortlaufend('PAR') for _ in range(10)))"

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--old-project',required=True,type=Path)
    parser.add_argument('--bundle',required=True,type=Path)
    args=parser.parse_args();source=args.old_project.resolve();bundle=args.bundle.resolve()
    manifest=json.loads((bundle/'manifest.json').read_text(encoding='utf-8'))
    assert manifest['schema']==11 and manifest['supported_schemas']==[8,11]
    for name,e in manifest['files'].items():assert sha(bundle/'payload'/name)==e['after']
    with tempfile.TemporaryDirectory(prefix='legacy-v11-acceptance-') as tmp:
        root=Path(tmp);target=root/'old';target.mkdir();home=root/'home';home.mkdir()
        shutil.copytree(source/'core',target/'core',ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
        before=sha(target/'core/storage.py')
        env=dict(os.environ,PYTHONPATH=str(target),PYTHONDONTWRITEBYTECODE='1',USERPROFILE=str(home),HOME=str(home))
        env.pop('SORTWARE_SQLITE_READONLY',None)
        def run(code,*arguments):
            r=subprocess.run([sys.executable,'-B','-c',code,*map(str,arguments)],cwd=target,env=env,capture_output=True,text=True,timeout=60)
            assert r.returncode==0,r.stdout+r.stderr
            return r.stdout
        command=[sys.executable,'-B',str(bundle/'install_patch.py'),'--project',str(target)]
        subprocess.run(command,check=True,capture_output=True,env=env)
        assert not (target/'compat_backups').exists()
        result=subprocess.run(command+['--apply'],capture_output=True,env=env)
        assert result.returncode==0,(result.stdout,result.stderr)
        assert sha(target/'core/storage.py')==before
        for name,e in manifest['files'].items():
            assert sha(target/name)==e['after']
            if e['before'] and e['before']!=e['after']:
                backups=list((target/'compat_backups').glob('*/'+name))
                assert len(backups)==1 and sha(backups[0])==e['before']
        result=subprocess.run(command+['--apply'],capture_output=True,env=env)
        assert result.returncode==0,(result.stdout,result.stderr)
        assert len(list((target/'compat_backups').iterdir()))==1
        for version in (8,11):
            data=root/f'data-{version}';schema=fixture(data,version)
            print(run(CHILD,data,version).strip())
            workers=[subprocess.Popen([sys.executable,'-B','-c',COUNTER,str(data)],cwd=target,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True) for _ in range(4)]
            numbers=[]
            for w in workers:
                out,err=w.communicate(timeout=50)
                assert w.returncode==0,err
                numbers.extend(out.strip().split(','))
            assert sorted(numbers)==[f'PAR-{n:04d}' for n in range(1,41)]
            with closing(sqlite3.connect(data/'sortware.sqlite3')) as c,c:
                assert c.execute('PRAGMA integrity_check').fetchone()==('ok',)
                assert c.execute('PRAGMA foreign_key_check').fetchall()==[]
                assert c.execute("SELECT value FROM meta WHERE name='relational_schema_version'").fetchone()==(str(version),)
                assert c.execute("SELECT type,name,sql FROM sqlite_master ORDER BY type,name").fetchall()==schema
                backend=relational_store if version==8 else domain_store
                assert backend.read_document(c,'belege')['fortlaufend_PAR']==40
            print('PASS 40 unique numbers; unchanged schema and integrity',version)
        changed=target/'core/legacy_sqlite/__init__.py'
        changed.write_text('# independently edited\n',encoding='utf-8')
        result=subprocess.run(command+['--apply'],capture_output=True,env=env)
        assert result.returncode!=0 and changed.read_text(encoding='utf-8')=='# independently edited\n'
        print('PASS installer backup/idempotence/modified source refusal',source.name)

if __name__=='__main__':main()

