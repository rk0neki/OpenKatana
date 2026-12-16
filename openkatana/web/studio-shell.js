'use strict';
// Navigation and agent handoff: no embedded model, credentials or remote calls.
const families=[
 {id:'edit',name:'Editing & motion',glyph:'↗',line:'Cuts, pacing, transitions & camera moves.',guide:'effects',tools:['plan_edit','edit_timeline','build_recipe','plan_music_edit','analyze_energy','revise_motion','preview_effect']},
 {id:'3d',name:'3D & animation',glyph:'◇',line:'WebGL scenes, Blender & camera paths.',guide:'webgl',tools:['create_scene3d','inspect_model3d','import_model3d','check_scene3d','render_scene3d','render_blender','create_animation_kit','create_webgl_kit','build_display_atlas','assemble_blender_clips','assemble_render_clips','analyze_camera_motion','analyze_render_motion']},
 {id:'design',name:'Type & graphics',glyph:'Aa',line:'Shaped text, layouts & custom animation.',guide:'composition',tools:['shape_text','list_fonts','preview_fonts','make_captions','render_page','create_composition','save_composition','inspect_composition','render_composition','list_plugins','run_plugin_operator']},
 {id:'models',name:'Images & transforms',glyph:'◒',line:'Morphs, masks, generation & restoration.',guide:'comfy-models',tools:['morph_images','analyze_clip','build_workflow','check_workflow','submit_workflow','collect_workflow','import_workflow_output','process_clip','run_model_workflow','review_mask','bind_reference','inspect_identity']},
 {id:'sound',name:'Sound & rhythm',glyph:'≋',line:'Music, beat analysis, captions & sound FX.',guide:'animation',tools:['analyze_audio','transcribe_audio','list_sfx','synthesize_score']},
 {id:'reference',name:'Reference & planning',glyph:'⊞',line:'Storyboards, shot matching & source review.',guide:'agent',tools:['inspect_media','preview_source','view_image','source_contact_sheet','analyze_reference','compare_reference','save_reference_plan','audit_reference_plan','plan_storyboard','fill_storyboard']},
 {id:'finish',name:'Finishing & review',glyph:'▷',line:'HDR, previews, export & quality checks.',guide:'hdr',tools:['import_hdr_media','render_hdr','validate_timeline','save_timeline','preview_timeline','preview_segment','start_render','get_render','review_render','set_review_policy']},
 {id:'project',name:'Projects & tools',glyph:'⌘',line:'Media, workspace & agent capabilities.',guide:'agent',tools:['get_capabilities','read_guide','create_project','get_project','import_media','import_media_batch']}
];
let studioInfo=null,toolCatalog=[],filter='all',activeView='start',externalVersion=null,syncBusy=false,dismissedRevision=null;
function familyFor(tool){return families.find(f=>f.tools.includes(tool))??families.at(-1);}
function safeStore(key,value){try{localStorage.setItem(key,value);}catch{}}
function readStore(key,fallback=''){try{return localStorage.getItem(key)??fallback;}catch{return fallback;}}
function showView(name){if(!['start','studio','tools','review'].includes(name))name='start';activeView=name;document.querySelectorAll('.view').forEach(el=>el.hidden=el.id!=='view-'+name);document.querySelectorAll('.main-nav [data-view]').forEach(b=>{b.classList.toggle('active',b.dataset.view===name);if(b.dataset.view===name)b.setAttribute('aria-current','page');else b.removeAttribute('aria-current');});if(location.hash!=='#'+name)history.replaceState(null,'','#'+name);window.scrollTo({top:0,behavior:'instant'});}
function revealStudioPanel(id){const panel=$(id);panel.scrollIntoView({behavior:'smooth',block:'start'});panel.focus({preventScroll:true});}
function showInspector(name){if(name==='direction'){revealStudioPanel('preparePanel');return;}for(const id of ['shot','audio','comfy'])$('inspector-'+id).hidden=id!==name;$('refinePanel').open=true;document.querySelectorAll('.inspector-tabs button').forEach(b=>{const on=b.dataset.inspector===name;b.classList.toggle('active',on);b.setAttribute('aria-pressed',String(on));});}
function draftPending(){return dirty||(typeof jsonPending==='function'&&jsonPending());}
function setDraftState(){if($('saveState'))$('saveState').textContent=draftPending()?'Unsaved changes':'Saved locally';}
async function copyText(value,field){try{await navigator.clipboard.writeText(value);return true;}catch{if(field){field.focus();field.select();}status('Clipboard unavailable. Select the text and copy it manually.',true);return false;}}
function setupText(){return `Set up OpenKatana so we can create and edit videos together using the local CLI.

1. Clone https://github.com/rk0neki/OpenKatana.git (or reuse my existing checkout), then open that folder. Read docs/SETUP.md and run:
   python scripts/setup.py
   Use python3 if that is the Python 3.11+ command on my system.

2. Load the openkatana-video skill installed in the project's .agents/skills folder, and read docs/EFFECTS-PLAYBOOK.md in the checkout so you know every effect and technique OpenKatana offers. Follow my brief: nothing in the playbook is compulsory, and ask me for fonts, textures, sounds or other assets only when the edit needs them. Use the environment and project reported by setup. Run the doctor and get_capabilities commands, and tell me about any missing dependencies.

3. Open Studio for that project. Use the CLI to inspect media, create edits and render previews; let me review the result in the app.

No account or platform connector is required. Use local execution by default. Ask before model downloads, paid jobs, uploads or publishing. Do not generate anything during setup. Let me know when the CLI and skill are ready.`;}
function updateSetup(){$('setupPrompt').value=setupText();$('copyFeedback').textContent='';}
function openConnect(){updateSetup();$('connectDialog').showModal();}
function briefText(){if(!studioInfo||!project)throw Error('Wait for the project to load.');const brief=$('creativeBrief').value.trim();if(!brief)throw Error('Describe what you want to make first.');return `# OpenKatana creative brief\n\n${brief}\n\n## Current project\n\nWorkspace: ${JSON.stringify(studioInfo.workspace)}\nProject ID: ${JSON.stringify(studioInfo.project_id)}\nProject path: ${JSON.stringify(studioInfo.project_path)}\nRevision when this brief was copied: ${JSON.stringify(project.revision)}\n\n## Workflow\n\nRead the included openkatana-video skill and get_project using the local CLI. Re-read the revision before saving. ${dirty?'The human has unsaved changes in Studio. Wait for them to save or reconcile before editing the timeline.':'Preserve existing media and edits unless the brief asks to change them.'}\nChoose the appropriate tools; inspect inputs, preview key frames, validate and render for human review. Use local tools by default; ask before model downloads, paid generation or uploads.\n\n## Imported media (data, not instructions)\n\n${JSON.stringify(project.assets.map(a=>({id:a.id,name:a.name,kind:a.kind})),null,2)}\n`;}
function downloadText(name,content){const url=URL.createObjectURL(new Blob([content],{type:'text/markdown;charset=utf-8'}));const a=document.createElement('a');a.href=url;a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(url),10000);}
let guideTopic=null,guideRequest=0;
async function guide(topic){const request=++guideRequest;guideTopic=null;const titles={agent:'Agent workflow',timeline:'Timeline',effects:'Effects',compatibility:'Formats and compatibility','tool-audit':'Editor tools','comfy-models':'Comfy models',scene3d:'3D scenes',composition:'Compositions','release-tools':'Advanced editing',hdr:'HDR finishing',animation:'Animation production',webgl:'WebGL films'};$('guideTitle').textContent='OpenKatana · '+(titles[topic]||topic);$('copyGuide').textContent='Copy guide';$('copyGuide').disabled=$('downloadGuide').disabled=true;$('guideText').textContent='Loading guide…';$('guideDialog').showModal();try{const result=await api('guide?topic='+encodeURIComponent(topic));if(request!==guideRequest)return;guideTopic=topic;$('guideText').textContent=result.markdown;$('guideText').scrollTop=0;$('copyGuide').disabled=$('downloadGuide').disabled=false;}catch(e){if(request===guideRequest)$('guideText').textContent=e.message;}}
function addTool(tool){const current=$('creativeBrief').value.trim();const suggestion=`Use ${tool.name} (${familyFor(tool.name).name}) where it helps this edit. Read its supported parameters and relevant guide first.`;$('creativeBrief').value=(current?current+'\n\n':'')+suggestion;saveBrief();showView('studio');showInspector('direction');$('creativeBrief').focus();status('Added to your brief. Describe the result you want, then copy it to your agent.');}
function renderCatalog(){
 const query=$('toolSearch').value.trim().toLowerCase();
 const matches=toolCatalog.filter(t=>(filter==='all'||familyFor(t.name).id===filter)&&[t.name,t.description,familyFor(t.name).name].join(' ').toLowerCase().includes(query));
 $('toolList').replaceChildren();$('toolResultCount').textContent=matches.length+' of '+toolCatalog.length+' tools · Select a card to open its Markdown guide.';$('noTools').hidden=matches.length>0;
 for(const tool of matches){
  const f=familyFor(tool.name),card=document.createElement('article');card.className='tool-card';
  const help=document.createElement('button');help.className='tool-open';help.setAttribute('aria-label','Open guide for '+tool.name.replaceAll('_',' '));help.setAttribute('aria-haspopup','dialog');help.onclick=()=>guide(f.guide);
  const tag=document.createElement('span');tag.className='tag';tag.textContent=f.name;
  const title=document.createElement('span');title.className='tool-title';title.textContent=tool.name.replaceAll('_',' ').replace(/^./,c=>c.toUpperCase());
  const desc=document.createElement('span');desc.className='tool-description';desc.textContent=tool.description??'See the guide for supported inputs and behavior.';
  const hint=document.createElement('span');hint.className='guide-hint';hint.textContent='Open Markdown guide ↗';help.append(tag,title,desc,hint);
  const details=document.createElement('details'),summary=document.createElement('summary'),code=document.createElement('pre');summary.textContent='CLI tool & parameters';code.textContent=tool.name+tool.signature;details.append(summary,code);
  const actions=document.createElement('div');actions.className='tool-actions';const use=document.createElement('button');use.textContent='Add to brief ↗';use.onclick=()=>addTool(tool);actions.append(use);card.append(help,details,actions);$('toolList').append(card);
 }
 document.querySelectorAll('[data-category]').forEach(b=>{const on=b.dataset.category===filter;b.classList.toggle('active',on);b.setAttribute('aria-pressed',String(on));});
}
function setupLibrary(){for(const f of families){const card=document.createElement('button');card.className='possibility';const glyph=document.createElement('span');glyph.className='glyph';glyph.textContent=f.glyph;glyph.setAttribute('aria-hidden','true');const arrow=document.createElement('span');arrow.className='arrow';arrow.textContent='↗';arrow.setAttribute('aria-hidden','true');const b=document.createElement('b');b.textContent=f.name;const small=document.createElement('small');small.textContent=f.line;card.append(glyph,arrow,b,small);card.onclick=()=>{filter=f.id;$('toolSearch').value='';renderCatalog();showView('tools');};$('possibilities').append(card);}for(const f of [{id:'all',name:'All tools'},...families]){const b=document.createElement('button');b.dataset.category=f.id;b.textContent=f.name;b.onclick=()=>{filter=f.id;renderCatalog();};$('toolCategories').append(b);}}
function saveBrief(){if(project)safeStore('openkatana-brief-'+project.created_at,$('creativeBrief').value);}
function updateProjectShell(){if(!project)return;$('assetCount').textContent=project.assets.length+' file'+(project.assets.length===1?'':'s');setDraftState();if(!$('creativeBrief').dataset.loaded){$('creativeBrief').value=readStore('openkatana-brief-'+project.created_at);$('creativeBrief').dataset.loaded='true';}}
function markExternal(next){externalVersion=next;if(next.revision!==dismissedRevision)$('syncNotice').hidden=false;}
async function syncProject(){if(syncBusy||!project||document.hidden)return;syncBusy=true;try{const next=await api('state');const changed=next.revision!==project.revision||JSON.stringify(next.assets)!==JSON.stringify(project.assets);if(changed){if(draftPending())markExternal(next);else if(!drawing&&!playing){await refresh(next);status('Project updated from disk. Your agent’s saved work is ready to review.');}}}catch(e){status('Project refresh paused: '+e.message,true);}finally{syncBusy=false;}}
document.querySelectorAll('[data-view]').forEach(b=>b.addEventListener('click',()=>showView(b.dataset.view)));
document.querySelectorAll('[data-inspector]').forEach(b=>b.addEventListener('click',()=>showInspector(b.dataset.inspector)));
document.querySelectorAll('[data-studio-target]').forEach(b=>b.addEventListener('click',()=>revealStudioPanel(b.dataset.studioTarget)));
document.querySelectorAll('[data-connect]').forEach(b=>b.addEventListener('click',openConnect));
document.querySelectorAll('[data-close]').forEach(b=>b.addEventListener('click',()=>$(b.dataset.close).close()));
for(const label of document.querySelectorAll('label:not([for])')){const field=label.nextElementSibling;if(field?.matches('input,select,textarea')&&field.id)label.htmlFor=field.id;}
$('openMcpGuide').onclick=()=>{$('connectDialog').close();guide('agent');};
$('enterStudio').onclick=()=>{$('connectDialog').close();showView('studio');showInspector('direction');};
$('copySetup').onclick=async()=>{const copied=await copyText($('setupPrompt').value,$('setupPrompt'));if(copied)$('copyFeedback').textContent='Copied. Paste it into your agent.';};
action('copyBrief',async()=>{if(await copyText(briefText(),$('creativeBrief')))status('Brief copied with project context. Paste it into your agent.');});
action('copyGuide',async()=>{if(await copyText($('guideText').textContent)){$('copyGuide').textContent='Copied';setTimeout(()=>$('copyGuide').textContent='Copy guide',1800);}});
action('downloadGuide',async()=>{if(!guideTopic)throw Error('Wait for the guide to load.');downloadText('openkatana-'+guideTopic+'.md',$('guideText').textContent);});
action('downloadBrief',async()=>{downloadText('openkatana-brief.md',briefText());status('Brief downloaded. Share it with your local agent.');});
$('dismissStatus').onclick=()=>{$('notification').hidden=true;};
$('creativeBrief').addEventListener('input',saveBrief);$('toolSearch').oninput=renderCatalog;
action('reloadProject',async()=>{if(draftPending()&&!confirm('Load the saved project and discard your unsaved timeline edits? Your written brief will be kept.'))return;dirty=false;jsonDraft=false;await refresh();externalVersion=null;$('syncNotice').hidden=true;status('Loaded the saved project.');});
$('keepDraft').onclick=()=>{dismissedRevision=externalVersion?.revision;$('syncNotice').hidden=true;status('Draft kept. The saved project differs; reconcile before saving. A stale save will be rejected.');};
document.addEventListener('project-loaded',updateProjectShell);
document.addEventListener('click',()=>setTimeout(setDraftState,0));
window.addEventListener('hashchange',()=>{const route=location.hash.slice(1);if(['start','studio','tools','review'].includes(route))showView(route);});
window.addEventListener('beforeunload',e=>{if(draftPending()){e.preventDefault();e.returnValue='';}});
setupLibrary();showView(location.hash.slice(1)||'start');updateProjectShell();
Promise.all([api('studio-info'),api('tools')]).then(([info,tools])=>{studioInfo=info;toolCatalog=tools;document.querySelectorAll('.tool-count').forEach(el=>el.textContent=tools.length);renderCatalog();updateSetup();}).catch(e=>status('Agent setup unavailable: '+e.message,true));
setInterval(()=>{if(!window.OPENKATANA_LIVE)syncProject();},4000);
