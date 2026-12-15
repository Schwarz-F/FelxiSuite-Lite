"use strict";
/* Sortware-only Bridge: kein JSON-Download, keine freien Python-Werkzeuge.
 * Der Desktop-Designer behält seinen eigenen Prozess und sein eigenes Icon.
 */

function sortwareUnsaved(go) {
  if (S.dirty) {
    return confirmDialog("Ungespeicherte Änderungen",
      "Die aktuelle Vorlage wurde geändert. Bitte zuerst speichern oder die Änderungen bewusst verwerfen.",
      "Änderungen verwerfen", go);
  }
  return go();
}

function sortwareLoadDocument(doc) {
  const spec = normalizeSpec(doc.spec);
  if (!doc.meta?.id || !spec) throw new Error("Ungültiger Bibliothekseintrag");
  S.sortware = {id:doc.meta.id, revision:doc.revision};
  installDesignerModes(doc);
  loadSpec(spec, `Sortware · ${doc.meta.name} · Version ${doc.revision}`);
  if(S.outputMode)document.querySelector('.tabs[data-group="left"] [data-pane="page"]')?.click();
  else activateSortwareTab();
  closeModal();
}

function sortwareNewTemplate() {
  if(S.outputMode)return newOutputFormat();
  const input = document.createElement("input");
  input.className = "input"; input.value = "Neue ReportLab-Vorlage";
  input.maxLength = 160;
  const body = document.createElement("div");
  body.appendChild(Object.assign(document.createElement("label"), {textContent:"Name der neuen Sortware-Vorlage"}));
  body.appendChild(input);
  const create = async () => {
    if (!input.value.trim()) return toast("Bitte einen Vorlagennamen angeben", "warn");
    try {
      const doc = await apiJson("/api/sortware/new", {name:input.value.trim()});
      sortwareLoadDocument(doc);
      toast("Neue Vorlage in Sortware angelegt.");
    } catch(e) { toast(e.message, "err"); }
  };
  sortwareUnsaved(() => {
    openModal("Neue Sortware-Vorlage", body, [
      modalBtn("Abbrechen","ghost",closeModal,"i-close"),
      modalBtn("Vorlage anlegen","primary",create,"i-plus")], "i-new");
    input.focus(); input.select();
  });
}

async function sortwareTemplateList(systemOnly = false) {
  try {
    // Beim ÖFFNEN zwischen Vorlagen und Ausgabetypen wählen; der Designer
    // selbst hat keine Modus-Tabs und wechselt erst nach der Dateiauswahl.
    const scopes = systemOnly ? [S.outputMode?'outputs':'templates'] : ['templates', 'outputs'];
    const collections = Object.fromEntries(await Promise.all(scopes.map(async scope =>
      [scope, await apiJson('/api/sortware/templates?scope=' + scope)])));
    const body = document.createElement('div');body.className='sortware-library-picker';
    const tabs = document.createElement('div');tabs.className='sortware-library-tabs';
    const listing = document.createElement('div');listing.className='sortware-templates-list';
    const state = {scope:systemOnly?'templates':S.outputMode?'outputs':'templates'};
    const draw=()=>{
      tabs.replaceChildren();listing.replaceChildren();
      for(const scope of scopes){
        const tab=document.createElement('button');tab.type='button';
        tab.className='btn '+(state.scope===scope?'primary':'ghost');
        tab.textContent=scope==='outputs'?'Ausgabetypen':'Dokumentvorlagen';
        tab.setAttribute('aria-pressed',String(state.scope===scope));
        tab.addEventListener('click',()=>{state.scope=scope;draw();});tabs.appendChild(tab);
      }
      const entries=(collections[state.scope]||[]).filter(m=>!systemOnly || (state.scope==='outputs'?m.builtin_key:(m.system_key||String(m.name||'').startsWith('Systemlayout'))));
      if(!entries.length){
        const empty=document.createElement('p');empty.className='pane-hint';
        empty.textContent=state.scope==='outputs'?'Keine Ausgabetypen vorhanden.':'Keine Dokumentvorlagen vorhanden.';
        listing.appendChild(empty);
      }
      for(const meta of entries){
        const btn=document.createElement('button');btn.type='button';btn.className='sortware-template-choice';
        const description=state.scope==='outputs'
          ? `${meta.art==='brief'?'Druckausgabe':'Digital'} · ${meta.size||'A4'} · ${meta.orientation==='landscape'?'Querformat':'Hochformat'}`
          : meta.dokumenttyp||'Dokumentvorlage';
        btn.innerHTML=`<strong>${esc(meta.name)}</strong><small>${esc(description)} · v${Number(meta.revision)||1}</small>`;
        btn.addEventListener('click',async()=>{
          try{const doc=await apiJson('/api/sortware/select',{template_id:meta.id,scope:state.scope});sortwareLoadDocument(doc);}
          catch(e){toast(e.message,'err');}
        });listing.appendChild(btn);
      }
    };
    body.append(tabs,listing);draw();
    openModal(systemOnly?'Systemvorlagen öffnen':'Dokumentvorlage oder Ausgabetyp öffnen',body,
      [modalBtn('Schließen','ghost',closeModal,'i-close')],'i-folder');
  } catch(e){toast(e.message,'err');}
}
function sortwareOpenTemplate() { sortwareUnsaved(() => sortwareTemplateList(false)); }
function sortwareSystemTemplates() { sortwareUnsaved(() => sortwareTemplateList(true)); }

async function previewPdfInBrowser() {
  if(S.outputMode)return previewOutputFormat();
  busy(true);
  try {
    // PDF wird ausschließlich auf Anforderung erzeugt. Zufälliger Einmal-Link
    // statt einer öffentlich erreichbaren oder dauerhaft gespeicherten Datei.
    const data = await apiJson("/api/preview/browser", {spec:S.spec});
    const link = document.createElement("a");
    link.href = data.url;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    document.body.appendChild(link);
    link.click(); link.remove();
    toast("PDF-Vorschau wurde im Standardbrowser geöffnet.");
  } catch (e) { toast("Vorschau: " + e.message,"err"); }
  finally { busy(false); }
}

async function sortwareHostAction(action) {
  try {
    if (typeof nativeSave==='function') nativeSave();
    if (S.dirty) await saveSpecFile();
    if (S.dirty) return toast('Bitte die Änderungen zuerst erfolgreich speichern.','warn');
    await apiJson('/api/sortware/document/action',{action});
    toast(action==='sync'?'Dokumentdaten werden übernommen.':action==='create'?'Dokument wird angelegt.':action==='output-formats'?'Ausgabetypen werden geöffnet.':'Das Fenster für die Dokumentdaten wird geöffnet.');
  } catch(e) {toast(e.message,'err');}
}

function installSortwareHostActions() {
  if (!S.hostOptions) return;
  const cancel=document.createElement('button');cancel.type='button';cancel.className='btn secondary';
  cancel.id='btnCancelDocument';cancel.textContent='Abbrechen';
  const cancelDocument=async()=>{try {await apiJson('/api/sortware/document/action',{action:'cancel'});}catch(e){toast(e.message,'err');}};
  cancel.onclick=()=>S.dirty ? confirmDialog('Ungespeicherte Änderungen',
    'Änderungen im Dokumenteditor verwerfen und abbrechen?', 'Verwerfen', cancelDocument) : cancelDocument();
  document.querySelector('#btnSave').before(cancel);
  const formats=document.createElement('button');formats.type='button';formats.className='btn secondary';
  formats.title='Ausgabetypen bearbeiten und anlegen';formats.setAttribute('aria-label',formats.title);
  formats.innerHTML=icon('i-layers');formats.onclick=()=>sortwareHostAction('output-formats');
  document.querySelector('#btnSave').after(formats);
  const create=document.createElement('button');create.type='button';create.className='btn primary';
  create.id='btnCreateDocument';create.textContent='Dokument anlegen';
  create.onclick=()=>sortwareHostAction('create');document.querySelector('#btnRender').after(create);
  const ribbon=document.querySelector('#editorRibbon');
  const dataButton=document.createElement('button');dataButton.type='button';
  dataButton.className='btn secondary';dataButton.id='btnDocumentData';
  dataButton.textContent='Dokumentdaten bearbeiten';
  dataButton.onclick=()=>sortwareHostAction('tab:'+(S.hostOptions.tabs[0]||'Allgemein'));
  document.querySelector('#btnRender').before(dataButton);
  if(S.hostOptions.embedded){
    document.body.classList.add('embedded-sortware');
    let fitTimer;
    new ResizeObserver(()=>{
      clearTimeout(fitTimer);fitTimer=setTimeout(()=>{
        const canvas=document.querySelector('#canvas');
        if(!canvas || !S.spec)return;
        const width=(typeof pagePoints!=='undefined' && pagePoints[0]) || 612;
        const zoom=Math.min(1.2,Math.max(.2,(canvas.clientWidth-56)/width));
        if(Math.abs(zoom-S.zoom)>.015){S.zoom=zoom;renderCanvas();}
      },60);
    }).observe(document.querySelector('#canvas'));
  }
  if(!S.hostOptions.embedded){
    const help=document.createElement('span');help.textContent='Dokumentdaten stehen im Sortware-Erfassungsbereich zur Verfügung.';
    ribbon.querySelector('nav').appendChild(help);
  }
  setInterval(async()=>{
    if (S.dirty) return;
    try {
      const doc=await apiJson('/api/sortware/document/context');
      if(doc.host?.number && doc.host.number!==S.documentNumber){S.documentNumber=doc.host.number;syncTitle();}
      if(doc.host?.created && !create.disabled){create.disabled=true;create.textContent='Dokument angelegt';toast('Dokument '+doc.host.created+' wurde in Sortware angelegt.');}
      if (doc.revision>S.documentRevision) {
        S.documentRevision=doc.revision;loadSpec(normalizeSpec(doc.spec),'Sortware · '+doc.name);
      }
    } catch(_e) {}
  },500);
}
