"""영상의 음성을 받아써 [시작, 끝, 단어] 목록으로 저장한다. ytsub.py 가 uv 로 실행한다."""
import json
import sys

import mlx_whisper

result = mlx_whisper.transcribe(
    sys.argv[1],
    path_or_hf_repo="mlx-community/whisper-large-v3-turbo",
    language="en",
    word_timestamps=True,
    condition_on_previous_text=False,  # 같은 말을 반복하는 오류가 번지지 않게 한다
)
words = [[float(w["start"]), float(w["end"]), w["word"].strip()]
         for s in result["segments"] for w in s.get("words", []) if w["word"].strip()]
with open(sys.argv[2], "w", encoding="utf-8") as f:
    json.dump(words, f, ensure_ascii=False)
