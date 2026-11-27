# Images API 실행 안내

Python 3.10 이상과 Pillow를 사용한다. 실제 생성과 편집은 API 계정의 사용량에 반영된다. [API 요금](https://developers.openai.com/api/docs/pricing#images)

아래 예제에서 `$imagegen`은 설치된 스킬의 `scripts/image_gen.py` 절대 경로다. 스킬 폴더에서 한 번 지정한 다음, 이미지를 저장할 작업 폴더로 이동해 실행할 수 있다.

```powershell
$imagegen = (Resolve-Path ./scripts/image_gen.py).Path
```

Windows 데스크톱에서는 `python -I $imagegen configure-openai`를 실행한 뒤 마스킹된 창에 프로젝트 키를 입력한다. 다음에 같은 명령을 실행하면 저장된 키를 교체한다. 자격 증명 관리자에서 `CodexImageGenAPI/OpenAI` 항목을 삭제하면 저장한 키가 제거된다. 키 출처를 확인하려면 `python -I $imagegen key-status`를 사용한다. 키 선택 순서는 프로세스의 `IMAGEGEN_OPENAI_API_KEY`, Windows 자격 증명 관리자, 프로세스의 `OPENAI_API_KEY`, Windows 사용자 환경 변수의 `OPENAI_API_KEY` 순이다.

```powershell
python -X utf8 $imagegen generate --prompt 'A copper shield with a clear silhouette' --size 1024x1024 --background transparent --out output/imagegen/shield.png
python -X utf8 $imagegen generate --prompt 'A copper shield draft' --quality low --out output/imagegen/shield-draft.png
python -X utf8 $imagegen edit --image input.png --prompt 'Change the outer trim to copper while preserving the silhouette and interior colors' --background transparent --out output/imagegen/shield-edit.png
```

- `--prompt-file`은 UTF-8 텍스트를 읽는다. `--dry-run`은 API 호출 없이 선택된 모델, 경로, 요청 인자와 로컬 입력을 검사한다. 성공 결과 JSON의 `model`, `request_id`, `usage`로 사용 모델, 호출과 반환 사용량을 확인할 수 있다.
- `--image`를 반복하면 최대 16장의 로컬 PNG, JPEG, WebP를 전달한다. 먼저 편집 대상, 그다음 참조를 넣는다. `--mask`와 `--markup`은 첫 이미지와 크기가 같은 투명 PNG를 받는다. 마스크의 완전히 투명한 영역이 편집 대상이다. 마크업은 수정 범위를 표시한 별도 주석 레이어이며 2.6에서 사용한다. [이미지 편집 API](https://developers.openai.com/api/reference/resources/images/methods/edit) · [마크업 편집](https://developers.openai.com/api/docs/guides/image-generation#guide-an-edit-with-markup)
- 출력 형식은 확장자나 `--output-format png|jpeg|webp|gif`로 정한다. `--n`은 같은 프롬프트의 변형 1~10개를 생성하며 여러 개일 때 파일명에 번호를 붙인다. 경로와 형식을 생략하면 `output/imagegen/output.png`에 저장한다.
- 정지 이미지의 `--downscale-max-dim 512`는 원본과 별도로 긴 변이 최대 512px인 복사본을 저장한다. `--downscale-suffix`의 기본값은 `-web`이다. 원본과 축소본의 경로를 생성 전에 검사하며, 축소본 경로는 결과 JSON의 `outputs_downscaled`에 나온다. `--force`로 편집 원본을 직접 교체할 때는 단일 결과의 `--out`에 첫 입력 이미지 경로를 명시한다. 프롬프트 파일, 보조 참조, 마스크, 마크업과 배치 목록은 입력으로 보호한다. 한 작업에서 여러 파일을 교체하다 실패하면 이미 교체한 기존 파일을 복원한다. 쓰기 도중 대상 파일이 다시 변경되는 등 복원할 수 없는 경우 원본 백업 경로를 표시한다.

## 모델 선택

- 정지 이미지와 GIF는 `low`를 포함한 모든 품질에서 2.6을 사용한다. 기본 Sunburst는 디테일, 구도, 정밀 편집을 우선할 때 적합하다. 응답 속도를 우선하는 시안이나 반복 작업은 `--variant flare`를 지정한다. 두 모델의 토큰 단가는 같다. [모델 선택 가이드](https://developers.openai.com/api/docs/guides/image-prompting#choose-a-model)
- `--complexity low|medium|high`는 렌더링 품질과 별도로 계획 정도를 설정한다. 정지 이미지의 크기는 `auto` 또는 `1536x864`처럼 지원되는 해상도를 사용한다. [모델별 설정](https://developers.openai.com/api/docs/guides/image-prompting#model-parameters)

## 애니메이션 GIF

```powershell
python -X utf8 $imagegen generate --prompt 'A fixed-camera loop of a copper coin turning once and returning to its starting pose' --frame-count 8 --frame-duration-ms 120 --out output/imagegen/coin.gif
python -X utf8 $imagegen edit --image input.png --prompt 'Animate a gentle idle sway and return to the original pose with the camera fixed' --output-format gif --out output/imagegen/idle.gif
```

- GIF는 `--frame-count` 2–16개(기본 9개), `--frame-duration-ms` 20–2000ms(기본 200ms)를 받는다. API는 프레임 시간을 10ms 단위로 반올림한다. 크기는 `auto`로 시작하거나 가로·세로가 각각 16의 배수인 값을 쓴다. API의 요청 픽셀 한도는 프레임 크기·개수와 변형 수를 함께 고려한다.
- 정지 참조는 `edit --image`로 넣는다. GIF에는 마스크와 출력 압축 옵션을 적용할 수 없다. API에서 투명 배경을 명시하는 경우 PNG 또는 WebP를 선택한다. GIF 생성은 API 프로젝트의 모델별 프리뷰 접근 권한에 따라 사용할 수 있다.
- 결과 JSON의 `animations`에서 파일별 프레임 크기, 실제 프레임 수, 각 프레임의 재생 시간과 루프 값을 확인한다. `loop: 0`은 무한 반복이다. [애니메이션 GIF API 안내](https://developers.openai.com/api/docs/guides/image-generation#generate-animated-gif-output)

## 여러 자산

UTF-8 JSONL에 자산마다 한 줄을 적는다. 프롬프트와 파일명을 넣고 필요한 작업에서만 품질이나 크기 등을 덮어쓴다.

```jsonl
{"prompt":"A copper shield, isolated on transparent background","out":"shield.png","background":"transparent","quality":"medium"}
{"prompt":"A sketch of a potion bottle","out":"potion-draft.png","quality":"low"}
{"prompt":"A coin turning once and returning to its starting pose","out":"coin.gif","frame_count":8,"frame_duration_ms":120}
```

```powershell
python -X utf8 $imagegen generate-batch --input jobs.jsonl --out-dir output/imagegen --dry-run
python -X utf8 $imagegen generate-batch --input jobs.jsonl --out-dir output/imagegen --concurrency 2
```

`generate-batch`는 Images API 생성 요청을 로컬에서 병렬로 보낸다. 기본 동시 실행 수는 2다. 출력 이름이 겹치면 요청 전에 중단한다. 실행 후 결과 JSON의 `outputs`와 `outputs_downscaled`에는 실제 저장된 파일만 표시한다. 실패한 작업의 `planned_outputs`에는 예정 경로가 들어간다. `--fail-fast`는 첫 일반 실패 후 아직 시작하지 않은 작업을 건너뛴다. 크레딧 소진 후에는 남은 작업별로 Codex 전환 가능 여부를 반환한다. 이미 진행 중인 작업은 결과를 회수한다. 연결 또는 저장이 실패했을 때는 사용량과 저장된 경로를 확인한 뒤 필요한 작업만 다시 실행한다.
