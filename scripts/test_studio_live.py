"""Real browser walkthrough against a disposable local project."""
import argparse,json,os,subprocess,sys,time
from pathlib import Path
from PIL import Image,ImageDraw
from playwright.sync_api import sync_playwright
from openkatana.projects import create,save,state
from openkatana.agent_api import TOOLS
from openkatana.render import chrome_path,write_json
from openkatana.gates import set_strict

def wait(page,expression,timeout=60000):
    deadline=time.monotonic()+timeout/1000
    while time.monotonic()<deadline:
        if page.evaluate('()=>'+expression):return
        time.sleep(.1)
    raise TimeoutError(page.locator('#status').inner_text())

def main():
    p=argparse.ArgumentParser();p.add_argument('--out',type=Path,required=True);args=p.parse_args();root=args.out.resolve();create(root,'Studio integration test')
    source=root/'test-plate.png';im=Image.new('RGB',(640,360),'#102735');d=ImageDraw.Draw(im);d.ellipse((200,50,440,320),fill='#e55d7c');d.rectangle((0,280,640,360),fill='#f0b756');im.save(source)
    proc=subprocess.Popen([sys.executable,'-m','openkatana','studio',str(root)],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
    try:
        address=json.loads(proc.stdout.readline())['studio'];errors=[]
        with sync_playwright() as pw:
            browser=pw.chromium.launch(executable_path=chrome_path(),headless=True,args=['--disable-gpu']);page=browser.new_page(viewport={'width':1440,'height':1000},permissions=['clipboard-read','clipboard-write']);page.on('pageerror',lambda e:errors.append(str(e)));page.goto(address)
            page.wait_for_selector('#projectName:has-text("Studio integration test")',state='attached')
            assert page.locator('#view-start').is_visible()
            assert not page.locator('.resume-bar, footer.statusbar').count()
            assert page.get_by_role('link',name='Give us a star on GitHub').get_attribute('href')=='https://github.com/rk0neki/OpenKatana'
            page.screenshot(path=str(root/'desktop-start.png'),full_page=True)
            page.locator('[data-connect]').first.click()
            setup=page.locator('#setupPrompt').input_value()
            assert 'https://github.com/rk0neki/OpenKatana.git' in setup
            assert 'python scripts/setup.py' in setup
            assert not page.locator('[data-agent]').count()
            assert str(root) not in setup and str(Path.home()) not in setup
            page.locator('#copySetup').click()
            wait(page,"document.getElementById('copyFeedback').textContent.startsWith('Copied')")
            assert page.evaluate('navigator.clipboard.readText()').replace('\r\n','\n')==setup
            page.locator('#connectDialog').screenshot(path=str(root/'onboarding.png'))
            page.locator('.mcp-setup>summary').click();page.locator('#openMcpGuide').click()
            assert not page.locator('#connectDialog').is_visible()
            wait(page,"document.getElementById('guideText').textContent.includes('Optional MCP setup')")
            page.keyboard.press('Escape');assert not page.locator('#guideDialog').is_visible()
            page.locator('.main-nav [data-view="tools"]').click()
            page.wait_for_selector('.tool-card')
            assert page.locator('.tool-card').count()==len(TOOLS)
            page.locator('#toolSearch').fill('morph_images')
            assert page.locator('.tool-card').count()==1
            page.locator('.tool-open').focus();page.keyboard.press('Enter')
            wait(page,"document.getElementById('guideText').textContent.includes('Comfy')")
            header=page.locator('#guideDialog .dialog-heading').bounding_box()
            page.locator('#guideText').evaluate('(el)=>el.scrollTop=el.scrollHeight')
            assert page.locator('#guideText').evaluate('(el)=>el.scrollTop')>0
            assert page.locator('#guideDialog .dialog-heading').bounding_box()==header
            page.locator('#copyGuide').click()
            wait(page,"document.getElementById('copyGuide').textContent==='Copied'")
            assert page.evaluate('navigator.clipboard.readText()').replace('\r\n','\n')==page.locator('#guideText').text_content().replace('\r\n','\n')
            with page.expect_download() as downloading:
                page.locator('#downloadGuide').click()
            download=downloading.value
            assert download.suggested_filename=='openkatana-comfy-models.md'
            guide_file=root/download.suggested_filename;download.save_as(str(guide_file))
            assert guide_file.read_text(encoding='utf-8')==page.locator('#guideText').text_content().replace('\r\n','\n')
            page.locator('#guideDialog').screenshot(path=str(root/'guide-scrolled.png'))
            page.get_by_role('button',name='Close guide').click()
            assert not page.locator('#guideDialog').is_visible()
            page.locator('.tool-card').get_by_role('button',name='Add to brief').click()
            assert 'morph_images' in page.locator('#creativeBrief').input_value()
            assert page.locator('#view-studio').is_visible()
            assert page.locator('.studio-steps button').count()==3
            assert not page.locator('#refinePanel').get_attribute('open')
            page.locator('#refinePanel>summary').click()
            page.locator('.inspector-tabs [data-inspector="comfy"]').click()
            page.locator('#workflowKind').select_option('qwen-generation')
            assert page.locator('#qwenComponents').is_visible()
            page.locator('#checkWorkflow').click();wait(page,"document.getElementById('status').textContent.includes('text encoder')")
            assert page.locator('#notification').is_visible()
            page.locator('#dismissStatus').click();assert not page.locator('#notification').is_visible()
            page.locator('#workflowKind').select_option('matte')
            assert not page.locator('#qwenComponents').is_visible()
            page.get_by_text('Media permissions',exact=True).click()
            page.locator('#rights').select_option('own');page.locator('#files').set_input_files(str(source));wait(page,"document.querySelectorAll('[data-asset]').length===1")
            page.locator('.quick-edit>summary').click()
            page.get_by_text('Opening lettering',exact=True).click()
            page.locator('#seconds').fill('1');page.locator('#caption').fill('OPEN KATANA');page.locator('#plan').click();wait(page,"document.getElementById('status').textContent.startsWith('Edit prepared')")
            page.locator('.inspector-tabs [data-inspector="shot"]').click()
            page.locator('#speed').fill('0');page.locator('#transition').select_option('mosaic');page.locator('#update').click();wait(page,"document.getElementById('status').textContent.startsWith('Shot updated')")
            page.locator('#save').click();wait(page,"document.getElementById('status').textContent.startsWith('Saved')")
            page.locator('#scrub').fill('20');page.locator('#scrub').dispatch_event('input');page.wait_for_timeout(400)
            # Simulate an agent saving the same project while the human reviews it.
            current=state(root);current['timeline']['shots'][0]['cam']['z']=1.1
            save(root,current['timeline'],current['revision'])
            wait(page,"document.getElementById('zoom').value==='1.1'")
            # Unsaved human changes must never adopt an external revision and overwrite it.
            page.locator('#zoom').fill('1.2');page.locator('#update').click();wait(page,"document.getElementById('status').textContent.startsWith('Shot updated')")
            current=state(root);current['timeline']['shots'][0]['cam']['z']=1.3
            save(root,current['timeline'],current['revision'])
            page.locator('#syncNotice').wait_for(state='visible',timeout=15000)
            assert page.locator('#zoom').input_value()=='1.2'
            page.locator('#save').click();wait(page,"document.getElementById('status').textContent.includes('changed since')")
            assert state(root)['timeline']['shots'][0]['cam']['z']==1.3
            page.once('dialog',lambda dialog:dialog.accept());page.locator('#reloadProject').click()
            wait(page,"document.getElementById('status').textContent==='Loaded the saved project.'")
            assert page.locator('#zoom').input_value()=='1.3'
            # Studio keeps the timeline as authored: native syntax an agent wrote survives a Studio edit and save.
            current=state(root);timeline=current['timeline'];shot=timeline['shots'][0]
            timeline['palette']={'brand':'#123456'};timeline['canvas']['bg']='$brand'
            timeline['shots'][0]={**{k:v for k,v in shot.items() if k not in ('f0','f1')},'t0':0,'t1':shot['f1']/timeline['canvas']['fps'],'note':'agent note'}
            save(root,timeline,current['revision'])
            wait(page,"!!(edit&&edit.palette)",timeout=15000)
            page.locator('#zoom').fill('1.4');page.locator('#update').click();wait(page,"document.getElementById('status').textContent.startsWith('Shot updated')")
            page.locator('#save').click();wait(page,"document.getElementById('status').textContent.startsWith('Saved')")
            stored=state(root)['timeline'];kept=stored['shots'][0]
            assert stored['palette']=={'brand':'#123456'} and stored['canvas']['bg']=='$brand',stored
            assert kept['note']=='agent note' and 't0' in kept and 'f0' not in kept and kept['cam']['z']==1.4,kept
            # The soundtrack control changes the first track only; other tracks, cues, ducking and loudness stay.
            mixed=page.evaluate("()=>{const t={audio:{mode:'mix',tracks:[{src:'a.wav',fade:1},{src:'b.wav'}],cues:[{sfx:'hit',at:1}],duck:[{track:1,under:0}],loudness:{lufs:-14}}};setSoundtrack(t,{src:'c.wav',start:0,at:0,volume:1});return t}")
            assert mixed['audio']['tracks']==[{'src':'c.wav','fade':1,'start':0,'at':0,'volume':1},{'src':'b.wav'}],mixed
            assert mixed['audio']['cues'] and mixed['audio']['duck'] and mixed['audio']['loudness'],mixed
            # Text typed into the JSON box survives the background sync, and Save refuses until it is applied.
            page.locator('.advanced-editor>summary').click()
            draft=page.locator('#json').input_value().replace('"note": "agent note"','"note": "typed in the box"');assert draft!=page.locator('#json').input_value()
            page.locator('#json').fill(draft)
            current=state(root);current['timeline']['shots'][0]['cam']['z']=1.5;save(root,current['timeline'],current['revision'])
            page.locator('#syncNotice').wait_for(state='visible',timeout=15000);page.wait_for_timeout(5000)
            assert page.locator('#json').input_value()==draft
            page.locator('#save').click();wait(page,"document.getElementById('status').textContent.startsWith('Apply the edits in the JSON box')")
            page.once('dialog',lambda dialog:dialog.accept());page.locator('#reloadProject').click()
            wait(page,"document.getElementById('status').textContent==='Loaded the saved project.'")
            assert '"z": 1.5' in page.locator('#json').input_value() and 'typed in the box' not in page.locator('#json').input_value()
            page.locator('.advanced-editor>summary').click()
            page.locator('#refinePanel>summary').click()
            page.locator('.quick-edit>summary').click()
            page.locator('.main-nav [data-view="studio"]').click()
            page.screenshot(path=str(root/'studio.png'),full_page=True)
            set_strict(root,True)   # a person renders to see the result: strict review mode does not hold Studio's Render back
            page.locator('#renderSettings>summary').click()   # the settings reach the job; the job list shows them
            page.select_option('#renderWorkers','2');page.select_option('#renderStream','on');page.select_option('#renderEncoder','libx264')
            page.locator('#render').click();wait(page,"document.getElementById('status').textContent.includes('still open for this version')")
            wait(page,"document.querySelector('#jobs video')!==null",timeout=60000)
            assert '2 workers \u00b7 streamed \u00b7 CPU \u00b7 libx264' in page.locator('#jobs').inner_text()
            assert 'review checks still open' in page.locator('#jobs').inner_text()   # the job records what was open
            page.locator('#jobs video').evaluate('(v)=>v.load()');wait(page,"document.querySelector('#jobs video').readyState>=1")
            page.locator('.main-nav [data-view="studio"]').click();page.locator('#reviewChecks>summary').click()
            wait(page,"document.querySelectorAll('#reviewList button').length>0")
            while page.locator('#reviewList button').count():   # Studio runs the source and preview checks itself
                before=page.locator('#reviewList li').count();page.locator('#reviewList button').first.click()
                wait(page,f"document.querySelectorAll('#reviewList li').length<{before}",timeout=90000)
            wait(page,"document.getElementById('reviewCount').textContent==='all done'")
            wait(page,"[...document.querySelectorAll('#reviewFrames img')].every(i=>i.complete&&i.naturalWidth>0)")
            page.locator('#reviewChecks').scroll_into_view_if_needed();page.screenshot(path=str(root/'studio-review-checks.png'))
            set_strict(root,False)
            response=page.request.post(address+'/api/save',data={'timeline':json.loads((root/'timeline.json').read_text()),'revision':'stale'})
            assert response.status==400
            rejected=page.request.post(address+'/api/render',headers={'Origin':'https://outside.example'},data={});assert rejected.status==403
            assert page.request.get(address+'/api/guide?topic=../../private').status==400
            assert page.request.get(address+'/api/tools',headers={'Host':'outside.example'}).status==403
            assert page.request.get(address+'/app/studio.css').status==200
            assert page.request.get(address+'/app/openkatana-logo.jpg').status==200
            assert "style-src 'self'" in page.request.get(address).headers['content-security-policy']
            page.locator('.main-nav [data-view="studio"]').click()
            assert page.evaluate('window.OPENKATANA_TEXT_PROBE===false'),'the preview does not read pixels back'
            page.locator('#proxies').check()   # the test plate is small: no proxy is needed, and nothing breaks
            wait(page,"document.getElementById('status').textContent.includes('proxies ready')||document.getElementById('status').textContent.includes('large enough')")
            page.locator('#proxies').uncheck()
            # Diagnostic overlays and sticker handles, on a timeline an agent saves: a clip with a matte and an object
            # track, and one sticker event of three placed at random.
            (root/'dplates').mkdir();(root/'dmask').mkdir();(root/'dst').mkdir();(root/'tracks').mkdir(exist_ok=True)
            for f in range(30):
                Image.new('RGB',(320,180),'#3c3c3c').save(root/'dplates'/f'{f:05d}.png')
                m=Image.new('RGBA',(320,180),(0,0,0,0));m.paste((255,255,255,255),(100,40,180,140));m.save(root/'dmask'/f'{f:05d}.png')
            for i,colour in enumerate(['#ff0000','#00ff00','#0000ff']):Image.new('RGBA',(24,24),colour).save(root/'dst'/f's{i}.png')
            (root/'tracks'/'box.json').write_text(json.dumps([{'f':f,'box':[40+4*f,60,40,30],'score':1,'src':'track'} for f in range(30)]))
            current=state(root)
            diagnostic={'canvas':{'w':320,'h':180,'fps':30,'frames':30},
                        'clips':{'D':{'frames_dir':'dplates','n':30,'fps':30,'w':320,'h':180,'mask_dir':'dmask','tracks':{'box':'tracks/box.json'}}},
                        'shots':[{'f0':0,'f1':30,'clip':'D'}],'assets':{'stickers':['dst/s0.png','dst/s1.png','dst/s2.png']},
                        'stickers':[{'f0':0,'f1':30,'n':3,'seed':4,'rot':0}]}
            save(root,diagnostic,current['revision'])
            wait(page,"typeof canon!=='undefined'&&canon&&canon.clips&&!!canon.clips.D")
            page.locator('#scrub').fill('15');page.locator('#scrub').dispatch_event('input');wait(page,'frame===15')
            page.select_option('#diagOverlay','both')
            overlay_pixels=("()=>{const c=document.getElementById('guides'),a=c.getContext('2d').getImageData(0,0,c.width,c.height).data;let box=0,matte=0;"
                            "for(let i=0;i<a.length;i+=4){if(a[i]<40&&a[i+1]>200&&a[i+2]>120&&a[i+2]<200&&a[i+3]>200)box++;if(a[i]<40&&a[i+1]>150&&a[i+2]>200&&a[i+3]>60&&a[i+3]<160)matte++;}return [box,matte];}")
            wait(page,f"({overlay_pixels})()[0]>50&&({overlay_pixels})()[1]>500")
            page.select_option('#diagOverlay','')
            wait(page,f"({overlay_pixels})()[0]===0&&({overlay_pixels})()[1]===0")
            layout=page.evaluate('()=>OpenKatanaStickers.layout(frame,canon.canvas.fps)')
            assert len(layout)==3,layout
            target=layout[0];rect=page.locator('#guides').bounding_box()
            sx,sy=rect['x']+target['x']/320*rect['width'],rect['y']+target['y']/180*rect['height']
            page.mouse.move(sx,sy);page.mouse.down();page.mouse.move(sx+rect['width']*.1,sy+rect['height']*.05,steps=6);page.mouse.up()
            wait(page,"document.getElementById('status').textContent.includes('moved')")
            page.mouse.move(rect['x']+5,rect['y']+5)
            moved=page.evaluate('()=>OpenKatanaStickers.layout(frame,canon.canvas.fps)')
            page.mouse.move(rect['x']+moved[0]['x']/320*rect['width'],rect['y']+moved[0]['y']/180*rect['height'])
            page.keyboard.down('Control');page.mouse.wheel(0,-100);page.keyboard.up('Control')
            wait(page,"document.getElementById('status').textContent.includes('turned')")
            page.locator('#save').click();wait(page,"document.getElementById('status').textContent.startsWith('Saved')")
            stored=json.loads((root/'timeline.json').read_text())['stickers'][0]
            assert sorted(k for k in ('slots','ids','sizes','angles') if k in stored)==['angles','ids','sizes','slots'],stored
            for k in (1,2):   # the siblings are written exactly where they were drawn
                assert abs(stored['slots'][k][0]*320-layout[k]['x'])<1e-6 and abs(stored['slots'][k][1]*180-layout[k]['y'])<1e-6,(stored,layout)
                assert abs(stored['angles'][k]-layout[k]['rot'])<1e-9 and abs(stored['sizes'][k]-layout[k]['size'])<1e-9
            dx,dy=stored['slots'][0][0]*320-layout[0]['x'],stored['slots'][0][1]*180-layout[0]['y']
            assert abs(dx-32)<3 and abs(dy-9)<3,(dx,dy)   # a tenth of the width and a twentieth of the height
            assert abs(stored['angles'][0]-0.0872665)<1e-4,stored['angles']   # one wheel step: 5 degrees
            # Timeline lanes: split the shot at the playhead (C), roll the new cut 5 frames later, trim the sticker event.
            wait(page,"!document.getElementById('lanes').hidden&&document.querySelectorAll('#lanes [data-lane=\"video\"] .lane-block').length===1")
            page.locator('#scrub').fill('15');page.locator('#scrub').dispatch_event('input');wait(page,'frame===15')
            page.locator('#lanes').scroll_into_view_if_needed();page.locator('.lanes-head .micro').click()
            page.keyboard.press('c');wait(page,"document.getElementById('status').textContent.includes('split at frame 15')")
            assert page.evaluate('canon.shots.length')==2
            track=page.locator('#lanes [data-lane="video"] .lane-track').bounding_box()
            cut=page.locator('#lanes .lane-cut').bounding_box();cx,cy=cut['x']+cut['width']/2,cut['y']+cut['height']/2
            page.mouse.move(cx,cy);page.mouse.down();page.mouse.move(cx+track['width']*5/30,cy,steps=8);page.mouse.up()
            wait(page,"document.getElementById('status').textContent.includes('Cut rolled from frame 15 to 20')")
            edge=page.locator('#lanes [data-lane="stickers"] .lane-edge.r').bounding_box();ex,ey=edge['x']+edge['width']/2,edge['y']+edge['height']/2
            page.mouse.move(ex,ey);page.mouse.down();page.mouse.move(ex-track['width']*6/30,ey,steps=8);page.mouse.up()
            wait(page,"document.getElementById('status').textContent.includes('now runs frames 0\u201323')")
            page.locator('#undo').click();wait(page,'canon.stickers[0].f1===30')   # undo reverts the trim alone
            page.locator('#redo').click();wait(page,'canon.stickers[0].f1===24')
            page.locator('#save').click();wait(page,"document.getElementById('status').textContent.startsWith('Saved')")
            stored=json.loads((root/'timeline.json').read_text())
            assert [(s['f0'],s['f1']) for s in stored['shots']]==[(0,20),(20,30)],stored['shots']
            assert 'src' not in stored['shots'][0] and abs(stored['shots'][1]['src']-20/30)<1e-5,stored['shots']   # split at .5 s, rolled 5 frames
            assert stored['stickers'][0]['f1']==24
            # Effect inspector: add Wave Warp to shot 1, set wave_height, key it at frames 3 and 12, drag the second key
            # up and 2 frames later, ease the first, undo and redo the ease, then save.
            page.locator('#shots .shot').first.click();wait(page,'selected===0')
            page.locator('#inspector-shot').scroll_into_view_if_needed();page.locator('#fxInspector summary').click()
            wait(page,"document.getElementById('fxAdd').options.length>40")
            page.select_option('#fxAdd','local_wave_warp');page.locator('#fxAddButton').click()
            wait(page,"edit.shots[0].fx&&JSON.stringify(edit.shots[0].fx.local_wave_warp)==='{}'")
            page.select_option('[data-effect="local_wave_warp"] .fx-add-field','wave_height')
            wait(page,'edit.shots[0].fx.local_wave_warp.wave_height===0')
            height=page.locator('[data-effect="local_wave_warp"] [data-field="wave_height"] input[type=number]')
            height.fill('12');height.dispatch_event('change');wait(page,'edit.shots[0].fx.local_wave_warp.wave_height===12')
            page.locator('[data-keys="local_wave_warp.wave_height"]').click();wait(page,"!document.getElementById('fxKeys').hidden")
            for f in (3,12):
                page.locator('#scrub').fill(str(f));page.locator('#scrub').dispatch_event('input');wait(page,f'frame==={f}')
                page.locator('#fxKeyAdd').click();wait(page,f'(edit.shots[0].fx.local_wave_warp.wave_height.length||0)==={1 if f==3 else 2}')
            assert page.evaluate('edit.shots[0].fx.local_wave_warp.wave_height')==[[0.1,12],[0.4,12]]
            curve=page.locator('#fxCurve');curve.scroll_into_view_if_needed();box=curve.bounding_box();sx,sy=box['width']/560,box['height']/180
            kx,ky=14+12/20*(560-28),180-14-(12+8)/40*(180-28)   # key 2 on the canvas: shot of 20 frames, values -8..32 shown
            page.mouse.move(box['x']+kx*sx,box['y']+ky*sy);page.mouse.down()
            page.mouse.move(box['x']+(kx+2/20*532)*sx,box['y']+(ky-38)*sy,steps=6);page.mouse.up()
            wait(page,"document.getElementById('status').textContent.includes('Key 2 moved')")
            moved=page.evaluate('edit.shots[0].fx.local_wave_warp.wave_height')
            assert moved[0]==[0.1,12] and moved[1][0]==round(14/30,6) and 20<moved[1][1]<24,moved   # on the frame grid
            k1x=14+3/20*532   # key 1 sits at frame 3; its height follows the editor's value range (the keys' range, padded)
            view=page.evaluate("(()=>{const ks=edit.shots[0].fx.local_wave_warp.wave_height,v=ks.map(k=>k[1]);let lo=Math.min(...v),hi=Math.max(...v);const pad=Math.max((hi-lo)*.25,Math.abs(hi)*.1,2000*.01,1e-3);return [Math.max(-1000,lo-pad),Math.min(1000,hi+pad)]})()")
            k1y=180-14-(12-view[0])/(view[1]-view[0])*152
            page.mouse.click(box['x']+k1x*sx,box['y']+k1y*sy);wait(page,"document.getElementById('fxKeyInfo').textContent.startsWith('Key 1 of 2')")
            page.select_option('#fxKeyEase','inout');wait(page,"edit.shots[0].fx.local_wave_warp.wave_height[0][2]==='inout'")
            # undo and redo set the timeline, then its canonical form and the preview; the status line comes last
            page.locator('#undo').click();wait(page,"document.getElementById('status').textContent.startsWith('Undone')&&canon.shots[0].fx.local_wave_warp.wave_height[0].length===2")
            page.locator('#redo').click();wait(page,"document.getElementById('status').textContent.startsWith('Redone')&&canon.shots[0].fx.local_wave_warp.wave_height[0][2]==='inout'")
            drawn=page.evaluate("canon.shots[0].fx.local_wave_warp.wave_height");assert drawn==[[0.1,12,'inout'],moved[1]],(drawn,moved)
            # an effect with a required field asks for it first: the map clip is picked from the timeline's clips
            page.select_option('#fxAdd','local_displacement_map');page.locator('#fxAddButton').click()
            wait(page,"!document.getElementById('fxNeeds').hidden");page.locator('#fxNeeds .fx-row select').select_option(index=1)
            page.locator('#fxNeeds button',has_text='Add local_displacement_map').click()
            wait(page,"typeof edit.shots[0].fx.local_displacement_map?.clip==='string'&&canon.shots[0].fx.local_displacement_map!==undefined")
            page.locator('[data-effect="local_displacement_map"] legend button').click()
            wait(page,"edit.shots[0].fx.local_displacement_map===undefined")
            page.locator('#fxInspector').screenshot(path=str(root/'inspector.png'))
            page.locator('#save').click();wait(page,"document.getElementById('status').textContent.startsWith('Saved')")
            stored=json.loads((root/'timeline.json').read_text())
            assert stored['shots'][0]['fx']['local_wave_warp']=={'wave_height':[[0.1,12,'inout'],moved[1]]},stored['shots'][0]['fx']
            page.select_option('#diagOverlay','both');page.wait_for_timeout(300)
            page.locator('.viewer').screenshot(path=str(root/'overlays.png'));page.locator('#lanes').screenshot(path=str(root/'lanes.png'))
            page.select_option('#diagOverlay','')
            page.set_viewport_size({'width':390,'height':844})
            for view in ('start','studio','tools','review'):
                page.locator('.main-nav [data-view="'+view+'"]').click()
                assert page.evaluate('document.documentElement.scrollWidth<=window.innerWidth'),view
                page.screenshot(path=str(root/('mobile-'+view+'.png')),full_page=True)
            page.locator('.main-nav [data-view="tools"]').click()
            page.locator('#toolSearch').fill('render_scene3d')
            page.locator('.tool-open').click()
            wait(page,"document.getElementById('guideText').textContent.includes('3D')")
            header=page.locator('#guideDialog .dialog-heading').bounding_box()
            page.locator('#guideText').evaluate('(el)=>el.scrollTop=el.scrollHeight')
            assert page.locator('#guideDialog .dialog-heading').bounding_box()==header
            assert page.get_by_role('button',name='Close guide').is_visible()
            assert page.locator('#copyGuide').is_visible()
            assert page.locator('#downloadGuide').is_visible()
            assert page.locator('#guideDialog').evaluate('(el)=>el.scrollWidth<=el.clientWidth')
            page.locator('#guideDialog').screenshot(path=str(root/'mobile-guide-scrolled.png'))
            page.get_by_role('button',name='Close guide').click()
            browser.close();assert not errors,errors
        job=json.loads(next((root/'.openkatana/jobs').glob('*/job.json')).read_text());receipt=json.loads((root/'.openkatana/jobs'/job['id']/'render/receipt.json').read_text());assert receipt['ok'];assert job.get('review_checks_open'),job
        assert job['render']=={'workers':2,'stream':True,'gpu':False,'encoder':'libx264'},job['render']
        assert (receipt['render_settings']['workers'],receipt['render_settings']['stream'])==(2,True),receipt['render_settings']
        write_json(root/'result.json',{'passed':True,'native_syntax_kept':True,'soundtrack_keeps_other_tracks':True,'json_draft_kept':True,'studio_render_records_open_checks':True,'studio_review_checks_run':True,'studio_render_settings':True,'studio_diagnostic_overlays':True,'studio_sticker_handles':True,'studio_timeline_lanes':True,'studio_effect_inspector':True,'browser_errors':errors,'import_plan_edit_save_render':True,'onboarding_and_tool_discovery':True,'setup_clipboard':True,'fixed_guide_toolbar_and_clipboard':True,'guide_download_content_and_filename':True,'keyboard_tool_cards':True,'guided_studio':True,'local_mcp_setup_guide':True,'dismissible_notifications':True,'tool_count':len(TOOLS),'external_agent_sync':True,'unsaved_human_edit_protected':True,'mobile_views_without_overflow':True,'stale_save_rejected':True,'cross_origin_write_rejected':True,'render_frames':receipt['frames'],'human_visual_approval':False})
        print((root/'result.json').read_text())
    finally:
        proc.terminate()
        try:proc.wait(timeout=10)
        except subprocess.TimeoutExpired:proc.kill();proc.wait()
if __name__=='__main__':main()
