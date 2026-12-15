"use strict";
document.addEventListener('focusin',event=>{
  const key=event.target.closest('.field')?.dataset.propKey;
  if(S.outputMode && ['company_text','recipient_text','details_text','sender_text'].includes(key))S.outputField=key;
});

function insertOutputField(key,imageId) {
  const node=selection()?.node;
  if(!node || !['document_header','text','image'].includes(node.type))return toast('Zuerst Kopfzeile oder einen Text-/Bildbereich auswählen.','warn');
  snapshot();
  if(imageId){node.props.sortwareImageId=imageId;node.props.file='';}
  else if(node.type==='document_header'){
    const field=S.outputField || 'company_text';node.props[field]=(node.props[field] || '')+'{{'+key+'}}';
  }else node.props.text=(node.props.text || '')+'{{'+key+'}}';
  setDirty(true);renderAll();
}

function installDesignerModes(doc) {
  // Der Einstieg erfolgt ausschließlich in der jeweiligen Sortware-Verwaltung.
  // Kein Umschalten innerhalb eines geöffneten Designers: die Libraries und
  // ihr jeweiliger ungespeicherter Arbeitsstand bleiben strikt getrennt.
  S.outputMode=doc.scope==='outputs';
  document.querySelector('#designerModes')?.remove();
  document.body.classList.remove('has-designer-modes');
  document.body.classList.toggle('output-format-mode',S.outputMode);
  document.querySelector('#designerScopeLabel')?.remove();
  const coordinateChip=document.querySelector('#chipCoords');
  if(coordinateChip)coordinateChip.hidden=!S.outputMode;
  document.querySelector('#btnSave').disabled=!S.sortware?.id;
  document.querySelector('#btnNew').title=S.outputMode?'Neuen Ausgabetyp anlegen':'Neue Dokumentvorlage anlegen';
  document.querySelector('#btnExample').innerHTML=icon('i-folder')+(S.outputMode?'Standardformate':'Systemvorlagen');
}

function newOutputFormat() {
  // Formatwahl gehört zum ANLEGEN, nicht in die Eigenschaften des Briefkopfs.
  const body=document.createElement('div');body.className='output-create-form';
  const add=(label,control)=>{
    const row=document.createElement('label');row.className='output-create-field';
    const title=document.createElement('span');title.textContent=label;
    row.append(title,control);body.appendChild(row);return row;
  };
  const name=document.createElement('input');name.className='input';name.placeholder='Bezeichnung';name.maxLength=160;
  add('Name des Ausgabetyps',name);
  const art=document.createElement('select');art.className='select';
  art.append(new Option('Digital','digital'),new Option('Brief / Druckausgabe','brief'));
  add('Ausgabeart',art);
  const envelope=document.createElement('select');envelope.className='select';
  for(const [value,label] of [['din-lang','DIN lang · Fenster links'],['c6-5','C6/5 · Fenster oben'],
    ['c5','C5 · Fenster oben'],['c4','C4 · Fenster oben'],['ohne-fenster','Ohne Fenster / Etikett']])
    envelope.add(new Option(label,value));
  const envelopeRow=add('Umschlag / Fenster',envelope);
  const form=document.createElement('select');form.className='select';
  form.append(new Option('Form B','B'),new Option('Form A','A'));
  const formRow=add('DIN 5008',form);
  const size=document.createElement('select');size.className='select';
  for(const value of S.registry?.page_sizes || ['A4','A5','A3'])size.add(new Option(value,value));
  size.value='A4';add('Papierformat',size);
  const orientation=document.createElement('select');orientation.className='select';
  orientation.append(new Option('Hochformat','portrait'),new Option('Querformat','landscape'));
  add('Ausrichtung',orientation);
  const show=()=>{envelopeRow.hidden=formRow.hidden=art.value!=='brief';};
  art.addEventListener('change',show);show();
  const create=async()=>{
    if(!name.value.trim())return toast('Bitte einen Namen eingeben.','warn');
    try{
      const doc=await apiJson('/api/sortware/new',{name:name.value.trim(),art:art.value,
        umschlag:envelope.value,size:size.value,orientation:orientation.value,brief_form:form.value});
      sortwareLoadDocument(doc);
    }catch(e){toast(e.message,'err');}
  };
  sortwareUnsaved(()=>{
    openModal('Neuen Ausgabetyp anlegen',body,[modalBtn('Abbrechen','ghost',closeModal,'i-close'),
      modalBtn('Anlegen und gestalten','primary',create,'i-plus')],'i-new');name.focus();
  });
}

function outputLiveSpec() {
  if(!S.outputMode)return S.spec;
  // A complete copy keeps sample document text, bound header layout and
  // temporary rendering information out of versioned format specifications.
  const spec=clone(S.spec);
  spec.story=[
    {id:'sample_title',type:'heading',props:{text:'Rechnung · Formatvorschau',level:0}},
    {id:'sample_intro',type:'paragraph',props:{text:'Beispieldokument – der Inhalt stammt später aus Ihrer Dokumentvorlage.'}},
    {id:'sample_table',type:'table',props:{data:[['Position','Menge','Betrag'],['Beispielleistung','2','120,00 EUR'],['Material','1','35,00 EUR']],headerRow:true,headerColor:'#4a145f'}},
    {id:'sample_end',type:'paragraph',props:{text:'Vielen Dank für Ihren Auftrag.'}},
    {id:'sample_break',type:'page_break',props:{}},
    {id:'sample_follow',type:'heading',props:{text:'Folgeseite',level:1}},
    {id:'sample_follow_text',type:'paragraph',props:{text:'Wiederholter Seitenkopf und Satzspiegel auf Folgeseiten.'}}
  ];
  for(const nodes of Object.values(spec.decorations))for(const node of nodes){
    if(node.type==='document_header')node.props._output={...spec.output_format,format_positions:spec.output_format.positions || {},format_styles:spec.output_format.styles || {}};
  }
  return spec;
}

const OUTPUT_HEADER_FIELDS=[
  ['company_text','Firmenanschrift','Name, Anschrift und Kontakt des Absenders'],
  ['recipient_text','Empfängeranschrift','Adresse im Fensterfeld oder auf dem Briefbogen'],
  ['details_text','Belegdaten','Belegnummer und Datum neben der Empfängeranschrift'],
  ['sender_text','Rücksendezeile','Kleine Absenderzeile oberhalb des Anschriftfelds'],
  ['logo','Firmenlogo','Logo aus Stammdaten oder fest eingebettete Bilddatei']
];
const OUTPUT_HEADER_DEFAULTS={
  company_text:{fontSize:10,align:'right'},recipient_text:{fontSize:10,align:'left'},
  details_text:{fontSize:10,align:'right'},sender_text:{fontSize:7,align:'left'}
};
function outputHeaderNode(){
  for(const nodes of Object.values(S.spec?.decorations || {})){
    const match=nodes.find(n=>n.type==='document_header');if(match)return match;
  }
  return null;
}
function outputHeaderPreviewRegion(field){
  const header=Object.values(activeCanvasSpec?.decorations || {}).flat().find(n=>n.type==='document_header');
  return canvasHeaders.get(header?.id)?.[0].regions.find(r=>r.field===field) || null;
}
function outputRegionMm(field){
  const existing=S.spec.output_format?.positions?.[field];
  if(existing)return {...existing};
  if(field==='logo')return {x:25,top:12,width:40,height:22};
  const region=outputHeaderPreviewRegion(field);
  if(!region)return {x:25,top:40,width:70};
  const mm=25.4/72;
  return {x:region.x*mm,top:region.top*mm,width:region.width*mm};
}
function outputChange(update,{refreshProps=false}={}){
  snapshot();update();setDirty(true);renderCanvas();
  if(refreshProps)renderProps();
  scheduleValidate();
}
function outputMm(value){
  return Number(value||0).toLocaleString('de-DE',{minimumFractionDigits:1,maximumFractionDigits:1});
}
function outputMeasureLabel(rect){
  return `X ${outputMm(rect.x)} mm · Y ${outputMm(rect.top)} mm · B ${outputMm(rect.width)} mm`
    +(rect.height!=null?` · H ${outputMm(rect.height)} mm`:'');
}
function outputDisplayMeasure(field,rect){
  const coords=document.querySelector('#chipCoords');if(!coords)return;
  coords.hidden=!S.outputMode;
  if(S.outputMode)coords.textContent=outputMeasureLabel(rect||outputRegionMm(field));
}
function outputSelectField(field){
  S.outputField=field;
  const node=outputHeaderNode();
  if(node){
    const group=Object.entries(S.spec.decorations).find(([,arr])=>arr.includes(node))?.[0]||'all';
    S.sel=node.id;S.selKind='deco';S.selDecoGroup=group;
  }
  document.querySelector('.side.right .tab[data-pane="props"]')?.click();
  outputDisplayMeasure(field);
  renderCanvas();renderProps();outputScrollToCurrentField();
}
function outputScrollToCurrentField(){
  const pane=document.querySelector('#pane-props');
  const section=pane?.querySelectorAll('.output-settings-section')[1];
  if(pane && section){
    const y=section.getBoundingClientRect().top-pane.getBoundingClientRect().top+pane.scrollTop-8;
    pane.scrollTo({top:y,behavior:'smooth'});
  }
}
function outputSection(title,detail){
  const section=document.createElement('section');section.className='form-section output-settings-section';
  const heading=document.createElement('h3');heading.textContent=title;section.appendChild(heading);
  if(detail){const hint=document.createElement('p');hint.className='pane-hint';hint.textContent=detail;section.appendChild(hint);}
  return section;
}
function outputPair(section,fields){
  const row=document.createElement('div');row.className='output-setting-pair';
  for(const field of fields)row.appendChild(field);
  section.appendChild(row);
}
function outputFieldName(key) {
  for(const group of variableGroups(key)){
    const item=group.fields.find(field=>field.key===key);
    if(item)return {label:item.label,category:group.label};
  }
  return {label:key.split('.').pop().replace(/_/g,' '),category:'Dokumentdaten'};
}

/**
 * Editierbarer Briefkopf-Text mit sichtbaren Datenfeld-Chips statt {{code}}.
 * Gespeichert wird weiterhin das bisherige ReportLab-kompatible Textformat,
 * sodass ältere Vorlagen/PDF-Bindings unverändert weiter funktionieren.
 */
function outputTextComposer(raw, update) {
  const panel=document.createElement('div');panel.className='output-text-composer';
  const caption=document.createElement('label');caption.className='output-composer-label';
  caption.textContent='Text und Datenfelder';panel.appendChild(caption);
  const editor=document.createElement('div');editor.className='output-rich-input';
  editor.contentEditable='true';editor.spellcheck=false;editor.setAttribute('role','textbox');
  editor.setAttribute('aria-label','Text und eingefügte Datenfelder');
  editor.setAttribute('aria-multiline','true');
  function chip(key) {
    const span=document.createElement('span');span.className='output-var-token';
    span.dataset.token=key;span.contentEditable='false';span.tabIndex=-1;
    const name=outputFieldName(key);span.textContent=name.label;
    span.title=name.category+' · '+key;return span;
  }
  let parent=editor;const ancestors=[editor];
  const tokenPattern=/(\{\{\s*([A-Za-z_]\w*(?:\.[A-Za-z_]\w*){0,7})\s*\}\}|<br\s*\/?\s*>|<\/?(?:b|strong|i|u)>)/gi;
  let cursor=0;
  for(const match of String(raw||'').matchAll(tokenPattern)){
    if(match.index>cursor)parent.appendChild(document.createTextNode(String(raw).slice(cursor,match.index)));
    const token=match[0];
    if(match[2])parent.appendChild(chip(match[2]));
    else if(/^<br/i.test(token))parent.appendChild(document.createElement('br'));
    else if(/^<\//.test(token)){
      if(ancestors.length>1){ancestors.pop();parent=ancestors[ancestors.length-1];}
    }else{
      const tag=/^<\s*(?:b|strong)/i.test(token)?'b':/^<i/i.test(token)?'i':'u';
      const node=document.createElement(tag);parent.appendChild(node);ancestors.push(node);parent=node;
    }
    cursor=match.index+token.length;
  }
  if(cursor<String(raw||'').length)parent.appendChild(document.createTextNode(String(raw).slice(cursor)));
  function serialize(node) {
    if(node.nodeType===Node.TEXT_NODE)return esc(node.textContent||'');
    if(node.nodeType!==Node.ELEMENT_NODE)return '';
    if(node.dataset?.token)return '{{'+node.dataset.token+'}}';
    const tag=node.tagName.toLowerCase();if(tag==='br')return '<br/>';
    const text=Array.from(node.childNodes).map(serialize).join('');
    if(['b','strong'].includes(tag))return '<b>'+text+'</b>';
    if(tag==='i'||tag==='em')return '<i>'+text+'</i>';
    if(tag==='u')return '<u>'+text+'</u>';
    return text+(tag==='div'||tag==='p'?'<br/>':'');
  }
  const persist=()=>update(Array.from(editor.childNodes).map(serialize).join('').replace(/(?:<br\/>)+$/,''));
  let lastCaret=null;
  const rememberCaret=()=>{
    const selection=window.getSelection();
    if(selection?.rangeCount && editor.contains(selection.getRangeAt(0).commonAncestorContainer))
      lastCaret=selection.getRangeAt(0).cloneRange();
  };
  editor.addEventListener('keyup',rememberCaret);
  editor.addEventListener('mouseup',rememberCaret);
  editor.addEventListener('blur',rememberCaret);
  editor.addEventListener('input',()=>{rememberCaret();persist();});
  editor.addEventListener('paste',event=>{
    event.preventDefault();document.execCommand('insertText',false,event.clipboardData.getData('text/plain'));
  });
  panel.appendChild(editor);

  const picker=document.createElement('div');picker.className='output-field-browser';
  const pickerHead=document.createElement('div');pickerHead.className='output-picker-title';
  pickerHead.textContent='Datenfeld einfügen';picker.appendChild(pickerHead);
  const searchbar=document.createElement('div');searchbar.className='output-picker-controls';
  const search=document.createElement('input');search.type='search';search.className='input';
  search.placeholder='Feld suchen …';search.setAttribute('aria-label','Datenfeld suchen');
  const category=document.createElement('select');category.className='select';
  category.setAttribute('aria-label','Datenfeld-Kategorie');category.add(new Option('Alle Kategorien','*'));
  const groups=variableGroups();
  for(const group of groups)category.add(new Option(group.label,group.key));
  searchbar.append(search,category);picker.appendChild(searchbar);
  const results=document.createElement('div');results.className='output-picker-results';picker.appendChild(results);
  function insert(key){
    const token=chip(key);
    const selection=window.getSelection();
    let range=lastCaret?.cloneRange();
    if(!range || !editor.contains(range.commonAncestorContainer)){
      range=document.createRange();range.selectNodeContents(editor);range.collapse(false);
    }
    editor.focus();selection.removeAllRanges();selection.addRange(range);
    range.deleteContents();range.insertNode(token);
    // Das kleine Leerzeichen ermöglicht direktes Weitertippen nach der Variable.
    const gap=document.createTextNode('\u00a0');token.after(gap);
    range.setStartAfter(gap);range.collapse(true);
    selection.removeAllRanges();selection.addRange(range);
    lastCaret=range.cloneRange();persist();editor.focus();
  }
  const render=()=>{
    results.replaceChildren();const query=search.value.trim().toLocaleLowerCase('de');
    let count=0;
    for(const group of groups){
      if(category.value!=='*'&&category.value!==group.key)continue;
      for(const field of group.fields){
        if(query&&!`${field.label} ${field.key} ${group.label}`.toLocaleLowerCase('de').includes(query))continue;
        const button=document.createElement('button');button.type='button';button.className='output-field-choice';
        const label=document.createElement('span');label.textContent=field.label;
        const info=document.createElement('small');info.textContent=group.label;
        button.append(label,info);button.title=field.key;
        button.addEventListener('click',()=>insert(field.key));results.appendChild(button);
        count++;if(count>=80)break;
      }
      if(count>=80)break;
    }
    if(!count){const empty=document.createElement('p');empty.className='output-field-empty';
      empty.textContent='Keine passenden Felder gefunden.';results.appendChild(empty);}
  };
  search.addEventListener('input',render);category.addEventListener('change',render);render();
  panel.appendChild(picker);return panel;
}

function renderOutputSettings(form){
  const cfg=S.spec.output_format;if(!cfg)return;
  const header=outputHeaderNode();
  const field=OUTPUT_HEADER_FIELDS.some(([k])=>k===S.outputField)?S.outputField:'company_text';
  S.outputField=field;form.replaceChildren();outputDisplayMeasure(field);
  if(!header){
    const missing=outputSection('Briefkopf fehlt');
    const restore=document.createElement('button');restore.className='btn primary';restore.type='button';
    restore.textContent='Briefkopf hinzufügen';
    restore.addEventListener('click',()=>outputChange(()=>{
      S.spec.decorations||={all:[],first:[],later:[]};S.spec.decorations.all||=[];
      S.spec.decorations.all.push({id:uid('header'),type:'document_header',props:{
        company_text:'<b>{{firma.name}}</b><br/>{{firma.adresse}}<br/>{{firma.kontakt}}',
        recipient_text:'{{kunde.name}}<br/>{{kunde.adresse}}',
        details_text:'{{beleg.nummer_label}}: {{beleg.nummer}}<br/>Datum: {{beleg.datum}}',
        sender_text:'{{firma.name}} · {{firma.adresse}}',
        sortwareImageId:'firma.logo',file:'',show_logo:true
      },children:[]});
    },{refreshProps:true}));missing.appendChild(restore);form.appendChild(missing);return;
  }

  // Ausgabeart, Umschlag, Briefbogen und Papierformat sind in der
  // Ausgabetypenverwaltung bzw. unter „Seite“ definiert. Sie werden hier
  // bewusst nicht erneut angeboten.
  const fields=outputSection('Briefkopf-Bereich');
  const select=document.createElement('select');select.className='select output-region-picker';
  select.setAttribute('aria-label','Briefkopf-Bereich auswählen');
  for(const [key,label] of OUTPUT_HEADER_FIELDS)select.add(new Option(label,key));
  select.value=field;select.addEventListener('change',()=>outputSelectField(select.value));
  fields.appendChild(select);form.appendChild(fields);

  const selected=OUTPUT_HEADER_FIELDS.find(([key])=>key===field);
  const properties=outputSection(selected[1]);
  if(field!=='logo'){
    properties.appendChild(outputTextComposer(String(header.props[field]||''),value=>{
      if(value===header.props[field])return;
      outputChange(()=>{header.props[field]=value;});
    }));
  }else{
    properties.appendChild(propField({key:'show_logo',label:'Logo anzeigen',type:'bool'},header.props.show_logo!==false,
      (_,v)=>outputChange(()=>{header.props.show_logo=v;},{refreshProps:true})));
    const upload=document.createElement('div');upload.className='output-logo-actions';
    const browse=document.createElement('button');browse.type='button';browse.className='btn secondary small';browse.textContent='Eigenes Logo wählen …';
    browse.addEventListener('click',()=>{
      const input=document.createElement('input');input.type='file';input.accept='image/png,image/jpeg';
      input.addEventListener('change',()=>{
        const file=input.files?.[0];if(!file)return;
        if(file.size>5_000_000)return toast('Bild größer als 5 MB.','warn');
        const reader=new FileReader();reader.onload=()=>outputChange(()=>{
          header.props.file=reader.result;header.props.sortwareImageId='';header.props.show_logo=true;
        },{refreshProps:true});reader.readAsDataURL(file);
      });input.click();
    });upload.appendChild(browse);
    const restore=document.createElement('button');restore.type='button';restore.className='btn ghost small';
    restore.textContent='Firmenlogo verwenden';restore.addEventListener('click',()=>outputChange(()=>{
      header.props.file='';header.props.sortwareImageId='firma.logo';header.props.show_logo=true;
    },{refreshProps:true}));upload.appendChild(restore);
    properties.appendChild(upload);
  }
  form.appendChild(properties);

  // Auch für automatisch berechnete Positionen immer exakte mm-Werte zeigen.
  // Die erste Änderung macht aus einem Standardmaß einen individuell
  // gespeicherten Override; „Standard“ stellt die DIN-Position wieder her.
  const position=outputSection('Position und Abmessungen (mm)');
  const current=outputRegionMm(field);
  const automatic=!(cfg.positions||{})[field];
  const info=document.createElement('div');info.className='output-position-status';
  info.textContent=automatic?'DIN-Standardposition':'Individuell positioniert';
  const reset=document.createElement('button');reset.type='button';reset.className='btn ghost small';
  reset.textContent='Auf Standard zurücksetzen';reset.disabled=automatic;
  reset.addEventListener('click',()=>outputChange(()=>{delete cfg.positions[field];},{refreshProps:true}));
  const tools=document.createElement('div');tools.className='output-position-tools';tools.append(info,reset);position.appendChild(tools);
  const pageWidth=pagePoints[0]*25.4/72,pageHeight=pagePoints[1]*25.4/72;
  const make=(key,label,max)=>propField({key,label,type:'number',min:0,max,step:0.1},
    Math.round((current[key]||0)*10)/10,(_,value)=>{
      if(value===''||!Number.isFinite(Number(value)))return;
      const v=Math.max(0,Math.min(max,Number(value)));
      // Textfelder innerhalb der Seite halten, auch beim manuellen Eingeben.
      const rect={...outputRegionMm(field),[key]:v};
      if(rect.x+rect.width>pageWidth||rect.top+(rect.height||10)>pageHeight)return;
      outputChange(()=>{cfg.positions||={};cfg.positions[field]=rect;});
      info.textContent='Individuell positioniert';reset.disabled=false;
    });
  outputPair(position,[make('x','X · links',pageWidth),make('top','Y · oben',pageHeight)]);
  outputPair(position,[make('width','Breite',pageWidth),
    ...(field==='logo'?[make('height','Höhe',pageHeight)]:[])]);
  form.appendChild(position);

  if(field!=='logo'){
    const style=cfg.styles?.[field] || {};
    const defaults=OUTPUT_HEADER_DEFAULTS[field] || {};
    const font=outputSection('Schriftgestaltung');
    const change=(key,value)=>outputChange(()=>{
      cfg.styles||={};cfg.styles[field]={...(cfg.styles[field]||{}),[key]:value};
    });
    font.appendChild(propField({key:'fontName',label:'Schriftart',type:'select',options:[
      {value:'Helvetica',label:'Arial / Helvetica'},{value:'Times-Roman',label:'Times New Roman'},
      {value:'Courier',label:'Courier New'}]},style.fontName||'Helvetica',change));
    outputPair(font,[
      propField({key:'fontSize',label:'Größe (pt)',type:'number',min:4,max:72,step:.5},style.fontSize||defaults.fontSize||10,change),
      propField({key:'align',label:'Ausrichtung',type:'select',options:[
        {value:'left',label:'Links'},{value:'center',label:'Zentriert'},
        {value:'right',label:'Rechts'}]},style.align||defaults.align||'left',change)]);
    font.appendChild(propField({key:'color',label:'Textfarbe',type:'color'},style.color||'#333333',change));
    form.appendChild(font);
  }
}

function outputAttachRegion(element,node,group,field,region,scale,pageIdx){
  if(!S.outputMode)return;
  element.tabIndex=0;
  const metric=document.createElement('span');metric.className='output-region-measure';
  const updateMetric=rect=>{metric.textContent=outputMeasureLabel(rect);if(S.outputField===field)outputDisplayMeasure(field,rect);};
  updateMetric(outputRegionMm(field));element.appendChild(metric);
  element.addEventListener('focus',()=>{S.outputField=field;outputDisplayMeasure(field);});
  element.addEventListener('keydown',event=>{
    const move={ArrowLeft:[-1,0],ArrowRight:[1,0],ArrowUp:[0,-1],ArrowDown:[0,1]}[event.key];
    if(!move||event.altKey||event.ctrlKey||event.metaKey)return;
    event.preventDefault();event.stopPropagation();
    const delta=event.shiftKey?2:0.1,rect=outputRegionMm(field),width=pagePoints[0]*25.4/72,height=pagePoints[1]*25.4/72;
    const round=n=>Math.round(n*10)/10;
    outputChange(()=>{
      S.spec.output_format.positions||={};
      S.spec.output_format.positions[field]={...rect,
        x:round(Math.min(Math.max(0,rect.x+move[0]*delta),width-rect.width)),
        top:round(Math.min(Math.max(0,rect.top+move[1]*delta),height-(rect.height||10)))};
    },{refreshProps:true});
    // renderCanvas ersetzt die DOM-Flächen. Den Tastaturfokus auf die neue
    // Fläche zurückgeben, damit mehrere Pfeiltasten hintereinander wirken.
    document.querySelector(`.output-region[data-field="${field}"]`)?.focus({preventScroll:true});
  });
  element.addEventListener('click',event=>{event.preventDefault();event.stopPropagation();});
  element.addEventListener('pointerdown',event=>{
    if(event.button!==0 || (field==='recipient_text' && pageIdx>0))return;
    event.preventDefault();event.stopPropagation();
    S.outputField=field;S.sel=node.id;S.selKind='deco';S.selDecoGroup=group;
    document.querySelectorAll('.output-region.active').forEach(el=>el.classList.remove('active'));
    element.classList.add('active');outputDisplayMeasure(field);renderProps();
    const start={x:event.clientX,y:event.clientY},rect=element.getBoundingClientRect();
    const resized=!!event.target.closest('.output-region-resize');
    const mm=25.4/72;
    let changed=false;
    try{element.setPointerCapture(event.pointerId);}catch(_e){}
    const move=ev=>{
      if(!element.hasPointerCapture?.(ev.pointerId))return;
      const dx=ev.clientX-start.x,dy=ev.clientY-start.y;
      if(Math.abs(dx)+Math.abs(dy)>3)changed=true;
      if(changed){
        const current=outputRegionMm(field),mm=25.4/72;
        const rounded=n=>Math.round(n*10)/10;
        const pageW=pagePoints[0]*mm,pageH=pagePoints[1]*mm;
        let next={...current};
        if(resized){
          next.width=rounded(Math.min(Math.max(5,current.width+dx/scale*mm),pageW-current.x));
          if(field==='logo')next.height=rounded(Math.min(Math.max(5,(current.height||22)+dy/scale*mm),pageH-current.top));
          element.style.width=Math.max(16,rect.width+dx)+'px';
          if(field==='logo')element.style.height=Math.max(12,rect.height+dy)+'px';
        }else{
          next.x=rounded(Math.min(Math.max(0,current.x+dx/scale*mm),pageW-current.width));
          next.top=rounded(Math.min(Math.max(0,current.top+dy/scale*mm),pageH-(current.height||10)));
          element.style.transform=`translate(${dx}px, ${dy}px)`;
        }
        updateMetric(next);
        const fields=document.querySelectorAll('#pane-props .output-settings-section input[type="number"]');
        // Realtime-Zahlen während der Mausbewegung, ohne Undo-Verlauf mit
        // Zwischenständen zu füllen oder den Fokus des Editors zu verlieren.
        if(fields.length>=3){fields[0].value=outputMm(next.x).replace(',','.');
          fields[1].value=outputMm(next.top).replace(',','.');fields[2].value=outputMm(next.width).replace(',','.');
          if(fields[3]&&next.height!=null)fields[3].value=outputMm(next.height).replace(',','.');}
      }
    };
    const finish=ev=>{
      element.removeEventListener('pointermove',move);
      element.removeEventListener('pointerup',finish);
      element.removeEventListener('pointercancel',cancel);
      if(!changed){renderCanvas();outputScrollToCurrentField();return;}
      const dx=(ev.clientX-start.x)/scale*mm,dy=(ev.clientY-start.y)/scale*mm;
      const current=outputRegionMm(field);
      const widthPt=pagePoints[0],heightPt=pagePoints[1];
      const round=v=>Math.round(v*10)/10;
      const clamp=(n,low,high)=>Math.min(Math.max(n,low),Math.max(low,high));
      outputChange(()=>{
        const positions=S.spec.output_format.positions ||= {};
        const next={...current};
        if(resized){
          next.width=round(clamp(current.width+dx,5,widthPt*mm-current.x));
          if(field==='logo')next.height=round(clamp((current.height||22)+dy,5,heightPt*mm-current.top));
        }else{
          next.x=round(clamp(current.x+dx,0,widthPt*mm-current.width));
          next.top=round(clamp(current.top+dy,0,heightPt*mm-(current.height||10)));
        }
        positions[field]=next;
      },{refreshProps:true});
      outputScrollToCurrentField();
    };
    const cancel=()=>{element.removeEventListener('pointermove',move);element.removeEventListener('pointerup',finish);element.removeEventListener('pointercancel',cancel);renderCanvas();};
    element.addEventListener('pointermove',move);element.addEventListener('pointerup',finish);element.addEventListener('pointercancel',cancel);
  });
  const handle=document.createElement('span');handle.className='output-region-resize';
  handle.title='Breite'+(field==='logo'?' und Höhe':'')+' durch Ziehen ändern';
  element.appendChild(handle);
}


async function previewOutputFormat() {
  busy(true);
  try{
    const {blob}=await postBlob('/api/render',{spec:S.spec});
    const pdf=await pdfjsLib.getDocument({data:await blob.arrayBuffer()}).promise;
    const body=document.createElement('div');body.className='output-pdf-preview';
    openModal('Ausgabetyp · Vorschau im Beispieldokument',body,[modalBtn('Schließen','ghost',closeModal,'i-close')],'i-eye');
    for(let n=1;n<=pdf.numPages;n++){
      const page=await pdf.getPage(n),base=page.getViewport({scale:1});
      const viewport=page.getViewport({scale:Math.min(1.4,(body.clientWidth || 750)/base.width)});
      const canvas=document.createElement('canvas');canvas.width=viewport.width;canvas.height=viewport.height;
      body.appendChild(canvas);await page.render({canvasContext:canvas.getContext('2d'),viewport}).promise;
    }
    pdf.destroy();
  }catch(e){toast(e.message,'err');}finally{busy(false);}
}
