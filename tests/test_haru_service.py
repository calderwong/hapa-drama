import asyncio
import base64
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from hapa_drama_node.haru_service import create_app,HaruRuntime,StartRequest,FrameRequest,SAMPLES

TOKEN='x'*32

def test_auth_and_format_boundaries(tmp_path):
    runtime=HaruRuntime(tmp_path,tmp_path)
    with TestClient(create_app(runtime,TOKEN)) as client:
        assert client.get('/health').json()['fullDuplex'] is True
        assert client.get('/capabilities').status_code==401
        assert client.post('/v1/sessions',headers={'Authorization':'Bearer '+TOKEN},json={}).status_code==422
        assert client.get('/health',headers={'host':'evil.example'}).status_code==403
        assert client.post('/v1/sessions',headers={'content-length':'40000'},content='{}').status_code==413
        assert client.post('/v1/sessions',headers={'transfer-encoding':'chunked'},content='{}').status_code==411

def test_sequence_busy_stop_and_single_worker(tmp_path):
    async def check():
        runtime=HaruRuntime(tmp_path,tmp_path)
        threads=[]
        def start(request):
            import threading
            threads.append(threading.get_ident());runtime.session=object();return {'audio':'fixture','text':'hello'}
        def step(audio):
            import threading
            threads.append(threading.get_ident());return {'audio':'fixture','text':'yes'}
        runtime._start=start;runtime._step=step
        req=StartRequest(avatarId='red',voiceCardId='voice',referencePath=str(tmp_path/'voice.wav'),referenceSha256='a'*64,systemPrompt='Red')
        try:
            result=await runtime.start(req);sid=result['sessionId']
            with pytest.raises(Exception,match='busy'):await runtime.start(req)
            with pytest.raises(Exception,match='sequence'):await runtime.frame(sid,FrameRequest(sequence=1,audio='AA=='))
            with pytest.raises(Exception,match='133 ms'):await runtime.frame(sid,FrameRequest(sequence=0,audio='AA=='))
            await runtime.frame(sid,FrameRequest(sequence=0,audio=base64.b64encode(bytes(SAMPLES*4)).decode()))
            assert len(set(threads))==1
            await runtime.stop(sid);assert runtime.session_id is None
            with pytest.raises(Exception,match='expired'):await runtime.frame(sid,FrameRequest(sequence=1,audio='AA=='))
        finally:await runtime.close()
    asyncio.run(check())
