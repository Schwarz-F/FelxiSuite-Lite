"""Merge form updates without removing manual document layout edits."""
from copy import deepcopy
from integrations.reportlab_designer.beleg_context import aktualisiere_auto_felder


def merge_document_layout(edited,previous,current):
    updated=aktualisiere_auto_felder(edited,previous,current)
    def merge_list(existing,before,after):
        before_ids={n['id'] for n in before};after_map={n['id']:n for n in after};before_map={n['id']:n for n in before}
        result=[deepcopy(n) for n in existing if n['id'] not in before_ids or n['id'] in after_map]
        for node in result:
            ident=node['id']
            if ident in before_map and ident in after_map:
                node['children']=merge_list(node.get('children',[]),before_map[ident].get('children',[]),after_map[ident].get('children',[]))
        for index,node in enumerate(after):
            if node['id'] in before_ids:continue
            later={n['id'] for n in after[index+1:]}
            insert=next((i for i,n in enumerate(result) if n['id'] in later),len(result))
            result.insert(insert,deepcopy(node))
        return result
    updated['story']=merge_list(updated.get('story',[]),previous.get('story',[]),current.get('story',[]))
    for group in ('all','first','later'):
        updated.setdefault('decorations',{})[group]=merge_list(updated.get('decorations',{}).get(group,[]),previous.get('decorations',{}).get(group,[]),current.get('decorations',{}).get(group,[]))
    if "_sortwareDocumentBindings" in current:
        updated["_sortwareDocumentBindings"] = deepcopy(current["_sortwareDocumentBindings"])
    updated['styles']={**deepcopy(current.get('styles',{})),**updated.get('styles',{})}
    from integrations.reportlab_designer.vendor.document_header import prepare_headers
    return prepare_headers(updated)
