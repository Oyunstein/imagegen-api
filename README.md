# ImageGen API

사진, 스프라이트, 투명 PNG와 애니메이션 GIF를 생성하거나 편집하는 Codex 스킬입니다. Python CLI로도 실행할 수 있습니다.

A Codex skill and Python CLI for the OpenAI Images API. Use the Codex install prompt below. On Windows, the setup dialog saves your project key in Credential Manager. On macOS, Linux, or headless hosts, set `IMAGEGEN_OPENAI_API_KEY` in your local environment.

## 설치 / Install

Codex 대화에 아래 한 줄을 붙여 넣으세요.

```text
$skill-installer https://github.com/Oyunstein/imagegen-api/tree/main/skills/imagegen-api
```

Python 3.10 이상이 필요합니다. 스킬을 실행할 Python 환경에 Pillow를 설치하세요. macOS나 Linux에서 Python 명령이 `python3`이면 아래 예제에도 `python3`를 사용하세요.

```sh
python -m pip install "Pillow>=9.1"
```

## API 키 설정 / API key setup

**Windows 데스크톱**에서 설치 후 새 Codex 대화를 열고 다음과 같이 요청하세요.

```text
$imagegen-api API 키 설정 창을 열어 줘.
```

마스킹된 창에 OpenAI 프로젝트 키를 입력하면 Windows 자격 증명 관리자의 `CodexImageGenAPI/OpenAI` 항목에 저장됩니다. 같은 요청으로 키를 교체할 수 있고, 삭제는 자격 증명 관리자에서 할 수 있습니다. 입력창은 Python의 Tcl/Tk를 사용합니다. [OpenAI 프로젝트 키 발급](https://platform.openai.com/api-keys)

**macOS, Linux 또는 화면이 없는 환경**에서는 Codex를 실행하는 프로세스에 `IMAGEGEN_OPENAI_API_KEY`를 설정하세요. 스킬은 이 변수, Windows 자격 증명 관리자, 기존 `OPENAI_API_KEY` 순서로 확인합니다. Windows에서는 마지막으로 사용자 환경 변수의 `OPENAI_API_KEY`도 확인합니다.

## Codex에서 사용

설정을 마치면 Codex에서 이미지를 요청하세요. 실제 API 호출은 사용하는 키의 프로젝트 사용량에 반영되며 해당 모델에 대한 접근 권한이 필요합니다.

> $imagegen-api 구리 방패 아이콘을 만들어 줘. 배경은 투명하게 하고 shield.png로 저장해 줘.

CLI를 직접 써 보려면 설치된 `imagegen-api` 폴더에서 다음 명령을 실행하세요. 첫 명령은 키의 설정 상태와 출처를 보여줍니다. 두 번째 명령은 API 키 없이 모델과 출력 경로를 미리 확인합니다.

```sh
python -I scripts/image_gen.py key-status
python -X utf8 scripts/image_gen.py generate --prompt "A copper shield" --background transparent --out shield.png --dry-run
```

마스크 편집, GIF 프레임 설정, JSONL 일괄 생성 예제는 [API 실행 안내](skills/imagegen-api/references/usage.md)에 있습니다. API 크레딧 소진 시 Codex에서 계속할 수 있는 작업과 조건은 [내장 도구 전환 안내](skills/imagegen-api/references/codex-fallback.md)에 있습니다.

## 라이선스 / License

[MIT](LICENSE)
