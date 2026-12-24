# onscreenonly 시작하기

이 ZIP에는 실행기와 실행에 필요한 Node 패키지가 들어 있습니다.

## 1. 압축을 풀고 예제 실행

Node.js 20 이상, Python 3.9 이상, 최신 Chrome·Chromium·Edge 중 하나가 설치된 컴퓨터에서 사용합니다. Git과 npm 설치 명령은 필요하지 않습니다. ZIP의 전체 내용을 압축 해제한 뒤 이 안내 파일이 들어 있는 폴더에서 터미널을 여세요.

```sh
node bin/onscreenonly.cjs demo
```

첫 번째 결과에는 출시가 연기됐다는 숨은 문장이 있습니다. 두 번째 결과에서는 그 문장이 빠지고 버전 2.4와 Linux, macOS가 남습니다. 맨 아래에 `4 text nodes checked, 1 rejected`가 표시되면 픽셀 검사까지 동작한 것입니다.

## 2. 내 파일 읽기

```sh
node bin/onscreenonly.cjs read --verify-pixels onscreenonly/release-notes.html
```

긴 Markdown 문서는 실행 전에 환경 변수 `ONSCREENONLY_LONG_MARKDOWN`을 `1`로 지정하면 최대 48,000px까지 검사할 수 있습니다. 메모리 사용량이 늘 수 있습니다.

경로 부분만 내 HTML이나 Markdown 파일의 경로로 바꿉니다. 공백이 있으면 경로 전체를 큰따옴표로 감싸세요. URL을 입력하면 네트워크 연결이 필요합니다. 화면에 보이는 지시문은 결과에 남을 수 있습니다. 출력 내용을 검토한 뒤 사용하세요.

## 3. 브라우저 점검

```sh
node bin/onscreenonly.cjs doctor
```

사용할 브라우저가 자동으로 잡히지 않으면 환경 변수 `ONSCREENONLY_CHROMIUM`에 실행 파일의 경로를 지정하세요. 한글 글꼴이 없으면 보이는 한글도 누락될 수 있습니다. 예제와 파일 판독에는 모델이나 API 키가 필요하지 않습니다.

## MCP에서 이 복사본 사용

클라이언트의 실행 명령을 `node`로 설정하고 첫 인자는 이 폴더의 `bin/onscreenonly.cjs` 절대경로, 두 번째와 세 번째 인자는 각각 `mcp`와 `--verify-pixels`로 지정하세요. MCP는 기본적으로 공개 웹 문서를 읽으며 로컬 파일은 받지 않습니다. 클라이언트의 모델에는 도구 결과가 전송될 수 있습니다.

[영어 안내](START.md) · [소스와 자세한 설명](https://github.com/sungeuns/onscreenonly/tree/v0.1.0) · [포함한 패키지](THIRD_PARTY.md)
