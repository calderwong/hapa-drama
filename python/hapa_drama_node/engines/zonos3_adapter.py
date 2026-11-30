"""Integrates Zyphra's local v2 server. It never starts/downloads a model."""
from __future__ import annotations
import base64
import io
import json
import os
from pathlib import Path
import urllib.request
import urllib.error
import urllib.parse
import wave
from .base import SynthesisResult

MAX_AUDIO=24*1024*1024

class Zonos3Engine:
    name='zonos3-mini'

    def __init__(self,url=None,token_file=None):
        config_path=Path(os.environ.get('HAPA_DRAMA_ZONOS3_CONFIG',str(Path(__file__).resolve().parents[3]/'data/zonos3-provider.json')))
        config=json.loads(config_path.read_text()) if config_path.is_file() else {}
        self.url=url or os.environ.get('HAPA_DRAMA_ZONOS3_URL') or config.get('url','http://127.0.0.1:1919')
        parsed=urllib.parse.urlsplit(self.url)
        if parsed.scheme!='http' or parsed.hostname!='127.0.0.1' or parsed.path or parsed.username or parsed.query or parsed.fragment:
            raise ValueError('Zonos3 must use a local loopback service URL.')
        self.token_file=token_file or os.environ.get('HAPA_DRAMA_ZONOS3_TOKEN_FILE') or config.get('tokenFile')

    def _request(self,route,payload=None,limit=MAX_AUDIO,timeout=180):
        if not self.token_file:raise RuntimeError('Set HAPA_DRAMA_ZONOS3_TOKEN_FILE for the private local service.')
        token=Path(self.token_file).read_text().strip()
        if len(token)<24:raise RuntimeError('Zonos3 service credential is missing.')
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self,*args,**kwargs):return None
        request=urllib.request.Request(self.url+route,data=json.dumps(payload).encode() if payload is not None else None,headers={'Authorization':'Bearer '+token,'Content-Type':'application/json'})
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect).open(request,timeout=timeout) as response:
                data=response.read(limit+1)
                if len(data)>limit:raise RuntimeError('Zonos3 response exceeds the admitted size.')
                return data,dict(response.headers)
        except urllib.error.HTTPError as e:
            raise RuntimeError(f'Zonos3 request failed ({e.code}): '+e.read(400).decode(errors='replace')) from e

    def readiness(self):
        try:
            body,_=self._request('/v2/capabilities',limit=256*1024,timeout=2)
            return {'id':self.name,'ready':True,'capabilities':json.loads(body),'tts':True,'full_duplex':False,'streaming':True}
        except Exception as e:return {'id':self.name,'ready':False,'error':str(e),'tts':True,'full_duplex':False}

    def synthesize(self,*,text,output_path,payload):
        reference=Path(str(payload.get('voice_clip_path') or ''))
        if not reference.is_file():raise ValueError('Choose a saved voice profile for Zonos3 Mini.')
        if reference.stat().st_size>15*1024*1024:raise ValueError('Reference exceeds 15 MiB.')
        options=payload.get('zonos3',{})
        allowed={'language','seed','controls','control_spans','speaker_mode','accent','accent_strength'}
        if not isinstance(options,dict) or set(options)-allowed:raise ValueError('Unsupported Zonos3 controls.')
        request={'text':text,'speaker_audio_base64':base64.b64encode(reference.read_bytes()).decode(),'speaker_mode':'embedding','language':'en_us',**options,'stream':False,'format':'wav','max_tokens':450}
        data,headers=self._request('/v2/generate',request)
        with wave.open(io.BytesIO(data)) as wav:
            rate=wav.getframerate();duration=wav.getnframes()/rate
            if rate!=44100 or wav.getnchannels()!=1 or not 0<duration<=31:raise ValueError('Unexpected Zonos3 audio format or duration.')
        output_path=Path(output_path);output_path.parent.mkdir(parents=True,exist_ok=True);output_path.write_bytes(data)
        return SynthesisResult(engine=self.name,audio_path=output_path,duration_seconds=duration,sample_rate=rate,metadata={'model':'Zyphra/ZONOS3-Mini','synthetic':True,'controls':options,'seed':headers.get('X-Seed'),'upstream':'https://github.com/Zyphra/ZONOS3-Mini'})
