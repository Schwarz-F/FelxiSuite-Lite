/* Direct editing on the sheet. The spec remains the only saved document. */
"use strict";
let nativeActive = null;
let nativeRange = null;

function nativeMarkup(node) {
  if (node.nodeType === Node.TEXT_NODE) return esc(node.textContent || "");
  if (node.nodeType !== Node.ELEMENT_NODE) return "";
  const tag = node.tagName.toLowerCase();
  if (tag === "br") return "<br/>";
  let inner = Array.from(node.childNodes).map(nativeMarkup).join("");
  if (["b","strong"].includes(tag) || Number(node.style.fontWeight) >= 600 || node.style.fontWeight === "bold") inner = `<b>${inner}</b>`;
  if (["i","em"].includes(tag) || node.style.fontStyle === "italic") inner = `<i>${inner}</i>`;
  if (tag === "u" || node.style.textDecoration.includes("underline")) inner = `<u>${inner}</u>`;
  const attrs = [];
  const font = node.dataset.rlFont || node.getAttribute("face");
  const size = node.dataset.rlSize;
  if (font) attrs.push(`name="${esc(font)}"`);
  if (size && Number(size) > 0) attrs.push(`size="${Number(size)}"`);
  let color = node.style.color || node.getAttribute("color");
  if (color) {
    const rgb = color.match(/^rgb\((\d+),\s*(\d+),\s*(\d+)\)$/);
    if (rgb) color = "#" + rgb.slice(1).map(n => Number(n).toString(16).padStart(2,"0")).join("");
    if (/^#[0-9a-f]{6}$/i.test(color)) attrs.push(`color="${color}"`);
  }
  if (attrs.length) inner = `<font ${attrs.join(" ")}>${inner}</font>`;
  return inner + (["div","p"].includes(tag) ? "<br/>" : "");
}

function nativeSave() { if (nativeActive?.element.isConnected) nativeActive.save(); }
function nativeChanged() { setDirty(true); scheduleValidate(); }

function nativeSelect(node, table, row, col) {
  const deco=typeof findDeco==='function'?findDeco(node.id):null;
  S.sel = node.id; S.selKind = deco?"deco":"story";S.selDecoGroup=deco?.group||null;
  document.querySelectorAll(".el.selected").forEach(el => el.classList.remove("selected"));
  document.querySelector(`.el[data-id="${CSS.escape((table || node).id)}"]`)?.classList.add("selected");
  nativeUpdateRibbon(table, row, col);
}

function nativeEditable(element, node, table = null, row = null, col = null, raw = null, write = null,
                        {keepDisplay = false, refreshProps = true, afterBlur = null, serialize = null} = {}) {
  if (!element) return;
  element.contentEditable = "true";
  element.spellcheck = false;
  element.dataset.nativeEdit = "1";
  element.title = "Klicken und schreiben · Tab: nächste Zelle · Strg+B/I/U: formatieren";
  let started = false;
  let baseline = "";
  const read = () => serialize ? serialize(element) : Array.from(element.childNodes).map(nativeMarkup).join("");
  const save = () => {
    if (!started) return;
    const value = read();
    if (value === baseline) return;
    snapshot();
    if (write) write(value); else node.props.text = value;
    baseline = value;
    nativeChanged();
  };
  element.addEventListener("focus", () => {
    nativeSave();
    // Edit the actual template, never bake displayed example values into it.
    if (!started) {
      const source = raw ? raw() : String(node.props.text || "");
      if (!keepDisplay) element.innerHTML = markup(source, true);
      started = true;
      baseline = read();
    }
    if (nativeActive?.element !== element) nativeRange = null;
    nativeActive = {element, node, table, row, col, save};
    nativeSelect(node, table, row, col);
    nativeSyncText();
    if (refreshProps) renderProps();
  });
  element.addEventListener("input", save);
  element.addEventListener("blur", () => {
    save();
    if (afterBlur) afterBlur();
  });
  element.addEventListener("click", event => event.stopPropagation());
  element.addEventListener("paste", event => {
    event.preventDefault(); document.execCommand("insertText", false, event.clipboardData.getData("text/plain")); save();
  });
  element.addEventListener("keydown", event => {
    if (event.key === "Escape") { event.preventDefault(); element.blur(); }
    if ((event.ctrlKey || event.metaKey) && ["b","i","u"].includes(event.key.toLowerCase())) {
      event.preventDefault(); nativeFormat(({b:"bold",i:"italic",u:"underline"})[event.key.toLowerCase()]);
    }
    if ((event.ctrlKey || event.metaKey) && ["z","y"].includes(event.key.toLowerCase())) {
      event.preventDefault();event.stopPropagation();nativeSave();
      event.key.toLowerCase()==='y'||event.shiftKey?redo():undo();
    }
    if (event.key === "Tab" && table) {
      event.preventDefault();
      const targets = Array.from(element.closest(".el").querySelectorAll('[data-native-edit="1"]')).filter(el => el.getClientRects().length);
      const next = targets[targets.indexOf(element) + (event.shiftKey ? -1 : 1)];
      if (next) { next.focus(); const r=document.createRange();r.selectNodeContents(next);r.collapse(true);const s=getSelection();s.removeAllRanges();s.addRange(r); }
    }
  });
}

function nativeSyncText() {
  const a=nativeActive,ribbon=document.getElementById('editorRibbon');
  if(!a?.element.isConnected||!ribbon)return;
  const selection=getSelection();let element=selection.anchorNode;
  if(element?.nodeType===Node.TEXT_NODE)element=element.parentElement;
  if(!element||!a.element.contains(element))element=a.element;
  const style=getComputedStyle(element),zoom=Number(getComputedStyle(a.element).getPropertyValue('--z'))||1;
  const size=Number(element.dataset.rlSize)||parseFloat(style.fontSize)/zoom;
  if(Number.isFinite(size))ribbon.querySelector('#nativeSize').value=Math.round(size*10)/10;
  const font=element.dataset.rlFont||a.node.props.fontName||S.spec.styles?.[a.node.props.style]?.fontName||'Helvetica';
  const picker=ribbon.querySelector('#nativeFont');
  if(!Array.from(picker.options).some(option=>option.value===font))picker.add(new Option(font.replace(/^Word_/,'').replace(/_/g,' '),font));
  picker.value=font;
  ribbon.querySelectorAll('[data-format]').forEach(button=>button.setAttribute('aria-pressed',String(document.queryCommandState(button.dataset.format))));
}

function installNativeEditing(el, node) {
  if (["paragraph","heading"].includes(node.type)) {
    nativeEditable(el.querySelector(".mini"), node);
  } else if (node.type === "table") {
    // Only this table's cells; nested tables are installed recursively below.
    const table = el.querySelector("table");
    if (!table) return;
    table.dataset.nativeTable = node.id;
    if (node.props.sortwareRows) {
      Array.from(table.rows[0]?.cells || []).forEach((cell,col)=>nativeEditable(cell,node,node,0,col,
        ()=>sortwareColumnList(node.props.sortwareColumns)[col]?.title || '',
        text=>{const columns=sortwareColumnList(node.props.sortwareColumns);columns[col].title=text.replace(/;/g,',');node.props.sortwareColumns=columns.map(c=>`${c.key}:${c.title}`).join(';');}));
      Array.from(table.rows).slice(1).forEach(row=>Array.from(row.cells).forEach(cell=>cell.title='Dieser Wert wird aus der Sortware-Datenquelle übernommen.'));
      return;
    }
    Array.from(table.rows).forEach((tr, row) => Array.from(tr.cells).forEach((cell, col) => {
      const value = node.props.data?.[row]?.[col];
      if (value?.nodes) {
        const refs = value.nodes.map(id => (node.children || []).find(n => n.id === id)).filter(Boolean);
        const minis = Array.from(cell.children);
        refs.forEach((child, index) => {
          if (["paragraph","heading"].includes(child.type)) nativeEditable(minis[index], child, node, row, col);
          if (child.type === "table") installNativeEditing(minis[index], child);
        });
        if (!refs.some(n => ["paragraph","heading","table","image"].includes(n.type))) {
          nativeEditable(cell, node, node, row, col, () => "", text => { node.props.data[row][col] = text; });
        }
      } else {
        nativeEditable(cell, node, node, row, col, () => String(node.props.data[row][col] ?? ""), text => { node.props.data[row][col] = text; });
      }
      cell.addEventListener("mousedown", () => nativeUpdateRibbon(node,row,col));
      cell.addEventListener("click", event => {
        if (event.target.closest('[data-native-edit]')) return;
        cell.querySelector('[data-native-edit]')?.focus();event.stopPropagation();
      });
    }));
  }
}

function nativeUpdateRibbon(table = null, row = null, col = null) {
  const ribbon = document.getElementById("editorRibbon");
  if (!ribbon) return;
  ribbon.querySelector('[data-ribbon-tab="table"]').hidden = !table;
  if (!table && ribbon.dataset.tab === "table") nativeRibbonTab("text");
  const status = ribbon.querySelector("#nativeContext");
  status.textContent = table ? `Tabelle · Zeile ${row+1}, Spalte ${col+1}` : "Text bearbeiten";
  if (table) {
    ribbon.querySelector("#nativeColWidth").value = Math.round(toPt(tableLengthList(table.props.colWidths)[col] || 60)*100)/100;
    ribbon.querySelector("#nativeRowHeight").value = tableLengthList(table.props.rowHeights)[row] ?? "";
    ribbon.querySelector("#nativeRepeat").checked = Number(table.props.repeatRows || 0) > 0;
  }
}

function nativeRefresh(active) {
  nativeActive=null;nativeRange=null;
  renderCanvas();renderProps();
  const table=document.querySelector(`table[data-native-table="${CSS.escape(active.table.id)}"]`);
  const row=table?.rows[Math.min(active.row,table.rows.length-1)];
  const cell=row?.cells[Math.min(active.col,row.cells.length-1)];
  const target=cell?.matches('[data-native-edit]')?cell:cell?.querySelector('[data-native-edit]');
  target?.focus();
}

function nativeMerge(split=false) {
  const a=nativeActive;if(!a?.table || !a.element.isConnected)return toast('Zuerst eine Tabellenzelle anklicken.');
  nativeSave();const p=a.table.props, r=a.row,c=a.col;
  if(p.sortwareRows)return toast('Die Spalten dieser Tabelle werden über die Datenbindung konfiguriert.');
  const spans=(p.commands||[]).filter(cmd=>cmd[0]==='SPAN');
  const own=spans.find(cmd=>cmd[1][0]===c&&cmd[1][1]===r);
  if(split) {
    if(!own)return toast('Diese Zelle ist nicht verbunden.');
    snapshot();p.commands=p.commands.filter(cmd=>cmd!==own);
  } else {
    const last=own?own[2][0]:c, next=last+1;
    if(next>=p.data[r].length)return toast('Rechts gibt es keine weitere Zelle.');
    const neighbor=spans.find(cmd=>cmd[1][0]===next&&cmd[1][1]===r);
    if((own&&own[2][1]!==r)||(neighbor&&neighbor[2][1]!==r)||spans.some(cmd=>cmd!==own&&cmd!==neighbor&&cmd[1][0]<=next&&cmd[2][0]>=next&&cmd[1][1]<=r&&cmd[2][1]>=r))return toast('Zuerst die senkrecht verbundenen Zellen teilen.');
    snapshot();const ids=[];
    for(const value of [p.data[r][c],p.data[r][next]]) {
      if(value?.nodes)ids.push(...value.nodes);
      else if(String(value??'')) {const child={id:uid(),type:'paragraph',props:{text:String(value),style:p.cellStyle||'Normal'},children:[]};a.table.children.push(child);ids.push(child.id);}
    }
    p.data[r][c]={nodes:ids};p.data[r][next]='';
    p.commands=(p.commands||[]).filter(cmd=>cmd!==own&&cmd!==neighbor);
    p.commands.push(['SPAN',[c,r],[neighbor?neighbor[2][0]:next,r]]);
  }
  nativeChanged();nativeRefresh(a);
}

function nativeRestoreRange() {
  if (!nativeActive?.element.isConnected) return false;
  nativeActive.element.focus();
  const selection = getSelection();
  if (nativeRange && nativeActive.element.contains(nativeRange.commonAncestorContainer)) {
    selection.removeAllRanges();selection.addRange(nativeRange);
  }
  if (!selection.rangeCount || !nativeActive.element.contains(selection.anchorNode)) {
    const range = document.createRange();range.selectNodeContents(nativeActive.element);selection.removeAllRanges();selection.addRange(range);
  }
  return true;
}

function nativePdfFormat(command,value) {
  if (!(S.documentMode && S.pdfExact)) return false;
  const hit=findNode(S.sel)||findDeco(S.sel),node=hit?.node;
  if (!node || !['paragraph','heading'].includes(node.type)) {
    toast('Zuerst einen Textblock auswählen.','warn');return true;
  }
  snapshot();
  if (command==='align') node.props.align=value;
  else {
    let text=String(node.props.text||'');
    const tag=({bold:'b',italic:'i',underline:'u'})[command];
    if (tag) text=text.startsWith('<'+tag+'>')&&text.endsWith('</'+tag+'>')?text.slice(tag.length+2,-tag.length-3):'<'+tag+'>'+text+'</'+tag+'>';
    else if (command==='size') text='<font size="'+Math.min(200,Math.max(1,Number(value)||10))+'">'+text+'</font>';
    else if (command==='font') text='<font name="'+esc(value)+'">'+text+'</font>';
    else if (command==='color' && /^#[0-9a-f]{6}$/i.test(value)) text='<font color="'+value+'">'+text+'</font>';
    node.props.text=text;
  }
  nativeChanged();renderCanvas();renderProps();return true;
}

function nativeFormat(command, value = null) {
  if (nativePdfFormat(command,value)) return;
  if (!nativeRestoreRange()) return toast("Zuerst Text oder eine Tabellenzelle auf dem Blatt anklicken.");
  if (["bold","italic","underline"].includes(command)) document.execCommand(command,false);
  else {
    const selection = getSelection();const range = selection.getRangeAt(0);
    if (range.collapsed) range.selectNodeContents(nativeActive.element);
    const span = document.createElement("span");
    if (command === "size") { span.dataset.rlSize = String(value);span.style.fontSize=`calc(${Number(value)}px * var(--z,1))`; }
    if (command === "font") { span.dataset.rlFont = value;span.style.fontFamily = value; }
    if (command === "color") span.style.color = value;
    span.appendChild(range.extractContents());range.insertNode(span);range.selectNodeContents(span);selection.removeAllRanges();selection.addRange(range);
  }
  nativeActive.save();
  const sel=getSelection();if(sel.rangeCount)nativeRange=sel.getRangeAt(0).cloneRange();
}

function nativeAlign(value) {
  if (nativePdfFormat("align",value)) return;
  if (!nativeActive?.element.isConnected) return;
  nativeSave();snapshot();
  const {node,table,row,col,element}=nativeActive;
  if (node !== table) node.props.align=value;
  else { table.props.commands ||= [];table.props.commands.push(["ALIGN",[col,row],[col,row],value.toUpperCase()]); }
  element.style.textAlign=value;nativeChanged();
}

function nativeTableProperty(kind,value) {
  const a=nativeActive;if(!a?.table || !a.element.isConnected)return toast("Zuerst eine Tabellenzelle anklicken.");
  nativeSave();snapshot();const p=a.table.props;
  if(kind==='width') {
    const widths = tableLengthList(p.colWidths);
    const count = p.data?.[0]?.length || sortwareColumnList(p.sortwareColumns).length;
    p.colWidths = Array.from({length: count}, (_, index) => widths[index] ?? 60);
    p.colWidths[a.col] = Math.max(1, Number(value) || 60);
  }
  if(kind==='height') {
    const heights = tableLengthList(p.rowHeights);
    p.rowHeights = Array.from({length: p.data?.length || 1}, (_, index) => heights[index] ?? null);
    p.rowHeights[a.row] = value === '' ? null : Math.max(1, Number(value) || 1);
  }
  if(kind==='background') {p.commands ||= [];p.commands.push(['BACKGROUND',[a.col,a.row],[a.col,a.row],value]);}
  if(kind==='borders') {
    const lines=['GRID','BOX','LINEABOVE','LINEBELOW','LINEBEFORE','LINEAFTER','INNERGRID'];
    p.commands=(p.commands||[]).filter(cmd=>!lines.includes(cmd[0]));
    p.borders=value==='none'?'none':'all';if(value!=='none')p.commands.push(['GRID',[0,0],[-1,-1],0.5,'#000000']);
  }
  if(kind==='repeat')p.repeatRows=value?1:0;
  nativeChanged();nativeRefresh(a);
}

/** Transform cell ranges with row/column insertion/deletion, including spans. */
function nativeTableStructure(axis,insert,after=false) {
  const a=nativeActive;if(!a?.table || !a.element.isConnected)return toast("Zuerst eine Tabellenzelle anklicken.");
  nativeSave();const node=a.table,p=node.props,data=p.data;
  if(p.sortwareRows)return toast("Die Zeilen dieser Tabelle kommen aus der Datenquelle.");
  const dim=axis==='row'?1:0, count=dim?data.length:data[0].length;
  if(!insert && count<=1)return toast("Die letzte Zeile oder Spalte kann nicht entfernt werden.");
  const at=(dim?a.row:a.col)+(insert&&after?1:0);
  snapshot();
  const commands=[];
  for(const original of p.commands||[]) {
    const cmd=clone(original);
    if(!Array.isArray(cmd[1])||!Array.isArray(cmd[2])){commands.push(cmd);continue;}
    let start=cmd[1][dim]<0?count+cmd[1][dim]:cmd[1][dim];
    let end=cmd[2][dim]<0?count+cmd[2][dim]:cmd[2][dim];
    if(!insert && cmd[0]==='SPAN' && start===at && end>at) {
      const c=cmd[1][0]<0?data[0].length+cmd[1][0]:cmd[1][0];
      const r=cmd[1][1]<0?data.length+cmd[1][1]:cmd[1][1];
      if(dim)data[r+1][c]=data[r][c];else data[r][c+1]=data[r][c];
    }
    if(insert){if(start>=at)start++;if(end>=at)end++;}
    else {if(start===at&&end===at)continue;if(start>at)start--;if(end>=at)end--;}
    cmd[1][dim]=start;cmd[2][dim]=end;
    if(cmd[0]!=='SPAN'||cmd[1][0]!==cmd[2][0]||cmd[1][1]!==cmd[2][1])commands.push(cmd);
  }
  if(dim) {
    if(insert)data.splice(at,0,Array(data[0].length).fill(''));else data.splice(at,1);
    const heights = tableLengthList(p.rowHeights);
    if (heights.length) {
      p.rowHeights = Array.from({length: count}, (_, index) => heights[index] ?? null);
      if (insert) p.rowHeights.splice(at, 0, null);
      else p.rowHeights.splice(at, 1);
    }
    p.wordRepeatRows=(p.wordRepeatRows||[]).filter(r=>insert||r!==at).map(r=>r>=at?r+(insert?1:-1):r);
    if(p.repeatRows && at<p.repeatRows)p.repeatRows+=insert?1:-1;
  } else {
    data.forEach(row=>insert?row.splice(at,0,''):row.splice(at,1));
    const widths = tableLengthList(p.colWidths);
    if (widths.length) {
      p.colWidths = Array.from({length: count}, (_, index) => widths[index] ?? 60);
      if (insert) p.colWidths.splice(at, 0, p.colWidths[Math.min(at, count - 1)] ?? 60);
      else p.colWidths.splice(at, 1);
    }
  }
  p.commands=commands;
  const refs=new Set(data.flatMap(row=>row.flatMap(cell=>cell?.nodes||[])));
  node.children=(node.children||[]).filter(child=>refs.has(child.id));
  nativeChanged();nativeRefresh(a);
}

function nativeRibbonTab(tab) {
  const ribbon=document.getElementById('editorRibbon');if(!ribbon)return;
  ribbon.dataset.tab=tab;
  ribbon.querySelectorAll('[data-ribbon-panel]').forEach(p=>p.hidden=p.dataset.ribbonPanel!==tab);
  ribbon.querySelectorAll('[data-ribbon-tab]').forEach(b=>{b.classList.toggle('active',b.dataset.ribbonTab===tab);b.setAttribute('aria-selected',String(b.dataset.ribbonTab===tab));});
}

function nativeInitRibbon() {
  const ribbon=document.createElement('section');ribbon.id='editorRibbon';ribbon.className='editor-ribbon';ribbon.setAttribute('aria-label','Dokumentwerkzeuge');
  ribbon.innerHTML=`<nav role="tablist" aria-label="Werkzeugbereiche">
    <button role="tab" data-ribbon-tab="text">Start</button><button role="tab" data-ribbon-tab="insert">Einfügen</button>
    <button role="tab" data-ribbon-tab="table" hidden>Tabelle</button><button role="tab" data-ribbon-tab="view">Ansicht</button><span id="nativeContext">Text oder Zelle anklicken</span></nav>
    <div data-ribbon-panel="text"><div class="ribbon-group"><div class="ribbon-tools">
      <select id="nativeFont" aria-label="Schriftart"><option value="Helvetica">Arial / Helvetica</option><option value="Times-Roman">Times</option><option value="Courier">Courier</option></select>
      <input id="nativeSize" type="number" min="1" max="200" value="10" aria-label="Schriftgröße in Punkt" title="Schriftgröße (pt)">
      <button data-format="bold" title="Fett (Strg+B)"><b>F</b></button><button data-format="italic" title="Kursiv (Strg+I)"><i>K</i></button><button data-format="underline" title="Unterstrichen (Strg+U)"><u>U</u></button>
      <label>Textfarbe <input id="nativeColor" type="color" value="#000000" aria-label="Textfarbe"></label></div><small>Schrift</small></div>
      <div class="ribbon-group"><div class="ribbon-tools"><button data-align="left">Linksbündig</button><button data-align="center">Zentriert</button><button data-align="right">Rechtsbündig</button><button data-align="justify">Blocksatz</button></div><small>Absatz</small></div>
      <div class="ribbon-group"><div class="ribbon-tools"><button id="nativeUndo">↶ Rückgängig</button><button id="nativeRedo">↷ Wiederholen</button></div><small>Bearbeiten</small></div></div>
    <div data-ribbon-panel="insert" hidden><div class="ribbon-group"><div class="ribbon-tools"><button data-native-insert="paragraph">¶ Text</button><button data-native-insert="table">▦ Tabelle</button><button data-native-insert="image">▧ Bild</button><button data-native-insert="page_break">Neue Seite</button></div><small>Bausteine</small></div><div class="ribbon-group"><div class="ribbon-tools"><button id="nativeFields">Datenfelder</button></div><small>Sortware-Daten</small></div></div>
    <div data-ribbon-panel="table" hidden><div class="ribbon-group"><div class="ribbon-tools"><button data-structure="row,before">Zeile darüber</button><button data-structure="row,after">Zeile darunter</button><button data-structure="col,before">Spalte links</button><button data-structure="col,after">Spalte rechts</button><button data-structure="row,delete">Zeile löschen</button><button data-structure="col,delete">Spalte löschen</button></div><small>Zeilen und Spalten</small></div>
      <div class="ribbon-group"><div class="ribbon-tools"><button id="nativeMerge">Mit rechter Zelle verbinden</button><button id="nativeSplit">Verbindung aufheben</button><label>Breite (pt) <input id="nativeColWidth" type="number" min="1" max="2000"></label><label>Höhe (pt) <input id="nativeRowHeight" type="number" min="1" max="2000" placeholder="Auto"></label></div><small>Zellen und Größe</small></div>
      <div class="ribbon-group"><div class="ribbon-tools"><label>Schattierung <input id="nativeFill" type="color" value="#ffffff"></label><button id="nativeGrid">Alle Rahmen</button><button id="nativeNoGrid">Keine Rahmen</button><label><input id="nativeRepeat" type="checkbox">Kopfzeile wiederholen</label></div><small>Tabellenentwurf</small></div></div>
    <div data-ribbon-panel="view" hidden><div class="ribbon-group"><div class="ribbon-tools"><button id="nativeLeft">Bausteine / Daten</button><button id="nativeRight">Weitere Eigenschaften</button><button id="nativePage">Seiteneinstellungen</button></div><small>Arbeitsbereich</small></div></div>`;
  document.querySelector('.topbar').after(ribbon);document.body.classList.add('has-editor-ribbon');
  ribbon.querySelectorAll('[data-ribbon-tab]').forEach(b=>b.onclick=()=>nativeRibbonTab(b.dataset.ribbonTab));
  ribbon.querySelectorAll('button').forEach(b=>b.addEventListener('mousedown',event=>event.preventDefault()));
  ribbon.querySelectorAll('[data-format]').forEach(b=>b.onclick=()=>nativeFormat(b.dataset.format));
  ribbon.querySelectorAll('[data-align]').forEach(b=>b.onclick=()=>nativeAlign(b.dataset.align));
  ribbon.querySelector('#nativeFont').onchange=e=>nativeFormat('font',e.target.value);
  ribbon.querySelector('#nativeSize').onchange=e=>nativeFormat('size',Math.min(200,Math.max(1,Number(e.target.value)||10)));
  ribbon.querySelector('#nativeColor').onchange=e=>nativeFormat('color',e.target.value);
  ribbon.querySelectorAll('[data-structure]').forEach(b=>b.onclick=()=>{const [axis,action]=b.dataset.structure.split(',');nativeTableStructure(axis,action!=='delete',action==='after');});
  for(const [id,kind] of [['nativeColWidth','width'],['nativeRowHeight','height'],['nativeFill','background']])ribbon.querySelector('#'+id).onchange=e=>nativeTableProperty(kind,e.target.value);
  ribbon.querySelector('#nativeRepeat').onchange=e=>nativeTableProperty('repeat',e.target.checked);
  ribbon.querySelector('#nativeGrid').onclick=()=>nativeTableProperty('borders','grid');ribbon.querySelector('#nativeNoGrid').onclick=()=>nativeTableProperty('borders','none');
  ribbon.querySelector('#nativeMerge').onclick=()=>nativeMerge();ribbon.querySelector('#nativeSplit').onclick=()=>nativeMerge(true);
  ribbon.querySelector('#nativeUndo').onclick=()=>undo();ribbon.querySelector('#nativeRedo').onclick=()=>redo();
  ribbon.querySelector('#nativeLeft').onclick=()=>document.body.classList.toggle('native-hide-left');
  ribbon.querySelector('#nativeRight').onclick=()=>{if(S.hostOptions?.embedded && innerWidth<1100)document.body.classList.toggle('embedded-props-open');else document.body.classList.toggle('native-hide-right');};
  ribbon.querySelector('#nativeFields').onclick=()=>{if(S.documentMode){document.querySelector('#btnDocumentData')?.click();return;}document.body.classList.remove('native-hide-left');document.querySelector('[data-pane="sortware"]')?.click();};
  ribbon.querySelector('#nativePage').onclick=()=>nativeSettingsDialog('pane-page','Seiteneinstellungen');
  ribbon.querySelectorAll('[data-native-insert]').forEach(b=>b.onclick=()=>{nativeSave();addElement(b.dataset.nativeInsert);});
  nativeExtendRibbon(ribbon);
  nativeRibbonTab('text');
  document.addEventListener('selectionchange',()=>{const s=getSelection();if(nativeActive?.element.isConnected&&s.rangeCount&&nativeActive.element.contains(s.anchorNode)){nativeRange=s.getRangeAt(0).cloneRange();nativeSyncText();}});
}
document.addEventListener('DOMContentLoaded',nativeInitRibbon);


function nativeSettingsDialog(id,title) {
  nativeSave();
  const pane=document.getElementById(id);if(!pane)return;
  const parent=pane.parentNode,next=pane.nextSibling,wasHidden=pane.hidden;
  const dialog=document.createElement('dialog');dialog.className='native-options-dialog';
  const heading=document.createElement('h2');heading.textContent=title;dialog.appendChild(heading);
  pane.hidden=false;dialog.appendChild(pane);
  const close=document.createElement('button');close.className='btn primary';close.textContent='Schließen';dialog.appendChild(close);
  function finish(){if(next&&next.parentNode===parent)parent.insertBefore(pane,next);else parent.appendChild(pane);pane.hidden=wasHidden;dialog.close();dialog.remove();renderCanvas();}
  close.onclick=finish;dialog.addEventListener('cancel',event=>{event.preventDefault();finish();});
  document.body.appendChild(dialog);dialog.showModal();
}

function nativeSelectedEdit(fn) {
  nativeSave();const selected=selection();if(!selected)return toast('Zuerst ein Element auswählen.','warn');
  snapshot();fn(selected.node,selected);nativeActive=null;nativeRange=null;nativeChanged();renderCanvas();renderProps();
}

function nativeParagraphSetting(key,value) {
  nativeSelectedEdit(node=>{
    if(!['paragraph','heading'].includes(node.type))return;
    if(key==='spaceBefore'||key==='spaceAfter')node.props[key]=Math.max(0,Number(value)||0);
    else {
      const name='document_'+node.id,old=node.props.style||'Normal';
      S.spec.styles[name]={...(S.spec.styles[name]||{parent:old})};
      if(key==='indent')S.spec.styles[name].leftIndent=Math.max(0,Number(S.spec.styles[name].leftIndent||0)+Number(value));
      if(key==='leading')S.spec.styles[name].leading=Math.max(1,Number(value)||12);
      node.props.style=name;
    }
  });
}

function nativeTextTransform(kind) {
  nativeSelectedEdit(node=>{
    if(!['paragraph','heading'].includes(node.type))return;
    let text=String(node.props.text||'');
    if(kind==='clear')text=text.replace(/<\/?(?:b|i|u|font|strong|em)\b[^>]*>/gi,'');
    else text=text.split(/<br\s*\/?\s*>|\n/gi).map((line,i)=>(kind==='bullet'?'• ':String(i+1)+'. ')+line.replace(/^(?:• |[0-9]+\. )/, '')).join('<br/>');
    node.props.text=text;
  });
}

function nativeExtendRibbon(ribbon) {
  const start=ribbon.querySelector('[data-ribbon-panel="text"]');
  const tools=document.createElement('div');tools.className='ribbon-group';
  tools.innerHTML='<div class="ribbon-tools"><button data-text-action="bullet">Aufzählung</button><button data-text-action="number">Nummerierung</button><button data-text-action="clear">Formatierung entfernen</button><button data-indent="18">Einzug +</button><button data-indent="-18">Einzug −</button></div><small>Listen und Einzüge</small>';
  start.appendChild(tools);
  tools.querySelectorAll('[data-text-action]').forEach(button=>button.onclick=()=>nativeTextTransform(button.dataset.textAction));
  tools.querySelectorAll('[data-indent]').forEach(button=>button.onclick=()=>nativeParagraphSetting('indent',Number(button.dataset.indent)));
  const tab=document.createElement('button');tab.dataset.ribbonTab='layout';tab.textContent='Layout';tab.onclick=()=>nativeRibbonTab('layout');
  ribbon.querySelector('nav').insertBefore(tab,ribbon.querySelector('[data-ribbon-tab="view"]'));
  const layout=document.createElement('div');layout.dataset.ribbonPanel='layout';layout.hidden=true;
  layout.innerHTML='<div class="ribbon-group"><div class="ribbon-tools"><button data-action="page">Seite und Ränder</button><button data-action="styles">Formatvorlagen</button></div><small>Dokument</small></div><div class="ribbon-group"><div class="ribbon-tools"><label>Abstand davor (pt) <input type="number" min="0" value="0" data-spacing="spaceBefore"></label><label>Danach (pt) <input type="number" min="0" value="0" data-spacing="spaceAfter"></label><label>Zeilenhöhe (pt) <input type="number" min="1" value="12" data-spacing="leading"></label></div><small>Absatzabstände</small></div><div class="ribbon-group"><div class="ribbon-tools"><button data-action="duplicate">Duplizieren</button><button data-action="up">Nach oben</button><button data-action="down">Nach unten</button><button data-action="delete">Element entfernen</button></div><small>Anordnen</small></div>';
  ribbon.appendChild(layout);
  layout.querySelectorAll('[data-spacing]').forEach(input=>input.onchange=()=>nativeParagraphSetting(input.dataset.spacing,input.value));
  layout.querySelectorAll('[data-action]').forEach(button=>button.onclick=()=>{
    const action=button.dataset.action;
    if(action==='page')return nativeSettingsDialog('pane-page','Seite und Ränder');
    if(action==='styles')return nativeSettingsDialog('pane-styles','Formatvorlagen');
    nativeSave();
    if(action==='duplicate')return duplicateSelected();
    if(action==='delete')return removeSelected();
    nativeSelectedEdit((node,sel)=>{const index=sel.list.indexOf(node),target=index+(action==='up'?-1:1);if(target>=0&&target<sel.list.length){sel.list.splice(index,1);sel.list.splice(target,0,node);}});
  });
}
