"""Persistent local render jobs shared by CLI, MCP and the local editor."""
import json
import os
from datetime import datetime,timezone
from pathlib import Path
import shutil
import subprocess
import sys
import uuid
from . import projects
from .contracts import ContractError,validate
from .locks import alive,exclusive,lock_file
from .render import read_json,write_json

OPTIONS=('workers','stream','gpu','encoder','master')
QUEUE_OPTIONS=('priority','max_parallel','queue_dir','max_memory_gb')   # render_queue: not passed to render()
STARTING_SECONDS=60   # a job whose worker process was not recorded within this never started

def folder(root,job_id):
    return root/'.openkatana/jobs'/uuid.UUID(job_id).hex

def submit_render(root,request_id,options=None,review='require'):
    """Start a render behind the review checks. The project is read once; strict review gates and the reference plan
    are checked on that snapshot, and the same snapshot is rendered, so a save in between cannot slip past them.
    AgentAPI (MCP, CLI, ComfyUI, hosted) and Studio all start renders here.
    review='require' (agents) refuses while strict review mode has open checks. review='record' (a person rendering
    from Studio) starts the render anyway, since they judge the edit by its result, and the job lists the checks that
    were open in review_checks_open. The reference plan is checked either way."""
    root=root.resolve()
    if review not in ('require','record'):raise ValueError('review: require or record')
    def check(state):
        from .gates import missing,require
        extra={}
        if review=='require':require(root,state)
        else:
            still_open=missing(root,state)
            if still_open:extra['review_checks_open']=still_open
        if (root/'reference-plan.json').exists():
            from .editor_tools import audit_plan
            audit=audit_plan(root,state['timeline'])
            if not audit['matches_plan']:raise ContractError('Reference plan mismatch; call audit_reference_plan and resolve issues before rendering: '+json.dumps(audit['issues']))
        return extra
    return start(root,request_id,options,check=check)

def start(root,request_id,options=None,state=None,check=None):
    """Start a render job for the saved timeline, or return the job this request_id already started.
    options: render() settings (workers, stream, gpu, encoder, master). Omitted ones come from the OPENKATANA_RENDER_* /
    OPENKATANA_ENCODER environment of this process, then the defaults; the job records the result. Reusing a request_id
    returns the recorded job without reading the environment again; an option given that differs from the recorded
    one is refused. check(state) runs on the project snapshot before a new job is created; fields it returns are
    recorded in the job."""
    root=root.resolve()
    if not isinstance(request_id,str) or not 1<=len(request_id)<=128:raise ContractError('Supply a request ID of 1..128 characters')
    from .render import environment_options,render_options
    unknown=set(options or {})-set(OPTIONS)-set(QUEUE_OPTIONS)
    if unknown:raise ContractError('Unknown render option: '+', '.join(sorted(map(str,unknown))))
    from .render_queue import options as queue_options
    queued={k:v for k,v in (options or {}).items() if k in QUEUE_OPTIONS and v is not None}
    given={k:v for k,v in (options or {}).items() if k in OPTIONS and v is not None}
    requested=render_options(**given)   # a bad option fails now, not in the detached worker
    queue_given=queue_options(**queued) if queued else {}
    job_id=uuid.uuid5(uuid.NAMESPACE_URL,str(root)+'/'+request_id).hex;target=folder(root,job_id)
    # One starter per request at a time: the check for an earlier job and the creation of a new one are one step.
    with exclusive(lock_file(root,'job-'+job_id),'Another program is starting this render request; retry in a moment'):
        state=state or projects.state(root)
        if (target/'job.json').is_file():
            saved=read_json(target/'job.json')
            if saved['revision']!=state['revision']:raise ContractError('This request ID belongs to an earlier timeline; use a new ID for the revision')
            recorded=render_options(**saved.get('render',{}))
            conflicts=[k for k in given if requested.get(k)!=recorded.get(k)]
            conflicts+=[k for k in queued if queue_given.get(k)!=saved.get('queue',{}).get(k)]
            requested={**requested,**queue_given};recorded={**recorded,**saved.get('queue',{})}
            if conflicts:raise ContractError('Request ID already used with different render options ('+'; '.join(
                f'{k}: {recorded.get(k)!r} recorded, {requested.get(k)!r} given' for k in conflicts)+'); use a new request ID')
            return status(root,job_id)
        if not state['timeline']:raise ContractError('Save a timeline before rendering')
        validate(state['timeline'],root)
        extra=check(state) if check else None
        settings=render_options(**{k:v for k,v in environment_options(given).items() if v is not None})
        from .render import master_canvas_problem
        problem=master_canvas_problem(settings.get('master'),state['timeline']['canvas'])
        if problem:raise ContractError(problem)
        queue=queue_options(**queued)   # OPENKATANA_MAX_RENDERS fills max_parallel
        if 'max_memory_gb' in queue:   # the estimate the queue weighs against the budget
            from .render import render_settings
            from .render_queue import memory_estimate_gb
            canvas=state['timeline']['canvas']
            workers=min(render_settings(**settings,hooks=bool(state['timeline'].get('hooks')))['workers'],canvas['frames'])
            queue['memory_gb']=memory_estimate_gb(canvas,workers)
        if target.exists():shutil.rmtree(target)   # an older version crashed between creating the folder and job.json
        snapshot=root/f'timeline-{job_id}.json';write_json(snapshot,state['timeline'])
        job={'id':job_id,'request_id':request_id,'state':'running','revision':state['revision'],'created_at':projects.stamp(),
             'video':f'.openkatana/jobs/{job_id}/render/video.mp4','render':settings}
        if queue:job['queue']=queue
        if extra:job.update(extra)
        staging=root/'.openkatana/jobs-staging'/uuid.uuid4().hex;staging.mkdir(parents=True)
        try:
            write_json(staging/'job.json',job)
            target.parent.mkdir(parents=True,exist_ok=True)
            os.replace(staging,target)   # the job folder appears complete, with its job.json, or not at all
        except BaseException:
            shutil.rmtree(staging,ignore_errors=True);raise
        try:
            with (target/'log.txt').open('w',encoding='utf-8') as log:
                proc=subprocess.Popen([sys.executable,'-m','openkatana.job_worker',str(root),job_id],stdin=subprocess.DEVNULL,
                    stdout=log,stderr=subprocess.STDOUT,close_fds=True,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
            write_json(target/'process.json',{'pid':proc.pid})
        except Exception as error:
            job.update(state='failed',message=str(error));write_json(target/'job.json',job);raise
    return status(root,job_id)

def status(root,job_id):
    """The job as recorded, completed from its receipt, worker process and progress. Reads only; never writes."""
    target=folder(root,job_id);job=read_json(target/'job.json')
    receipt=target/'render/receipt.json'
    if receipt.is_file():
        data=read_json(receipt)
        if data.get('ok'):job.update(state='succeeded',frames=data['frames'],sha256=data['sha256'])
    process=target/'process.json'
    if job['state']=='running' and process.is_file():
        pid=read_json(process)['pid'];job['pid']=pid
        progress=target/'render/progress.json'
        if alive(pid) is False:   # a worker that died while queued leaves queued.json behind: it is interrupted, not queued
            job.update(state='interrupted',message='Worker exited without a completed receipt; this request is not automatically restarted')
        elif (target/'queued.json').is_file():
            try:
                waiting=read_json(target/'queued.json')
                job.update(state='queued',queue_position=waiting['position'])
                if waiting.get('reason'):job['queue_reason']=waiting['reason']
            except (OSError,ValueError,KeyError):job['state']='queued'
        try:
            done=read_json(progress);job['rendered_frames']=done['rendered_frames'];job['total_frames']=done['frames']
        except (OSError,ValueError,KeyError):
            job['rendered_frames']=len(list((target/'render/frames').glob('*.png')))
            try:job['total_frames']=read_json(root/f'timeline-{job_id}.json')['canvas']['frames']
            except (OSError,ValueError,KeyError,TypeError):pass
    elif job['state']=='running':
        try:age=(datetime.now(timezone.utc)-datetime.fromisoformat(job['created_at'])).total_seconds()
        except (KeyError,ValueError):age=0
        if age>STARTING_SECONDS:job.update(state='interrupted',message='The render worker never started; this request is not automatically restarted')
    if job['state']=='failed' and (target/'log.txt').is_file():job['message']=(target/'log.txt').read_text(encoding='utf-8',errors='replace')[-3000:]
    job.update(project=str(root.resolve()),video_path=str((root/job['video']).resolve()))
    return job

def run_worker(root,job_id):
    from .render import render
    target=folder(root,job_id);job=json.loads((target/'job.json').read_text(encoding='utf-8'))
    try:
        from .render_queue import turn
        waiting=lambda position,reason='order':write_json(target/'queued.json',{'position':position,'reason':reason})
        with turn(root,job_id,job['created_at'],job.get('queue',{}),waiting):
            (target/'queued.json').unlink(missing_ok=True)
            result=render(root/f'timeline-{job_id}.json',target/'render',**job.get('render',{}))
        job.update(state='succeeded',frames=result['frames'],sha256=result['sha256'])
    except Exception as error:
        job.update(state='failed',message=f'{type(error).__name__}: {error}')
        print(job['message'],file=sys.stderr)
    finally:
        (target/'queued.json').unlink(missing_ok=True)
        job['finished_at']=projects.stamp();write_json(target/'job.json',job)
