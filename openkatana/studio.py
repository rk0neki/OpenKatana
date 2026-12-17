"""Loopback-only editor. Background work uses isolated CLI child processes."""
import contextlib
import json
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from functools import partial
from .http_runtime import LocalHTTPServer
from pathlib import Path
from urllib.parse import urlsplit,unquote,parse_qs
from .render import Handler,write_json
from .contracts import local_path,ContractError
from . import projects

def project_api(project):
    """The agent tools for this Studio's project, whatever its folder is called: Studio opens any folder, while a tool's
    project_id must be a simple name inside the workspace."""
    from .agent_api import AgentAPI
    class Here(AgentAPI):
        def _project(self,project_id):return project
    return Here(project.parent)

class Studio(Handler):
    def host_ok(self):return self.headers.get('Host')==f'127.0.0.1:{self.server.server_port}'
    def json(self,value,status=200):
        raw=json.dumps(value).encode();self.send_response(status);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
    def do_GET(self):
        if not self.host_ok():return self.json({'error':'Invalid host'},403)
        route=urlsplit(self.path).path
        if route=='/':self.path='/app/studio.html'
        if route=='/api/studio-info':
            from . import __version__
            from pathlib import Path
            source=Path(__file__).resolve().parent.parent
            return self.json({'version':__version__,'project_path':str(self.project),'project_id':self.project.name,
                'workspace':str(self.project.parent),'python':sys.executable,
                'source':str(source) if (source/'pyproject.toml').is_file() else None,
                'skill':str(next((p for p in (source/'skills/openkatana-video/SKILL.md',Path(sys.prefix)/'share/openkatana/skills/openkatana-video/SKILL.md') if p.is_file()),''))})
        if route=='/api/tools':
            from .agent_api import AgentAPI
            return self.json(AgentAPI(self.project.parent).catalog())
        if route=='/api/effect-schema':   # the effect inspector's controls, built from the validators' own tables
            from .effect_schema import schema
            return self.json(schema())
        if route=='/api/guide':
            from .agent_api import AgentAPI
            try:return self.json(AgentAPI(self.project.parent).read_guide(parse_qs(urlsplit(self.path).query).get('topic',['agent'])[0]))
            except (ValueError,RuntimeError) as e:return self.json({'error':str(e)},400)
        if route=='/api/state':
            value=projects.state(self.project)
            if value.get('timeline'):
                # Studio edits and saves the timeline as authored (native t0/t1, beats, $palette, looks, notes kept) and
                # previews the canonical form beside it.
                from .native import normalize
                try:value['canonical']=normalize(value['timeline'],self.project)
                except ContractError as e:value['timeline_error']=str(e)
            return self.json(value)
        if route=='/api/events':return self.events()
        if route=='/api/review-checks':   # strict review mode's open checks; Studio shows them and runs those it can
            from .gates import checklist,load
            return self.json({'strict':load(self.project)['strict'],'missing':checklist(self.project,projects.state(self.project))})
        if route=='/api/history':return self.history(parse_qs(urlsplit(self.path).query).get('revision',[None])[0])
        if route=='/api/transcripts':   # words files from transcribe_audio, newest first
            found=[]
            for f in (self.project/'.openkatana/transcripts').glob('*/words.json'):
                try:data=json.loads(f.read_text(encoding='utf-8'))
                except (OSError,ValueError):continue
                words=data.get('words',[]) if isinstance(data,dict) else []
                if data.get('timing_basis')=='seconds of the edited timeline':continue   # a cut's own words, for captions
                found.append({'path':f.relative_to(self.project).as_posix(),'words':len(words),'modified':f.stat().st_mtime,
                              'text':' '.join(str(w.get('word','')) for w in words[:12] if isinstance(w,dict))})
            return self.json(sorted(found,key=lambda x:-x['modified']))
        if route=='/api/comments':
            from .comments import listing
            try:return self.json(listing(self.project,include_resolved=True))
            except ContractError as e:return self.json({'error':str(e)},400)
        if route=='/api/jobs':   # read-only: the same job status get_render reports
            from .jobs import status
            jobs=[]
            for f in (self.project/'.openkatana/jobs').glob('*/job.json'):
                try:jobs.append(status(self.project,f.parent.name))
                except (OSError,ValueError,KeyError):continue
            return self.json(sorted(jobs,key=lambda job:job.get('created_at','')))
        super().do_GET()
    def signature(self):
        """What the live feed watches: the saved project, the render jobs and their progress, and the frame comments.
        File sizes and times only; nothing is parsed."""
        def stat(path):
            try:s=path.stat();return (s.st_mtime_ns,s.st_size)
            except OSError:return None
        root=self.project;jobs=[]
        try:
            for entry in os.scandir(root/'.openkatana/jobs'):
                if entry.is_dir():
                    d=Path(entry.path);jobs.append((entry.name,stat(d/'job.json'),stat(d/'render/receipt.json'),stat(d/'render/progress.json'),stat(d/'process.json')))
        except OSError:pass
        return {'project':(stat(root/'project.json'),stat(root/'timeline.json')),'jobs':sorted(jobs),'comments':stat(root/'comments.json')}
    def events(self):
        """Server-sent events: one 'change' event naming what changed (project, jobs, comments) whenever the files
        behind them change, checked every 0.4 s, and a comment line every 15 s to keep the connection open. A stream
        ends after 10 minutes, or as soon as the server shuts down (handler threads are daemon threads that closing the
        server does not wait for, so without that a stream would keep polling after Studio stopped); the browser's
        EventSource reconnects by itself. Reads only."""
        self.send_response(200);self.send_header('Content-Type','text/event-stream');self.send_header('Cache-Control','no-store');self.end_headers()
        last=None;beat=started=time.monotonic();stopping=getattr(self.server,'stopping',None) or threading.Event()
        try:
            while time.monotonic()-started<600 and not stopping.is_set():
                now=self.signature()
                if now!=last:
                    changed={k:last is None or now[k]!=last[k] for k in now};last=now;beat=time.monotonic()
                    self.wfile.write(b'event: change\ndata: '+json.dumps(changed).encode()+b'\n\n');self.wfile.flush()
                elif time.monotonic()-beat>=15:
                    beat=time.monotonic();self.wfile.write(b': live\n\n');self.wfile.flush()
                stopping.wait(.4)
        except (OSError,ValueError):pass   # the browser went away
    def history(self,revision):
        """The saved versions Studio can load back: each save keeps the timeline it replaced in history/<revision>.json.
        Without a revision, the newest 50 (revision, time saved over, size); with one, that timeline."""
        folder=self.project/'history'
        if revision is None:
            items=[]
            for p in folder.glob('*.json') if folder.is_dir() else ():
                s=p.stat();items.append({'revision':p.stem,'replaced_at':datetime.fromtimestamp(s.st_mtime,timezone.utc).isoformat(),'bytes':s.st_size})
            return self.json(sorted(items,key=lambda i:i['replaced_at'],reverse=True)[:50])
        if not re.fullmatch(r'[0-9A-Za-z_-]{1,128}',revision) or not (folder/(revision+'.json')).is_file():
            return self.json({'error':'Unknown saved version'},404)
        from .render import read_json
        return self.json({'revision':revision,'timeline':read_json(folder/(revision+'.json'))})
    def review_check(self,body):
        """Run one of strict review mode's checks from Studio, with the tool an agent uses, so the check is recorded the
        same way: 'inspect' shows frames across a timeline clip's source (preview_source), 'preview' renders frames
        across the saved timeline (preview_timeline). Nothing is skipped or marked done without the frames being made;
        the response carries them for Studio to show, and the checks still open."""
        from .gates import checklist
        state=projects.state(self.project);api=project_api(self.project);kind=body.get('kind')
        if kind=='preview':
            if not state.get('timeline'):raise ContractError('Save a timeline first')
            from .native import normalize
            frames=normalize(state['timeline'],self.project)['canvas']['frames']
            result=api.preview_timeline(self.project.name,sorted({round(i*(frames-1)/5) for i in range(6)}))
        elif kind=='inspect':
            asset=next((a for a in state['assets'] if a['id']==body.get('asset') and 'clip' in a),None)
            if asset is None:raise ContractError('asset: an imported clip or image of this project')
            clip=asset['clip'];duration=clip['n']/clip['fps'] if clip.get('n',1)>1 else 0
            result=api.preview_source(self.project.name,str(local_path(self.project,asset['path'])),_spread(duration) if duration else [0])
        else:raise ContractError('kind: inspect or preview')
        root=self.project.resolve()
        return {'frames':result.get('frames'),'warnings':result.get('warnings',[]),
                'images':['/project/'+Path(p).resolve().relative_to(root).as_posix() for p in result['preview_images']],
                'missing':checklist(self.project,projects.state(self.project))}
    def do_POST(self):
        origin=self.headers.get('Origin');expected=f'http://127.0.0.1:{self.server.server_port}'
        if not self.host_ok() or origin not in (None,expected):return self.json({'error':'Invalid origin'},403)
        if self.headers.get('Content-Type')!='application/json':return self.json({'error':'JSON required'},415)
        try:
            size=int(self.headers.get('Content-Length',0))
            if not 0<size<=96*1024*1024:raise ContractError('Request too large; import large media with the CLI')
            body=json.loads(self.rfile.read(size));route=urlsplit(self.path).path
            # Previews and proxies save nothing to the project; they may render comps or make proxies for minutes, which
            # their own cache locks guard, so saves and other requests are not held up behind them.
            guard=contextlib.nullcontext() if route in ('/api/normalize','/api/proxies','/api/review-check') else self.server.mutation_lock
            with guard:
                if route=='/api/save':result=projects.save(self.project,body['timeline'],body.get('revision'))
                elif route=='/api/normalize':   # the canonical form of a draft, for the preview; saves nothing
                    from .native import normalize
                    from .audio_react import attach,bindings   # the preview draws audio-reactive values too
                    from .contracts import validate
                    from .precomp import attach as attach_comps,items as comp_items
                    canonical=normalize(body['timeline'],self.project);drawn=canonical
                    if comp_items(canonical):   # nested timelines: rendered once into the comp cache, then played as clips
                        try:drawn=attach_comps(validate(json.loads(json.dumps(canonical)),self.project),self.project,quick=True)[0]
                        except ContractError:   # an unfinished draft previews without its comps
                            drawn={**canonical,'overlays':[o for o in canonical.get('overlays',[]) if o.get('type')!='comp']}
                    if bindings(drawn):
                        try:drawn=attach(validate(json.loads(json.dumps(drawn)),self.project),self.project)
                        except ContractError:pass   # an unfinished draft previews them at their min
                    missing=[]
                    if body.get('proxies'):   # preview only: large clips from their proxy frames, where made
                        from .proxies import apply
                        drawn,missing=apply(drawn,self.project)
                    result={'timeline':drawn,'proxies_missing':missing}
                elif route=='/api/plan':result=projects.plan(self.project,**body)
                elif route=='/api/import':
                    import base64
                    ext=Path(body['name']).suffix.lower()
                    if ext not in ('.png','.jpg','.jpeg','.webp','.mp4','.mov','.mkv','.webm','.avi','.wav','.mp3','.m4a','.flac','.ogg','.aac','.ttf','.otf','.woff','.woff2'):raise ContractError('Unsupported media format')
                    path=self.project/'media'/(uuid.uuid4().hex+ext);path.parent.mkdir(exist_ok=True);path.write_bytes(base64.b64decode(body['data'],validate=True))
                    result=projects.register(self.project,path,Path(body['name']).name,body.get('rights','review_pending'))
                elif route=='/api/render':   # unknown options are refused; open strict-mode checks are recorded, not waited for
                    from .jobs import submit_render
                    result=submit_render(self.project,uuid.uuid4().hex,body,review='record')
                elif route=='/api/comfy-check':
                    from .workflows import build_from_form,preflight
                    result=preflight(build_from_form(body['kind'],body),body['native_endpoint'])
                elif route=='/api/comfy-submit':
                    from .workflows import build_from_form
                    from .comfy import submit
                    graph=build_from_form(body['kind'],body)
                    job_id=uuid.uuid4().hex;folder=self.project/'.openkatana/comfy'/job_id;folder.mkdir(parents=True)
                    workflow=folder/'workflow.json';write_json(workflow,graph);bindings=[]
                    if body['kind'] not in ('generation','qwen-generation'):
                        data=projects.state(self.project);assets={a['id']:a for a in data['assets']}
                        ids=[body.get('image')]+([body.get('second')] if body['kind']=='interpolation' else [])
                        for i,key in enumerate(ids):
                            clip=assets.get(key,{}).get('clip')
                            if not clip:raise ContractError('Choose an imported image or clip')
                            filename=clip.get('pattern','%05d.png')%0
                            source=local_path(self.project,clip['frames_dir']+'/'+filename);bindings.append(f'{i+1}.image={source}')
                    result=submit(workflow,folder/'job',body['endpoint'],bindings,body['native_endpoint']);result['studio_id']=job_id
                elif route in ('/api/comfy-collect','/api/comfy-import'):
                    from .comfy import collect
                    from .comfy_assets import import_outputs
                    key=str(uuid.UUID(body['id'])).replace('-','');folder=self.project/'.openkatana/comfy'/key/'job'
                    result=collect(folder) if route.endswith('collect') else import_outputs(folder,self.project,body.get('kind','clip'),body.get('clip'),body.get('fps',30))
                elif route=='/api/comments':   # Studio's comments are the person's; agents use frame_comments
                    from . import comments
                    if body.get('action')=='add':result=comments.add(self.project,body.get('frame'),body.get('text'),body.get('x'),body.get('y'),author='human')
                    elif body.get('action')=='resolve':result=comments.resolve(self.project,body.get('id'),body.get('note') or '',author='human')
                    else:raise ContractError('action: add or resolve')
                elif route=='/api/proxies':   # make preview proxies for a draft's large clips
                    from .native import normalize
                    from .proxies import apply,needed
                    canonical=normalize(body['timeline'],self.project)
                    _drawn,missing=apply(canonical,self.project,build=True)
                    result={'clips':sum(1 for c in canonical.get('clips',{}).values() if needed(c) and not c.get('mask_dir')),'missing':missing}
                elif route=='/api/transcript-edit':   # the same tool agents use; returns a proposal, never saves
                    options={k:body[k] for k in ('text','remove_fillers','max_gap') if body.get(k) is not None}
                    result=project_api(self.project).transcript_edit(self.project.name,body.get('words'),body.get('asset'),**options)
                elif route=='/api/review-check':result=self.review_check(body)
                elif route=='/api/review':result=projects.review(self.project,local_path(self.project,'.openkatana/jobs/'+body['job_id']),body['decision'],body.get('notes',''))
                else:return self.json({'error':'Unknown endpoint'},404)
            return self.json(result)
        except Exception as e:return self.json({'error':str(e)},400)

def _spread(duration,count=6):
    """`count` times spread evenly over a source, each in the middle of its stretch."""
    return [round((i+.5)*duration/count,3) for i in range(count)]

class StudioServer(LocalHTTPServer):
    """The loopback Studio server. Shutting it down or closing it also ends open event streams."""
    def __init__(self,address,project):
        super().__init__(address,partial(Studio,project=project))
        self.mutation_lock=threading.Lock();self.stopping=threading.Event()
    def shutdown(self):
        self.stopping.set();super().shutdown()
    def server_close(self):
        self.stopping.set();super().server_close()

def serve(root,port=0):
    root=root.resolve();projects.state(root)
    server=StudioServer(('127.0.0.1',port),root)
    print(json.dumps({'studio':f'http://127.0.0.1:{server.server_port}','project':str(root)}),flush=True)
    try:server.serve_forever()
    finally:server.server_close()
