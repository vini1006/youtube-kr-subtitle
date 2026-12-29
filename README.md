# youtube-kr-subtitle

영어 YouTube 영상을 받아 읽기 편한 **한글·영어 자막**을 붙인 mp4를 만드는 [Claude Code](https://claude.com/claude-code) 스킬입니다.

원래 음성은 그대로 두고, 켜고 끌 수 있는 자막 트랙 두 개(한글 기본, 영어)를 넣습니다. 번역은 Claude가 영상 전체 대본을 읽고 직접 하므로 별도 번역 API가 필요 없습니다.

## 특징

- 단어가 이어 붙는 자동 자막을 문장·절 단위로 다시 묶습니다.
- 영상마다 용어표를 만들어 번역 용어를 통일합니다.
- 한글은 한 줄 25자, 두 줄 이내로 하고 뜻이 끊기지 않는 곳에서 줄을 나눕니다.
- 번역 누락, 중복, 길이, 시간 겹침을 스크립트로 검사합니다.
- 재인코딩 없이 자막만 넣습니다. `.srt`를 고친 뒤 합치기만 다시 할 수 있습니다.

## 필요한 것

- [Claude Code](https://claude.com/claude-code)
- Python 3.9 이상
- [yt-dlp](https://github.com/yt-dlp/yt-dlp), [ffmpeg](https://ffmpeg.org/)
- [Deno](https://deno.com/): yt-dlp가 YouTube 영상을 받을 때 사용
- [uv](https://docs.astral.sh/uv/): 음성 인식을 쓸 때만 필요

macOS에서는 Homebrew로 설치합니다.

```sh
brew install yt-dlp ffmpeg deno uv
```

macOS(Apple Silicon)에서 만들고 확인했습니다. 음성 인식은 MLX Whisper를 쓰므로 Apple Silicon이 필요합니다.

## 사용법

```sh
git clone https://github.com/vini1006/youtube-kr-subtitle.git
cd youtube-kr-subtitle
claude
```

새 영상에 자막을 붙입니다.

```text
/youtube-kr-subtitle https://www.youtube.com/watch?v=...
```

자동 자막 대신 음성 인식을 쓰려면 링크 뒤에 `음성 인식`을 붙입니다.

만든 자막을 고칩니다. 영상을 지정하지 않으면 최근에 작업한 영상을 고칩니다.

```text
/youtube-kr-subtitle-edit 샤드를 전부 "조각"으로 바꿔줘
```

`.srt`를 직접 고쳤다면 내용 없이 `/youtube-kr-subtitle-edit`만 실행해 다시 합칩니다.

## 결과물

```text
~/Movies/yt-ko/
├── 제목 [영상ID].mp4      # 1080p 이하, 한글·영어 자막 트랙
└── srt/영상ID/
    ├── ko.srt             # 고칠 수 있는 한글 자막
    ├── en.srt             # 고칠 수 있는 영어 자막
    └── glossary.txt       # 이 영상의 용어표
```

## 동작 방식

1. **받기**: 영상과 영어 대본을 받습니다. 제작자 자막, 자동 자막, 음성 인식(Whisper) 순서로 쓸 수 있는 것을 고릅니다.
2. **나누기**: 대본을 최대 두 줄, 약 7초의 자막 단위로 나눕니다.
3. **번역**: Claude가 전체 대본을 읽고 용어를 정한 뒤 자막 단위마다 번역합니다. 제작자가 올린 한글 자막이 있으면 번역하지 않고 그것을 씁니다.
4. **합치기**: 검사를 통과한 자막을 mp4에 넣습니다.

다운로드, 나누기, 검사, 합치기는 [`ytsub.py`](.claude/skills/youtube-kr-subtitle/scripts/ytsub.py)가 맡습니다.

## 제한

- 영어 음성 영상만 지원합니다. 라이브와 비공개 영상은 지원하지 않습니다.
- 줄바꿈은 규칙으로 나누므로 가끔 어색할 수 있습니다. 수정 스킬로 다듬을 수 있습니다.

## 테스트

`ffmpeg`가 필요하고 네트워크는 쓰지 않습니다.

```sh
python3 -m unittest discover tests
```

## 주의

개인 학습용으로 만들었습니다. 영상을 내려받기 전에 YouTube 약관과 영상의 저작권을 확인하고, 결과물을 허락 없이 배포하지 마세요. 번역할 때 자막, 제목, 설명이 Claude로 전송됩니다.

## 라이선스

[MIT](LICENSE)
