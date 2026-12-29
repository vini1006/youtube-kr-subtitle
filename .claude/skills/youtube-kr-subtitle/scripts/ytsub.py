#!/usr/bin/env python3
"""YouTube 영어 영상에 읽기 편한 영어·한글 자막 트랙을 붙인다.

  fetch URL [--whisper]  영상과 대본을 받아 자막 단위와 번역용 chunks/ 를 만든다
  prepare ID             받아 둔 대본에서 자막 단위만 다시 만든다
  assemble ID            ko/*.txt 와 fixes.txt 를 검사해 ko.srt, en.srt 를 만든다
  mux ID                 srt 두 개를 mp4 에 넣는다 (srt 를 고친 뒤에도 사용)
"""
import argparse, hashlib, json, os, re, subprocess, sys
from pathlib import Path

HOME = Path(os.environ.get("YTKO_HOME") or Path.home() / "Movies" / "yt-ko")
LINE = 42            # 영어 한 줄 글자 수
MAX_CHARS = LINE * 2
MAX_SECONDS = 7.0
KO_LINE = 25
CHUNK = 100          # 번역 파일 하나에 담는 자막 단위 수
ABBREV = re.compile(r"^(mr|mrs|ms|dr|prof|st|vs|etc|e\.g|i\.e|no|[a-z])\.$", re.I)
CONJ = {"and", "but", "so", "because", "which", "that", "when", "if", "or", "while", "where", "who",
        "until", "before", "after", "than", "then", "to", "for", "with", "from", "into", "as", "in", "on", "by"}

# 한글 줄바꿈: 앞말에 붙는 말, 뒷말을 꾸미는 말, 절의 끝, 관형형, 조사
KO_BOUND = re.compile(r"(수|것|건|걸|게|겁|때|적|줄|뿐|만큼|동안|대신|뒤|후|전|중|번|번째|개|대|명|가지)(?![가-힣])"
                      r"|(수|것|때|번째|번|개|명|대|가지|동안|중|뒤|전)(이|가|은|는|을|를|의|에|도|만|로|까지|마다|부터|입니다|이고|보다)(?![가-힣])"
                      r"|(겁니다|것입니다|있|없|않|합니다|하는|됩니다|아니라|위한|대한)")
KO_MODIFIER = re.compile(r"^(한|두|세|네|다섯|여섯|몇|첫|이|그|저|각|매|모든|여러|어느|어떤|무슨|다른|새|옛|큰|작은|아주|가장|같은|남은|많은|짧은|더|안|못|또|약|초당|총)$")
KO_CLAUSE = re.compile(r"([가-힣](면|고|서|니|며|지만|는데|은데|려고|느라|도록|때마다|아도|어도|해도|나도|돼도|라도))$")
KO_ADNOMINAL = re.compile(r"(짜리|별도|(하|있|없|않|되|라|다|쓰|오|가|주|보|드|르|리|나|키|이)는)$")
KO_PARTICLE = re.compile(r"[가-힣A-Za-z0-9%)](이|가|을|를|에|에서|에게|로|와|과|도|만|까지|부터|보다|처럼|마다)$")


class Stop(Exception):
    pass


def run(cmd):
    r = subprocess.run([str(c) for c in cmd], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if r.returncode:
        raise Stop("%s 실패:\n%s" % (cmd[0], r.stderr.strip()[-1500:]))
    return r.stdout


def load(p):
    return json.loads(p.read_text(encoding="utf-8"))


def save(p, data):
    p.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def workdir(vid):
    if not re.fullmatch(r"[\w-]{11}", vid):
        raise Stop("영상 ID가 아닙니다: " + vid)
    return HOME / "srt" / vid


def video_id(url):
    m = re.search(r"(?:youtu\.be/|[?&]v=|/(?:shorts|live|embed)/)([\w-]{11})(?![\w-])", url)
    if not m:
        raise Stop("영상 하나를 가리키는 YouTube 링크가 아닙니다: " + url)
    return m.group(1)


def output_of(vid):
    return next((p for p in HOME.glob("*.mp4") if p.name.endswith("[%s].mp4" % vid)), None)


# ---------- 대본 → 단어 ----------

def words_of(captions):
    """json3 자막을 [시작 초, 끝 초 또는 None, 단어] 목록으로 바꾼다."""
    segs = []
    for e in captions.get("events", []):
        if e.get("aAppend"):
            continue
        t0 = e.get("tStartMs", 0)
        for s in e.get("segs", []):
            segs.append((t0 + s.get("tOffsetMs", 0), t0 + e.get("dDurationMs", 0), s.get("utf8", "")))
    words = []
    for i, (a, b, text) in enumerate(segs):
        if i + 1 < len(segs):
            b = min(b, segs[i + 1][0])
        b = max(a, b)
        text = re.sub(r"\[[^\]]*\]|[♪♫]|>>+", " ", text)
        parts, total, pos = text.split(), len(text.split()) and sum(map(len, text.split())), 0
        for p in parts:  # 단어별 시간이 없으면 글자 수에 비례해 나눈다
            words.append([(a + (b - a) * pos / total) / 1000, None, p])
            pos += len(p)
    return words


def ends_sentence(word):
    w = word.rstrip("\"'”’)]")
    return bool(re.search(r"[.?!…]$", w)) and not (ABBREV.match(w) and w != "I.")


def punctuated(words):
    """문장부호가 거의 없는 대본은 문장으로 묶을 수 없다."""
    return bool(words) and sum(ends_sentence(w[2]) for w in words) / len(words) >= 1 / 50


# ---------- 단어 → 자막 단위 ----------

def speech_end(words, i):
    s, e, t = words[i]
    end = e if e is not None else s + 0.25 + 0.06 * len(t)
    return min(end, words[i + 1][0]) if i + 1 < len(words) else end


def wrap(text, width):
    """두 줄 이하로, 줄 길이가 비슷하게 나눈다."""
    if len(text) <= width:
        return text
    ws = text.split()
    cuts = [(" ".join(ws[:i]), " ".join(ws[i:])) for i in range(1, len(ws))]
    if not cuts:
        return text
    return "\n".join(min(cuts, key=lambda c: (max(len(c[0]), len(c[1])) > width, abs(len(c[0]) - len(c[1])))))


def ko_break(prev, nxt):
    """한글 두 어절 사이에서 줄을 나눌 때의 어색함. 작을수록 자연스럽다."""
    end = prev.rstrip("\"'”’)")
    if re.search(r"[.?!]$", end):
        return -3
    if end.endswith(","):
        return -1
    if KO_BOUND.match(nxt) or KO_MODIFIER.search(end):
        return 14  # "할 / 수", "세 / 번째", "큰 / 서버"
    if KO_CLAUSE.search(end):
        return 2
    if KO_ADNOMINAL.search(end):
        return 7   # "쓰는 / 토큰 버킷"
    if re.search(r"[은는]$", end):
        return 2
    if re.search(r"[을를]$", end):
        return 7   # "요청을 / 쏟아붓는"
    if KO_PARTICLE.search(end):
        return 5
    return 11      # 조사 없는 명사: "멱등 / 키"


def wrap_ko(text, width):
    """한글을 두 줄 이하로, 뜻이 끊기지 않는 곳에서 나눈다. 비슷하면 줄 길이가 고른 쪽을 고른다."""
    ws = text.split()
    if len(text) <= width or len(ws) < 2:
        return text

    def cost(i):
        a, b = len(" ".join(ws[:i])), len(" ".join(ws[i:]))
        return max(a, b) > width, ko_break(ws[i - 1], ws[i]) + 7 * abs(a - b) / width, max(a, b)

    i = min(range(1, len(ws)), key=cost)
    return " ".join(ws[:i]) + "\n" + " ".join(ws[i:])


def fits(text):
    return all(len(l) <= LINE for l in wrap(text, LINE).split("\n"))


def split(words, a, b):
    """words[a:b] 한 문장을 절 경계를 우선해 자막 단위로 나눈다."""
    best = {a: (0.0, None)}
    for j in range(a + 1, b + 1):
        if j == b:
            cut = 0
        elif re.search(r"[,;:—–-]$", words[j - 1][2]):
            cut = 1
        elif words[j][2].lower() in CONJ:
            cut = 4
        else:
            cut = 12
        for i in range(j - 1, a - 1, -1):
            text = " ".join(w[2] for w in words[i:j])
            if j - i > 1 and (not fits(text) or speech_end(words, j - 1) - words[i][0] > MAX_SECONDS):
                break
            cost = best[i][0] + cut + 3 + 5 * (1 - min(len(text), MAX_CHARS) / MAX_CHARS) ** 2 + (6 if len(text) < 18 else 0)
            if j not in best or cost < best[j][0]:
                best[j] = (cost, i)
    out, j = [], b
    while j > a:
        out.append((best[j][1], j))
        j = best[j][1]
    return out[::-1]


def build_cues(words):
    spans, a = [], 0
    for j in range(1, len(words) + 1):
        if j == len(words) or ends_sentence(words[j - 1][2]) or words[j][0] - speech_end(words, j - 1) > 2:
            spans += split(words, a, j)
            a = j
    merged = []  # 1초도 안 되는 토막은 옆 자막에 붙인다
    for s in spans:
        if merged:
            p = merged[-1]
            text = " ".join(w[2] for w in words[p[0]:s[1]])
            dur = lambda x: speech_end(words, x[1] - 1) - words[x[0]][0]
            if min(dur(p), dur(s)) < 1 and words[s[0]][0] - speech_end(words, p[1] - 1) < 0.6 \
                    and fits(text) and dur((p[0], s[1])) <= 5:
                merged[-1] = (p[0], s[1])
                continue
        merged.append(s)
    cues = []
    for k, (i, j) in enumerate(merged):
        start, end = words[i][0], speech_end(words, j - 1)
        nxt = words[merged[k + 1][0]][0] if k + 1 < len(merged) else end + 1
        end = max(end, min(max(end + 0.5, start + 1.2), nxt, max(end, start + MAX_SECONDS)))
        end = nxt if 0 < nxt - end < 0.15 else end  # 짧은 틈의 깜빡임을 없앤다
        cues.append([round(start, 3), round(max(end, start + 0.05), 3), " ".join(w[2] for w in words[i:j])])
    return cues


# ---------- SRT ----------

def stamp(t):
    ms = int(round(t * 1000))
    return "%02d:%02d:%02d,%03d" % (ms // 3600000, ms // 60000 % 60, ms // 1000 % 60, ms % 1000)


def write_srt(path, cues, width, wrap=wrap):
    path.write_text("\n".join("%d\n%s --> %s\n%s\n" % (i, stamp(a), stamp(b), wrap(t, width))
                              for i, (a, b, t) in enumerate(cues, 1)), encoding="utf-8")


def check_srt(path):
    """합치기 전에 형식, 시간 순서, 겹침을 검사하고 자막 개수를 돌려준다."""
    if not path.exists():
        raise Stop("없는 파일: %s" % path)
    last, n, bad = 0, 0, []
    for block in re.split(r"\n\s*\n", path.read_text(encoding="utf-8-sig").replace("\r\n", "\n").strip()):
        lines = block.split("\n")
        n += 1
        m = re.match(r"(\d+):(\d\d):(\d\d),(\d{3}) --> (\d+):(\d\d):(\d\d),(\d{3})", lines[1] if len(lines) > 2 else "")
        if not m or not "".join(lines[2:]).strip():
            bad.append("%d번째: 형식 오류 또는 빈 자막" % n)
            continue
        g = list(map(int, m.groups()))
        a, b = [((x[0] * 60 + x[1]) * 60 + x[2]) * 1000 + x[3] for x in (g[:4], g[4:])]
        if a < last:
            bad.append("%d번째: 앞 자막과 시간이 겹침" % n)
        if b <= a:
            bad.append("%d번째: 끝이 시작보다 빠름" % n)
        last = b
    if bad:
        raise Stop("%s\n%s" % (path, "\n".join(bad[:30])))
    return n


# ---------- 명령 ----------

def prepare(vid):
    d = workdir(vid)
    words = load(d / "words.json") if load(d / "meta.json")["source"] == "whisper" else words_of(load(d / "captions.en.json3"))
    cues = build_cues(words)
    if not cues:
        raise Stop("대본에서 말을 찾지 못했습니다.")
    save(d / "cues.json", cues)
    write_srt(d / "en.srt", cues, LINE)
    (d / "chunks").mkdir(exist_ok=True)
    for p in (d / "chunks").glob("*.txt"):
        p.unlink()
    for k in range(0, len(cues), CHUNK):
        (d / "chunks" / ("%02d.txt" % (k // CHUNK + 1))).write_text(
            "".join("%d|%s\n" % (i, c[2]) for i, c in enumerate(cues[k:k + CHUNK], k + 1)), encoding="utf-8")
    print("자막 단위 %d개, 번역 파일 %d개: %s" % (len(cues), (len(cues) - 1) // CHUNK + 1, d / "chunks"))


def ytdlp(*args):
    return run(["yt-dlp", "--no-playlist", "--no-warnings", *args])


def fetch(url, whisper):
    vid = video_id(url)
    d, url = workdir(vid), "https://www.youtube.com/watch?v=" + vid
    done = output_of(vid)
    if done and not whisper:
        print("이미 결과가 있습니다: %s\n자막: %s" % (done, d))
        return
    if (d / "ko.srt").exists() and whisper:
        raise Stop("이미 만든 자막이 있습니다. 새로 만들려면 먼저 옮기거나 지워야 합니다: %s" % d)

    info = json.loads(ytdlp("-J", url))
    if info.get("live_status") in ("is_live", "is_upcoming", "post_live"):
        raise Stop("라이브이거나 아직 처리 중인 영상은 지원하지 않습니다.")
    lang = info.get("language")
    if lang and not lang.lower().startswith("en"):
        raise Stop("영어 음성이 아닙니다 (%s)." % lang)
    d.mkdir(parents=True, exist_ok=True)
    meta = {k: info.get(k) for k in ("id", "title", "channel", "duration", "description")}

    subs, autos = info.get("subtitles") or {}, info.get("automatic_captions") or {}
    pick = lambda keys, pat: next(iter(sorted((k for k in keys if re.match(pat, k)), key=len)), None)

    def captions(key, flag, name):
        ytdlp("--skip-download", flag, "--sub-langs", "^%s$" % re.escape(key), "--sub-format", "json3",
              "-o", str(d / "dl.%(ext)s"), url)
        got = next(iter(d.glob("dl.*.json3")), None)
        if not got:
            raise Stop("자막 %s 을(를) 받지 못했습니다. 잠시 뒤 다시 시도하세요." % key)
        got.replace(d / name)
        return load(d / name)

    meta["source"] = None
    if not whisper:
        for source, key, flag in (("creator", pick(subs, r"en\b"), "--write-subs"),
                                  ("auto", pick(autos, r"en\b.*-orig$"), "--write-auto-subs")):
            if key and punctuated(words_of(captions(key, flag, "captions.en.json3"))):
                meta["source"] = source
                break
    ko = pick(subs, r"ko\b")
    meta["creator_ko"] = bool(ko)

    src = d / "source.mp4"
    if not src.exists():
        ytdlp("-q", "-f", "bv[height<=1080][vcodec^=avc1]+ba[ext=m4a]/bv[height<=1080]+ba/b[height<=1080]/b",
              "--merge-output-format", "mp4", "--remux-video", "mp4", "-o", str(d / "source.%(ext)s"), url)
    if not meta["source"]:
        meta["source"] = "whisper"
        run(["uv", "run", "--no-project", "--python", "3.12", "--with", "mlx-whisper==0.4.3", "python",
             Path(__file__).with_name("transcribe.py"), src, d / "words.json"])
    save(d / "meta.json", meta)
    print("제목: %s\n길이: %d분\n대본: %s" % (meta["title"], (meta["duration"] or 0) // 60, meta["source"]))
    prepare(vid)
    if ko:
        cues = [[e["tStartMs"] / 1000, (e["tStartMs"] + e.get("dDurationMs", 0)) / 1000,
                 " ".join("".join(s.get("utf8", "") for s in e["segs"]).split())]
                for e in captions(ko, "--write-subs", "captions.ko.json3")["events"] if e.get("segs")]
        cues = [c for c in cues if c[2]]
        for x, y in zip(cues, cues[1:]):
            x[1] = min(x[1], y[0])
        write_srt(d / "ko.srt", cues, KO_LINE)
        print("제작자 한글 자막을 ko.srt 로 저장했습니다. 번역 없이 mux 하면 됩니다.")


def numbered(path, total, problems):
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        num, sep, text = line.partition("|")
        if not sep or not num.strip().isdigit():
            problems.append("%s: '번호|내용' 형식이 아님: %s" % (path.name, line[:40]))
            continue
        n, text = int(num), " ".join(text.split())
        if not 1 <= n <= total:
            problems.append("%d번: 없는 번호" % n)
        elif n in out:
            problems.append("%d번: 중복" % n)
        elif not text:
            problems.append("%d번: 비어 있음" % n)
        out[n] = text
    return out


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def assemble(vid):
    d = workdir(vid)
    cues, meta, problems, ko = load(d / "cues.json"), load(d / "meta.json"), [], {}
    target = d / "ko.srt"
    if target.exists() and digest(target) != meta.get("ko_hash"):
        raise Stop("ko.srt 가 직접 수정되었거나 제작자 자막입니다. 덮어쓰지 않습니다. 합치기만 하려면 mux 를 쓰세요.")
    for p in sorted((d / "ko").glob("*.txt")):
        for n, t in numbered(p, len(cues), problems).items():
            if n in ko:
                problems.append("%d번: 중복" % n)
            ko[n] = t
            if len(t) > KO_LINE * 2:
                problems.append("%d번: 너무 긺 (%d자, 최대 %d자)" % (n, len(t), KO_LINE * 2))
            if len(t) > 15 and not re.search("[가-힣]", t):
                problems.append("%d번: 번역되지 않음" % n)
    missing = [str(n) for n in range(1, len(cues) + 1) if n not in ko]
    if missing:
        problems.append("번역 누락 %d개: %s" % (len(missing), ", ".join(missing[:40])))
    fixes = numbered(d / "fixes.txt", len(cues), problems) if (d / "fixes.txt").exists() else {}
    if problems:
        raise Stop("\n".join(problems))
    en = [[a, b, fixes.get(i, t)] for i, (a, b, t) in enumerate(cues, 1)]
    write_srt(d / "en.srt", en, LINE)
    write_srt(target, [[a, b, ko[i]] for i, (a, b, _) in enumerate(cues, 1)], KO_LINE, wrap_ko)
    meta["ko_hash"] = digest(target)
    save(d / "meta.json", meta)
    print("영어 %d개, 한글 %d개" % (check_srt(d / "en.srt"), check_srt(target)))
    for n, t in sorted(fixes.items()):
        print("영어 수정 %d번: %s → %s" % (n, cues[n - 1][2], t))


def mux(vid):
    d, old = workdir(vid), output_of(vid)
    counts = [check_srt(d / f) for f in ("ko.srt", "en.srt")]
    src = d / "source.mp4" if (d / "source.mp4").exists() else old
    if not src:
        raise Stop("영상 파일이 없습니다. fetch 부터 다시 하세요.")
    title = load(d / "meta.json")["title"] or vid
    safe = re.sub(r"\s+", " ", re.sub(r'[/\\:*?"<>|\x00-\x1f]', " ", title)).strip(" .")[:60].strip()
    out, tmp = old or HOME / ("%s [%s].mp4" % (safe, vid)), d / "out.tmp.mp4"
    run(["ffmpeg", "-v", "error", "-y", "-i", src, "-i", d / "ko.srt", "-i", d / "en.srt",
         "-map", "0:v:0", "-map", "0:a:0", "-map", "1:0", "-map", "2:0", "-c", "copy", "-c:s", "mov_text",
         "-metadata", "title=" + title, "-metadata:s:s:0", "language=kor", "-metadata:s:s:0", "handler_name=한국어",
         "-metadata:s:s:1", "language=eng", "-metadata:s:s:1", "handler_name=English",
         "-disposition:s:0", "default", "-disposition:s:1", "0", "-movflags", "+faststart", tmp])
    probe = lambda p: json.loads(run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", p]))
    got = probe(tmp)
    langs = [s.get("tags", {}).get("language") for s in got["streams"] if s["codec_type"] == "subtitle"]
    drift = abs(float(got["format"]["duration"]) - float(probe(src)["format"]["duration"]))
    if langs != ["kor", "eng"] or drift > 5:
        raise Stop("합친 영상이 이상합니다 (자막 %s, 길이 차이 %.1f초). 기존 파일은 그대로입니다: %s" % (langs, drift, tmp))
    tmp.replace(out)
    if src != old:
        src.unlink()  # 영상은 결과물 안에 그대로 있다
    print("완성: %s\n자막 한글 %d개, 영어 %d개\n고칠 수 있는 자막: %s" % (out, counts[0], counts[1], d))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("command", choices=["fetch", "prepare", "assemble", "mux"])
    p.add_argument("target", help="fetch 는 URL, 나머지는 영상 ID")
    p.add_argument("--whisper", action="store_true", help="YouTube 자막 대신 음성 인식을 쓴다")
    # ID 가 '-' 로 시작할 수 있다
    argv = sys.argv[1:]
    if len(argv) > 1 and argv[1].startswith("-") and re.fullmatch(r"[\w-]{11}", argv[1]):
        argv = [argv[0], "--", argv[1]]
    a = p.parse_args(argv)
    try:
        if a.command == "fetch":
            fetch(a.target, a.whisper)
        else:
            {"prepare": prepare, "assemble": assemble, "mux": mux}[a.command](a.target)
    except Stop as e:
        sys.exit("중단: %s" % e)


if __name__ == "__main__":
    main()
