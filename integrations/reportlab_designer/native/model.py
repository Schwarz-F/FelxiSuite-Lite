"""Native, reversible Bearbeitung des ReportLab-JSON-Layouts."""
from __future__ import annotations

import copy
import html
import re
import uuid
from PySide6.QtCore import QObject, Signal

from .session import NativeSession, _check
from ..vendor.app.registry import registry
from ..vendor.sortware_library import BLOCKED_ELEMENTS

_ZONES = ("story","all","first","later")
_CLAUSE_ID = re.compile(r"^sortware-entwurfsklausel-[0-9a-f]{32}$")
_SECTION = re.compile(r"^\s*§\s*[0-9]+(?:[.:])?\s*")
_SIGNATURE = re.compile(r"^(?:unterschriften?|unterzeichnung|signaturen?)$", re.I)
_FIELD = re.compile(r"\{\{\s*custom\.vertrag\.([a-z_]+)\s*\}\}")


def _zone(zone):
    zone = str(zone or "story").replace("decorations.", "").replace("decoration.", "")
    if zone == "deco":
        zone = "all"
    if zone not in _ZONES:
        raise ValueError("Unbekannter Dokumentbereich.")
    return zone


def _root_list(spec, zone):
    zone = _zone(zone)
    return spec.setdefault("story",[]) if zone == "story" else spec.setdefault("decorations",{}).setdefault(zone,[])


def _walk(nodes, zone, parent=None):
    for index,node in enumerate(nodes):
        yield node,zone,parent,index,nodes
        yield from _walk(node.get("children") or [], zone, node.get("id"))


def _all(spec):
    for zone in _ZONES:
        yield from _walk(_root_list(spec, zone),zone)


def _hit(spec, ident):
    return next((entry for entry in _all(spec) if entry[0].get("id") == ident),None)


def _ensure_ids(spec):
    seen=set()
    for node,*_ in _all(spec):
        ident=node.get("id")
        if not isinstance(ident,str) or not ident or ident in seen:
            ident="n-"+uuid.uuid4().hex
            node["id"]=ident
        seen.add(ident)


def _clause(node):
    return bool(node and node.get("type") == "keep_together" and node.get("props",{}).get("sortwareContractClause") is True
                and _CLAUSE_ID.fullmatch(node.get("id","")))


def _parent_clause(spec, ident):
    return next((node for node in spec.get("story", []) if _clause(node) and ident != node["id"]
                 and str(ident).startswith(node["id"]+"-")), None)


def _paragraphs(text):
    return [p for p in re.split(r"\n[ \t]*\n+",str(text or "")) if p.strip()]


def _signature(node):
    text = _SECTION.sub("",str(node.get("props",{}).get("text","")))
    normalized = re.sub(r"<[^>]*>","",text).strip().rstrip(":")
    return node.get("type") == "signature_block" or (node.get("type") == "heading"
           and (node.get("props",{}).get("vertragUnterschrift") is True or _SIGNATURE.fullmatch(normalized)))


def _renumber(spec, host):
    if not (host.get("contractClauses") or any(_clause(n) for n in spec.get("story",[]))):
        return
    number=1
    root_heading_seen=False
    for node,*_ in _walk(spec.get("story",[]),"story"):
        if node.get("type") != "heading":
            continue
        props=node.setdefault("props",{})
        text=props.get("text")
        if not isinstance(text,str):
            continue
        title=_SECTION.sub("",text)
        managed = _parent_clause(spec,node.get("id")) is not None and node.get("id","").endswith("-titel")
        if not managed and props.get("toc", True):
            try:
                root_heading_seen |= int(props.get("level",0)) == 0
            except (TypeError, ValueError):
                pass
        if managed:
            # ReportLab erlaubt keine erste Outline auf Ebene 1. Beim
            # Verschieben einer Klausel vor den Titel bleibt das PDF gültig.
            props["level"] = 1 if root_heading_seen else 0
        if _signature(node) and not managed:
            props["text"]=title
        elif managed or props.get("vertragAbschnitt") is True or _SECTION.search(text):
            props["text"]=f"§ {number}  {title}"
            number+=1


def _descriptors(zone="story"):
    cat = registry()
    key = "elements" if zone == "story" else "decorations"
    return {entry["type"]: entry for entry in cat[key]}


def _element_zone(spec, zone, parent_id=None):
    """Children of a Word band are flowables, even on a decoration layer."""
    while parent_id:
        hit = _hit(spec, parent_id)
        if not hit:
            break
        if hit[0].get("type") == "word_band":
            return "story"
        parent_id = hit[2]
    return "story" if zone == "story" else "all"


def _make_node(kind, zone="story"):
    desc = _descriptors(zone).get(kind)
    if not desc or kind in BLOCKED_ELEMENTS:
        raise ValueError("Dieser Elementtyp ist in diesem Dokumentbereich nicht verfügbar.")
    props={p["key"]:copy.deepcopy(p["default"]) for p in desc["props"]
           if p.get("default") is not None and p.get("default") != "" and p["key"] not in ("python","expression","imports")}
    props.update(copy.deepcopy(desc.get("defaults",{}).get("props",{})))
    return {"id":"n-"+uuid.uuid4().hex,"type":kind,"props":props,"children":[]}


class NativeModel(QObject):
    """Einzelne autorisierte Dokumentinstanz, inklusive atomarem Undo/Redo."""

    changed = Signal()
    selection_changed = Signal(str)
    saved = Signal()
    dirty_changed = Signal(bool)

    def __init__(self, session, parent=None):
        super().__init__(parent)
        if not isinstance(session, NativeSession):
            raise TypeError("NativeSession erforderlich.")
        self.session = session
        self.spec = copy.deepcopy(session.spec)
        _ensure_ids(self.spec)
        self.selected_id = ""
        self._baseline = copy.deepcopy(self.spec)
        self._undo=[]
        self._redo=[]

    @property
    def dirty(self):
        return self.spec != self._baseline

    @property
    def can_undo(self):
        return bool(self._undo)

    @property
    def can_redo(self):
        return bool(self._redo)

    @property
    def selected_zone(self):
        location=self.location()
        return location[0] if location else "story"

    def select(self, id):
        new=str(id or "")
        if new and not _hit(self.spec,new):
            new=""
        if new != self.selected_id:
            self.selected_id=new
            self.selection_changed.emit(new)
        return new

    def node(self, node_id=None):
        hit=_hit(self.spec,node_id or self.selected_id)
        return hit[0] if hit else None

    def location(self,node_id=None):
        hit=_hit(self.spec,node_id or self.selected_id)
        return (hit[1],hit[2],hit[3]) if hit else None

    def iter_nodes(self):
        """(node, zone, parent_id, index), in derselben Reihenfolge wie PDF-Story."""
        for node,zone,parent,index,_ in _all(self.spec):
            yield node,zone,parent,index

    def _emit(self, old_dirty, old_selected):
        if self.selected_id and not _hit(self.spec,self.selected_id):
            self.selected_id=""
        self.changed.emit()
        if self.selected_id != old_selected:
            self.selection_changed.emit(self.selected_id)
        if self.dirty != old_dirty:
            self.dirty_changed.emit(self.dirty)

    def _commit(self, candidate, label, selection=None):
        _ensure_ids(candidate)
        _renumber(candidate, self.session.host)
        _check(candidate)
        if candidate == self.spec:
            if selection is not None: self.select(selection)
            return False
        previous_dirty,previous_selected=self.dirty,self.selected_id
        self._undo.append((copy.deepcopy(self.spec),self.selected_id,str(label)))
        if len(self._undo)>50:
            del self._undo[0]
        self._redo.clear()
        self.spec=candidate
        if selection is not None:
            self.selected_id=selection
        self._emit(previous_dirty,previous_selected)
        return True

    def edit_document(self, mutator, label="Bearbeiten"):
        candidate=copy.deepcopy(self.spec)
        result=mutator(candidate)
        if isinstance(result,dict) and result is not candidate and "page" in result and "story" in result:
            candidate=copy.deepcopy(result)
        return self._commit(candidate,label)

    def _target(self, spec, zone, parent_id=None):
        zone=_zone(zone)
        if self.session.mode == "output" and zone == "story":
            raise ValueError("Der Dokumentinhalt wird aus der Dokumentvorlage übernommen; Ausgabeformate bearbeiten nur den Seitenkopf.")
        if parent_id:
            hit=_hit(spec,parent_id)
            if not hit or hit[1] != zone:
                raise ValueError("Zielelement nicht gefunden.")
            desc=_descriptors(_element_zone(spec,zone,hit[2])).get(hit[0].get("type"),{})
            if desc.get("children") != "block" and hit[0].get("type") != "word_band":
                raise ValueError("Dieses Element kann keine Unterelemente aufnehmen.")
            if _clause(hit[0]) or _parent_clause(spec,parent_id):
                raise ValueError("Vertragsklauseln werden als zusammengehöriger Block bearbeitet.")
            return hit[0].setdefault("children",[])
        return _root_list(spec,zone)

    def add_element(self, type, zone="story", parent_id=None,index=None):
        if type == "contract_clause":
            return self.add_contract_clause(index=index)
        zone=_zone(zone)
        if type == "document_header":
            for node, *_ in _all(self.spec):
                if node["type"] == type:
                    return self.select(node["id"])
            zone,parent_id="all",None
        candidate=copy.deepcopy(self.spec)
        target=self._target(candidate,zone,parent_id)
        node=_make_node(type,_element_zone(candidate,zone,parent_id))
        if getattr(self.session,"central_design",False) and type=="document_header":
            node["props"].pop("details_text",None)
        target.insert(len(target) if index is None else max(0,min(int(index),len(target))),node)
        self._commit(candidate,"Element einfügen",node["id"])
        return node["id"]

    def move(self,node_id,zone,parent_id=None,index=None):
        zone=_zone(zone)
        candidate=copy.deepcopy(self.spec)
        hit=_hit(candidate,node_id)
        if not hit:
            raise ValueError("Element nicht gefunden.")
        if _parent_clause(candidate,node_id):
            raise ValueError("Klausel-Unterelemente müssen zusammen verschoben werden.")
        if _clause(hit[0]) and (zone != "story" or parent_id):
            raise ValueError("Vertragsklauseln gehören in den Haupttext.")
        descendants={entry[0]["id"] for entry in _walk(hit[0].get("children") or [],hit[1],node_id)}
        if parent_id == node_id or parent_id in descendants:
            raise ValueError("Ein Element kann nicht in sich selbst verschoben werden.")
        target=self._target(candidate,zone,parent_id)
        source_zone = _element_zone(candidate,hit[1],hit[2])
        target_zone = _element_zone(candidate,zone,parent_id)
        # Shared type names (e.g. image) have different geometry and defaults
        # on the page and in the text flow. Silently changing semantics loses
        # the user's absolute placement or introduces invisible elements.
        if source_zone != target_zone or hit[0].get("type") not in _descriptors(target_zone):
            raise ValueError("Dieses Element kann nicht zwischen Seitenhintergrund und Haupttext verschoben werden.")
        source,old_index=hit[4],hit[3]
        pos=len(target) if index is None else max(0,min(int(index),len(target)))
        if source is target and old_index < pos:
            pos-=1
        node=source.pop(old_index)
        target.insert(pos,node)
        return self._commit(candidate,"Element verschieben",node_id)

    def set_prop(self,key,value,node_id=None):
        ident=node_id or self.selected_id
        key=str(key)
        if key in ("python","expression","imports") and value:
            raise ValueError("Ausführbare Python-Ausdrücke sind gesperrt.")
        def edit(spec):
            hit=_hit(spec,ident)
            if not hit:
                raise ValueError("Element nicht gefunden.")
            if _clause(hit[0]) and key in ("vertragKlauselTitel","vertragKlauselText"):
                props=hit[0]["props"]
                self._rewrite_clause(spec,hit[0],value if key=="vertragKlauselTitel" else props.get("vertragKlauselTitel"),
                                     value if key=="vertragKlauselText" else props.get("vertragKlauselText"))
            else:
                hit[0].setdefault("props",{})[key]=copy.deepcopy(value)
        return self.edit_document(edit,"Eigenschaft bearbeiten")

    def delete(self,node_id=None):
        ident=node_id or self.selected_id
        candidate=copy.deepcopy(self.spec)
        hit=_hit(candidate,ident)
        if not hit: return False
        if _parent_clause(candidate,ident):
            raise ValueError("Klausel-Unterelemente können nur als Block gelöscht werden.")
        node,zone,parent,index,nodes=hit
        nodes.pop(index)
        next_id=nodes[min(index,len(nodes)-1)]["id"] if nodes else parent or ""
        return self._commit(candidate,"Element löschen",next_id)

    def duplicate(self,node_id=None):
        ident=node_id or self.selected_id
        candidate=copy.deepcopy(self.spec)
        hit=_hit(candidate,ident)
        if not hit: return ""
        if _parent_clause(candidate,ident):
            raise ValueError("Klausel-Unterelemente können nur als Block dupliziert werden.")
        new=copy.deepcopy(hit[0])
        if _clause(new):
            old=new["id"]
            nid="sortware-entwurfsklausel-"+uuid.uuid4().hex
            new["id"]=nid
            for child,*_ in _walk(new.get("children") or [],"story"):
                child["id"]=nid+child["id"][len(old):] if child["id"].startswith(old+"-") else "n-"+uuid.uuid4().hex
        else:
            new["id"]="n-"+uuid.uuid4().hex
            for child,*_ in _walk(new.get("children") or [],hit[1]):
                child["id"]="n-"+uuid.uuid4().hex
        hit[4].insert(hit[3]+1,new)
        self._commit(candidate,"Element duplizieren",new["id"])
        return new["id"]

    def _clause_markup(self,text,allow_fields=False):
        def literal(value):
            return html.escape(str(value)).replace("{","&#123;").replace("}","&#125;").replace("\n","<br/>")
        if not allow_fields:
            return literal(text)
        fields={f.get("key"):f for f in self.session.host.get("contractFields",[]) if isinstance(f,dict)}
        result=[]; start=0
        for match in _FIELD.finditer(text):
            rec=fields.get(match[1])
            value=str(rec.get("value") if rec.get("value") not in (None, "") else "-") if rec else ""
            if rec and rec.get("type")=="date" and re.fullmatch(r"\d{4}-\d{2}-\d{2}",value):
                value=".".join(reversed(value.split("-")))
            if rec and rec.get("type")=="money" and re.fullmatch(r"\d+(?:[,.]\d{1,2})?",value):
                value=f"{float(value.replace(',','.')):.2f}".replace(".",",")+" EUR"
            result.append(literal(text[start:match.start()]))
            result.append(literal(value) if rec else match.group())
            start=match.end()
        result.append(literal(text[start:]))
        return "".join(result)

    def _rewrite_clause(self,spec,node,title,body):
        title=re.sub(r"\s*\n\s*"," ",_SECTION.sub("",str(title or ""))).strip()
        body=str(body or "").replace("\r\n","\n").replace("\r","\n").strip()
        count=sum(len(_paragraphs(n.get("props",{}).get("vertragKlauselText"))) for n in spec.get("story",[])
                  if _clause(n) and n is not node)+len(_paragraphs(body))
        if not title or not body or len(title)>160 or len(body)>8000 or count>210:
            raise ValueError("Klauseltext und Überschrift dürfen nicht leer oder zu lang sein.")
        ident=node["id"]
        props=node.setdefault("props",{})
        old_title,old_body=props.get("vertragKlauselTitel"),props.get("vertragKlauselText")
        current=node.get("children") or []
        heading=next((c for c in current if c.get("id")==ident+"-titel"),None)
        paragraphs=[c for c in current if str(c.get("id","")).startswith(ident+"-text-")]
        def style(name):
            return {"style":name} if name in spec.get("styles",{}) else {}
        if heading and old_title==title:
            head=heading
        else:
            head={"id":ident+"-titel","type":"heading","props":{"level":1,**style("VertragAbschnitt"),
                  **((heading or {}).get("props",{})),"text":self._clause_markup(title)},"children":[]}
        old_parts=_paragraphs(old_body)
        children=[head]
        for i,text in enumerate(_paragraphs(body)):
            previous=paragraphs[i] if i<len(paragraphs) else None
            if previous and i<len(old_parts) and old_parts[i]==text:
                children.append(previous)
            else:
                children.append({"id":ident+"-text-"+str(i),"type":"paragraph","props":{**style("VertragText"),
                                 **((previous or {}).get("props",{})),"text":self._clause_markup(text,True)},"children":[]})
        children.extend(c for c in current if c is not heading and c not in paragraphs)
        props.update(vertragKlauselTitel=title,vertragKlauselText=body)
        node["children"]=children

    def add_contract_clause(self,title="Neue Klausel",body="Vertragstext",index=None):
        if self.session.mode=="output":
            raise ValueError("Vertragsklauseln gehören ins Dokument, nicht in den Ausgabetyp.")
        candidate=copy.deepcopy(self.spec)
        node={"id":"sortware-entwurfsklausel-"+uuid.uuid4().hex,"type":"keep_together",
              "props":{"sortwareContractClause":True},"children":[]}
        self._rewrite_clause(candidate,node,title,body)
        story=candidate.setdefault("story",[])
        if index is None:
            index=next((i for i,n in enumerate(story) if _signature(n)),len(story))
        story.insert(max(0,min(int(index),len(story))),node)
        self._commit(candidate,"Klausel einfügen",node["id"])
        return node["id"]

    def set_contract_clause(self,node_id,title,body):
        def edit(spec):
            hit=_hit(spec,node_id)
            node=hit[0] if hit else None
            if not _clause(node):
                node=_parent_clause(spec,node_id)
            if not node:
                raise ValueError("Vertragsklausel nicht gefunden.")
            self._rewrite_clause(spec,node,title,body)
        return self.edit_document(edit,"Klausel bearbeiten")

    edit_clause=set_contract_clause

    def undo(self):
        if not self._undo: return False
        old_dirty,old_selected=self.dirty,self.selected_id
        spec,selection,label=self._undo.pop()
        self._redo.append((copy.deepcopy(self.spec),self.selected_id,label))
        self.spec,self.selected_id=spec,selection
        self._emit(old_dirty,old_selected)
        return True

    def redo(self):
        if not self._redo: return False
        old_dirty,old_selected=self.dirty,self.selected_id
        spec,selection,label=self._redo.pop()
        self._undo.append((copy.deepcopy(self.spec),self.selected_id,label))
        self.spec,self.selected_id=spec,selection
        self._emit(old_dirty,old_selected)
        return True

    def save(self):
        old_dirty,old_selected=self.dirty,self.selected_id
        self.session.save(self.spec)
        self.spec=copy.deepcopy(self.session.spec)
        _ensure_ids(self.spec)
        self._baseline=copy.deepcopy(self.spec)
        self._emit(old_dirty,old_selected)
        self.saved.emit()
        return self.spec

    def _load_model(self):
        old_dirty,old_selected=self.dirty,self.selected_id
        self.spec=copy.deepcopy(self.session.spec)
        _ensure_ids(self.spec)
        self._baseline=copy.deepcopy(self.spec)
        self._undo.clear()
        self._redo.clear()
        self.selected_id=""
        self._emit(old_dirty,old_selected)
        return self.spec

    def reload(self):
        self.session.reload()
        return self._load_model()

    def reset_session(self,session):
        self.session=session
        return self._load_model()

    def render_pdf(self):
        return self.session.render_pdf(self.spec)
