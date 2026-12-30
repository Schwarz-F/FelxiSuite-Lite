"""Pure isolated tests of the shipped compatibility adapter, no database.initialize."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import importlib.util
import json,sqlite3,sys
from pathlib import Path
import pytest
from core import relational_store,normalized_store,compact_store,domain_store

PROJECT=Path(__file__).resolve().parents[2]

@pytest.fixture
def adapter(tmp_path,monkeypatch):
    pkg=tmp_path/'adapter';pkg.mkdir()
    name='compat_adapter_test_'+tmp_path.name.replace('-','_')
    (pkg/'__init__.py').write_text((Path(__file__).parent/'core/legacy_sqlite/__init__.py').read_text(encoding='utf-8'),encoding='utf-8')
    for module in ('relational_store','normalized_store','compact_store','domain_store'):
        text=(PROJECT/'core'/f'{module}.py').read_text(encoding='utf-8').replace('from core import normalized_store as normalized','from . import normalized_store as normalized').replace('from core import compact_store as codec','from . import compact_store as codec').replace('from core.relational_store import','from .relational_store import')
        (pkg/f'{module}.py').write_text(text,encoding='utf-8')
    spec=importlib.util.spec_from_file_location(name,pkg/'__init__.py',submodule_search_locations=[str(pkg)])
    result=importlib.util.module_from_spec(spec);sys.modules[name]=result;spec.loader.exec_module(result)
    yield result
    for n in list(sys.modules):
        if n==name or n.startswith(name+'.'):sys.modules.pop(n,None)


def fixture(root,version,migrated=False):
    root.mkdir();db=root/'sortware.sqlite3'
    with closing(sqlite3.connect(db)) as conn,conn:
        conn.execute('PRAGMA foreign_keys=ON')
        if version==8:
            relational_store.create_schema(conn);normalized_store.create_schema(conn);store=relational_store
        else:
            if migrated:
                compact_store.create_schema(conn)
                for table in ('business_record_keys','invoice_lines','invoice_payments','business_records','business_sections'):conn.execute('DROP TABLE '+table)
            domain_store.create_schema(conn);domain_store.enable_invoice_number_guard(conn);store=domain_store
        conn.execute("INSERT INTO meta VALUES('relational_schema_version',?)",(str(version),))
        store.write_document(conn,'kunden',{'kunden':[{'id':'k1','name':'Alt','future':{'flag':True,'large':'x'*1500}}],'other':17},'test')
        store.write_document(conn,'dokumenttypen',{'_version':99,'Rechnung':{'native':{'engine':'reportlab'},'aktiv':True}},'test')
        store.write_document(conn,'belege',{'fortlaufend_PAR':0,'belege':[{'id':'r1','rechnungsnummer':'R-1','typ':'Rechnung','future':True,'positionen':[{'id':'pos1','beschreibung':'Alt','menge':1,'einzelpreis':5,'gesamt':5}]},{'id':'signed','rechnungsnummer':'POS-1','typ':'Kassenbon','tse':{'simuliert':True,'signatur':'synthetisch'}}]},'test')
        store.write_document(conn,'settings',{'nullfield':None,'ambiguous':[{'name':'one','future':3}]},'test')
    return db,store


@pytest.mark.parametrize('version,migrated',[(8,False),(11,False),(11,True)])
def test_read_write_known_schema(adapter,tmp_path,monkeypatch,version,migrated):
    root=tmp_path/'data';db,store=fixture(root,version,migrated);monkeypatch.setattr(adapter,'_root',lambda:root)
    tse=root/'tse_simulation.sqlite3';tse.write_bytes(b'isolated untouched TSE sentinel')
    path=root/'kunden.json';belege=root/'belege.json';types=root/'dokumenttypen.json';settings=root/'settings.json'
    with closing(sqlite3.connect(db)) as c:before=adapter._schema_signature(c)
    with pytest.raises(adapter.CompatibilityError):adapter.save(path,'kunden',[{'id':'k1','name':'unread'}])
    assert adapter.load(path,'kunden')[0]['future']['flag']
    adapter.save(path,'kunden',[{'id':'k1','name':'Neu'}]);assert adapter.load_document(path)['other']==17
    assert adapter.load(path,'kunden')[0]['future']['large']=='x'*1500
    adapter.save(path,'kunden',[{'uuid':'k1','name':'Alias'}]);assert adapter.load(path,'kunden')[0]['future']['flag']
    with pytest.raises(adapter.CompatibilityError):adapter.save(path,'kunden',[{'id':'one','uuid':'k1','name':'Kollision'}])
    with pytest.raises(adapter.CompatibilityError):adapter.save(path,'kunden',[{'id':'k1','name':'A'},{'uuid':'k1','name':'B'}])

    adapter.load_document(types);adapter.save_document(types,{'_version':1,'Rechnung':{'aktiv':False}})
    assert adapter.load_document(types)=={'_version':99,'Rechnung':{'native':{'engine':'reportlab'},'aktiv':False}}
    assert adapter.load_document(settings)['nullfield'] is None
    with pytest.raises(adapter.CompatibilityError):adapter.save(settings,'nullfield','unread')
    adapter.load(settings,'ambiguous')
    with pytest.raises(adapter.CompatibilityError):adapter.save(settings,'ambiguous',[{'name':'changed'}])
    assert adapter.load(settings,'ambiguous')[0]['future']==3
    rows=adapter.load(belege,'belege');updated=[{'id':'r1','positionen':[{'id':'pos1','menge':2,'gesamt':10}]},rows[1]]
    adapter.save(belege,'belege',updated)
    assert adapter.load(belege,'belege')[0]['positionen'][0]['beschreibung']=='Alt'
    rows=adapter.load(belege,'belege')
    with pytest.raises(adapter.CompatibilityError):adapter.save(belege,'belege',[rows[0]])
    assert adapter.load(belege,'belege')[1]['tse']['signatur']=='synthetisch'
    # Concurrent incompatible edit must not be overwritten by the old UI.
    adapter.load(path,'kunden')
    with closing(sqlite3.connect(db)) as c,c:
        c.execute('PRAGMA foreign_keys=ON');store.write_collection(c,'kunden','kunden',[{'id':'k1','name':'Extern','future':{'flag':True}}],'other')
    with pytest.raises(adapter.CompatibilityError):adapter.save(path,'kunden',[{'id':'k1','name':'stale'}])
    assert adapter.load(path,'kunden')[0]['name']=='Extern'
    # Four independent writers use BEGIN IMMEDIATE and exact read-before-write.
    def counters(_):
        out=[]
        for i in range(5):
            with adapter.transaction(write=True):
                n=adapter.load(belege,'fortlaufend_PAR',0)+1
                adapter.save(belege,'fortlaufend_PAR',n);out.append(n)
        return out
    with ThreadPoolExecutor(max_workers=4) as pool:nums=[n for group in pool.map(counters,range(4)) for n in group]
    assert sorted(nums)==list(range(1,21))
    # Failed outer transaction never publishes saved state or partial rows.
    with pytest.raises(RuntimeError):
        with adapter.transaction(write=True):
            adapter.load(belege,'fortlaufend_PAR');adapter.save(belege,'fortlaufend_PAR',21);raise RuntimeError('rollback')
    assert adapter.load(belege,'fortlaufend_PAR')==20
    monkeypatch.setenv('SORTWARE_SQLITE_READONLY','1')
    with pytest.raises(adapter.CompatibilityError):adapter.save(belege,'fortlaufend_PAR',22)
    with closing(sqlite3.connect(db)) as c:
        assert adapter._schema_signature(c)==before
        assert c.execute("SELECT value FROM meta WHERE name='relational_schema_version'").fetchone()==(str(version),)
        assert c.execute('PRAGMA integrity_check').fetchone()==('ok',)
        assert c.execute('PRAGMA foreign_key_check').fetchall()==[]
        if version==11:
            assert c.execute("SELECT quantity,line_total_cents FROM document_lines").fetchall()==[('2',1000)]
    assert tse.read_bytes()==b'isolated untouched TSE sentinel'
    assert not list(root.glob('*.json'))


def test_unknown_or_modified_schema_no_fallback(adapter,tmp_path,monkeypatch):
    root=tmp_path/'data';db,_=fixture(root,11);monkeypatch.setattr(adapter,'_root',lambda:root);path=root/'kunden.json'
    with closing(sqlite3.connect(db)) as c,c:c.execute('DROP TRIGGER tr_v11_invoice_update')
    with pytest.raises(adapter.CompatibilityError):adapter.load(path,'kunden')
    with pytest.raises(adapter.CompatibilityError):adapter.save(path,'kunden',[])
    assert not path.exists()
    with closing(sqlite3.connect(db)) as c,c:c.execute("UPDATE meta SET value='12' WHERE name='relational_schema_version'")
    with pytest.raises(adapter.CompatibilityError):adapter.load(path,'kunden')
    assert not path.exists()
