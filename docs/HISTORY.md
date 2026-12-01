# 작업 기록 (ebook_capture)

날짜별로 무엇을 실제 책으로 돌려 봤고, 무엇이 문제였고, 어떻게 고쳤는지 남긴다. 지금 상태와 할 일은 [CONTEXT.md](CONTEXT.md), 동작 규칙은 [ARCHITECTURE.md](ARCHITECTURE.md)에 있다. 이 파일은 추가만 하고 고쳐 쓰지 않는다.

---

## 2026-07-25 리팩터: 출력 기준 구조

출력 3종(`images` / `pdf` / `text`)과 `job_plan` → `job_runner` → `pipeline` / `assemble` 흐름으로 정리했다. 결과 구조는 ARCHITECTURE §3에 반영되어 있다. 당시 남긴 후속 후보(GUI resume 토글, `pipeline.py` mock 테스트, Windows CI)는 CONTEXT의 할 일로 옮겼다.

## 2026-07-25 Kindle for PC 캡처 루프 검증

`kindle_app`에서 "중앙 클릭×2 → settle → 캡처 → right" 루프를 확정하고, 같은 값을 `_proven_capture_defaults()`로 묶어 다른 프로필에 퍼뜨렸다. 그 과정에서 잡은 함정(더블클릭 줌, 합성 Alt, `SetFocus`, 포인터 클램프, 상단 크롬)은 ARCHITECTURE §12에 있다. 통과한 재현 명령:

```powershell
python -m ebook_capture run --config default_config.jsonc --reader kindle_app --pdf --pages 4 --debug-capture --title kindle_verify_final -y
```

기대 로그: `READER_FOCUS clicks=2 @(…,…) ratio=(0.50,0.50) settle=1.0s` 뒤 `DEBUG_KEY_EFFECT meandiff=… (page moved)` 반복, `PDF_TRIM … top: …`.

## 2026-10-10 ~ 10-22 `rdp_full` (원격 데스크톱 창 캡처)

대상: mstsc 창("… - Remote Desktop Connection") 안에서 전체 화면으로 띄운 리더. `window_full` + `screen` 백엔드로 client 영역(1438x1761)을 그대로 찍는다. 3페이지 시험 캡처에서 `right`/SendInput으로 한 장씩 넘어감을 확인했다.

이번에 들어간 동작 (코드: `core/pipeline.py`, `core/auto_crop.py`, `core/windows_util.keep_display_awake`):

| 요구 | 구현 | 로그 키 |
|------|------|---------|
| 포커스가 나가도 캡처 유지 | 키 전송 실패 시 재포그라운드 후 재전송 (`page_turn_retries`), 화면이 전과 같으면 재포그라운드 + 키 재전송 + 재촬영 후에야 반복으로 간주 | `TARGET_KEY_RETRY`, `PAGE_TURN_RETRY*` |
| 상하단 바 없는 상태에서 캡처 | 포인터를 창 옆에 세워 두고 되돌리지 않음 (`keep_pointer_outside`); 연속 두 장이 같아질 때까지 재촬영 (`settle_stable_sec`/`settle_max_sec`) | `SETTLE_STABLE`, `SETTLE_TIMEOUT` |
| 화면 보호기 차단 | 캡처 phase 동안 `SetThreadExecutionState(ES_DISPLAY_REQUIRED)` (`prevent_sleep`) | `SLEEP_BLOCK` |
| 책마다 다른 crop | 캡처 완료 후 PNG 전체에서 공통 페이지 윤곽 추출 → PDF crop (`pdf_auto_crop`). crop이 바뀌면 페이지 PDF 재생성 | `PDF_AUTO_CROP` |

320페이지 전체 실행 결과 (`허깅페이스_트랜스포머_하드_트레이닝`): 키 실패·settle 타임아웃 0회, 자동 윤곽은 320장 모두 solid로 좌우 15px(RDP 검은 바)만 crop (`left=right=0.0104`, 상하 0). 책은 318쪽(판권지)에서 끝났고 319쪽에서 재시도 2회가 돌았다.

끝 감지 허용치 (`stop_repeat_tolerance`, 기본 0.3): 320쪽은 판권지에 리더의 오른쪽 화살표 오버레이가 겹쳐 픽셀 해시가 달라졌고, 그래서 "책 끝"이 자동으로 안 걸렸다. 지금은 160x260 회색 썸네일의 평균 차이로 비교한다. 측정값: 오버레이 차이 0.003, 실제 넘김 최소 3.98 (같은 책 318쪽 연속 비교). 재시도 판단도 같은 기준을 쓴다. 0.0이면 예전처럼 완전 일치.

두 번째 책 (`마스터링_트랜스포머`, 505쪽): 213장째부터 원격 리더의 상단 툴바(46px, 픽셀 동일)가 페이지 위에 겹쳐 끝까지 남았다. 내용 위치는 안 밀렸고 빈 위 여백만 덮였다. 이를 위해 `auto_crop`에 크롬 감지 2단계를 넣었다: 윤곽 가로 범위 안에서 상하단 행이 30% 이상 페이지에서 동일하고 그 띠에 비균일 행(아이콘)이 있으면 crop. 결과 top 48px, 첫 책은 0px(회귀 확인). 505장 분석에 약 40초. 480장으로 시작했다가 끝이 아니어서 `test-key --repeat 1`로 한 장 넘긴 뒤 `--pages 640 --resume`으로 이어 붙였고, 끝 감지(허용치 0.3)가 505쪽에서 멈췄다.

세 번째 책 (`프렌즈_튀르키예`, 2026-10-22, 823쪽): 이번 원격 세션은 4K 전체 화면(client 3840x2160)이고 리더 창이 왼쪽 1280px만 차지해서 `window_subrect`(CLI `--sub-left 2 --sub-top 81 --sub-width 1277 --sub-height 1975`)를 추가해 리더 페이지 영역만 찍었다. 주의: `inspect`가 DPI 인식 전에 창 좌표를 읽어 4800x2700(1.25배)으로 보고했고 `run`은 물리 3840x2160으로 잡아 첫 27장이 어긋났다. `inspect`도 `run`과 같은 시점에 `ensure_windows_capture_environment()`를 부르도록 고쳤으니 probe 좌표를 그대로 써도 된다. 결과: 키 유실 2회(232, 821쪽) 모두 재시도 1회로 복구 → 실제 포커스 이탈 재시도 경로 검증됨. 리더가 824쪽이라 표시했지만 마지막 두 장(824, 825)은 뒷표지 위에 "마지막 페이지입니다/평점" 대화상자가 뜬 화면이라 `dropped_tail/`로 빼고 823쪽으로 PDF를 다시 만들었다(`--pages 823 --force-phase pdf`). 자동 윤곽: solid 264/823, trim left 0.0376 / right 0.0516 / top 0.0607 / bottom 0.0713 (리더 흰 여백 제거), 크롬 0. 페이지 1163x1714.

네 번째 책 (`권력중독`, 2026-10-22, 243쪽): 리더 카운터는 254쪽이었지만 화면 기준으로는 243장(뒷표지)에서 끝났고, 끝 감지가 244장(평점 대화상자)에서 멈췄다. 244장은 `dropped_tail/`로. 리플로우 본문이 윤곽(표지 박스와 동일) 끝까지 꽉 차서 크롭선이 글자 끝과 1px 겹쳤다 → `--pdf-auto-crop-margin 0.005`로 재생성(CLI 플래그 신설). OCR(`--text`)은 Gemini 402 RESOURCE_EXHAUSTED(선불 크레딧 소진)로 보류. `.env`의 `GOOGLE_API_CA_BUNDLE`이 가리키는 `cato-root.cer`는 Windows 루트 저장소에서 `certutil -store Root <sha1> cato-root.cer`로 내보내면 된다(gitignore).

## 2026-10-22 Datalab OCR → Markdown

**2026-10-22 추가: PDF/PNG → Datalab OCR → Markdown 파이프라인.** `D:\projects\parallax`의 vlmparse datalab 백엔드를 `core/datalab_ocr.py`로 옮겼다(429/전송 오류 백오프, 과금 단위 센트, `chunks` 형식, Picture/Figure 설명문 폐기, `<math>`→`$…$`, 표 HTML 보존). 설정은 `ocr_engine`(`google`|`datalab`) · `datalab_mode` · `ocr_workers`(CLI `--ocr-engine --datalab-mode --ocr-workers`). OCR 단계(`pipeline._run_phase_ocr`)는 엔진 공통으로 재작성했다: 건너뛸 쪽을 먼저 거르고, `ocr_workers>1`이면 ThreadPool로 동시 요청, 한 쪽 실패는 `OCR_PAGE_FAIL`로 남기고 계속(Gemini는 전역 실패가 흔해 순차 모드에서 첫 실패에 멈춤), 끝에 `OCR_COST`/`OCR_FAIL n page(s)`. Datalab 블록 유형을 기존 section 타입으로 대응시켰으므로 조립(`assemble_markdown`)은 그대로다. 입력이 `--input-pdf`면 PyPDF2로 한 쪽짜리 PDF를 잘라 그대로 보낸다(렌더 불필요, fitz 의존성 없음).

조립 쪽에서 같이 고친 것 셋. ① 장 감지: Datalab은 장 머리의 작은 "Chapter N" 라벨을 `PageHeader`로 준다 → `promote_chapter_label_header()`가 페이지 첫 header/page_number(또는 title)가 라벨이고 다음이 제목이면 둘 다 title로 올려 기존 `N장` 규칙을 태운다. 라벨 정규식을 `N장|제N장|Chapter N|PART N|N부`(한 줄 전체)로 넓혔고, 선두 제목에 라벨이 2개 이상이면 목차 페이지로 보고 장 시작에서 제외. ② `paragraph_ends()`가 각주 표식(`보았다.^6^`)을 무시하도록 — 전에는 마침표 뒤 `^6^` 때문에 다음 단락과 붙었다. ③ 같은 페이지 안의 body 병합은 앞 블록이 30자 이상일 때만 — 목차 항목처럼 짧은 줄이 한 덩어리로 붙던 것을 막는다.

`권력중독` 실측: 243쪽 accurate, 6워커, 실패 0, $1.82(쪽당 0.75센트), 벽시계 약 14분(쪽당 9-10초, 요청 동시성으로 나눠짐). 장 구조 13개(Front matter · PART 1 · Chapter 1-6 · PART 2 · Chapter 7-9 · 참고문헌)가 전부 잡혔다. 주의: 조립 코드만 바뀐 뒤 `--text`를 다시 돌리면 planner가 "Nothing to do"로 끝난다(`.md` 존재) — 이번엔 `core.assemble_markdown.assemble_markdown()`을 직접 불러 재조립했다. 재조립 전용 플래그는 아직 없다(TODO 후보). 이번 실행분 `.ocr.json`은 제목의 장식 불릿("• ")이 들어간 채 저장돼 사후 스크립트로 지웠고, 코드에는 `SectionHeader` 선두 불릿 제거가 들어가 있어 다음 책부터는 바로 깨끗하다.

같은 날 후속 — **제목 등급은 글자 크기가 아니라 위치로.** 사용자 지적: 원본(리플로우 리더)이 번호 목록·인용·미주를 본문보다 훨씬 큰 글자로 그려서 글자 크기가 단락 성격과 맞지 않고, Marker는 그 큰 글자를 SectionHeader h1/h2로 붙인다(h1/h2 배정은 실측상 무작위). `datalab_ocr.classify_heading()`이 bbox로 정한다: 장 라벨(`Chapter N`/`PART N`/`N장`)→title, 그림 직후→caption, `1. …` 번호 항목·본문 폭 80% 이상→body, `Chapter N. 제목` 꼴→subtitle, 가운데 정렬(페이지 중심 ±5%)→section_title(###), 그 외(왼쪽 정렬)→subtitle(####), 숫자만·장식 기호(`•••`, `...`)→버림. 페이지 중심·폭은 그 페이지 bbox 전체의 min/max로 추정(Datalab bbox 좌표계는 보낸 이미지보다 약 1.2배 커서 절대값을 쓰면 안 된다). Datalab의 `TableOfContents`는 미주 목록에도 붙어서 body로 접었다. 조립 쪽: 뒷부분 표제어에 `주/미주/감사의 글/옮긴이의 글/찾아보기` 등 추가, PageHeader로 온 뒷부분 표제어를 title로 승격, 같은 표제어가 반복되는 페이지(러닝 헤더)는 새 장을 열지 않음, 장 제목이 본문 첫 ### 로 한 번 더 찍히던 중복 제거, 짧은 줄 두 개(각 30자 미만, 문장 끝 아님)는 페이지 안/경계 어디서든 붙이지 않음(목차 줄이 한 덩어리로 뭉치던 문제). 결과(권력중독): ## 16(Front matter·PART 2·Chapter 9·감사의 글·주·참고문헌 3), ### 25, #### 64 — 원본 대조로 ###=가운데 파란 소제목(••• 장식 뒤), ####=왼쪽 소제목 두 단계와 일치. 남은 오차: 그림 제목이 본문 중간에 큰 글자로 선 경우(74쪽 "비언어적 및 준언어적 신호", 48쪽) 2건은 ###로 남는다. 기존 `.ocr.json`은 `rebuild_page_structure()`로 재OCR 없이 재분류했다.

이어서 사용자 요청 넷을 반영: ① `full` 스타일의 `<!-- pages -->` 주석 기본 꺼짐(`assemble_options._STYLE_DEFAULTS`), ② 각주 참조 `<sup>N</sup>`는 본문에서 제거(전에는 `^N^`로 남겨 문장 끝마다 붙었다), ③ `<li>• 항목`의 이중 글머리 제거, ④ `<li>1. 항목`·`<li>1 항목`은 `-` 없이 번호 목록으로. 미주는 `<li><div><div>8</div><div>Magee (2008)</div></div></li>` 꼴이라 번호 줄과 본문 줄이 갈라지므로 `html_to_text`가 `- 8` 다음 줄을 붙여 `8. Magee (2008)`로 만든다. 결과: 각주 표식 0, 이중 글머리 0, 번호 목록 219, 남은 `- N` 6건(페이지 경계에서 번호와 본문이 갈라진 것).

## 2026-10-25 기술서 변환, 오타 보정, LLM 교정

**2026-10-25 추가: 기술서 검증(수식·그림·표).** `데이터분석을_위한_머신러닝_입문.pdf` 4장(PDF 106-205쪽, `--input-pdf` + Datalab accurate, 100쪽 $0.72, 실패 0)으로 확인했다. 수식은 `Equation` 블록의 `<math display="block">`을 `$$…$$`로, `TextInlineMath` 안의 `<math>`를 `$…$`로 옮기면 스캔본과 1:1로 맞는다(110쪽 유도식 `\begin{aligned}` 3줄, 베르누이 분포 지수까지 확인). 그림은 `chunk["images"]`(base64)를 `harvest_images()`가 `<output_dir>/assets/<sha1>.jpg`로 저장하고 `figure` 섹션 `![그림](assets/…)`로 끼운다 — Picture 블록뿐 아니라 모든 블록을 보며(표지 그림이 SectionHeader에 실려 온 적 있음), 파일명은 내용 해시(Datalab 이름은 페이지 간 충돌), alt는 고정 "그림"(Marker가 넣는 긴 설명문은 페이지 글이 아니다), `blocks_raw`에는 저장 경로를 남겨 `rebuild_page_structure()`가 API 없이 재조립한다. 코드 목록은 `Code` 블록 또는 `<pre>`로 감싼 Text → ` ``` ` 펜스. 표는 병합 셀이 없으면 파이프 표, 있으면 HTML(수식만 `$…$`로). 제목: `SECTION_NUMBER_RE`로 `4.3 …`→section_title(###), `4.3.1 …`→subtitle(####)을 위치 규칙보다 먼저 적용(그림 바로 아래 번호 제목이 caption으로 잡히던 것 방지), 절 번호만 `PageHeader`로 떨어진 쪽(`4.8`/`4.10`)은 다음 SectionHeader에 붙여 `4.8 자기 회귀`로 복원, `C O L U M N` 상자 라벨은 버림, 캡션 앞 장식 글리프(`♥ ▼`) 제거. 장 표시가 전혀 없는 입력은 `book_structure`가 "Front matter" 대신 제목이 title인 단일 장으로 만든다. 결과: ## 1, ### 12(4.1-4.12 전부), #### 96, 그림 29, 파이프 표 9 + HTML 표 1(혼동 행렬, rowspan). 남은 오차: 파이프 표 셀 안의 `|`는 `\|`로 이스케이프하므로 `$P(c\|x)$`처럼 수식 안에도 들어간다(GitHub는 렌더됨, 다른 뷰어는 확인 불가); 거리 공식 소제목(`유클리드 거리` 등)과 코드 파일명(`kmeans.py`)은 원본대로 ####로 남긴다.

후속(같은 날): ① 수식 블록은 Typora 호환을 위해 `$$`를 별도 줄에 두는 형식(`display_math()`), 본문 블록 안의 `<math display="block">`도 독립 단락으로 분리. ② 코드 목록 병합 `paragraph_merge.merge_code_blocks()`: 연속한 code 섹션(같은 쪽 안, 또는 쪽 경계에서 사이에 header/page_number/쪽 하단 footnote만 있는 경우)을 한 펜스로 합친다 — Datalab은 긴 목록을 줄 묶음마다 Code 블록으로 쪼개고(133쪽 11조각) 쪽이 넘어가면 당연히 끊긴다(4장에서 25곳). 4장 결과 코드 블록 118 → 70. 이어붙인 뒤 쪽 들여쓰기는 OCR이 준 대로라 연속 쪽 첫 줄들이 왼쪽으로 붙는 경우가 있다(수정 안 함, 원본 참조 필요). ③ 출력 파일은 LF로만 쓴다(`_atomic_write_text`에 `newline="\n"`): `Path.write_text`가 Windows에서 CRLF를 내보내 `$$` 블록 안 `\\` 행 구분 뒤에 CR이 붙었고, Typora가 그 수식(자카드/다이스 계수의 aligned)을 렌더하지 못했다. 문법상 다른 결함이 없어 CR을 원인으로 본다(추정, Typora 직접 확인은 사용자 측).

**2026-10-25 전체 책 변환(266쪽, $2.00, 실패 0).** 장 감지가 처음엔 2개(Front matter·찾아보기)였다. 원인은 장 머리의 `<h1>1<sup>장</sup></h1>` — `<sup>`를 각주 표식으로 통째로 버려 "1"만 남고 숫자 규칙에 걸려 사라졌다. 고친 것: ① `<sup>`는 내용이 숫자·기호(`3`, `*`, `a`)일 때만 버리고 글자는 살린다(`_sup_replacement`). ② `N장` 라벨 바로 다음 SectionHeader는 폭·위치와 무관하게 title(장 제목이 페이지 폭을 다 써서 body로 떨어지던 것). ③ 라벨 title 뒤에 title이 오지 않으면(활용법 페이지의 스크린샷 라벨 `4장`/`5장`) body로 내린다 — 단 페이지 마지막 블록이면 그대로(부 표지). ④ 목차 줄(`1.1 인공지능이란? 016`, `1장 … ..... 015`)은 끝의 쪽 번호로 알아보고 body. ⑤ 대문자 러닝 헤더(`MACHINE LEARNING FOR DATA ANALYSIS`)는 SectionHeader/Text로 와도 header — 절 번호 `3.3`이 이 러닝 헤더에 붙던 것도 같이 해결. ⑥ `- 1.1 제목` 목록 줄을 `1. 1 제목` 순서 목록으로 오인하던 `LIST_ORDERED_RE`에 `(?!\d)` 추가. ⑦ 목록 항목은 reflow·단락 병합 양쪽에서 줄 경계 고정(`is_list_item`): 장 머리 절 목록이 한 줄로 뭉치거나 다음 단락과 붙던 문제. 결과: ## 12(목차·Front matter·1~5장·찾아보기 외), ### 42(1.1~5.6 전부), #### 253, 그림 124, 수식 블록 134, 코드 171. 권력중독 재조립은 장 구성 동일(## 16/### 25/#### 64), 목록 항목이 단락에 붙지 않게 되어 순서 목록 219 → 244.

**2026-10-25 OCR 오타 보정(`core/ocr_typo_fix.py`).** 사용자 요청 "ocr 오타도 수정하도록 반영". 조립(`assemble_markdown`) 첫 단계에서 한글 어절을 사전으로 고친다: 코드 기본 항목(`BUILTIN_TYPOS`) + 프로젝트 루트 `ocr_typos.txt` + 책 폴더 `ocr_typos.txt`(`틀린표기 -> 맞는표기`, 어절 앞부분 매칭이라 조사 유지, `!단어` 보호). `$…$`/`$$…$$`/백틱/그림·링크 경로는 보호, code/equation/figure 섹션은 건너뜀. 내역은 `{title}_typo_fixes.txt`. 책 안 빈도 추정(드문 어절 앞부분 ↔ 헷갈리는 자모 하나 차이의 잦은 어절, 자모 혼동 집합 ㅂ/ㅁ·ㄷ/ㅌ·ㅇ/ㅎ·된소리·겹받침·ㅐ/ㅔ)도 구현했지만 **기본 꺼짐(`--typo-freq`)**: 실측에서 ML 책은 사전이 잡은 것 외에 전부 오탐(`빅테이블→빅데이블`, `창에서→장에서`, `처리함으로써→처리합으로써`)이었고 권력중독은 17건 모두 오탐(`앉는다→않는다`, `차원을→자원을`, `상대를→상태를`). 한국어는 활용·조사 때문에 멀쩡한 희귀 단어가 잦은 단어와 자모 하나 차이인 경우가 흔해서 책 안 빈도만으로는 판별이 안 된다. 또 Datalab 오타는 책 전체에서 일관되게 틀리는 편(`맴리듀스` 5회 전부)이라 빈도로는 원래 못 잡는다 — 사전이 맞는 도구. 결과: ML 책 `맴리듀스` 5회·`텐드로그램` 2회 교정, 장 구성 변화 없음(## 12), 권력중독 0건. 이어서 사용자가 `.env`에 `ANTHROPIC_API_KEY`를 넣어 **LLM 교정 `core/llm_proofread.py`** 추가(`--proofread`, 기본 꺼짐): 쪽마다 산문 섹션을 `[n] 텍스트`로 보내고 교정 목록 JSON만 받는다(쪽을 다시 쓰게 하지 않음 → 출력 토큰이 적어 싸고, 문장 바꿔치기가 구조적으로 불가). 로컬 검증(`validate_fix`): 세그먼트에 정확히 1회 존재, 길이 차 ≤4, difflib 유사도 ≥0.5, 한글 포함, `$`/백틱 제외, 보호 스팬 안이면 무시. 캐시 `tmp/{title}_NNNN.proof.json`(프롬프트+모델 sha1). SDK는 `anthropic` 2.x(httpx2), 회사 CA는 `google_ocr._ssl_context()`를 `DefaultHttpxClient(verify=…)`로 재사용. 모델 `claude-opus-5-5`, effort medium, 시스템 프롬프트 cache_control, `fallbacks="default"`(400이면 일반 요청으로 전환). 10쪽 시험: 9쪽 $0.04, 제안 1건 `추가 예측→주가 예측`(156쪽, 맞는 교정 — 자기 회귀 설명의 "주가 예측"). 전체 실행: ML 책 247쪽 $1.08, 적용 82건(맬리듀스×20, 퍼센트론→퍼셉트론, 원도→윈도, 바이어→바이어스, 경시하강법→경사하강법, 하지모토→하시모토 등; 표본 대조에서 오교정 0 — `가장 클 카테고리→가장 큰`, `바뀜 드립니다→바꿔`도 맞음). 권력중독 243쪽 $1.56, 적용 32건(쿼팅→퀼팅, 쏠도→쇄도, 엘론→엔론, 키츠볜→키츠뷜, 값아먹는→갉아먹는 등; `브릭클레→블릭클레`는 인명이라 확인 불가). 검증 규칙 조정: 1~2음절 교정은 유사도 조건 면제(`뻗→밴`, `허둠→하둡`), `$…$`가 양쪽에 똑같이 있으면 허용(`바이러스 $b$를→바이어스 $b$를`), 호환 자모(ㄱ-ㅎ)도 한글로 인정(찾아보기 머리글 `L→ㄴ`). 빈도 추정과 달리 LLM 교정은 전수 검토에서 오탐이 없었으므로 기본 흐름은 "사전 + `--proofread`"이고, 빈도(`--typo-freq`)는 쓰지 않는다.

**2026-10-25 소스 우선순위 변경(`job_plan`).** `마스터링_트랜스포머` PDF→MD 요청에서 책 폴더 `tmp/`에 캡처 PNG 505장이 남아 있어 플래너가 `--input-pdf`를 무시하고 원본 PNG(크롭 전)를 OCR하려 했다. 이제 `--input-pdf`/`input_pdf`가 실제 파일을 가리키면 PNG보다 먼저 쓴다. 같이 고친 것: 명시한 PDF인데 `n_pages`가 기본값 1이면 PDF 전체 쪽 수로 올린다(첫 실행이 1쪽만 처리하고 끝났음 — `_clamp_n_pages`는 줄이기만 한다). `--pages`를 주면 그대로.

**2026-10-25 마스터링_트랜스포머 PDF→MD(505쪽, Datalab $3.78 + 교정 $4.90).** 장 머리가 `01`(큰 숫자) + 제목 꼴이라 처음엔 "부"만 잡혔다. 추가 규칙(`_opens_chapter`): 쪽 첫머리의 1~2자리 숫자 블록이 표시 크기(높이 ≥ 쪽 너비의 4.5%; 러닝 헤드 쪽 번호는 약 3%)이고 바로 뒤에 제목 블록(SectionHeader, 또는 역시 표시 크기인 PageHeader — 오른쪽 쪽은 둘 다 PageHeader로 온다)이 오면 `N장` 라벨 title로 만들고 다음 블록을 장 제목으로 삼는다. 함께 고친 것: `html_to_text`가 인라인 태그(`<b>`/`<i>`/`<u>`…)를 공백으로 바꿔 `자연어 처리 (NLP )`가 되던 것을 공백 없이 제거. 교정 캐시 해시는 공백을 뺀 텍스트 기준(구 해시도 인정)이라 공백만 바뀐 재조립은 무료지만, 섹션 분류가 바뀐 쪽은 다시 요청된다(2차 재조립에서 361쪽 $2.13, 3차 11쪽 $0.06 — 분류 규칙을 먼저 안정시킨 뒤 `--proofread`를 켜는 편이 싸다). 결과: ## 23(목차·Front matter·1~4부·1~18장), ### 100, 그림 126, 코드 블록 695. LLM 교정 211건 적용(`허킹 페이스→허깅 페이스`, `토큰나이저→토크나이저`, `옳긴이→옮긴이`가 대부분; 캡처 PNG로 원본 대조해 셋 다 OCR의 일관된 오인임을 확인). 12장 제목 "efficient transformer"는 원서 디자인 그대로 영문(오류 아님). 남은 흠: 차례 쪽의 `03 부`/`04 부`가 ###로 2건 남음.

운영 실수 기록: Git Bash에서 `--base-dir D:\ebook`을 따옴표 없이 넘겨 백슬래시가 사라졌고(`D:ebook` = 드라이브 상대 경로) 출력이 `D:\projects\ebook\…`로 갔다. 그래서 미리 복사해 둔 4장 OCR 결과를 못 보고 100쪽을 다시 보냈다(약 $0.72 낭비). Windows 경로는 항상 따옴표로 감싸거나 슬래시로 쓴다. 결과 폴더는 `D:\ebook\데이터분석을_위한_머신러닝_입문\`로 옮겼다.

**2026-10-25 허깅페이스_트랜스포머_하드_트레이닝 PDF→MD(318쪽, Datalab $2.38 + 교정 $1.53, 119건 적용).** 첫 조립은 장 2개(Front matter·찾아보기)뿐이었다. 장 머리가 `CHAPTER`(SectionHeader) → `1`(큰 숫자) → 제목 순인데, `_opens_chapter`가 "숫자 앞에는 header/page_number/figure만" 조건으로 `CHAPTER` 섹션 때문에 거부했고 숫자는 버려졌다. `CHAPTER_WORD_RE`(`chapter|part`)를 라벨의 일부로 보고 무시·제거하도록 고친 뒤 `rebuild_page_structure`로 재조립(재OCR 없음, 교정 캐시 308/316 적중, $0.01) → 8장 전부 검출. 출력은 `D:\ebook\nlp_llm_agents\{title}\`, 최종 md는 PDF 옆에 복사. 장 첫 쪽의 절 목록(`1.1 … / 1.2 …`)은 `- ` 목록으로 조립된다.

## 2026-11-17 죽음리허설 재캡처 재시도 (알라딘 앱)

기록일: 2026-11-17

### 요청

- 알라딘 전자책 뷰어에서 열린 “죽음 리허설”을 681쪽 기준으로 다시 캡처
- PDF와 이미지 포함 Markdown 생성

### 확인 결과

- 뷰어는 표지 `1/681`에서 시작함.
- 사용자가 본문 포커스를 맞춘 직후 `pyautogui.press("right")` 단일 입력은 `2/681`로 정상 전환됨.
- 기존 공통 캡처 루프에서는 창 재활성화와 포인터 이동 뒤 다음 페이지가 바뀌지 않아, 동일 화면 반복으로 조기 종료됨.
- 창 재활성화·마우스 이동을 제거한 임시 전용 루프도 첫 페이지 뒤에 같은 반복 판정을 보여 전체 캡처를 완료하지 못함.

### 산출물 상태

- 이번 재시도에서 유효하게 새로 확보된 이미지는 표지 1장뿐임.
- PDF와 Markdown은 재생성하지 않음.
- 기존 `D:\ebook\죽음리허설` 산출물은 삭제하지 않음.

### 원복

- `core/pipeline.py`의 pyautogui 포커스 보존 변경을 제거함.
- `core/windows_util.py`의 pyautogui 재활성화 우회 변경을 제거함.
- 임시 키보드 캡처 설정과 전용 캡처 스크립트를 제거함.

## 2026-11-24 알라딘 웹 뷰어(Chrome) 캡처와 Claude Vision OCR

- 대상: Chrome 탭 `마흔에 읽는 비트겐슈타인 - Google Chrome`, URL은 `webviewer.ebook.aladin.co...`.
- 시작 화면 확인: 표지, 진행률 `0%` (`처음으로`)였다. Chrome client capture rect는 `left=810, top=-2160, width=1278, height=2159`.
- 출력 경로: `D:\ebook\마흔에 읽는 비트겐슈타인`.
- 현재 PDF/PNG는 **유효한 완성본이 아님**: 표지 1장만 있다. `capture_state.json`의 `end_of_book_last_page: 1`은 잘못된 종료 감지 결과이므로 재시도 전 제거해야 한다.

### 실패 원인

1. Windows Computer Use (`cua_repl`)는 두 번 모두 `native pipe is unavailable` / `The system cannot find the file specified`로 초기화 실패. Chrome UI 자동화 도구 자체가 현 세션에서 불가했다.
2. repo CLI가 Chrome 창을 찾아 화면 캡처하는 데는 성공했지만, `right` + `pyautogui`는 웹뷰어의 페이지 전환을 일으키지 않았다. 중앙 클릭 1회 후에도 같은 결과였다.
3. 화면 fingerprint `meandiff=0.285`가 기본 tolerance `0.300` 이하라 페이지 미전환으로 분류되었고, 3회 반복 뒤 1쪽에서 끝장으로 오인했다.

### 남겨둔 재시도 설정

`tmp\chrome_ebook_capture_config.json`:

- Chrome window-full screen capture
- 중심보다 위쪽의 뷰어 본문 지점 `(0.5, 0.28)` 클릭 1회로 포커스 확보
- 다음 키는 마지막에 `pagedown`으로 바꿔 둠 (아직 단발 검증하지 않음)
- 자동 크롭, 사방 4% PDF 여백, 왼쪽 1%·하단 5% white fill

### 해결 (2026-11-24 저녁)

- 원인: 알라딘 웹뷰어는 `right`/`pagedown`/`space`/`down` 키를 pyautogui·SendInput 어느 쪽으로 보내도 무시한다 (`test-key` 전후 meandiff 0.0). 본문 클릭은 메뉴 오버레이(상단 바·좌우 화살표·하단 진행바) 토글이라 포커스 클릭 2회는 메뉴를 켰다 끄는 동작이었다.
- 되는 입력: 캡처 영역 중앙에서 마우스 휠 1칸(meandiff 13~17), 메뉴를 연 상태의 우측 `>` 버튼 클릭(오버레이가 캡처에 남아 부적합).
- 조치: `next_key`에 `wheeldown`/`wheelup` 의사 키 추가(`windows_util.send_page_turn_key` → `_deliver_wheel_to_rect`), `aladin_web` 프로필을 `wheeldown` + `reader_focus_clicks=0`으로 변경, GUI 콤보에 Wheel Down/Up 추가.
- 검증: `run --reader aladin_web --pages 4 --debug-capture` 4쪽 모두 `page moved`, PDF 생성. 전체 캡처 명령은 USAGE 예시와 같고 `--pages N --no-resume`을 붙인다.

### 전체 캡처 결과 (2026-11-24 18:37)

- 명령: `python -m ebook_capture run --reader aladin_web --title "비트겐슈타인" --base-dir D:/ebook --window-title "비트겐슈타인" --pdf --pages 400 --no-resume -y`
- 결과: 233쪽에서 끝장 감지(`마지막 페이지입니다` 100%)로 정상 종료. PNG 233장, `D:\ebook\비트겐슈타인\비트겐슈타인.pdf` 233쪽.
- 첫 실행은 이전 시도의 `capture_state.json`에 남은 `end_of_book_last_page: 2` 때문에 `--no-resume`인데도 2쪽에서 멈췄다. `pipeline.run`에서 `--no-resume`이면 그 값을 버리도록 고쳤다(`CAPTURE_END_OF_BOOK_RESET` 로그).
- PDF는 처음에 Chrome 탭/주소창/북마크 바와 뷰어 하단 상태줄이 그대로 들어갔다. 책 config의 `pdf_trim`은 프로필 적용 시 프로필의 `pdf_trim`(전부 0)에 덮였다. 그래서 측정값을 `aladin_web` 프로필 자체에 넣었다: top 0.058(Chrome UI 121px/2159), bottom 0.040(하단 러닝헤드·진행률 2086~2098행). 본문 최저 행은 0.94. `--force-phase pdf`로 재조립해 확인함. 재조립용 책 config: `tmp/wit_book_config.json`.
- 남은 흠: 마지막 PNG(0233)는 `마지막 페이지입니다` 대화상자가 판권면 하단 여백 위에 겹쳐 있다. 본문 내용은 가려지지 않았다.
- 미해결(보류): 물리 키보드로는 넘김이 되는데 주입 키(pyautogui·SendInput, VK/스캔코드 조합 전부)는 뷰어 페이지가 무시한다. Ctrl+F는 Chrome UI에 닿으므로 OS→Chrome 경로는 정상. top 프레임 콘솔 `keydown` 리스너에는 아무것도 안 찍혔고, `max.aladin.co.kr` iframe 컨텍스트 결과는 확인 전. 후보는 (1) 이 PC의 키보드 보안 모듈(nProtect Online Security·INITECH·Softcamp) 저수준 훅의 주입 키 필터, (2) 뷰어 스크립트의 포커스 요소 조건. 휠 넘김으로 우회했으므로 캡처에는 영향 없음.
- 테스트: 176 통과. `test_apply_kindle_app_profile`, `test_apply_rdp_full_profile` 2건은 이 세션 전부터 작업 중이던 `pdf_trim` fill_left/fill_right 변경(`core/config.py`, `reader_profiles.jsonc`)과 어긋나 실패한다. 테스트 기대값을 새 fill 필드에 맞춰야 한다.

### OCR → Markdown (2026-11-24 19:36)

- 명령: `python -m ebook_capture run --config tmp/wit_book_config.json --text --ocr-engine anthropic --ocr-workers 4 --style full -y` (Claude Vision haiku-4-5, 4 동시 요청).
- 결과: `D:\ebook\비트겐슈타인\비트겐슈타인.md` (233쪽, 장 6개, h2 7 / h3 164), `*.ocr.json` 233개, `_ocr.txt`, `_structure.json`, `_typo_fixes.txt`(교정 0).
- 첫 실행에서 6쪽(77, 98, 132, 179, 201, 203)이 `Expecting ',' delimiter` JSON 파싱 오류로 실패. 모델이 본문의 큰따옴표를 이스케이프 없이 JSON 문자열 안에 그대로 넣은 것이 원인이고, 98·132쪽은 재시도해도 같은 위치에서 반복됐다.
- 조치: `google_ocr._extract_json_object`에 마지막 단계 복구(`_repair_json_strings`: 문자열 안의 맨 큰따옴표·원시 줄바꿈 이스케이프)를 넣고, `anthropic_ocr`는 `JSONDecodeError`도 재시도 대상으로 바꿨다. 회귀 테스트 `test_extract_json_object_repairs_bare_quotes_and_newlines`. 그 뒤 `--text` 재실행으로 남은 쪽이 모두 통과했다.

### Datalab 재OCR (2026-11-24 20:50)

- 명령: `--text --ocr-engine datalab --ocr-workers 6 --force-phase ocr`. 233쪽 중 51쪽이 429로 실패해 `--ocr-workers 1`로 재개. 주의: 실패한 쪽의 이전 엔진 `.ocr.json`이 남아 있으면 resume이 "Nothing to do"로 끝나므로 그 쪽 파일을 지우고 재개해야 한다.
- Claude Vision 결과 보관: `비트겐슈타인_anthropic.md`, `비트겐슈타인_anthropic_ocr.txt`, `tmp_anthropic_ocr/`.
- 첫 조립은 장 1개(h2 2, h3 51)로 잘못 묶였다. 원인 2가지: (1) 장 표지 페이지 맨 앞에 Chrome 탭 텍스트·러닝헤드가 `header`로 붙어 `leading_titles`가 제목 수집을 시작도 못 함, (2) 4장은 "4장" 라벨이 SectionHeader가 아닌 Text 블록이라 본문으로 떨어지고, 라벨과 제목 사이 장식 그림(Picture) 때문에 "라벨 다음 제목" 규칙도 안 걸림.
- 조치: `section_normalize.leading_titles`가 앞쪽 `header`/`page_number`(섹션 번호 제외)를 건너뜀. `datalab_ocr`: 페이지 첫 내용이 "N장" Text이면 title로 승격, 라벨→제목 판정과 `_demote_stray_chapter_labels`가 사이의 figure를 건너뜀(`_follows_chapter_label`). `rebuild_page_structure`로 전 쪽 재구성 후 `assemble_markdown` 재실행 → 장 6개(h2 7, h3 43). 재OCR 비용 0.

## 2026-11-25 웹 리더, 쪽 경계 복원, 저장소 정리

- 웹 리더 `reader/`를 추가했다. 목차 트리 + 장 단위 본문, 하이라이트·메모·태그, 책 폴더의 `<책>.notes.json` 저장, 선택한 문장에 대한 Claude 문답(브라우저가 API를 직접 호출, 키는 설정에서 입력, 기본 Claude Sonnet 5.5). 상세는 [reader/SPEC.md](../reader/SPEC.md).
- `비트겐슈타인.md`를 리더로 읽으며 쪽 경계에서 잘린 문단과 두 줄로 나뉜 제목을 발견했다. 사용자 결정으로 교정은 파이프라인에서 하기로 하고 `core/seam_repair.py`를 넣었다. 문단을 이을 때 띄어쓰기를 책 전체의 낱말 목록으로 판단한다(55곳 전수 확인, 37곳 붙임 18곳 띄움). 같은 규칙을 리더에도 두어 이미 만든 Markdown도 바로 읽힌다.
- LLM 교정 프롬프트의 "한국어 기술서" 한정을 풀었다.
- 문서를 `docs/`와 `reader/`로 나누고, 겹치던 내용을 한 곳으로 모았다. 비어 있던 `image_trans.py`를 지웠다.
- `main`의 `pdf_trim` fill 필드 변경에 맞춰 프로필 테스트 2건의 기대값을 고쳤다(전부터 실패하던 것). `pytest` 191 통과.

## 2026-11-25 알라딘 PDF형 책 (디자인 심리 108)

- 첫 실행이 `Window not found: '디자인심리'`로 멈췄다. 탭 제목은 "광고, UX/UI, 브랜딩에 바로 쓰는 디자인 심리 108 - Google Chrome"(띄어쓰기). `--window-title "디자인 심리 108"`로 해결.
- 다음 실행은 1쪽만 찍고 끝 감지로 멈췄다. 이 책은 주소가 `/pdfViewer/`인 PDF형 뷰어라 휠·`right`·`pagedown`·`space` 모두 변화량 0. 본문 클릭은 메뉴(상단 제목줄, 좌우 `‹ ›`, 하단 도구줄)를 띄우고 다시 눌러도 꺼지지 않는다. 오른쪽 `›`(캡처 영역 가로 0.965, 세로 0.527) 클릭이 넘김을 한다.
- `next_key`에 `click:X,Y` 의사 키를 추가하고 `aladin_pdf` 프로필을 만들었다. 메뉴는 모두 페이지 밖이라 고정 `pdf_trim`(좌우 0.054, top 0.155, bottom 0.098; 1294x2167 창, 107% 확대)으로 자른다. `pdf_auto_crop`은 회색 페이지와 흰 배경의 차이가 작아 화면 전체를 돌려줬다.
- 3쪽 시험 캡처 통과: 쪽 간 변화량 26.7 / 5.0, 잘린 페이지에 메뉴 없음. 두 번째 넘김의 `DEBUG_KEY_EFFECT`는 렌더 전에 재서 0.01로 나왔지만 저장된 장은 달랐다.
- 진단 중 `inspect`를 돌렸더니 Chrome 창을 주 모니터 (0,0)으로 옮겼다(`inspect`는 fit을 실제로 적용한다). 원래 위치(802, -2160, 1294x2167)로 되돌렸다. `inspect`는 창을 옮기므로 캡처 직전 진단에 쓰지 말 것.

## 2026-11-25 알라딘 웹 뷰어 PDF 책 캡처 (스마트스토어+쿠팡, `aladin_web_pdf`)

- 대상: Chrome `webviewer.ebook.aladin.co.kr/pdfViewer/...` (ePub 뷰어와 다른 뷰어). 책: 스마트스토어+쿠팡, 354쪽. 출력 `D:\ebook\스마트스토어+쿠팡\스마트스토어+쿠팡.pdf`.
- 넘김: 키보드·휠 모두 무시. **메뉴가 닫힌 상태에서 오른쪽 여백(0.97, 0.5) 클릭**이 한 쪽 넘김, 왼쪽 여백(0.03, 0.5)이 이전 쪽. 본문을 클릭하면 메뉴가 열리고, 메뉴가 열린 채 클릭하면 하단 슬라이더를 건드려 임의 쪽으로 튄다(탐색 중 120→133→14 경험). 캡처 루프는 본문을 클릭하지 않으므로 안전.
- 조치: `next_key="click"` 의사 키 + `next_click_x_ratio`/`next_click_y_ratio` 설정(`windows_util._deliver_click_to_rect`), 프로필 `aladin_web_pdf`(클릭 넘김, 포커스 클릭 0, 브라우저 여백은 aladin_web과 동일), GUI 콤보 "Click (next zone)".
- 검증: 354쪽 캡처, 1/100/200/354쪽 뷰어 카운터 순서 일치.
- 책 영역 크롭: `pdf_auto_crop`은 흰 뷰어 배경 위 흰 페이지라 좌우 윤곽을 못 잡고(left 0 / right 1.0) 프로필 `pdf_trim`까지 덮어써 Chrome 바가 되살아남 → 쓰지 말 것. 표지 PNG(1278x2159)에서 페이지 상자를 직접 측정: x 70~1207, y 363~1917 → `pdf_trim` left/right 0.054, top 0.167, bottom 0.111. 프로필이 책 config의 `pdf_trim`을 덮어쓰므로 **reader_profile 없는** 책 config(`tmp/ss_book_config.json`)로 `--force-phase pdf --no-pdf-auto-crop` 재조립. 결과 1140x1558, 본문만 남음.
- 주의: `--force-phase pdf` 재조립에도 `--pages N`(또는 config `n_pages`)이 필요하다. 빠뜨리면 기본 1쪽만 조립해 PDF가 1쪽짜리로 덮인다(한 번 겪음).

## 2026-11-25 리더 편집 모드 PoC A (Vditor 4.0.1)

- 편집 엔진 후보를 npm·GitHub 수치와 문서로 비교하고(`reader/EDITOR.md` §8.1) Vditor 즉시 렌더링부터 시험했다.
- 세 권 42개 장을 그대로 넣었다 꺼내 보니 8개 장만 원문과 같았다. 빈 줄, 표 칸 맞춤, `01.`→`1.`을 바꾼다. 수식·HTML 표·코드는 그대로였다.
- 그래서 줄 단위 비교로 바뀐 줄만 Vditor 출력으로 쓰는 블록 단위 저장을 만들었다. 무편집 42/42, 문단 수정 33/33, 삭제·삽입·합치기 각 31/31, 표 칸 수정 18/18이 원문에서 편집한 곳만 바뀌었다. 처음 블록(빈 줄 단위)으로 맞췄을 때는 5/33이었다(띄운 목록을 Vditor가 붙여 씀).
- 리더에 장 편집 모드를 붙였다(`reader/editor.js`). 헤드리스 Chrome에서 머신러닝 입문 4장 편집·한글 IME 입력·저장까지 확인: 본문 변경 1줄, 수식 271개 렌더링, 원본 사본·기록 생성.
- 편집기 안에서 리더 단축키(←/→, H/M/A)가 작동하던 문제를 막았다.
- 회귀 테스트(주석·AI, 폴더·글꼴, 디자인) 통과. 폴더·글꼴 테스트가 한 번 멈췄는데, 이전 테스트에서 남은 브라우저 프로세스를 정리한 뒤에는 통과했다(원인 추정).


## 2026-11-28 리더 디자인 다듬기 (주석 카드, 편집 툴바, 위치 유지)

- 주석 카드: 글자를 모두 14pt Pretendard로 맞추고, 원문 위치 줄은 위치를 잃었을 때만 보이게 했다. 답 아래 모델·날짜·토큰 줄을 없앴다(주석 파일에는 그대로 저장). Q·AI 꼬리표를 첫 줄 기준선에 맞췄다. 이미 따옴표로 감싼 인용은 따옴표를 겹치지 않는다.
- 편집 툴바: 본문 아래 편집 막대를 없애고 "편집 중"·저장 상태·변경 보기·저장·편집 끝을 상단 툴바의 편집 버튼 자리에 넣었다. 모두 위치 저장 버튼과 같은 30px·14px·둥글기 7px.
- 편집 모드에 들어가거나 나올 때 보던 위치를 유지한다. 맨 위 블록의 글자로 상대 블록을 찾고 블록 안 비율까지 맞춘 뒤, 수식 렌더링이 늦게 끝나면 다시 맞춘다. 4장에서 시작 위치 4곳 × 들어가기·나오기 8회 중 7회 같은 블록, 1회 바로 옆 수식 블록.
- 회귀: 블록 저장 단위 테스트 7개, 편집 e2e(본문 변경 1줄), 주석·AI, 폴더·글꼴, 디자인 스모크, pytest 194개 통과.
- 패널 너비 손잡이: 목차·주석 패널 경계선 가운데에 끌 수 있는 손잡이를 두었다(주석 패널은 새로 추가). 끈 거리만큼 바뀌어 누를 때 튀지 않고, 두 번 누르면 기본값. 본문 영역은 최소 360px를 남긴다.
- 문단 폭 버튼: 글자 크기 버튼 옆에 좁게/넓게(`[`/`]`)를 넣었다. 본문 영역 대비 기본 70%, 10%씩. 한 줄이 20–50em이 되도록 본문 영역 너비와 글자 크기로 범위를 다시 계산한다(1500px 창, 주석 패널 열림, 14pt에서 60–100%).
- 형광펜 도구의 "AI"가 다른 버튼보다 10px 아래로 내려가 있었다. 주석 카드 질문 칸용 `.ask { margin-top }` 규칙이 같은 클래스의 도구 버튼에도 걸린 것이 원인이라, 규칙을 카드 안으로 한정하고 세 버튼 폭을 맞췄다.

## 2026-11-28 리더 EPUB 내보내기, Kindle 펜 주석 기획

- Kindle Scribe Colorsoft에서 펜으로 주석을 다는 방안을 기획했다(`reader/KINDLE.md`). 웹(Vercel) 경로는 Kindle 브라우저가 펜 입력을 웹 페이지에 어떻게 넘기는지 공개 자료가 없어 기기 탐침(PoC 0)이 먼저다. 대안은 EPUB을 보내 기본 앱에서 펜을 쓰는 것.
- 그 대안의 앞단으로 리더에 EPUB 내보내기를 넣었다(`reader/epub.js`). 화면과 같은 렌더링 함수를 쓰고, 목차는 nav·NCX 둘 다, Pretendard 포함, 수식은 MathJax로 SVG.
- 허깅페이스 트랜스포머(그림 71, 수식 36)와 머신러닝 입문(수식 250종)으로 확인: 각 2초, 변환 실패 0, 구조 검사 문제 0건. 처음에는 `E_{##ing}` 하나가 실패했다(`#`가 TeX 특수문자). 변환 전에 `#`·`%`를 이스케이프해 해결.
- 문장에 붙어 있는 `$$` 수식이 문단 안에 인라인으로 들어가던 것을 가운데 정렬된 별도 줄로 바꿨다(머신러닝 입문 4장: 블록 수식 21개 → 92개로 제대로 잡힘).
- EPUBCheck와 실제 Kindle 표시는 확인하지 못했다.

## 2026-11-28 리더 서재

- 앱 아래 `reader/library/`를 책 저장소로 두고 시작 화면에서 책을 고르게 했다(`reader/library.js`). Chrome·Edge에서는 폴더를 한 번 연결하면 기억하고, 웹 서버에 올리면 `library/index.json`으로 목록을 보여 준다.
- `file://`에서는 페이지가 이웃 파일을 읽지 못한다. 그래서 로컬은 폴더 핸들, 웹은 주소 방식으로 나눴다. 주소로 연 책의 그림과 EPUB 그림도 주소에서 읽게 했다.
- `reader/library.py`로 책을 서재에 복사하고(Markdown·주석 파일·링크된 그림만) 목록을 만든다. 비트겐슈타인과 허깅페이스 트랜스포머를 넣었다(7.2MB). 서재의 책은 `.gitignore`로 저장소에서 뺐다.
- Kindle로 보낸 EPUB에서 Pretendard가 나오지 않았다(사용자 확인). Send to Kindle 변환이 내장 글꼴 지정을 지운다는 보고와 맞는다. 기기에 글꼴을 직접 넣는 방법을 대안으로 제시했다(미확인).

## 2026-11-28 리더 Export 메뉴

- EPUB 버튼을 "Export" 메뉴로 바꿨다: EPUB, PDF, To Kindle, To Google Drive (`reader/export.js`).
- PDF는 책 전체를 인쇄용으로 조판해 브라우저 인쇄 창으로 넘긴다(A5, Pretendard 포함, 수식은 벡터). 헤드리스 Chrome으로 실제 파일을 만들어 확인: 비트겐슈타인 163쪽, 허깅페이스 트랜스포머 355쪽.
- 허깅페이스 책 PDF가 처음에 글자가 작게 나왔다. 쪽 폭을 넘는 표·코드가 있으면 Chrome이 문서 전체를 축소하기 때문. 표 칸과 코드를 쪽 안에서 줄바꿈하게 해 해결(220쪽 → 355쪽, 제 크기).
- To Kindle과 To Google Drive는 페이지가 파일을 직접 올릴 수 없어, 내려받기 + 해당 페이지 열기로 했다. Drive는 PC용 Google Drive 폴더를 골라 두면 바로 저장한다. Drive API 직접 업로드는 OAuth와 웹 출처가 필요해 남겨 뒀다.
- 수식 조판을 EPUB과 PDF가 같이 쓰도록 `epub.js`를 정리했다.
- To Kindle의 기본을 메일 보내기로 바꿨다. 받는 Kindle 주소를 채운 Gmail 작성 창을 열고 EPUB을 내려받는다. 저장소가 공개라 주소는 코드에 넣지 않고 git에서 뺀 `reader/config.local.js`에 뒀다(예시는 `config.example.js`). 메뉴의 "To Kindle 설정"으로 브라우저별로 바꿀 수 있다.
- To Google Drive의 기본을 "정해 둔 Drive 폴더를 정해 둔 계정으로 열고 EPUB 내려받기"로 바꿨다. 방법을 묻던 대화상자는 없앴고, 폴더 주소·계정·PC 폴더는 메뉴의 "To Google Drive 설정"에서 다룬다. 값은 Kindle 주소와 같이 `config.local.js`에 둔다.

## 2026-11-28 내보내기에 주석 넣기

- EPUB과 PDF에 주석을 넣는다. 형광펜은 색 바탕, 메모와 AI 문답은 그 문단 아래 작은 글씨 상자. 메뉴의 "주석 포함"으로 끌 수 있다.
- 비트겐슈타인의 실제 주석 파일로 확인: 주석 112개 모두 색칠, 상자 5개(AI 문답 4, 시험용 메모 1). 이 책의 주석에는 메모가 없고 채택한 AI 답도 없어서, 채택한 답이 없으면 문답 전체를 넣게 했다(처음 설계는 채택한 답만).
- 화면용 형광펜 칠하기 함수를 내보내기에서도 쓰도록 문서와 태그를 인자로 받게 했다.

## 2026-11-29 Vercel 배포, 책 파일 노출 사고

- Vercel CLI 로그인, Vercel 플러그인 켜기, Vercel MCP 서버 등록(인증은 남음). 프로젝트 `markdown-reader`를 만들어 리더 앱을 운영 배포했다.
- 사고: 첫 배포에 서재의 책 그림 96개와 비트겐슈타인 주석 파일이 함께 올라갔다. `.vercelignore`의 `library/*`가 하위 폴더 안의 파일을 막지 못했다(`*.md`와 `index.json`은 빠져 책 본문은 올라가지 않음). 배포 직후 파일 목록을 확인하다 발견해 약 6분 뒤(10:35 → 10:41 KST) 그 배포를 삭제했다. 메일 주소가 든 `config.local.js`는 올라가지 않았다.
- 재발 방지: `reader/deploy.py`를 만들었다. 허용한 앱 파일 11개만 임시 폴더에 복사해 배포하고, 배포된 파일 목록을 Vercel API로 다시 읽어 허용 목록과 다르면 배포를 지운다. `.vercelignore`도 패턴을 늘렸지만 이것만 믿지 않는다.
- 이 PC의 네트워크에서는 `*.vercel.app` 주소가 응답하지 않아 배포된 화면은 확인하지 못했다. 파일 목록(11개)은 API로 확인했다.

## 2026-11-29 리더 피드백 5건 (문단 나누기, 제목 형광펜, 도구 순서, 태그 삭제)

- 편집 모드에서 넣은 줄바꿈이 읽기 화면에 안 보이던 문제. 파일에는 저장돼 있었고(싸움의교양 373·375행), 읽기 화면의 "끊긴 문단 잇기"가 `“…” — 『손자병법』 모공편`(40자 이상, 문장부호 없이 끝남)을 다음 문단과 다시 붙이고 있었다.
  - 대시 뒤 출처로 끝나는 문단은 끝난 문단으로 본다.
  - 편집기에서 새로 만든 문단 경계 중 리더가 이을 자리에는 저장할 때 줄 끝 공백 두 칸을 붙이고, 리더는 그 자리를 잇지 않는다(`keepBreaks`, 단위 테스트 4개 추가). 원문에 원래 있던 경계는 건드리지 않는다.
- 장 제목과 소제목에도 형광펜·메모·AI를 쓸 수 있다. 제목은 그 절의 블록 -1로 저장해 기존 주석의 블록 번호가 그대로다. 내보내기(EPUB·PDF)에도 들어간다.
- 선택 도구 순서를 메모 · 복사 · AI로 바꿨다.
- 주석의 태그 기능(메모의 `#낱말`, 태그 줄, 태그 필터)을 없앴다. 이전 주석 파일의 `tags`는 읽을 때 버린다. 메모 글은 그대로 둔다.

## 2026-11-29 Google로 바로 보내기 (Drive API, Gmail API)

- Export의 To Kindle과 To Google Drive가 Google OAuth 클라이언트 ID가 있으면 새 창 없이 바로 보낸다(`reader/google.js`). Kindle은 Gmail API로 Kindle 주소에 EPUB 첨부 발송, Drive는 지정 폴더에 업로드(같은 이름은 교체).
- 권한은 `gmail.send`와 `drive.file`만 요청한다. 지정 폴더가 `drive.file`로 안 써지면 다음 시도에 `drive`를 요청한다.
- `file://`에서는 Google 로그인이 안 되므로 로컬 서버 `reader/serve.py`(127.0.0.1:8765)를 만들었다.
- Google 쪽을 흉내 낸 테스트로 요청 주소·권한·MIME 첨부(5.27MB EPUB이 그대로 들어감)·실패 시 내려받기·권한 확대 순서를 확인했다. 실제 Google 로그인과 실제 발송·업로드는 확인하지 못했다(사람이 로그인해야 함).
- 재확인(2026-11-29): "바로 보내기가 안 되고 창이 뜬다"는 보고. 리더를 `file://`로 열고 있었고, 그 화면에서는 Google 로그인이 안 돼 예전 방식으로 넘어간 것이었다. `http://localhost:8765`에서는 바로 보내기가 켜지고, 로그인 창이 올바른 클라이언트 ID·권한으로 열리며, Google이 그 요청을 받아들인다(등록하지 않은 주소는 `origin_mismatch`). API 주소와 CORS도 확인했다. 배포 주소는 `markdown-reader-ashen.vercel.app`만 등록되어 있다.
  - 파일로 연 화면에서 누르면 이유를 알리는 대화상자를 띄우고, 로컬 서버가 켜져 있으면 localhost로 옮겨 가게 했다. 더블클릭용 `reader/start.bat`을 추가했다.
  - 긴 알림은 글자 수에 맞춰 더 오래(최대 10초) 보이게 했다. 2.2초로는 오류 문구를 읽을 수 없었다.

## 2026-11-29 리더 전용 저장소와 Vercel 자동 배포

- 비공개 저장소 `jangwonboo/visual_ebook`을 만들고 `reader/` 폴더만 `git subtree`로 올렸다(리더 커밋 이력 포함). 올리기 전에 이력의 모든 파일을 훑어 메일 주소·Drive 폴더·클라이언트 ID·책 파일이 들어간 적이 없음을 확인했다.
- 책과 `config.local.js`를 막는 규칙이 상위 `.gitignore`에만 있어서, 새 저장소에서도 지켜지도록 `reader/.gitignore`에 넣었다.
- Vercel 프로젝트 `markdown-reader`를 이 저장소의 `main`에 연결했다. 이후 `git subtree push --prefix reader reader main`이 곧 배포다.

## 2026-11-29 Gmail 전송 경로 수정, 읽기 화면 수식

- To Kindle이 "Failed to fetch"로 실패. Gmail의 대용량 업로드 주소는 오류 응답에 CORS 헤더를 붙이지 않아(같은 요청을 curl로 보내 확인: 사전 요청에는 있고 실제 응답에는 없음), Google이 무엇을 돌려주든 브라우저에는 연결 실패로만 보인다. 일반 전송 주소는 헤더를 붙인다.
  - 일반 주소로 먼저 보내고, 크기로 거절되면 로컬 서버가 대용량 주소로 전달하게 했다(`serve.py`의 `/api/gmail-send`). 7MB 메일을 가짜 토큰으로 전달해 Gmail의 401이 그대로 돌아오는 것을 확인.
  - Kindle용 EPUB에서 글꼴 파일을 뺐다(비트겐슈타인 5.0MB → 3.0MB).
  - 시스템 Python 3.14는 사내 프록시 인증서에서 `CERTIFICATE_VERIFY_FAILED`(Basic Constraints not critical)가 난다. 3.13에서 켜진 엄격 검사만 끄니 접속된다.
  - 시험 중 포트 8765의 프로세스를 정리하다 사용자가 띄워 둔 로컬 서버를 종료시켰다. 새 코드로 다시 띄워 두었다.
- 읽기 화면에서 수식을 그린다(`reader/math.js`). 원문 글자를 숨긴 채 남겨 주석 위치가 변하지 않게 했다. 머신러닝 입문 4장 270개 확인.
- 싸움의교양의 `$m_{ax}$`·`$min$`은 수식이 아니라 OCR이 "max"·"min"을 잘못 읽은 것이다.

## 2026-11-29 PDF 책 읽기 기획과 PoC 0

- 리더에서 PDF 책도 같은 틀로 읽는 계획을 썼다(`reader/PDF.md`). 가진 PDF는 글자가 든 것, 캡처한 이미지, 스캔본 세 종류이고 종류마다 되는 범위가 다르다.
- PoC 0: PDF.js 3.11.174는 `file://`에서 동작하고 5.4.149는 문서 열기가 멈춘다. 3.x의 CVE-2024-4367은 `isEvalSupported: false`로 막는다.
- 206MB 캡처 PDF가 1.2초에 열리고 쪽당 0.05초. 캡처 PDF는 구조상 열 때 전체를 읽는다. 751MB 스캔본은 8MB만 읽고 열리지만 쪽당 0.4–2.4초로 느리다.
- 책갈피 387개를 0.1초에 쪽 번호로 풀었다. 계층, 쪽으로 이동, 지금 쪽이 속한 항목 찾기를 확인했다.
- 글자 선택에서 얻은 사각형을 다시 그리면 글자 줄에 정확히 겹친다.

## 2026-11-29 조립본 후처리: 중복 쪽·오버레이 누락·표제지 이미지

- 대상: `D:\ebook\싸움의교양`, `D:\ebook\죽음리허설` (알라딘 ePub 뷰어 캡처, Datalab OCR 조립본). 스크립트는 세션 스크래치(`fix_books.py`, `apply_full_pages.py`)에만 있고 저장소에는 `core/page_layout.py`만 들어갔다.
- 중복: 같은 쪽이 두 번 캡처된 구간(장 표제지·PART 표지·출판사 인사말)이 조립본에 두 번 들어감. 이미지 파일명이 달라도 본문 블록 열이 같으면(유사도 0.85) 뒤쪽을 지움. 싸움 123블록, 죽음 67블록.
- 누락: 뷰어 메뉴가 열린 채 캡처된 쪽(OCR 텍스트에 `[HEADER]`로 시작, 싸움 32쪽·죽음 46쪽)은 조립 때 통째로 빠졌다. `_ocr.txt`에서 메뉴 글자(책장·목차·검색·설정·이전·N / N·온도)를 걷어내고 앞뒤 쪽 사이에 끼워 복원. 조립 코드가 header 블록 선두 쪽을 버리는 원인은 아직 손대지 않았다.
- 계층: PART → `##`, 그 아래 제목 `###`, INSIGHT/리허설 상자 `####`. 목차는 `##` 기준으로 재생성(쪽 번호는 `_ocr.txt`에서 역추적).
- 표제지: 글보다 그림이 압도적인 쪽(표지, PART 표지, 장 표제지)은 쪽 전체 이미지를 넣고 아래에 글만 둔다. 파이프라인은 `core/page_layout.py`(`datalab_ocr.chunks_to_page_structure`가 호출): 텍스트 블록 면적 ≤ 15% 이고 (그림 블록 ≥ 50% 또는 비백색 픽셀 ≥ 45%). 장 표제지는 Datalab이 장식만 Picture로 자르고 어두운 배경은 블록으로 안 잡으므로 픽셀 기준이 필요했다(실측: 본문 쪽 0.06~0.11, 표제지 0.58~0.60, 캡처에 뷰어 흰 여백 포함). 기존 두 책은 `.ocr.json`이 없어 PDF 쪽 픽셀 + OCR 글자 수(중앙값 대비 80%/50%)로 판정해 싸움 30쪽·죽음 31쪽에 `assets/page_NNNN.jpg`를 넣었다.

## 2026-12-01 웹 리더를 별도 저장소로 분리

- `reader/` 폴더를 이 저장소에서 지웠다. 리더는 `visual_ebook` 저장소(`github.com/jangwonboo/visual_ebook`, 비공개)에서만 개발한다. 그 저장소는 2026-11-29부터 `git subtree push`로 `reader/`를 받아 왔고 Vercel에 연결되어 있다.
- 이 파일의 리더 항목(2026-11-25 ~ 11-29)은 기록으로 남겨 두고, 같은 내용을 리더 저장소의 `HISTORY.md`에도 옮겼다. 이후의 리더 기록은 그쪽에만 쓴다.
- README, ARCHITECTURE, USAGE, CONTEXT에서 `reader/`를 가리키던 곳을 리더 저장소 안내로 바꿨다. CONTEXT의 리더 할 일 3건은 뺐다(리더의 `SPEC.md`에 있다).
- `.gitignore`는 `reader/` 전체를 무시한다. 예전 checkout에 남은 책과 개인 설정(`config.local.js`)이 이 공개 저장소에 올라가지 않게 하려는 것이다.
- 이력은 다시 쓰지 않았다. 지난 커밋에는 `reader/`가 그대로 있다.

## 2026-12-01 `main`과 합치기

- `visual_ebook` 브랜치(쪽 경계 복원, 문서의 `docs/` 정리, 리더 제거)와 `main`(쪽 전체 이미지 `page_layout`, `tools/book_fixups`, 세션 기록)을 합쳤다. 2026-11-25에 갈라진 뒤 양쪽이 알라딘 PDF형 뷰어의 "클릭으로 쪽 넘김"을 따로 만들어 7개 파일이 충돌했다.
- 어느 쪽도 버리지 않았다. 넘김 키는 `click:X,Y`(위치가 키 안에)와 `click`(위치가 `next_click_x_ratio`·`next_click_y_ratio`에) 둘 다 되고, `windows_util.click_point()`가 한 곳에서 위치를 정한다.
- 프로필도 둘 다 남겼다. `aladin_web_pdf`(`main`)는 메뉴를 닫은 채 오른쪽 여백을 누르고 브라우저 UI만 자른다. 354쪽 전권을 캡처했다. `aladin_pdf`(브랜치)는 메뉴를 띄운 채 `›` 화살표를 누르고 쪽만 남기게 자른다. 3쪽 시험만 했다. 같은 뷰어를 다루므로 하나로 정리할 일이 남았다(CONTEXT §5).
- `main`이 `CONTEXT.md`와 `USAGE.md`에 덧붙인 내용은 이 브랜치의 문서 구조로 옮겼다: 실행 기록 3건은 이 파일의 날짜 자리에, 조립 규칙 "그림이 대부분인 쪽"은 ARCHITECTURE의 조립 표에, 프로필과 `--next-key` 설명은 USAGE에.

## 2026-12-01 알라딘 PDF형 뷰어 프로필을 하나로, 세션 기록을 저장소에서 내림

- 사용자 결정으로 `aladin_web_pdf`만 남기고 `aladin_pdf`를 지웠다(프로필, 설정 파일 항목, 테스트). 전권을 캡처해 본 쪽이 `aladin_web_pdf`다. `aladin_pdf`가 재 둔 값(화살표 0.965, 0.527, 쪽만 남기는 trim 좌우 0.054·top 0.155·bottom 0.098, 1294x2167 창 107% 확대)은 위 2026-11-25 항목에 남아 있다.
- 넘김 키 `click:X,Y`는 남겼다. 지금 이 꼴을 쓰는 프로필은 없고, 명령줄에서 위치를 바로 줄 때 쓴다.
- `sessions/`(세션 기록 1개와 스크래치 24개, 24MB)를 git에서 뺐다. 캡처한 책 두 권의 본문 사본과 세션 기록이 공개 저장소에 올라가 있었다. 파일은 `D:\projects\ebook_capture\sessions`에 그대로 두고 `.gitignore`에 넣었다. 지난 커밋(`1ccc5dd`)에는 아직 남아 있다.
