"""Optional render-time hit geometry from the actual ReportLab draw pass.

No PDF annotations, global monkey patches, additional rendering or data writes.
Only Flowable instances created for a geometry-enabled preview are instrumented.
"""
from __future__ import annotations

from math import isfinite
import re
from types import MethodType
from reportlab.platypus import Table, KeepTogether, Spacer


_CELL_NAME = re.compile(r'^\((\d+),\s*(\d+)\)')


class GeometryMap:
    def __init__(self, records, page_height):
        self.records=records
        self.page_height=page_height
        self.groups={}

    def reset(self):
        self.records.clear()
        self.groups.clear()

    def rect(self, canvas, x, y, w, h):
        try:
            points=[canvas.absolutePosition(x+i*w,y+j*h) for i in (0,1) for j in (0,1)]
            v=[min(p[0] for p in points),self.page_height-max(p[1] for p in points),
               max(p[0] for p in points),self.page_height-min(p[1] for p in points)]
            if not all(isfinite(n) for n in v) or v[2]<=v[0] or v[3]<=v[1]:return None
            return v
        except (ValueError,TypeError,AttributeError):
            return None

    def install(self, flow, chain):
        # Instance-local hooks; the class methods remain untouched, and normal
        # printing/export never allocates a GeometryMap in the first place.
        if getattr(flow,'_geometry_hook_owner',None) is flow and getattr(flow,'_geometry_collector',None) is self:
            return
        flow._geometry_hook_owner=flow
        flow._geometry_collector=self
        flow._geometry_chain=chain
        cls=type(flow)
        def draw_on(instance, canvas):
            cls._drawOn(instance,canvas)
            self.capture(instance,canvas,chain)
        def split(instance,*args,**kwargs):
            parts=cls.split(instance,*args,**kwargs)
            for part in parts or []:
                # KeepTogether yields previously attributed real children (and
                # layout control flowables). Do not replace their own IDs.
                if part is instance or getattr(part,'_geometry_hook_owner',None) is part:
                    continue
                if isinstance(instance,KeepTogether):
                    continue
                self.install(part,chain)
            return parts
        flow._drawOn=MethodType(draw_on,flow)
        flow.split=MethodType(split,flow)

    def capture(self,flow,canvas,chain):
        if not chain:return
        if isinstance(flow,Table):
            width,height=flow._width,flow._height
        else:
            width=getattr(flow,'width',None)
            height=getattr(flow,'height',None)
        if width is None or height is None:return
        rect=self.rect(canvas,0,0,width,height)
        if rect is None:return
        page=canvas.getPageNumber()-1
        ident,kind,props=chain[-1]
        if ident and not (kind in ('keep_together','signature_block') and isinstance(flow,Spacer)):
            item={'id':ident,'page':page,'rect':rect,'kind':kind}
            if isinstance(flow,Table):item['cells']=self.cells(flow,canvas,props)
            self.records.append(item)
        # KeepTogether and signature composites only exist as their drawn child
        # flowables. Union actual children per page, including empty line space.
        for parent_id,parent_kind,_ in chain[:-1]:
            if not parent_id or parent_kind not in ('keep_together','signature_block'):
                continue
            key=(parent_id,page)
            if key not in self.groups:
                group={'id':parent_id,'page':page,'rect':rect[:],'kind':parent_kind}
                self.groups[key]=group
                self.records.append(group)
            else:
                old=self.groups[key]['rect']
                old[:]=[min(old[0],rect[0]),min(old[1],rect[1]),max(old[2],rect[2]),max(old[3],rect[3])]

    def cells(self,table,canvas,props):
        result=[]
        data=props.get('data') or []
        for r in range(table._nrows):
            for c in range(table._ncols):
                if table._spanCmds:
                    box=table._spanRects.get((c,r))
                    if box is None:continue
                else:
                    box=(table._colpositions[c],table._rowpositions[r+1],
                         table._colWidths[c],table._rowHeights[r])
                rect=self.rect(canvas,*box)
                if rect is None:continue
                # ReportLab's own CellStyle.name preserves initial row/column,
                # including repeated header rows and split-in-row copies.
                name=table._cellStyles[r][c].name
                match=_CELL_NAME.match(name)
                row,col=(int(match[1]),int(match[2])) if match else (None,None)
                child_ids=[]
                if row is not None and col is not None and row<len(data) and isinstance(data[row],(list,tuple)) and col<len(data[row]):
                    cell=data[row][col]
                    if isinstance(cell,dict):child_ids=[str(i) for i in cell.get('nodes') or []]
                result.append({'row':row,'column':col,'rect':rect,'child_ids':child_ids})
        return result
