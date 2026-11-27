# 크레딧 소진 시 Codex 전환

Images API가 HTTP 429와 `credit_balance_exhausted`를 함께 반환하면 CLI는 해당 API 키의 소진 상태를 한 시간 기억한다. 그동안 API 호출을 생략하고, 시간이 지나면 다음 실제 작업에서 다시 시도한다. 키를 바꾸면 별도로 판단한다. 이 방식은 연결된 조직에서 구독 크레딧만 사용하는 결제 설정을 전제로 한다. [구독 API 크레딧](https://developers.openai.com/api/docs/guides/chatgpt-api-credits#when-your-free-credits-run-out)

- 종료 코드 3은 크레딧 사유로 미완료된 작업을 뜻한다. 배치에 일반 실패가 섞이면 종료 코드 1이므로 각 결과의 `status`를 확인한다. `ok: true`인 결과는 그대로 사용한다.
- `codex_fallback`은 출력이 아직 저장되지 않았고 내장 도구로 처리할 수 있음을 뜻한다. `native`에 프롬프트, 참조 경로, 배경, 저장 계획이 들어 있다. API를 요구하는 요청은 `--api-only`를 사용한다. GIF, PNG 외 형식, 고정 해상도, 마스크·마크업, 명시 모델 변형, `high` 이상 품질과 `complexity`는 API에서 처리한다. 이런 요청이 소진으로 중단되면 `credit_exhausted`와 `retry_after`를 보고한다.
- 크레딧 코드가 확인된 경우에만 전환한다. 일반 속도 제한, 인증 오류, 타임아웃, 출력 저장 오류는 원래 실패로 다룬다.

## 내장 도구 실행과 저장

1. `native.prompt`와 입력 역할을 유지해 Codex 내장 `image_gen`을 호출한다. `background`가 `transparent`이면 `transparent_background`를 켠다. `opaque`는 프롬프트에도 명시한다. 참조 경로 또는 대화 이미지는 도구가 제공하는 입력 방식으로 전달한다. 필수 참조를 전달할 수 없거나 도구가 제공되지 않으면 해당 작업을 미완료로 보고한다.
2. 미완료 결과 한 장당 한 번 호출한다. 배치에서는 `codex_fallback`인 항목만 처리하며 이미 완료된 파일과 일반 실패 항목을 다시 생성하지 않는다.
3. 실제 생성 파일이 확인되면 같은 작업 디렉터리에서 아래 명령으로 `native.outputs`에 게시한다. `$nativeBackground`에는 `native.background`의 값(`auto`, `opaque`, `transparent`)을 사용한다. 여러 장은 `--image`와 `--out`을 각각 반복하고 같은 순서로 지정한다. 축소본을 요청받았으면 `--downscale-max-dim`과 `native.outputs_downscaled`에 대응하는 `--downscaled-out`을 전달한다. `native.force`가 참인 경우만 `--force`를 전달한다. 게시 결과를 확인하고 사용 경로를 Codex로 알린다.

```powershell
python -X utf8 $imagegen publish-native --image <실제-생성된-PNG> --out <계획된-PNG-경로> --background $nativeBackground
```

내장 `image_gen`은 Codex 사용량 한도를 사용한다. [Codex 이미지 생성 안내](https://learn.chatgpt.com/docs/image-generation#generate-or-edit-an-image)
