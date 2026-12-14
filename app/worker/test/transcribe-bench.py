#!/usr/bin/env python3
"""How long does local speech-to-text take on a machine the size of the sync VM (2 vCPU, 4 GiB)?

Makes one Archil sandbox (Ubuntu 22.04, as the exec VM), synthesises about a minute of English speech with
espeak-ng (synthetic: no real recording), and transcribes it with faster-whisper (CTranslate2, int8) at model
sizes tiny.en, base.en and small.en, timing each and checking which seeded phrases come back. Deletes the sandbox.
Usage: transcribe-bench.py OUTDIR
"""
import base64, json, os, sys, time
import archil

OUT = sys.argv[1]; os.makedirs(OUT, exist_ok=True)
LOG = open(os.path.join(OUT, "transcribe-bench.log"), "a")


def log(*a):
    line = time.strftime("%H:%M:%S ") + " ".join(map(str, a))
    print(line, flush=True); LOG.write(line + "\n"); LOG.flush()


def sh(sb, script, timeout=1800):
    b = base64.b64encode(script.encode()).decode()
    r = sb.exec(f"echo {b} | base64 -d > /tmp/s.sh && bash /tmp/s.sh", timeout_seconds=timeout)
    return (r.stdout or "") + (r.stderr or "")


SCRIPT = """Good morning, this is the Riverside library coordination call for the thirteenth of December.
First item. The retaining wall on the north side needs a second survey before the contractor can price it.
Tomas will ask the surveyor for a quote by Wednesday.
Second item. The fire door between the stair and the lobby is rated E I sixty, and the schedule still shows thirty.
Noor will update the door schedule and send a new model on Friday.
Third item. The children's reading room ceiling height is two point seven metres, and acoustic panels are still open.
Fourth item. The quayside pavement needs a drainage check after the November flooding.
Any other business. The client asked for the next meeting to move to Thursday at ten.
That is everything for today. Thank you all."""
PHRASES = ["retaining wall", "second survey", "fire door", "door schedule", "reading room", "acoustic panels",
           "drainage", "flooding", "thursday at ten"]

RUN = r'''
import json, sys, time, subprocess
from faster_whisper import WhisperModel
dur = float(subprocess.run(["ffprobe","-v","error","-show_entries","format=duration","-of","csv=p=0","/root/t/speech.wav"],capture_output=True,text=True).stdout)
phr = json.loads(sys.argv[2])
for size in sys.argv[1].split(","):
    t0 = time.time(); m = WhisperModel(size, device="cpu", compute_type="int8", cpu_threads=2); load = time.time() - t0
    t1 = time.time(); segs, info = m.transcribe("/root/t/speech.wav", beam_size=1, language="en", vad_filter=False)
    text = " ".join(s.text.strip() for s in segs); tx = time.time() - t1
    low = text.lower()
    print(json.dumps({"model": size, "audio_s": round(dur, 1), "load_s": round(load, 1), "transcribe_s": round(tx, 1),
                      "s_per_audio_min": round(tx / dur * 60, 1), "phrases_found": [p for p in phr if p in low],
                      "phrases_missed": [p for p in phr if p not in low], "text": text}), flush=True)
'''

archil.configure(api_key=os.environ.get("ARCHIL_API_KEY", "key-dummy-proxy-injected"), region="aws-us-east-1", timeout=120)
sb = None
try:
    sb = archil.create_sandbox(name="tx-bench", base_image="ubuntu:22.04", vcpu_count=2, mem_size_mib=4096,
                               idle_ttl_seconds=1800, max_ttl_seconds=7200, on_timeout="delete")
    log("sandbox up (2 vCPU, 4 GiB, ubuntu:22.04)")
    t = time.time()
    o = sh(sb, "export DEBIAN_FRONTEND=noninteractive; apt-get update -qq >/dev/null 2>&1; "
               "apt-get install -y -qq python3-pip espeak-ng ffmpeg >/tmp/apt.log 2>&1; echo apt=$?; "
               "pip3 install -q faster-whisper==1.1.1 requests >/tmp/pip.log 2>&1; echo pip=$?; tail -2 /tmp/pip.log; "
               "python3 -c 'import faster_whisper, ctranslate2; print(faster_whisper.__version__, ctranslate2.__version__)'; "
               "du -sh /usr/local/lib/python3.10/dist-packages 2>/dev/null | cut -f1")
    log(f"install {time.time() - t:.0f} s:", " | ".join(o.strip().splitlines()))
    b = base64.b64encode(SCRIPT.encode()).decode()
    o = sh(sb, f"mkdir -p /root/t && echo {b} | base64 -d > /root/t/script.txt && "
               "espeak-ng -v en-us -s 150 -f /root/t/script.txt -w /root/t/raw.wav && "
               "ffmpeg -loglevel error -y -i /root/t/raw.wav -ar 16000 -ac 1 /root/t/speech.wav && "
               "ffprobe -v error -show_entries format=duration -of csv=p=0 /root/t/speech.wav")
    log("speech synthesised, seconds:", o.strip())
    rb = base64.b64encode(RUN.encode()).decode()
    o = sh(sb, f"echo {rb} | base64 -d > /root/t/run.py && python3 /root/t/run.py tiny.en,base.en,small.en '{json.dumps(PHRASES)}' 2>&1 | grep '^{{' ; "
               "du -sh /root/.cache/huggingface 2>/dev/null | cut -f1; free -m | sed -n 2p", timeout=3600)
    results = []
    for line in o.strip().splitlines():
        if line.startswith("{"):
            r = json.loads(line); results.append(r)
            log(f"{r['model']}: {r['transcribe_s']} s for {r['audio_s']} s of audio = {r['s_per_audio_min']} s per audio minute "
                f"(model load {r['load_s']} s); phrases {len(r['phrases_found'])}/{len(PHRASES)} missed {r['phrases_missed']}")
        else:
            log("info:", line)
    json.dump(results, open(os.path.join(OUT, "transcribe-bench.json"), "w"), indent=1)
finally:
    if sb:
        try:
            sb.delete(); log("sandbox deleted")
        except Exception as e:
            log("LEFTOVER sandbox:", type(e).__name__)
