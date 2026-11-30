# Haru4B and Zonos3 Mini

Additional local prototype integrations; upstream model ownership remains with
[higurashi](https://github.com/higurashi-ai/Haru) and
[Zyphra](https://github.com/Zyphra/ZONOS3-Mini).

## Zonos3 Mini

The existing command router accepts `payload.tts_engine="zonos3-mini"`.
Choose Zonos3 Mini in the advanced web engine picker, or use:

```sh
hapa-drama synthesize --tts-engine zonos3-mini --voice-profile-id PROFILE \
  --text "Hello" --zonos3 '{"language":"en_us","seed":42}'
```

Existing command authentication and output/provenance paths apply. Configure
private `data/zonos3-provider.json` with `url` (literal loopback origin, normally
http://127.0.0.1:1919) and `tokenFile`. Environment overrides:
`HAPA_DRAMA_ZONOS3_URL`, `HAPA_DRAMA_ZONOS3_TOKEN_FILE`, or
`HAPA_DRAMA_ZONOS3_CONFIG`. The upstream service must already be running;
the adapter never installs, launches or downloads anything.

Use a permitted saved reference profile. Native `payload.zonos3` fields include
language, seed, controls, control_spans, speaker_mode, accent and accent_strength.
The minimal installed model set supports embedding cloning and steering.
Raw-reference encoders/accent adapters were not installed; requesting their
capabilities must fail explicitly. WAV output is 44.1 kHz mono, maximum 450
codec frames (30 seconds), bounded to 24 MiB. Split long scripts. Explicit
Zonos requests never fall back to another voice engine.

## Haru conversation service

Haru receives human speech and emits model speech/text together. It is not
routed through scripted synthesis. The existing Avatar Builder owns saved
voice attachment, the microphone UI and authenticated proxy API. Open its
Voice & Scripts panel through the link in Drama's advanced controls.

Install Haru's `haru_mlx` package in an isolated Apple Silicon environment,
plus FastAPI/Uvicorn, and explicitly provision the checkpoint. Start once:

```sh
PYTHONPATH=python python -m hapa_drama_node.haru_service \
  --model /path/to/Haru-4B \
  --reference-root /path/to/avatar-builder/data/avatar-voices \
  --token-file /path/to/private/haru-token --port 8769
```

Use a random private credential of at least 24 characters. This foreground
command owns one worker; stop with Ctrl-C. No autoreload, watchdog, login agent,
network model fetch, media store or automatic session replay is created.
Avatar Builder receives only the URL and token-file configuration.

`GET /health` provides public readiness; authenticated `/capabilities` gives
transport limits. POST `/v1/sessions` takes the Avatar/Voice Card IDs, reference
path and digest, systemPrompt, optional persona/name/language/speakFirst/seed.
The path must resolve inside the configured owner and contain a valid 3–30 s
reference. POST `/v1/sessions/{id}/frames` takes sequence + base64 float32 audio;
DELETE `/v1/sessions/{id}` closes the session. Responses contain synthetic
24 kHz mono audio (3200 samples/frame), model text and measured compute time.
POST bodies require Content-Length and are capped at 32 KiB.

All model work runs on one thread. One active session, ordered frames, 30 s
idle expiry and ten-minute session cap bound resources. Warm-up precedes the
first live session. Nine native character-card language templates are exposed;
only English is locally exercised. Haru is an experimental base conversation
model; natural speech is not evidence of factual reliability or tool authority.

## Local evidence

Actual Red reference cloning: Zonos generated 5.93 seconds of WAV in 1.69 s
through this adapter. Haru produced 14.4 seconds in a paced input test, with
107 frames averaging 46.7 ms (p95 93.9, max 110.1) per 133 ms frame after
warm-up. Avatar Builder's real microphone start/speech/text/stop also worked.
Temporary/memory-only test audio was not archived. Human listening acceptance,
voice similarity, long sessions, other languages and animated streaming remain
unqualified. `/capabilities.additional_voice_options` distinguishes TTS from
full-duplex and configured service from unprobed availability.
