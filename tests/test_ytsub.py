"""ytsub.py 명령을 실제로 실행해 결과 파일을 검사한다. 네트워크는 쓰지 않는다.
실행: python3 -m unittest discover tests
"""
import json, os, re, subprocess, sys, tempfile, unittest
from pathlib import Path

SCRIPT = Path(__file__).parents[1] / ".claude/skills/youtube-kr-subtitle/scripts/ytsub.py"
VID = "abcdefghijk"


def auto(*lines):
    """자동 자막 json3: (시작 ms, [(단어, 오프셋 ms)])"""
    ev = []
    for start, words in lines:
        ev.append({"tStartMs": start, "dDurationMs": 5000,
                   "segs": [{"utf8": w, "tOffsetMs": o} for w, o in words]})
        ev.append({"tStartMs": start + 10, "dDurationMs": 10, "aAppend": 1, "segs": [{"utf8": "\n"}]})
    return {"events": ev}


def seconds(t):
    h, m, s = t.replace(",", ".").split(":")
    return int(h) * 3600 + int(m) * 60 + float(s)


def srt(path):
    out = []
    for block in path.read_text(encoding="utf-8").strip().split("\n\n"):
        _, times, text = block.split("\n", 2)
        a, b = times.split(" --> ")
        out.append((seconds(a), seconds(b), text))
    return out


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.work = self.home / "srt" / VID
        self.work.mkdir(parents=True)
        (self.work / "meta.json").write_text(json.dumps(
            {"id": VID, "title": "Test: A/B", "duration": 20, "source": "auto"}))

    def run_cmd(self, *args, ok=True):
        r = subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True,
                           env={**os.environ, "YTKO_HOME": str(self.home)})
        self.assertEqual(r.returncode == 0, ok, r.stdout + r.stderr)
        return r.stdout + r.stderr

    def prepare(self, captions):
        (self.work / "captions.en.json3").write_text(json.dumps(captions))
        self.run_cmd("prepare", VID)

    def two_cues(self):
        self.prepare(auto((0, [("Hello", 0), (" there", 400), (" my", 800), (" friend.", 1200)]),
                          (4000, [("Caches", 0), (" are", 400), (" very", 700), (" fast.", 1000)])))

    def ko(self, text):
        (self.work / "ko").mkdir(exist_ok=True)
        (self.work / "ko" / "01.txt").write_text(text, encoding="utf-8")


class Prepare(Base):
    def test_sentence_broken_across_caption_lines_becomes_one_cue(self):
        self.prepare(auto((1000, [("Caches", 0), (" [music]", 200), (" make", 400)]),
                          (2000, [("reads", 0), (" fast.", 500)])))
        cues = srt(self.work / "en.srt")
        self.assertEqual([c[2] for c in cues], ["Caches make reads fast."])
        self.assertEqual(cues[0][0], 1.0)

    def test_long_sentence_splits_within_limits_and_keeps_every_word(self):
        text = ("When the database gets slow because every request reads the same rows, we put a cache "
                "in front of it, and the server checks the cache first before it asks the database again.")
        self.prepare(auto((0, [(" " + w, i * 300) for i, w in enumerate(text.split())])))
        cues = srt(self.work / "en.srt")
        self.assertGreater(len(cues), 1)
        for a, b, t in cues:
            self.assertLessEqual(b - a, 7.5)
            self.assertLessEqual(len(t.split("\n")), 2)
            self.assertTrue(all(len(l) <= 42 for l in t.split("\n")), t)
        self.assertEqual(" ".join(" ".join(c[2] for c in cues).split()), text)

    def test_cues_never_overlap(self):
        self.prepare(auto(*[(i * 700, [("Go", 0), (" now", 200), (" please.", 400)]) for i in range(20)]))
        cues = srt(self.work / "en.srt")
        for x, y in zip(cues, cues[1:]):
            self.assertLessEqual(x[1], y[0])
            self.assertLess(x[0], x[1])

    def test_abbreviation_and_decimal_do_not_end_a_sentence(self):
        self.prepare(auto((0, [("Dr.", 0), (" Kim", 300), (" uses", 600), (" version", 900), (" 2.5", 1200), (" daily.", 1500)])))
        self.assertEqual(len(srt(self.work / "en.srt")), 1)

    def test_creator_captions_without_word_timing(self):
        self.prepare({"events": [{"tStartMs": 0, "dDurationMs": 4000, "segs": [{"utf8": "Hello everyone.\nWelcome back to the show."}]}]})
        cues = srt(self.work / "en.srt")
        self.assertEqual([c[2] for c in cues], ["Hello everyone.", "Welcome back to the show."])
        self.assertTrue(0.5 < cues[1][0] < 3)


class Assemble(Base):
    def test_korean_gets_the_english_timing(self):
        self.two_cues()
        self.ko("1|안녕하세요, 여러분.\n2|캐시는 매우 빠릅니다.\n")
        self.run_cmd("assemble", VID)
        en, ko = srt(self.work / "en.srt"), srt(self.work / "ko.srt")
        self.assertEqual([c[:2] for c in en], [c[:2] for c in ko])
        self.assertEqual(ko[1][2], "캐시는 매우 빠릅니다.")

    def test_korean_lines_break_between_phrases(self):
        self.two_cues()
        for want in ["벤은 아무거나 좋다고 해 놓고,\n전부 싫다고 합니다.",
                     "다음은 두 번째, 그다음은 세 번째로,\n그리고 다시 처음으로 갑니다.",
                     "투표가 끝나면\n그룹 전원에게 알리는 기능입니다.",
                     "이걸 풀 테이블 스캔이라고 합니다.\n점심 부하 속에서는"]:
            self.ko("1|%s\n2|캐시는 빠릅니다.\n" % want.replace("\n", " "))
            self.run_cmd("assemble", VID)
            self.assertEqual(srt(self.work / "ko.srt")[0][2], want)

    def test_korean_line_limit_wins_over_phrase_boundary(self):
        self.two_cues()
        text = "그렇습니다. 복제본은 데이터를 복사해 더 많이 읽고 장애를 견디게 합니다."
        self.ko("1|%s\n2|캐시는 빠릅니다.\n" % text)
        self.run_cmd("assemble", VID)
        lines = srt(self.work / "ko.srt")[0][2].split("\n")
        self.assertEqual(" ".join(lines), text)
        self.assertEqual(len(lines), 2)
        self.assertLessEqual(max(map(len, lines)), 25)

    def test_reports_missing_duplicate_empty_and_unknown_numbers(self):
        self.two_cues()
        for text, word in [("1|안녕하세요.\n", "2"), ("1|가\n1|나\n2|다\n", "1"), ("1|가\n2|\n", "2"), ("1|가\n2|나\n9|다\n", "9")]:
            self.ko(text)
            self.assertIn(word, self.run_cmd("assemble", VID, ok=False))
            self.assertFalse((self.work / "ko.srt").exists())

    def test_fixes_correct_the_english_and_are_reported(self):
        self.two_cues()
        self.ko("1|안녕하세요.\n2|캐시는 빠릅니다.\n")
        (self.work / "fixes.txt").write_text("2|Caches are really fast.\n")
        out = self.run_cmd("assemble", VID)
        self.assertEqual(srt(self.work / "en.srt")[1][2], "Caches are really fast.")
        self.assertIn("Caches are very fast.", out)

    def test_does_not_overwrite_hand_edited_subtitles(self):
        self.two_cues()
        self.ko("1|안녕하세요.\n2|캐시는 빠릅니다.\n")
        self.run_cmd("assemble", VID)
        p = self.work / "ko.srt"
        p.write_text(p.read_text(encoding="utf-8").replace("빠릅니다", "빨라요"), encoding="utf-8")
        self.run_cmd("assemble", VID, ok=False)
        self.assertIn("빨라요", p.read_text(encoding="utf-8"))


class Mux(Base):
    def setUp(self):
        super().setUp()
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=s=160x90:d=8:r=10", "-f", "lavfi",
                        "-i", "sine=d=8", "-pix_fmt", "yuv420p", "-shortest", str(self.work / "source.mp4")], check=True)
        self.two_cues()
        self.ko("1|안녕하세요.\n2|캐시는 빠릅니다.\n")
        self.run_cmd("assemble", VID)
        self.run_cmd("mux", VID)
        self.out = next(self.home.glob("*.mp4"))

    def korean(self):
        return subprocess.run(["ffmpeg", "-v", "error", "-i", str(self.out), "-map", "0:s:0", "-f", "srt", "-"],
                              capture_output=True, text=True, check=True).stdout

    def test_two_tracks_with_korean_default(self):
        self.assertTrue(self.out.name.endswith("[%s].mp4" % VID))
        s = json.loads(subprocess.run(["ffprobe", "-v", "error", "-select_streams", "s", "-show_streams", "-of", "json",
                                       str(self.out)], capture_output=True, text=True).stdout)["streams"]
        self.assertEqual([(x["tags"]["language"], x["disposition"]["default"]) for x in s], [("kor", 1), ("eng", 0)])
        self.assertIn("캐시는 빠릅니다.", self.korean())

    def test_edited_srt_can_be_muxed_again(self):
        p = self.work / "ko.srt"
        p.write_text(p.read_text(encoding="utf-8").replace("빠릅니다", "빨라요"), encoding="utf-8")
        self.run_cmd("mux", VID)
        self.assertIn("빨라요", self.korean())
        self.assertEqual(len(list(self.home.glob("*.mp4"))), 1)

    def test_broken_srt_leaves_the_existing_video_alone(self):
        before = self.out.stat().st_mtime_ns
        (self.work / "ko.srt").write_text("1\n00:00:05,000 --> 00:00:01,000\n거꾸로\n", encoding="utf-8")
        self.run_cmd("mux", VID, ok=False)
        self.assertEqual(self.out.stat().st_mtime_ns, before)


if __name__ == "__main__":
    unittest.main()
