"""Exercise the generated legacy overlay against disposable SQLite-v8 data."""
from pathlib import Path
from contextlib import closing
import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile

PROJECT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT))
from core import relational_store, normalized_store


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bundle', type=Path, default=PROJECT/'output/kompatibilitaet/sqlite_v11_patch')
    parser.add_argument('--old-project', type=Path)
    args = parser.parse_args()
    bundle = args.bundle.resolve()
    manifest = json.loads((bundle/'manifest.json').read_text(encoding='utf-8'))
    for relative, entry in manifest['files'].items():
        assert hashlib.sha256((bundle/'payload'/relative).read_bytes()).hexdigest() == entry['after']
    (PROJECT/'output').mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='sqlite_compat_', dir=PROJECT/'output') as temp:
        root = Path(temp)
        old = root/'old'
        shutil.copytree(bundle/'payload', old)
        (old/'core/__init__.py').touch()
        (old/'documents/__init__.py').touch()
        env = dict(os.environ, PYTHONPATH=str(old), PYTHONDONTWRITEBYTECODE='1')
        env.pop('SORTWARE_SQLITE_READONLY', None)
        def run(code, *arguments):
            result = subprocess.run([sys.executable, '-c', code, *map(str, arguments)], cwd=old,
                                    env=env, text=True, capture_output=True)
            assert result.returncode == 0, result.stdout + result.stderr
            return result.stdout

        data = root/'data'
        data.mkdir()
        dbpath = data/'sortware.sqlite3'
        with closing(sqlite3.connect(dbpath)) as conn, conn:
            conn.execute('PRAGMA foreign_keys=ON')
            conn.execute('CREATE TABLE meta(name TEXT PRIMARY KEY,value TEXT NOT NULL)')
            conn.execute("INSERT INTO meta VALUES('relational_schema_version','8')")
            relational_store.create_schema(conn)
            normalized_store.create_schema(conn)
            for name, value in {
                'kunden': {'kunden': [{'id':'k1','name':'Alt','new_field':{'future':True}}], 'new_section':17},
                'belege': {'belege':[{'id':'b1','rechnungsnummer':'R-0001','betrag':119,'future':'keep'}],
                           'fortlaufend_R':1, 'gutscheine':[{'id':'g1','code':'TEST'}]},
                'personal': {'mitarbeiter':[{'id':'p1','name':'Person','future':42}], 'benutzer':[{'id':'u1'}]},
                'settings': {'option':{'enabled':True,'future':9}},
                'dokumenttypen': {'_version':99,'Rechnung':{'aktiv':True,'native_new':{'engine':'reportlab'}}},
            }.items():
                relational_store.write_document(conn, name, value, 'test')
        checks = run(r'''
import sys, os, json, sqlite3
from pathlib import Path
from core import storage as S, legacy_sqlite as A, doktypen
data=Path(sys.argv[1]);S.setze_datenverzeichnis(data)
assert S.load_kunden()[0]['new_field']['future'] is True
S.save_kunden([{'id':'k1','name':'Geändert'}])
assert S.load_kunden()[0]['new_field']=={'future':True}
assert S.load_document(S.KUNDEN_PATH)['new_section']==17
assert S.load_belege()[0]['betrag']==119
assert S.next_fortlaufend('R', 'Rechnung')=='R-0002'
assert S.load_document(S.BELEGE_PATH)['gutscheine'][0]['code']=='TEST'
assert S._load(S.PERSONAL_PATH,'mitarbeiter')[0]['future']==42
types=doktypen.load_doktypen()
assert '_version' not in types and types['Rechnung']['native_new']['engine']=='reportlab'
doktypen.save_doktypen({'Rechnung':{'aktiv':False}})
types=S.load_document(S.DOKTYPEN_PATH)
assert types['_version']==99 and types['Rechnung']['native_new']['engine']=='reportlab'
with A.open_json(S.SETTINGS_PATH,encoding='utf-8') as f: settings=json.load(f)
with A.open_json(S.SETTINGS_PATH,'w',encoding='utf-8') as f: json.dump({'option':{'enabled':False}},f)
assert S.load_document(S.SETTINGS_PATH)['option']=={'enabled':False,'future':9}
stale=S.load_kunden()
with sqlite3.connect(data/A.DB_NAME) as c:
    c.execute('PRAGMA foreign_keys=ON')
    A.store.write_collection(c,'kunden','kunden',[{'id':'k1','name':'Extern','future':10}],'test')
try:S.save_kunden(stale)
except A.CompatibilityError:pass
else:raise AssertionError('Stale write accepted')
assert S.load_kunden()[0]['name']=='Extern'
with A.open_json(S.SETTINGS_PATH) as f: settings=json.load(f)
with sqlite3.connect(data/A.DB_NAME) as c:
    c.execute('PRAGMA foreign_keys=ON')
    A.store.replace_object_field(c,'settings','option',{'enabled':True,'future':11},'test')
try:
    with A.open_json(S.SETTINGS_PATH,'w') as f:json.dump(settings,f)
except A.CompatibilityError:pass
else:raise AssertionError('Virtual open refreshed stale snapshot')
os.environ['SORTWARE_SQLITE_READONLY']='1'
try:S.save_kunden(S.load_kunden())
except A.CompatibilityError:pass
else:raise AssertionError('Readonly accepted write')
os.environ.pop('SORTWARE_SQLITE_READONLY')
assert not list(data.glob('*.json'))
S.setze_datenverzeichnis(data/'json_fallback')
S.save_kunden([{'name':'JSON'}]);assert S.load_kunden()==[{'name':'JSON'}]
assert Path(S.KUNDEN_PATH).is_file() and not (Path(S.data_dir())/A.DB_NAME).exists()
S.setze_datenverzeichnis(data);assert S.load_kunden()[0]['name']=='Extern'
with sqlite3.connect(data/A.DB_NAME) as c:c.execute("UPDATE meta SET value='999' WHERE name='relational_schema_version'")
try:S.load_kunden()
except A.CompatibilityError:pass
else:raise AssertionError('Unsupported schema accepted')
with sqlite3.connect(data/A.DB_NAME) as c:c.execute("UPDATE meta SET value='8' WHERE name='relational_schema_version'")
print('PASS: normalized read/write, field preservation, counters, types, JSON I/O, conflict detection, readonly, JSON fallback, directory switch, schema guard')
''', data)
        print(checks.strip())
        # Independent processes reserve numbers using BEGIN IMMEDIATE.
        code = "from core import storage as S;import sys;S.setze_datenverzeichnis(sys.argv[1]);print(','.join(S.next_fortlaufend('PAR') for _ in range(10)))"
        workers = [subprocess.Popen([sys.executable,'-c',code,str(data)],cwd=old,env=env,
                                    text=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE) for _ in range(4)]
        numbers = []
        for worker in workers:
            stdout, stderr = worker.communicate(timeout=45)
            assert worker.returncode == 0, stderr
            numbers.extend(stdout.strip().split(','))
        assert len(numbers) == len(set(numbers)) == 40
        assert sorted(numbers) == [f'PAR-{n:04d}' for n in range(1,41)]
        with closing(sqlite3.connect(dbpath)) as conn, conn:
            assert conn.execute('PRAGMA integrity_check').fetchone() == ('ok',)
            assert conn.execute('PRAGMA foreign_key_check').fetchall() == []
            assert relational_store.read_document(conn,'belege')['fortlaufend_PAR']==40
        print('PASS: 40 unique numbers from 4 processes; integrity and foreign keys')
        if args.old_project:
            target = root/'install_target'
            target.mkdir()
            for relative, entry in manifest['files'].items():
                if entry['before']:
                    dest=target/relative;dest.parent.mkdir(parents=True,exist_ok=True)
                    shutil.copy2(args.old_project/relative,dest)
            command=[sys.executable,str(bundle/'install_patch.py'),'--project',str(target)]
            subprocess.run(command,check=True,capture_output=True)
            assert not (target/'compat_backups').exists()
            original=(target/'core/storage.py').read_bytes()
            subprocess.run(command+['--apply'],check=True,capture_output=True)
            assert next((target/'compat_backups').glob('*/core/storage.py')).read_bytes()==original
            subprocess.run(command,check=True,capture_output=True)
            (target/'core/storage.py').write_text('changed',encoding='utf-8')
            result=subprocess.run(command+['--apply'],capture_output=True)
            assert result.returncode != 0 and (target/'core/storage.py').read_text()=='changed'
            print('PASS: installer dry run, apply, code backup, idempotence, divergent-source rejection')


if __name__ == '__main__':
    main()
