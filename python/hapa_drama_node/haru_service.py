"""Hapa-owned loopback transport for higurashi Haru. No downloads or audio store.

One process / one MLX thread / one conversation / one in-flight frame. The
browser connects through Avatar Builder's existing authenticated owner routes.
"""
from __future__ import annotations

import argparse
import asyncio
import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
import hashlib
import hmac
import importlib.util
import json
import os
from pathlib import Path
import time
import uuid

from fastapi import FastAPI, HTTPException, Request, Depends
from pydantic import BaseModel, Field
from typing import Literal

RATE = 24000
SAMPLES = 3200
MAX_SECONDS = 600
IDLE_SECONDS = 30


class StartRequest(BaseModel):
    avatarId: str = Field(min_length=1, max_length=128)
    voiceCardId: str = Field(min_length=1, max_length=128)
    referencePath: str = Field(min_length=1, max_length=4096)
    referenceSha256: str = Field(pattern=r'^[a-f0-9]{64}$')
    systemPrompt: str = Field(min_length=1, max_length=6000)
    persona: str | None = Field(default=None, max_length=3000)
    name: str = Field(default="Avatar", max_length=128)
    language: Literal["en","ja","zh","ko","es","fr","de","pt","ru"] = "en"
    speakFirst: bool = False
    seed: int | None = None


class FrameRequest(BaseModel):
    sequence: int = Field(ge=0, le=4500)
    audio: str = Field(min_length=1, max_length=17068)


class HaruRuntime:
    def __init__(self, model_path: Path, reference_root: Path, quantize: int = 8):
        self.model_path = model_path.resolve()
        self.reference_root = reference_root.resolve()
        self.quantize = quantize
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='hapa-haru')
        self.lock = asyncio.Lock()
        self.model = None
        self.session = None
        self.session_id = None
        self.sequence = 0
        self.started = 0.0
        self.last_activity = 0.0
        self.expiry = None
        self.state = 'unloaded'
        self.error = None
        self.warmed = False

    def status(self):
        installed = importlib.util.find_spec('haru_mlx') is not None
        checkpoint = all((self.model_path/f).is_file() for f in ('config.json','model.safetensors','tokenizer.json'))
        return {'id':'haru4b','model':'higurashi-ai/Haru-4B','configured':installed and checkpoint,
                'state':self.state,'loaded':self.model is not None,'active':self.session_id is not None,
                'fullDuplex':True,'tts':False,'voiceReference':True,'sampleRate':RATE,
                'frameSamples':SAMPLES,'frameMilliseconds':1000*SAMPLES/RATE,
                'maxSessions':1,'maxSeconds':MAX_SECONDS,'idleSeconds':IDLE_SECONDS,
                'recording':False,'downloads':False,'quantize':self.quantize,
                'error':self.error or (None if installed and checkpoint else 'Install the Haru runtime and checkpoint explicitly.')}

    async def work(self, fn, *args):
        # All model loading, sessions and frame work stays on this same thread.
        return await asyncio.get_running_loop().run_in_executor(self.executor, fn, *args)

    def _start(self, request):
        import numpy as np
        from haru_mlx import HaruModel, DuplexSession, DuplexConfig
        from haru_mlx.audio import load_audio, prepare_reference
        reference = Path(request.referencePath).resolve(strict=True)
        if not reference.is_relative_to(self.reference_root):
            raise ValueError('Reference is outside the configured voice owner.')
        if reference.stat().st_size > 15*1024*1024:
            raise ValueError('Reference exceeds 15 MiB.')
        with reference.open('rb') as f:
            digest=hashlib.file_digest(f,'sha256').hexdigest()
        if digest != request.referenceSha256:
            raise ValueError('Voice reference digest changed.')
        audio=load_audio(str(reference))
        if not 3*RATE <= len(audio) <= 30.1*RATE or not np.isfinite(audio).all():
            raise ValueError('Use a valid saved 3–30 second voice reference.')
        if self.model is None:
            self.model=HaruModel.from_pretrained(str(self.model_path), quantize=self.quantize)
        if not self.warmed:
            warm=DuplexSession(self.model,config=DuplexConfig(seed=0,max_frames=4))
            warm.start()
            for _ in range(3): warm.step(np.zeros(SAMPLES,dtype=np.float32))
            del warm
            self.warmed=True
        prompt=request.systemPrompt
        if request.persona:
            from haru_mlx.prompt import card_templates, render_card
            prompt=render_card({'persona':request.persona,'name':request.name,
                                'backchannel':'moderate','other_name':'Calder',
                                'relationship':'Creative companions.',
                                'situation':'A friendly voice conversation.'},card_templates()['templates'][request.language])
        session=DuplexSession(self.model, system_prompt=prompt,
                              reference=prepare_reference(audio),
                              config=DuplexConfig(seed=request.seed,speak_first=request.speakFirst,
                                                  max_frames=int(MAX_SECONDS*RATE/SAMPLES)))
        frame=session.start()
        self.session=session
        return self.encode(frame)

    @staticmethod
    def encode(frame):
        import numpy as np
        audio=np.asarray(frame.audio,dtype='<f4')
        if audio.shape!=(SAMPLES,) or not np.isfinite(audio).all():
            raise ValueError('Haru returned an invalid audio frame.')
        return {'audio':base64.b64encode(audio.tobytes()).decode(),'text':frame.text,
                'index':frame.index,'computeMs':frame.seconds*1000,'done':frame.done,
                'sampleRate':RATE,'synthetic':True}

    def _step(self, audio):
        import numpy as np
        pcm=np.frombuffer(audio,dtype='<f4')
        if len(pcm)!=SAMPLES or not np.isfinite(pcm).all() or np.max(np.abs(pcm))>1.001:
            raise ValueError('Expected 3200 finite float32 samples in [-1,1].')
        return self.encode(self.session.step(pcm))

    def arm_expiry(self):
        if self.expiry: self.expiry.cancel()
        sid=self.session_id
        self.expiry=asyncio.get_running_loop().call_later(IDLE_SECONDS,lambda:asyncio.create_task(self.expire(sid)))

    async def expire(self, sid):
        async with self.lock:
            if sid!=self.session_id or time.monotonic()-self.last_activity<IDLE_SECONDS: return
            await self.work(self._drop_session)
            self.session_id=None; self.state='ready' if self.model else 'unloaded'

    async def start(self, request):
        if self.lock.locked() or self.session_id:
            raise HTTPException(409,'Haru is busy. Stop the existing conversation or wait for its idle expiry.')
        async with self.lock:
            self.state='loading'; self.error=None
            try:
                result=await self.work(self._start,request)
                self.session_id=str(uuid.uuid4()); self.sequence=0
                self.started=self.last_activity=time.monotonic(); self.state='talking'
                self.arm_expiry()
                return {'sessionId':self.session_id,'avatarId':request.avatarId,
                        'voiceCardId':request.voiceCardId,'referenceSha256':request.referenceSha256,
                        'frame':result,'capabilities':self.status()}
            except Exception as e:
                self.state='error'; self.error=str(e)
                raise HTTPException(503,str(e)) from e

    async def frame(self, sid, request):
        if sid!=self.session_id: raise HTTPException(404,'Conversation is closed or expired.')
        if self.lock.locked(): raise HTTPException(409,'Only one frame may be in flight.')
        async with self.lock:
            if request.sequence!=self.sequence: raise HTTPException(409,'Unexpected frame sequence; do not replay audio.')
            if time.monotonic()-self.started>MAX_SECONDS: raise HTTPException(410,'Conversation time limit reached.')
            try:
                audio=base64.b64decode(request.audio,validate=True)
                if len(audio)!=SAMPLES*4: raise ValueError('Expected one 133 ms float32 PCM frame.')
                result=await self.work(self._step,audio)
            except ValueError as e: raise HTTPException(400,str(e)) from e
            except Exception as e:
                self.error=str(e); self.state='error'
                raise HTTPException(503,str(e)) from e
            self.sequence+=1; self.last_activity=time.monotonic(); self.arm_expiry()
            return result

    async def stop(self, sid):
        async with self.lock:
            if sid!=self.session_id: return {'ok':True,'state':'closed'}
            if self.expiry: self.expiry.cancel(); self.expiry=None
            await self.work(self._drop_session)
            self.session_id=None; self.state='ready' if self.model else 'unloaded'
            return {'ok':True,'state':'closed'}

    def _drop_session(self):
        self.session=None

    async def close(self):
        await self.stop(self.session_id)
        await self.work(self._drop_model)
        self.executor.shutdown(wait=True,cancel_futures=True)

    def _drop_model(self): self.model=None


def create_app(runtime, token):
    if len(token)<24: raise ValueError('Use a private service credential of at least 24 characters.')
    @asynccontextmanager
    async def lifespan(app):
        yield
        await runtime.close()
    app=FastAPI(title='Hapa Drama · Haru realtime',lifespan=lifespan)
    def auth(request:Request):
        if not hmac.compare_digest(request.headers.get('authorization',''),'Bearer '+token):
            raise HTTPException(401,'Unauthorized')
    @app.middleware('http')
    async def boundary(request,call_next):
        host=request.headers.get('host','').split(':')[0]
        if host not in ('127.0.0.1','localhost','testserver'):
            return __import__('starlette.responses',fromlist=['JSONResponse']).JSONResponse({'error':'loopback_only'},403)
        length=request.headers.get('content-length')
        if request.method=='POST' and (not length or request.headers.get('transfer-encoding')):
            return __import__('starlette.responses',fromlist=['JSONResponse']).JSONResponse({'error':'content_length_required'},411)
        if length and (not length.isdigit() or int(length)>32768):
            return __import__('starlette.responses',fromlist=['JSONResponse']).JSONResponse({'error':'request_too_large'},413)
        return await call_next(request)
    @app.get('/health')
    def health(): return {'service':'hapa-drama-haru','ok':True,**runtime.status()}
    @app.get('/capabilities',dependencies=[Depends(auth)])
    def capabilities(): return runtime.status()
    @app.post('/v1/sessions',dependencies=[Depends(auth)])
    async def start(value:StartRequest): return await runtime.start(value)
    @app.post('/v1/sessions/{sid}/frames',dependencies=[Depends(auth)])
    async def frame(sid:str,value:FrameRequest): return await runtime.frame(sid,value)
    @app.delete('/v1/sessions/{sid}',dependencies=[Depends(auth)])
    async def stop(sid:str): return await runtime.stop(sid)
    return app


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--model',type=Path,required=True)
    parser.add_argument('--reference-root',type=Path,required=True)
    parser.add_argument('--token-file',type=Path,required=True)
    parser.add_argument('--port',type=int,default=8769)
    parser.add_argument('--quantize',type=int,choices=[8],default=8)
    args=parser.parse_args()
    os.environ['HF_HUB_OFFLINE']='1'; os.environ['HF_HUB_DISABLE_TELEMETRY']='1'
    import uvicorn
    runtime=HaruRuntime(args.model,args.reference_root,args.quantize)
    uvicorn.run(create_app(runtime,args.token_file.read_text().strip()),host='127.0.0.1',port=args.port,
                access_log=False,limit_concurrency=8,timeout_keep_alive=5)

if __name__=='__main__': main()
