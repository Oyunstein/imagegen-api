---
name: imagegen-api
description: 사진, 스프라이트, 투명 PNG와 GIF를 생성하거나 편집하고 이 스킬의 OpenAI API 키를 설정한다. Images API를 우선 쓰고 크레딧 소진 시 가능한 작업을 Codex로 전환한다.
---

# 이미지 생성과 편집

스크립트 경로는 이 파일을 기준으로 `scripts/image_gen.py`를 사용한다. 사용자가 키 설정·교체를 요청하면 로컬 Windows 데스크톱에서 `python -I <스크립트 경로> configure-openai`를 실행해 마스킹된 창을 열고, 사용자가 저장하거나 취소하면 결과를 알린다. 키는 이 창에만 입력받고 채팅이나 명령 인자로 받지 않는다. 설정 확인은 `key-status`를 사용한다. 다른 OS나 화면이 없는 환경에서는 로컬 환경 변수 `IMAGEGEN_OPENAI_API_KEY`를 안내한다.

- [API 실행 안내](references/usage.md)에 따라 생성·편집을 실행한다. API 기본값은 `medium`과 2.6 Sunburst다. 특정 모델이나 API 사용이 필수인 요청에는 `--api-only`를 전달한다.
- 원본과 참조의 역할을 구분하고, 바꿀 영역·보존할 요소·정확한 문구를 프롬프트에 담는다. GIF에는 동작과 반복 연결을 지정한다. 픽셀 보존이 필요한 편집은 승인된 수정 영역을 원본에 합성한다.
- 결과가 `codex_fallback`이면 [내장 도구 전환](references/codex-fallback.md)을 따른다. `credit_exhausted`이면 요청에 필요한 API 기능과 재시도 가능 시각을 알린다. 배치에서는 완료된 출력을 보존한다.
- 결과를 요청된 표시 크기와 배경에서 확인하고, 최종 파일 경로·사용 경로·프롬프트를 전달한다. 교체를 요청받은 파일에만 `--force`를 사용한다.
