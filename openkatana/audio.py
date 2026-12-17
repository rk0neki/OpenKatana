"""Place, trim, fade and mix supplied recordings without synthesizing audio.

Validation and rendering share one track planner (`plan_tracks`), so every problem that can be known before rendering
(missing audio stream, trim beyond the recording, fades longer than the span, nothing inside the output interval,
copy-mode length, clipping without the limiter) is reported by validate_timeline instead of by a failed render job.
"""
from collections import deque
from contextlib import ExitStack
from pathlib import Path
import subprocess
import tempfile
import numpy as np
from .contracts import ContractError,fields,number,local_path

BLOCK=48000   # samples per block when audio is read in pieces: one second; keep it a multiple of 480 (10 ms ducking windows)


class _Stream:
    """The raw f32le samples an ffmpeg command writes to stdout, read a block at a time, so a long recording is never
    held in memory whole. Leaving the block waits for ffmpeg and raises CalledProcessError if it failed, like
    subprocess.run(check=True); leaving with an exception stops ffmpeg instead."""
    def __init__(self,args,channels=1):
        self.channels=channels;self.errors=tempfile.TemporaryFile()
        self.process=subprocess.Popen([str(a) for a in args],stdout=subprocess.PIPE,stderr=self.errors,stdin=subprocess.DEVNULL)
    def __enter__(self):return self
    def read(self,frames):
        """Up to `frames` frames as a (k, channels) float32 array; fewer only where the output ends."""
        size=frames*4*self.channels;chunks=[];got=0
        while got<size:
            data=self.process.stdout.read(size-got)
            if not data:break
            chunks.append(data);got+=len(data)
        raw=b''.join(chunks)
        return np.frombuffer(raw,dtype='<f4',count=len(raw)//(4*self.channels)*self.channels).reshape(-1,self.channels)
    def __exit__(self,kind,error,trace):
        try:
            if kind is None:
                while self.process.stdout.read(1<<16):pass   # output past what was needed is read and dropped
                self.process.stdout.close()
                if self.process.wait():
                    self.errors.seek(0)
                    raise subprocess.CalledProcessError(self.process.returncode,self.process.args,stderr=self.errors.read())
            else:
                from .render import stop_process   # a package manager's ffmpeg can be a shim with the real one as its child
                stop_process(self.process);self.process.stdout.close();self.process.wait()
        finally:
            self.errors.close()
        return False


def _stream_peak(args):
    """(largest |sample|, number of samples) of an ffmpeg command's f32le output, read a block at a time."""
    peak=np.float32(0);count=0
    with _Stream(args) as s:
        while len(x:=s.read(BLOCK*2)):
            peak=np.maximum(peak,np.max(np.abs(x)));count+=x.size
    return float(peak),count


def _file_peak(path):
    """(largest |sample|, stereo frames) of a rendered mix."""
    peak,count=_stream_peak(['ffmpeg','-v','error','-i',str(path),'-f','f32le','-'])
    return peak,count//2


def _stream_info(path):
    from .render import probe
    try:info=probe(path)
    except Exception as e:raise ContractError(f'Cannot read audio source {Path(path).name}: {e}') from e
    stream=next((s for s in info['streams'] if s['codec_type']=='audio'),None)
    if not stream:raise ContractError(f'No audio stream: {Path(path).name}')
    total=float(stream.get('duration') or info['format'].get('duration') or 0)
    return stream,total


ROLES=('dialogue','music','effects','ambience','other')
PROCESSING=('eq','highpass','lowpass','compressor','denoise','deess')
EQ_TYPES=('peak','low_shelf','high_shelf')
BUS_TYPES={'reverb':'decay predelay damping','echo':'delay feedback damping'}
BUS_DEFAULTS={'decay':1.5,'predelay':.02,'damping':.5,'delay':.25,'feedback':.35,'return_db':-6}


def _keys(v,where,lo,hi):
    """A number, or keyframes [[seconds from the track's `at`, value], ...] with increasing times (linear between keys,
    held before the first and after the last)."""
    if not isinstance(v,list):
        number(v,where,lo,hi);return
    if not 1<=len(v)<=256:raise ContractError(f'{where}: a number or 1..256 keyframes [seconds, value]')
    last=-1
    for i,k in enumerate(v):
        if not isinstance(k,list) or len(k)!=2:raise ContractError(f'{where}[{i}]: a keyframe [seconds, value]')
        number(k[0],f'{where}[{i}][0]',0,86400);number(k[1],f'{where}[{i}][1]',lo,hi)
        if k[0]<=last:raise ContractError(f'{where}: keyframe times must increase')
        last=k[0]


def _processing(t,where):
    for k in ('highpass','lowpass'):
        if k in t:number(t[k],f'{where}.{k}',20,20000)
    if 'highpass' in t and 'lowpass' in t and t['highpass']>=t['lowpass']:
        raise ContractError(f'{where}: highpass must be below lowpass')
    if 'eq' in t:
        if not isinstance(t['eq'],list) or not 1<=len(t['eq'])<=8:raise ContractError(f'{where}.eq: 1..8 bands')
        for j,b in enumerate(t['eq']):
            w=f'{where}.eq[{j}]'
            if not isinstance(b,dict):raise ContractError(f'{w}: a band {{type, freq, gain_db, q}}')
            fields(b,'type freq gain_db q',w)
            if b.get('type','peak') not in EQ_TYPES:raise ContractError(f'{w}.type: '+', '.join(EQ_TYPES))
            number(b.get('freq'),f'{w}.freq',20,20000);number(b.get('gain_db'),f'{w}.gain_db',-24,24);number(b.get('q',1),f'{w}.q',.1,20)
    if 'compressor' in t:
        c=t['compressor'];w=f'{where}.compressor'
        if not isinstance(c,dict):raise ContractError(f'{w}: {{threshold_db, ratio, attack, release, makeup_db, knee_db}}')
        fields(c,'threshold_db ratio attack release makeup_db knee_db',w)
        number(c.get('threshold_db',-18),f'{w}.threshold_db',-60,0);number(c.get('ratio',3),f'{w}.ratio',1,20)
        number(c.get('attack',.01),f'{w}.attack',.0001,2);number(c.get('release',.25),f'{w}.release',.01,9)
        number(c.get('makeup_db',0),f'{w}.makeup_db',0,24);number(c.get('knee_db',2.8),f'{w}.knee_db',1,8)
    if 'denoise' in t:number(t['denoise'],f'{where}.denoise',1,40)
    if 'deess' in t:
        d=t['deess'];w=f'{where}.deess'
        if not isinstance(d,dict):raise ContractError(f'{w}: {{freq, threshold_db, ratio, attack, release}}')
        fields(d,'freq threshold_db ratio attack release',w)
        number(d.get('freq',5500),f'{w}.freq',2000,12000);number(d.get('threshold_db',-30),f'{w}.threshold_db',-60,0)
        number(d.get('ratio',6),f'{w}.ratio',1,20);number(d.get('attack',.001),f'{w}.attack',.0001,.05)
        number(d.get('release',.06),f'{w}.release',.005,.5)
    if 'role' in t and t['role'] not in ROLES:raise ContractError(f'{where}.role: '+', '.join(ROLES))


def _buses(audio):
    """Validate audio.buses ({name: {type, ..., return_db, role}}) and every track's sends ({bus name: level})."""
    import re
    buses=audio.get('buses',{})
    if not isinstance(buses,dict) or len(buses)>8:raise ContractError('audio.buses: up to 8 named effect buses')
    for name,b in buses.items():
        w=f'audio.buses.{name}'
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,32}',name):raise ContractError(f'{w}: a name of letters, digits, _ or -')
        if not isinstance(b,dict) or b.get('type') not in BUS_TYPES:raise ContractError(f'{w}.type: reverb or echo')
        fields(b,'type return_db role '+BUS_TYPES[b['type']],w)
        if b['type']=='reverb':
            number(b.get('decay',1.5),f'{w}.decay',.1,10);number(b.get('predelay',.02),f'{w}.predelay',0,.25)
        else:
            number(b.get('delay',.25),f'{w}.delay',.02,2);number(b.get('feedback',.35),f'{w}.feedback',0,.9)
        number(b.get('damping',BUS_DEFAULTS['damping'] if b['type']=='reverb' else .3),f'{w}.damping',0,1)
        number(b.get('return_db',-6),f'{w}.return_db',-60,12)
        if 'role' in b and b['role'] not in ROLES:raise ContractError(f'{w}.role: '+', '.join(ROLES))
    for i,t in enumerate(audio.get('tracks',[])):
        if 'sends' not in t:continue
        s=t['sends'];w=f'audio.tracks[{i}].sends'
        if not isinstance(s,dict) or not s:raise ContractError(f'{w}: {{bus name: level 0..1}}')
        for name,level in s.items():
            if name not in buses:raise ContractError(f'{w}: no bus named {name!r} in audio.buses')
            number(level,f'{w}.{name}',0,1)


def validate_audio(audio,root=None,duration=None):
    if audio is None:return
    if not isinstance(audio,dict):raise ContractError('audio must be an object')
    if audio.get('mode')=='copy':
        fields(audio,'src mode','audio')
        if not isinstance(audio.get('src'),str):raise ContractError('audio.src is required')
        if root:
            path=local_path(root,audio['src'])
            if not path.is_file():raise ContractError('Soundtrack missing')
            _stream,total=_stream_info(path)
            if duration is not None and total>duration+.05:
                raise ContractError(f'audio copy keeps the recording unchanged, but it is {total:.3f} s and the timeline is {duration:.3f} s; '
                                    'use mode "mix" with start/duration to trim it')
        return
    fields(audio,'mode tracks gain limiter loudness duck cues stems buses','audio')
    if audio.get('mode')!='mix':raise ContractError('Audio mode must be copy or mix')
    cues=audio.get('cues',[])
    if not isinstance(cues,list) or len(cues)>256:raise ContractError('audio.cues: up to 256 sound-effect cues')
    from .sfx import validate_cue
    for j,c in enumerate(cues):validate_cue(c,f'audio.cues[{j}]')
    tracks=audio.get('tracks',[])
    if not isinstance(tracks,list) or not (1 if not cues else 0)<=len(tracks)<=64:raise ContractError('audio.tracks requires 1..64 recordings (or cues); omit audio for silence')
    number(audio.get('gain',1),'audio.gain',0,16)
    if not isinstance(audio.get('limiter',False),bool):raise ContractError('audio.limiter must be boolean')
    if not isinstance(audio.get('stems',False),bool):raise ContractError('audio.stems must be boolean')
    for i,t in enumerate(tracks):
        if not isinstance(t,dict):raise ContractError(f'audio.tracks[{i}]: a track object')
        fields(t,'src start at duration volume fade_in fade_out speed pan role sends '+' '.join(PROCESSING),'audio track')
        if not isinstance(t.get('src'),str):raise ContractError('Track src is required')
        for k in ('start','at','duration','fade_in','fade_out','speed'):
            if k in t:number(t[k],'audio.'+k,.001 if k in ('duration','speed') else 0,4 if k=='speed' else None)
        if 'volume' in t:_keys(t['volume'],'audio.volume',0,16)
        if 'pan' in t:_keys(t['pan'],f'audio.tracks[{i}].pan',-1,1)
        _processing(t,f'audio.tracks[{i}]')
        if root and not local_path(root,t['src']).is_file():raise ContractError('Audio track missing')
    _buses(audio)
    if 'loudness' in audio:   # audit F-AUD-005: integrated loudness target with a true-peak ceiling
        L=audio['loudness'];fields(L,'lufs true_peak lra','audio.loudness')
        number(L.get('lufs'),'audio.loudness.lufs',-40,-5);number(L.get('true_peak',-1.5),'audio.loudness.true_peak',-9,0)
        number(L.get('lra',11),'audio.loudness.lra',1,20)
    for j,d in enumerate(audio.get('duck',[]) if isinstance(audio.get('duck',[]),list) else [None]):
        where=f'audio.duck[{j}]'
        if not isinstance(d,dict):raise ContractError('audio.duck: list of {track, under, db, threshold_db, attack, release}')
        fields(d,'track under db threshold_db attack release',where)
        for k in ('track','under'):number(d.get(k),f'{where}.{k}',0,len(tracks)-1,integer=True)
        if d['track']==d['under']:raise ContractError(f'{where}: a track cannot duck under itself')
        number(d.get('db',-10),f'{where}.db',-60,0);number(d.get('threshold_db',-40),f'{where}.threshold_db',-80,0)
        number(d.get('attack',.05),f'{where}.attack',.001,2);number(d.get('release',.3),f'{where}.release',.01,5)
    if root and duration is not None:   # checking writes nothing to the project: uncached cue sounds go to a temporary folder
        with tempfile.TemporaryDirectory(prefix='openkatana-check-') as scratch:
            audio=expanded(audio,root,scratch)
            plan=plan_tracks(audio,root,duration)
            if not audio.get('limiter') and 'loudness' not in audio:_check_clipping(audio,root,duration,plan)


def expanded(audio,root,scratch=None):
    """Mix with each sound-effect cue appended as a track of its generated file (audit F-SFX-001). With `scratch`,
    uncached cue sounds are generated there rather than in the project (see sfx.cue_track)."""
    if not audio or audio.get('mode')!='mix' or not audio.get('cues'):return audio
    from .sfx import cue_track
    return {**{k:v for k,v in audio.items() if k!='cues'},'tracks':list(audio.get('tracks',[]))+[cue_track(c,root,scratch) for c in audio['cues']]}


def plan_tracks(audio,root,duration):
    """Resolve every track against its recording and the output interval; raise ContractError on anything unrenderable."""
    plan=[]
    for i,t in enumerate(audio['tracks']):
        path=Path(t['_path']) if '_path' in t else local_path(root,t['src']);_stream,total=_stream_info(path)   # _path: a cue being checked
        start=t.get('start',0);at=t.get('at',0);speed=t.get('speed',1);label=f'audio track {i} ({t["src"]})'
        if at>=duration:raise ContractError(f'{label}: placed at {at} s, at or after the end of the {duration:.3f} s timeline')
        if start>=total:raise ContractError(f'{label}: start {start} s is beyond the {total:.3f} s recording')
        span=min(t.get('duration',max(0,(total-start)/speed)),duration-at)
        if span<=0:raise ContractError(f'{label}: no samples inside the output interval')
        if start+span*speed>total+.002:
            raise ContractError(f'{label}: trim {start}+{span*speed:.3f} s extends beyond the {total:.3f} s recording (duration is output seconds after speed)')
        if t.get('fade_in',0)+t.get('fade_out',0)>span:raise ContractError(f'{label}: fades ({t.get("fade_in",0)}+{t.get("fade_out",0)} s) exceed its {span:.3f} s span')
        plan.append({'path':path,'src':t['src'],'start':start,'at':at,'span':span,'speed':speed,'total':total,'track':t})
        if 'denoise' in t:plan[-1]['noise_floor_db']=_noise_floor(plan[-1])
    return plan


def _noise_floor(p):
    """The track's noise floor for the denoiser: the 10th percentile of its 50 ms RMS levels in dB (the quietest
    stretches, where only the noise is), kept within -80..-20 dB. Read a block at a time; only the levels are kept."""
    win=2400;levels=[];rest=np.zeros(0,dtype=np.float32)
    with _Stream(['ffmpeg','-v','error','-ss',str(p['start']),'-t',str(p['span']*p['speed']),'-i',str(p['path']),'-ac','1','-ar','48000','-f','f32le','-']) as s:
        while len(block:=s.read(BLOCK)):
            x=np.concatenate([rest,block[:,0]]);m=len(x)//win
            if m:levels.append(20*np.log10(np.maximum(1e-9,np.sqrt(np.mean(x[:m*win].reshape(m,win).astype(np.float64)**2,axis=1)))))
            rest=x[m*win:]
    if not levels:return -60.0
    return round(float(np.clip(np.percentile(np.concatenate(levels),10)+1,-80,-20)),1)


def _segment_peak(p):
    return _stream_peak(['ffmpeg','-v','error','-ss',str(p['start']),'-t',str(p['span']*p['speed']),'-i',str(p['path']),'-ac','2','-f','f32le','-'])[0]


def _top(v):return max(k[1] for k in v) if isinstance(v,list) else v


def _check_clipping(audio,root,duration,plan):
    # The quick bound holds only for plain gain: filters, EQ boosts and compressor makeup can exceed the recording's peak.
    if not any(k in p['track'] for p in plan for k in PROCESSING) and not _sends(audio,plan):
        bound=sum(_segment_peak(p)*_top(p['track'].get('volume',1)) for p in plan)*audio.get('gain',1)
        if bound<=1.00001:return
    with tempfile.TemporaryDirectory() as tmp:
        peak=_render_mix(audio,root,Path(tmp)/'check.wav',duration,plan)[1]
    if peak>1.00001:
        raise ContractError(f'Audio mix clips (peak {peak:.3f} > 1.0). Lower gain/track volumes or set audio.limiter true')


def source_paths(audio):
    if not audio:return []
    return [audio['src']] if audio['mode']=='copy' else [t['src'] for t in audio['tracks']]


def _balance(p):
    """Left and right gains for pan p in -1..1: the far side is lowered, the near side kept (no boost)."""
    return min(1.0,1-p),min(1.0,1+p)


def _keyed(t):return isinstance(t.get('volume'),list) or isinstance(t.get('pan'),list)


def _track_chain(p,tag='0'):
    """FFmpeg filters for one track, in order: trim and speed, high-pass, low-pass, denoise, EQ, de-esser, compressor,
    volume, pan, fades, then the delay to its place. Keyframed volume and pan are applied to the samples instead
    (_sample_mix). tag keeps the de-esser's internal pad names apart when several tracks share one filter graph."""
    t=p['track'];start,at,speed,span=p['start'],p['at'],p['speed'],p['span']
    chain=[f'atrim=start={start}:duration={span*speed}','asetpts=PTS-STARTPTS','aresample=48000','aformat=sample_fmts=fltp:channel_layouts=stereo']
    rate=speed
    while rate<.5:chain.append('atempo=0.5');rate/=.5
    while rate>2:chain.append('atempo=2');rate/=2
    if rate!=1:chain.append(f'atempo={rate}')
    chain.append(f'atrim=duration={span}')
    if 'highpass' in t:chain.append(f'highpass=f={t["highpass"]}:poles=2')
    if 'lowpass' in t:chain.append(f'lowpass=f={t["lowpass"]}:poles=2')
    if 'denoise' in t:chain.append(f'afftdn=nr={t["denoise"]}:nf={p.get("noise_floor_db",-50)}')
    for b in t.get('eq',[]):
        kind=b.get('type','peak')
        if kind=='peak':chain.append(f'equalizer=f={b["freq"]}:t=q:w={b.get("q",1)}:g={b["gain_db"]}')
        else:chain.append(f'{"lowshelf" if kind=="low_shelf" else "highshelf"}=f={b["freq"]}:t=q:w={b.get("q",.707)}:g={b["gain_db"]}')
    if 'deess' in t:   # split-band: only the band above freq is compressed (Linkwitz-Riley crossover, flat when idle)
        d=t['deess']
        chain.append(f'acrossover=split={d.get("freq",5500)}:order=4th[dslo{tag}][dshi{tag}];'
                     f'[dshi{tag}]acompressor=threshold={10**(d.get("threshold_db",-30)/20):.6f}:ratio={d.get("ratio",6)}'
                     f':attack={d.get("attack",.001)*1000:g}:release={d.get("release",.06)*1000:g}:knee=2[dsc{tag}];'
                     f'[dslo{tag}][dsc{tag}]amix=inputs=2:normalize=0')
    if 'compressor' in t:
        c=t['compressor']
        chain.append(f'acompressor=threshold={10**(c.get("threshold_db",-18)/20):.6f}:ratio={c.get("ratio",3)}:attack={c.get("attack",.01)*1000:g}'
                     f':release={c.get("release",.25)*1000:g}:makeup={10**(c.get("makeup_db",0)/20):.6f}:knee={c.get("knee_db",2.8)}')
    if not _keyed(t):
        chain.append(f'volume={t.get("volume",1)}')
        if t.get('pan'):
            left,right=_balance(t['pan']);chain.append(f'pan=stereo|c0={left:.6f}*c0|c1={right:.6f}*c1')
    if t.get('fade_in'):chain.append(f'afade=t=in:st=0:d={t["fade_in"]}')
    if t.get('fade_out'):chain.append(f'afade=t=out:st={span-t["fade_out"]}:d={t["fade_out"]}')
    chain.append(f'adelay={round(at*48000)}S:all=1')
    return chain


def _curve(v,at,n,default,start=0):
    """Per-sample values of a number or keyframes (seconds from the track's `at`) over n output samples from `start`."""
    if not isinstance(v,list):return np.full(n,default if v is None else v,dtype=np.float32)
    times=np.arange(start,start+n,dtype=np.float64)/48000-at
    return np.interp(times,[k[0] for k in v],[k[1] for k in v]).astype(np.float32)


def _duck_block(under,d,state):
    """One block of a duck's gain on its `track`, from the `under` track's samples in the same block. While the level of
    a 10 ms window of `under` is above threshold_db the gain moves toward db, with attack/release smoothing. `state`
    carries [envelope value, gain of the last whole window] from block to block; samples after the last whole window
    of the edit keep that window's gain."""
    win=480;b=len(under);sc=under.mean(axis=1);m=b//win
    level=20*np.log10(np.maximum(1e-9,np.sqrt(np.mean(sc[:m*win].reshape(m,win)**2,axis=1))))
    active=(level>d.get('threshold_db',-40)).astype(np.float32)
    a=1-np.exp(-win/(48000*d.get('attack',.05)));r=1-np.exp(-win/(48000*d.get('release',.3)));env=np.zeros(m,dtype=np.float32);v=state[0]
    for k in range(m):
        v+=(a if active[k]>v else r)*(active[k]-v);env[k]=v
    state[0]=v
    g=10**(d.get('db',-10)*np.repeat(env,win)/20)
    if len(g):state[1]=g[-1]
    if b>m*win:
        g=np.concatenate([g,np.full(b-m*win,np.float32(1) if state[1] is None else state[1],dtype=g.dtype)])
    return g.astype(np.float32)


class _Convolver:
    """FFT overlap-add convolution of a stereo signal that arrives in pieces: blocks of max(65536, the impulse
    response's length rounded up to a power of two) on one grid from the first sample, so the output does not depend
    on how the input was split and memory stays bounded however long the signal. A block of output is ready once its
    input block is complete (or the input has finished)."""
    def __init__(self,ir):
        m=len(ir);self.block=max(1<<16,1<<int(np.ceil(np.log2(m))));self.size=1<<int(np.ceil(np.log2(self.block+m-1)))
        self.spectra=[np.fft.rfft(ir[:,c],self.size) for c in (0,1)];self.sums=[np.zeros(self.size) for _ in (0,1)]
        self.inbox=[];self.waiting=0;self.done=deque();self.ready=0
    def push(self,x):
        self.inbox.append(x);self.waiting+=len(x)
        while self.waiting>=self.block:self._run(self.block)
    def finish(self):
        if self.waiting:self._run(self.waiting)
    def _run(self,k):
        x=np.concatenate(self.inbox) if len(self.inbox)>1 else self.inbox[0];piece,rest=x[:k],x[k:]
        self.inbox=[rest] if len(rest) else [];self.waiting=len(rest);out=[]
        for c in (0,1):
            self.sums[c]+=np.fft.irfft(np.fft.rfft(piece[:,c],self.size)*self.spectra[c],self.size)
            out.append(self.sums[c][:k].copy());self.sums[c]=np.concatenate([self.sums[c][self.block:],np.zeros(self.block)])
        self.done.append(np.stack(out,1).astype(np.float32));self.ready+=k
    def take(self,k):
        parts=[]
        while k:
            a=self.done[0]
            if len(a)<=k:parts.append(self.done.popleft());k-=len(a);self.ready-=len(a)
            else:parts.append(a[:k]);self.done[0]=a[k:];self.ready-=k;k=0
        return np.concatenate(parts) if len(parts)>1 else parts[0]


def _blocks(audio,duration,plan,returns=True):
    """The sample mix one block at a time (BLOCK samples): yields (tracks, wets), where tracks[k] is plan[k]'s (b, 2)
    float32 samples at their place with keyframed volume, pan and ducking applied, and wets is [(bus name, (b, 2) wet
    signal, role)] for every bus with a send. A send takes the track after its volume, pan, fades and ducking
    (post-fader); a bus's role is its `role`, else the one role all its senders share, else 'other'.

    Memory stays bounded however long the edit: each track is decoded by its own ffmpeg and read a block at a time,
    and a bus holds about one convolution block. Every step works per sample, per 10 ms window or on the bus's own
    block grid, so the samples are the same, bit for bit, as processing whole tracks at once."""
    n=round(duration*48000);ducks=audio.get('duck',[]);buses=[]
    if returns:
        for name,b in (audio.get('buses') or {}).items():
            senders=[(k,p['track']['sends'][name]) for k,p in enumerate(plan) if name in p['track'].get('sends',{})]
            if not senders:continue
            roles={plan[k]['track'].get('role','other') for k,_level in senders}
            buses.append((name,senders,b.get('role',roles.pop() if len(roles)==1 else 'other'),_Convolver(bus_response(b))))
    with ExitStack() as stack:
        streams=[stack.enter_context(_Stream(['ffmpeg','-nostdin','-v','error','-i',str(p['path']),'-af',
                                              ','.join(_track_chain(p)+[f'apad=whole_len={n}',f'atrim=end_sample={n}']),
                                              '-ar','48000','-ac','2','-f','f32le','-'],2)) for p in plan]
        states=[[0.0,None] for _ in ducks];waiting=deque()
        for start in range(0,n,BLOCK):
            b=min(BLOCK,n-start);signals=[]
            for p,s in zip(plan,streams):
                x=s.read(b);x=np.pad(x,((0,b-len(x)),(0,0)));t=p['track']
                if _keyed(t):
                    volume=_curve(t.get('volume',1),p['at'],b,1,start);pan=_curve(t.get('pan',0),p['at'],b,0,start)
                    x=x*np.stack([np.minimum(1,1-pan),np.minimum(1,1+pan)],1)*volume[:,None]
                signals.append(x.astype(np.float32))
            gains=[None]*len(plan)
            for d,state in zip(ducks,states):
                g=_duck_block(signals[d['under']],d,state);k=d['track']
                gains[k]=np.minimum(np.ones(b,dtype=np.float32) if gains[k] is None else gains[k],g)
            tracks=[s if g is None else s*g[:,None] for s,g in zip(signals,gains)]
            if not buses:
                yield tracks,[];continue
            for _name,senders,_role,convolver in buses:
                convolver.push(sum(tracks[k]*level for k,level in senders).astype(np.float64))
                if start+b>=n:convolver.finish()
            waiting.append(tracks)
            while waiting and all(c.ready>=len(waiting[0][0]) for *_rest,c in buses):
                tracks=waiting.popleft()
                yield tracks,[(name,c.take(len(tracks[0])),role) for name,_senders,role,c in buses]


def _lowpass(size,damping,taps=1):
    """Magnitude of a one-pole low-pass on an rfft grid of `size`, applied `taps` times (zero phase): damping 0 is no
    filter, and above 0 the corner moves from 12 kHz down to 1.5 kHz at 1."""
    f=np.fft.rfftfreq(size,1/48000)
    if damping<=0:return np.ones_like(f)
    corner=12000**(1-damping)*1500**damping
    return (1/np.sqrt(1+(f/corner)**2))**taps


def bus_response(b):
    """The bus's impulse response, (m, 2) at 48 kHz, scaled by return_db.
    reverb: decaying noise from a fixed seed (the same on every machine), one per channel, falling 60 dB in `decay`
    seconds after `predelay`, darkened by `damping`, normalised to unit energy so a send's level is its wet level.
    echo: repeats every `delay` seconds, each `feedback` times the last and darker by `damping`, until -60 dB (64 at most)."""
    s=bus_settings(b);g=10**(s['return_db']/20);damping=s['damping']
    if b['type']=='reverb':
        decay=s['decay'];pre=round(s['predelay']*48000);m=round(decay*48000)
        t=np.arange(m)/48000;out=[]
        for seed in (11,12):
            ir=np.random.default_rng(seed).standard_normal(m)*np.exp(-6.907755*t/decay)
            size=1<<int(np.ceil(np.log2(m)));ir=np.fft.irfft(np.fft.rfft(ir,size)*_lowpass(size,damping),size)[:m]
            ir/=np.sqrt(np.sum(ir**2));out.append(np.concatenate([np.zeros(pre),ir]))
        return np.stack(out,1)*g
    d=round(s['delay']*48000);fb=s['feedback']
    count=1 if fb<=0 else min(64,1+int(np.floor(np.log(1e-3)/np.log(fb))))
    size=1<<int(np.ceil(np.log2(d*count+4800)));spectrum=np.zeros(size//2+1,complex);k=np.arange(size//2+1)
    for j in range(1,count+1):
        spectrum+=fb**(j-1)*np.exp(-2j*np.pi*k*j*d/size)*_lowpass(size,damping,j)
    ir=np.fft.irfft(spectrum,size)[:d*count+4800]
    return np.stack([ir,ir],1)*g


def bus_settings(b):
    """The bus as rendered: its own values with the defaults filled in."""
    keys=('type','return_db','damping',*BUS_TYPES[b['type']].split())
    damping=.5 if b['type']=='reverb' else .3
    return {k:b.get(k,damping if k=='damping' else BUS_DEFAULTS.get(k)) for k in keys}


def _sends(audio,plan):
    return any(p['track'].get('sends') for p in plan) and bool(audio.get('buses'))


def _encode(raw,target,limiter=False):
    """Encode raw stereo f32le samples (written block by block) to the WAV `target`, then remove the raw file."""
    from .render import run
    af=['alimiter=limit=0.95:level=0:latency=1'] if limiter else ['anull']
    try:run(['ffmpeg','-v','error','-f','f32le','-ar','48000','-ac','2','-i',raw,'-af',','.join(af),'-c:a','pcm_f32le',target])
    finally:raw.unlink(missing_ok=True)


def _sample_mix(audio,target,duration,plan):
    """Mixes that need the samples: ducking (audit F-AUD-005; while the `under` track's level is above threshold_db the
    `track` is lowered by `db`, with attack/release smoothing), keyframed volume or pan, and bus sends. Summed, then
    gain and the optional limiter; written a block at a time."""
    raw=Path(str(target)+'.mix.f32')
    try:
        with open(raw,'wb') as out:
            for tracks,wets in _blocks(audio,duration,plan):
                out.write(np.ascontiguousarray((sum(tracks)+sum(w for _n,w,_r in wets))*audio.get('gain',1),dtype='<f4').tobytes())
    except BaseException:
        raw.unlink(missing_ok=True);raise
    _encode(raw,target,audio.get('limiter'))


def stems(audio,root:Path,folder:Path,duration:float)->dict:
    """One WAV per track role (dialogue, music, effects, ambience, other; cues count as effects): every per-track process,
    ducking and audio.gain applied, before the limiter and loudness normalisation, so the stems sum to the mix before
    mastering."""
    audio=expanded(audio,root);plan=plan_tracks(audio,root,duration)
    folder.mkdir(parents=True,exist_ok=True);out={}
    from .render import digest
    roles=[p['track'].get('role','other') for p in plan];files={};bus_roles={}
    try:
        with ExitStack() as stack:
            for tracks,wets in _blocks(audio,duration,plan):   # one pass writes every role's samples, a block at a time
                bus_roles={n:r for n,_wet,r in wets}
                for role in ROLES:
                    members=[s for s,r in zip(tracks,roles) if r==role]+[wet for _n,wet,r in wets if r==role]
                    if not members:continue
                    if role not in files:files[role]=stack.enter_context(open(folder/f'{role}.wav.mix.f32','wb'))
                    files[role].write(np.ascontiguousarray(sum(members)*audio.get('gain',1),dtype='<f4').tobytes())
    except BaseException:
        for role in files:(folder/f'{role}.wav.mix.f32').unlink(missing_ok=True)
        raise
    for role in ROLES:
        if role not in files:continue
        path=folder/f'{role}.wav';_encode(folder/f'{role}.wav.mix.f32',path)
        out[role]={'path':f'stems/{path.name}','tracks':[k for k,r in enumerate(roles) if r==role],
                   'sha256':digest(path)}   # read in 1 MB blocks: a stem of a long edit is large
        buses=[n for n,r in bus_roles.items() if r==role]
        if buses:out[role]['buses']=buses
    return out


def _render_mix(audio,root,target,duration,plan):
    from .render import run
    if audio.get('duck') or any(_keyed(p['track']) for p in plan) or _sends(audio,plan):
        _sample_mix(audio,target,duration,plan)
        placements=[{'src':p['src'],'source_start':p['start'],'output_start':p['at'],'output_duration':p['span'],'speed':p['speed']} for p in plan]
        return (placements,*_file_peak(target))
    args=['ffmpeg','-v','error'];filters=[];labels=[];placements=[]
    for i,p in enumerate(plan):
        args+=['-i',p['path']]
        filters.append(f'[{i}:a:0]'+','.join(_track_chain(p,str(i)))+f'[a{i}]');labels.append(f'[a{i}]')
        placements.append({'src':p['src'],'source_start':p['start'],'output_start':p['at'],'output_duration':p['span'],'speed':p['speed'],
                           **({'noise_floor_db':p['noise_floor_db']} if 'noise_floor_db' in p else {})})
    tail=f'amix=inputs={len(labels)}:duration=longest:dropout_transition=0:normalize=0,volume={audio.get("gain",1)}'
    if audio.get('limiter'):tail+=',alimiter=limit=0.95:level=0:latency=1'
    # Both pad and output have finite sample bounds. Never use an unbounded apad
    # source: some FFmpeg builds keep draining it after a downstream atrim ends.
    sample_count=round(duration*48000)
    tail+=f',apad=whole_len={sample_count},atrim=end_sample={sample_count}[mix]'
    filters.append(''.join(labels)+tail)
    run(args+['-filter_complex',';'.join(filters),'-map','[mix]','-ar','48000','-t',str(duration),'-c:a','pcm_f32le',target])
    return (placements,*_file_peak(target))   # the peak is measured a block at a time, never the whole mix in memory


def measure_loudness(path,target=None):
    """loudnorm analysis pass: integrated loudness, true peak, LRA, threshold (and target offset when given)."""
    import json as _json,re
    L=target or {'lufs':-23,'true_peak':-1,'lra':11}
    err=subprocess.run(['ffmpeg','-nostdin','-hide_banner','-nostats','-i',str(path),'-af',
                        f'loudnorm=I={L["lufs"]}:TP={L.get("true_peak",-1.5)}:LRA={L.get("lra",11)}:print_format=json','-f','null','-'],
                       capture_output=True,text=True,errors='replace',stdin=subprocess.DEVNULL).stderr
    return _json.loads(re.findall(r'\{[^{}]*\}',err)[-1])


def _normalise(target,L):
    from .render import run
    m=measure_loudness(target,L);tmp=Path(str(target)+'.norm.wav')
    run(['ffmpeg','-v','error','-i',target,'-af',
         f'loudnorm=I={L["lufs"]}:TP={L.get("true_peak",-1.5)}:LRA={L.get("lra",11)}:measured_I={m["input_i"]}:measured_TP={m["input_tp"]}:'
         f'measured_LRA={m["input_lra"]}:measured_thresh={m["input_thresh"]}:offset={m["target_offset"]}:linear=true',
         '-ar','48000','-ac','2','-c:a','pcm_f32le',tmp])
    tmp.replace(target)
    after=measure_loudness(target,L)
    return {'target':{'lufs':L['lufs'],'true_peak':L.get('true_peak',-1.5),'lra':L.get('lra',11)},
            'before':{'lufs':float(m['input_i']),'true_peak':float(m['input_tp']),'lra':float(m['input_lra'])},
            'after':{'lufs':float(after['input_i']),'true_peak':float(after['input_tp']),'lra':float(after['input_lra'])},
            'mode':m.get('normalization_type','linear'),'tool':'ffmpeg loudnorm (two-pass)'}


def mix(audio,root:Path,target:Path,duration:float):
    validate_audio(audio,root)
    cues=audio.get('cues')
    audio=expanded(audio,root)
    plan=plan_tracks(audio,root,duration)
    placements,peak,frames=_render_mix(audio,root,target,duration,plan)
    loudness=None
    if audio.get('loudness'):
        loudness=_normalise(target,audio['loudness'])
        peak=_file_peak(target)[0]
    receipt={'peak':peak,'sample_frames':frames,'sample_rate':48000,'duration':duration,'placements':placements,'limiter':audio.get('limiter',False),
             'loudness':loudness,'duck':audio.get('duck'),'cues':cues}
    if _sends(audio,plan):
        receipt['buses']={name:{**bus_settings(b),'senders':[k for k,p in enumerate(plan) if name in p['track'].get('sends',{})]}
                          for name,b in audio['buses'].items()}
    if audio.get('stems'):receipt['stems']=stems(audio,root,target.parent/'stems',duration)
    if peak>1.00001:raise ContractError('Audio mix clips. Lower gain/track volumes or explicitly enable the limiter')
    return receipt
