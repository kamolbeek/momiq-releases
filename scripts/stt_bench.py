# O'zbekcha diktovka: audio_ctx (kodlovchi oynasi) qisqartirilsa tezlik va aniqlik qanday o'zgaradi.
# FLEURS uz_uz (dev) yozuvlari, whisper-server orqali — Momiq ilovasidagidek.
import csv, json, math, os, random, re, subprocess, sys, time, urllib.request, uuid, wave
import jiwer

SRV, MODEL, AUDIO_DIR, TSV, OUT = sys.argv[1:6]
THREADS = os.environ.get("THREADS", "4")
BEAM = os.environ.get("BEAM", "1")
ONLY = [int(x) for x in os.environ.get("VARIANTS", "").split(",") if x.strip()]
N_SHORT, N_MID = int(os.environ.get("N_SHORT", "40")), int(os.environ.get("N_MID", "20"))

rows = []
with open(TSV, encoding="utf-8") as f:
    for r in csv.reader(f, delimiter="\t", quoting=csv.QUOTE_NONE):
        if len(r) >= 6 and os.path.exists(os.path.join(AUDIO_DIR, r[1])):
            rows.append((r[1], r[3], int(r[5]) / 16000))
seen, uniq = set(), []
for r in sorted(rows, key=lambda x: x[2]):
    if r[1] not in seen:
        seen.add(r[1]); uniq.append(r)
random.seed(7)
short = uniq[:N_SHORT]
rest = uniq[N_SHORT:]
mid = random.sample(rest, min(N_MID, len(rest)))
clips = short + mid
print(f"{len(clips)} ta yozuv; uzunligi {min(c[2] for c in clips):.1f}–{max(c[2] for c in clips):.1f} s", flush=True)

def norm(s):
    s = s.lower()
    s = re.sub(r"[ʼʻ‘’`´]", "'", s)
    s = s.replace("-", " ")
    s = re.sub(r"[^\w' ]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()

def post(port, path, params):
    data = open(path, "rb").read()
    b = uuid.uuid4().hex
    body = b""
    for k, v in params.items():
        body += f"--{b}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode()
    body += f"--{b}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"a.wav\"\r\nContent-Type: audio/wav\r\n\r\n".encode() + data + f"\r\n--{b}--\r\n".encode()
    req = urllib.request.Request(f"http://127.0.0.1:{port}/inference", data=body, headers={"Content-Type": f"multipart/form-data; boundary={b}"})
    t = time.time()
    j = json.loads(urllib.request.urlopen(req, timeout=300).read())
    return j.get("text", ""), time.time() - t

def start(port, extra=()):
    p = subprocess.Popen([SRV, "-m", MODEL, "-l", "uz", "-bs", BEAM, "-nt", "-fa", "-t", THREADS, "--host", "127.0.0.1", "--port", str(port), *extra], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(120):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=1); break
        except Exception:
            time.sleep(1)
    return p

def ctx(d, margin, floor=0):
    return min(1500, max(floor, math.ceil(d * 50) + margin))

variants = [
    ("to'liq (1500)", lambda d: 0),
    ("uzunlik+64", lambda d: ctx(d, 64)),
    ("uzunlik+128", lambda d: ctx(d, 128)),
    ("uzunlik+256", lambda d: ctx(d, 256)),
    ("uzunlik+128, kamida 512", lambda d: ctx(d, 128, 512)),
]
if ONLY:
    variants = [variants[i] for i in ONLY]

port = 8771
p = start(port)
post(port, os.path.join(AUDIO_DIR, clips[0][0]), {"response_format": "json"})  # isitish
res = {}
lines = []
for name, f in variants:
    refs, hyps, times, durs = [], [], [], []
    for fn, ref, d in clips:
        prm = {"response_format": "json", "language": "uz", "beam_size": BEAM, "no_timestamps": "true"}
        if BEAM == "1":
            prm.update({"temperature": "0", "temperature_inc": "0"})
        ac = f(d)
        prm["audio_ctx"] = str(ac)
        txt, dt = post(port, os.path.join(AUDIO_DIR, fn), prm)
        refs.append(norm(ref)); hyps.append(norm(txt) or "-"); times.append(dt); durs.append(d)
    w = jiwer.wer(refs, hyps)
    sh = [t for t, d in zip(times, durs) if d <= 8]
    res[name] = {"wer": w, "avg": sum(times) / len(times), "short_avg": (sum(sh) / len(sh)) if sh else None, "hyps": hyps}
    line = f"{name:28s} WER {w*100:5.1f}%  o'rtacha {sum(times)/len(times):.2f} s  (≤8 s yozuvlarda {res[name]['short_avg'] or 0:.2f} s)"
    print(line, flush=True); lines.append(line)
p.terminate()

# misol: farqlar
base = res[variants[0][0]]["hyps"]
ex = []
for name in res:
    if name.startswith("to'liq"): continue
    diff = [(clips[i][1], base[i], res[name]["hyps"][i]) for i in range(len(clips)) if res[name]["hyps"][i] != base[i]][:4]
    ex.append(f"\n## {name}: to'liqdan farq qilgan {sum(1 for i in range(len(clips)) if res[name]['hyps'][i] != base[i])} ta")
    for r, b, h in diff:
        ex.append(f"- asl: {r}\n  to'liq: {b}\n  bu:     {h}")
open(OUT, "w", encoding="utf-8").write("\n".join(lines + ex) + "\n")
print("\n".join(ex))
