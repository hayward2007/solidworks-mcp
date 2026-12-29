# Design Studio v0.1 검증 보고

검증일: 2026-10-21 (Asia/Seoul). 개발 호스트: macOS arm64, Python 3.12.13,
SQLite 3.51.0, MCP Python SDK 1.30.0.

## 구현과 실제 확인

- CLI `sw-design` 및 `python -m solidworks_mcp` 설치·실행.
- 독립 MCP 프로세스 initialize / tools/list / tools/call: **16개 도구** 확인.
  잘못된 요청 후에도 같은 MCP 세션에서 정상 호출 가능.
- 기존 native 서버는 대체 COM 객체를 사용한 계약 시험에서 **기존 34개 + 새 17개 = 51개**
  도구 및 design 계산 dispatch 확인. 이는 실제 Windows COM 시험이 아님.
- 현재 호스트의 Codex에 `solidworks-design` stdio 서버 전역 등록.
  Claude Code는 이 저장소 local 범위에 등록 후 **Connected** 상태 확인.
  새 에이전트 세션에서 도구를 불러와야 함.
- 지식 **21개 노트 / 110개 섹션** SQLite FTS5 색인. 한국어 확장·BM25 검색.
  직접 작성한 9개 문서 라우팅 질의는 모두 top 8 안에 기대 문서가 있었음.
  작은 관련성 smoke set이며 의미 검색/생성 품질 또는 토큰 절감의 벤치마크가 아님.
- 휠 빌드 후 저장소 밖 임시 폴더에 풀어 실행. bundled knowledge 21개/110섹션,
  MCP 16개와 실패→통과 예제 실행을 확인. 개발 checkout으로 우회하지 않는 import 경로 확인.
- `pip check`: 의존성 충돌 없음. `git diff --check`: 공백 오류 없음.

## 테스트

```text
python -m unittest \
  solidworks_mcp.tests.test_design_studio \
  solidworks_mcp.tests.test_setup \
  solidworks_mcp.tests.test_gears \
  solidworks_mcp.tests.test_topopt -q

Ran 61 tests
OK
```

주요 검증: 독립적인 수치 기대값, 잘못된 단위/비유한 수치, 공차·불확도의 최악조건,
한영 검색, 수정·삭제된 지식의 갱신, 원본 보존/해시 손상, 프로젝트 격리, 요구사항 완화
및 보호 치수 변경 차단, 실패 게이트, 이전 revision 승인·승인 철회·계산 가정 변경,
검토 전 handoff/학습 차단, 승인 사례 지식화 후 철회 시 RAG 제외, CLI 오류와 원자적
프로젝트 초기화, HTML escape/CSP/첨부 manifest, native 추출 API 계약.

## 구체적인 예제 결과

가정: 20 N 끝단 하중, 60 x 25 mm 직사각형 이상 외팔보,
E=69000 MPa, 항복=240 MPa, 밀도=2700 kg/m3. 실제 로봇 치수/재료/하중의 실측이 아님.

| 지표 | 3 mm baseline | 4 mm 제안 | 예제 기준 |
|---|---:|---:|---:|
| 끝단 처짐 | 0.371014 mm | 0.156522 mm | <=0.3 mm |
| 굽힘 응력 | 32 MPa | 18 MPa | <=60 MPa |
| 보 단품 질량 | 12.15 g | 16.20 g | 비교 지표 |
| 항복 안전율 | 7.5 | 13.3333 | >=2.5 |

3 mm revision의 실제 자동 게이트 실패와 4 mm revision의 통과를 보존했습니다.
추가 revision에서는 같은 계산 파라미터를 유지하며 도해의 치수/라벨 배치를 개선했습니다.
HTML 보고서를 브라우저에서 열어 이미지·표·검토 상태 표시를 확인했습니다.
원본 파일, proposal, evaluation, 전체 정밀도 수치, SHA-256 manifest를 함께 보존합니다.
**사용자 검토 기록은 생성하지 않았습니다.**

## Windows 실기 검증 (2026-10-23)

환경: Windows, SOLIDWORKS 2025 (한국어 UI), Python 3.14.7 (기본 인코딩 cp949), MCP Python SDK 1.30.0, SQLite 3.50.4.

- Windows native 서버를 새 프로세스(stdio)로 실행해 initialize / tools/list에서 **51개 도구**와 새 instructions를 확인.
  `design_calculate`(외팔보 결과가 손계산과 일치), `design_context`(quality), `design_schema`, 한국어 `knowledge_search` 호출 확인.
- 실제 COM으로 `design_capture` 확인. 임시 파트(60 x 40 x 10 mm, 지름 10 mm 관통 구멍)에서 피처 19개, D1 = 0.010 m,
  면 7개(평면 6, 원통 r = 5 mm), 면적 합 = 보고 면적, 부피 23,214.6 mm3(해석값과 일치), extraction issue 없음.
  새 서버 프로세스에서 `design_project` 다음 `design_capture`로 AISI 1020 블록의 질량 0.1896 kg, 밀도 7900 kg/m3를 기록.
- 이 검증에서 고친 문제:
  - `model_report` 질량·밀도: `IMassProperty`에서 Volume이나 SurfaceArea를 먼저 읽으면 Mass와 Density가
    밀도 1 kg/m3 기준으로 나옴(AISI 1020 블록 0.1896 kg이 0.00002 kg으로 보고됨). Mass와 Density를 먼저 읽도록 고침
    (`verification.mass_properties`). `model_report`, `execute_python`의 `report()`, `design_capture` metrics가 모두 이 값을 씀.
  - `design_capture`를 SolidWorks 연결 전에 부르면 열린 문서가 있어도 "no active SolidWorks document"로 실패하던 문제:
    다른 native 도구처럼 먼저 연결함.
  - 테스트 1개가 UTF-8 HTML 보고서를 기본 인코딩으로 읽어 한글 Windows(cp949)에서 실패: `encoding="utf-8"` 지정.
- 단위 테스트 62개 OK (Windows 전용 `test_verification` 포함; 설치 테스트 1개는 Windows에서 의도적으로 건너뜀).

### capture 지표 불확도 (2026-10-23)

- `design_capture` 지표마다 `uncertainty`(같은 단위)와 `uncertainty_basis`를 기록하도록 고침. 이전에는 불확도가 없어
  체크에 바로 쓸 수 없었고, 같은 값을 불확도와 함께 evidence로 다시 기록해야 했음.
- 외곽 치수는 `IBody2.GetExtremePoint`로 구한 꽉 맞는 값(부품 좌표 → 어셈블리 좌표 변환). 차동기어 어셈블리에서
  `GetBox`는 184.096 × 81.42 × 118.124 mm, 꽉 맞는 값은 183.886 × 81.42 × 117.695 mm. 크로스핀 지름 7.9955는
  7.995 ± 0.00052로 나옴(`GetPartBox`는 7.996).
- 질량특성 수치 하한을 실측으로 정함. 와셔 두 개(평면·원통, 직선·원 모서리)는 닫힌식과 5e-16 이내로 일치.
  지름 8 핀에 지름 3 교차 구멍(교차 모서리)은 체적 -4.8e-6, 면적 -7.8e-6 / -1.8e-5로 어긋남.
  그래서 직선·원·타원 모서리만 있는 해석 형상은 1e-8 × 값, 그 외는 1e-4 × 값 + 보고 자리수 절반.
- 개수 지표(rebuild_errors, solid_bodies, components, mates)는 정확값(불확도 0). 어셈블리에서 경량화·미해결
  부품이 있으면 capture가 incomplete로 표시되고, 근사 박스는 `uncertainty: null`이라 체크에 쓸 수 없음.
- 테스트 38개(design studio + verification) OK. execute_python에서 테스트를 돌릴 때는 `stdin=subprocess.DEVNULL`로
  띄워야 함: MCP 서버의 stdio 파이프를 물려받으면 CLI 테스트가 멈춤.

## v5 검증 (2026-12-26): 가설계 · 버전 관리 · 완전 구속 · 도면

환경: Linux, Python 3.13.18, `cadquery-ocp-novtk` 8.0.1.1.0과 `cadquery-ocp` 7.9.3.1.1, MCP Python SDK 1.30.0.
이 절은 SolidWorks 대역(`tests/fake_solidworks.py`)과 순수 Python으로 얻은 결과임. 대역은 형상을 Open CASCADE로 계산하고,
스케치 상태를 구속식의 계수(rank)로 판정하며, 공개된 API의 인자 수를 검사함. 실제 SolidWorks 결과는 다음 절.

- 단위 테스트 157개 OK (두 커널 버전 모두). 커널이 없으면 127개 OK, 30개 건너뜀.
- 부품 10종(돌출, 컷, 구멍, 회전, 필렛, 모따기, 쉘, 원형·선형·대칭 패턴)을 가설계하고 같은 사양으로 네이티브 피처를 만듦.
  스케치는 모두 완전 구속이고 과구속이 없으며(미지수 수 = 식의 수 = 계수), `FullyDefineSketch` 대체 경로는 한 번도 쓰지 않음.
  피처마다 부피와 무게중심이 가설계와 일치하고, 미리 계산한 치수 이름이 실제 이름과 같음.
- 변수 연결: 전역 변수를 하나씩 바꿔 다시 계산한 형상이, 사양에서 같은 파라미터를 바꾼 가설계와 같음(대역이 스케치를 다시 풀어 확인).
- 버전 관리: 저장 안 된 변경의 비교, 값·파일·피처 단위 되돌리기, 확정(승인 문구 필수), 내용이 같은 파일의 중복 저장 방지를 확인.
- 도면: 공차 한계값, 볼트 틈새로 정한 간격 공차의 상한, 이유가 없거나 "정밀도"뿐인 공차의 거절, 근거표를 확인.
  가설계 도면 초안(PNG, PDF)은 부품 10종을 그려 눈으로 확인.
- 토큰(글자 수로 낸 추정): 도구 목록 9,503 → 3,842, 서버 instructions 869 → 481, `agent-guide` 1,708 → 915,
  `design_context` compact 10,911 → 4,173.

## v5 Windows 실기 검증 (2026-12-29)

환경: Windows, SOLIDWORKS 2025 SP5 (33.5.0, 한국어 UI), Python 3.14.7, `cadquery-ocp` 7.9.3.1.1, MCP Python SDK 1.30.0.
모두 새 문서와 임시 폴더에서 했음. 이전 버전은 커밋 7a3ad91(v3)이고, 두 버전 모두 서버를 따로 띄워 stdio로 같은 도구를 같은 순서로 부름.

### 동작

- `python -m solidworks_mcp.native_check`: **30/30 OK**. 상수 16개가 설치된 `swconst.tlb`와 같음. 부품 10종의 스케치가 모두 완전 구속이고
  부피·외곽·바디 수가 가설계와 같음. 전역 변수를 바꾸면 형상이 따라옴. 버전 저장·비교·값 되돌리기·롤백 막대·사본, 도면(뷰, 공차와 번호, 근거표, PDF).
- 네이티브 도구를 하나씩 불러 결과 형상까지 본 62항목: 이전 버전 44개, 새 버전 **62개** OK. 이전 버전에서 실패한 것은 `create_new_part`,
  `create_new_assembly`, `fillet_edges`, `chamfer_edges`, 제자리 저장(`save_document`, `close_document(save)`), `.iges` 내보내기와 그 뒤의 단계.
- 가설계 → 만들기 → 비교 → 버전 저장·되돌리기 → 도면을 서버를 거쳐 한 번에 실행. 45초가 넘는 호출은 `[RUNNING]`과 `job_result`로 이어지고,
  서버를 하나 더 띄우면 `[BUSY]`로 기다림.

### 속도

같은 PC, 같은 모델, 두 번씩 잰 값(초).

| 작업 | 이전 | 새 버전 |
|---|---|---|
| `verify_model`: 구멍 1,000개 판 (면 1,006개, 모서리 2,012개) | 143.0 / 145.5 | 0.29 / 0.32 |
| `verify_model`: 부품 100개 어셈블리 | 119.2 / 119.2 | 1.7 / 1.8 |
| `verify_model`: 피처 13개 파트 | 4.2 / 4.5 | 0.23 / 0.21 |
| `model_report` | 1.6 / 1.6 | 0.08 / 0.07 |
| 모델링 스크립트 (피처 13개) | 9.0 / 9.1 | 4.0 / 3.8 |
| `render_views` 4방향 | 3.8 / 4.0 | 1.7 / 1.8 |
| `create_gear` (평기어, 이 20개) | 5.5 / 5.4 | 2.3 / 2.2 |
| API 호출 한 번 (ms) | 10.7 / 11.1 | 0.45 / 0.27 |
| 위 순서 전체 | 296 / 298 | 15 / 15 |

빨라진 이유: `sw.CommandInProgress`로 호출 사이의 대기 작업을 멈춤(호출당 13~20 ms → 약 0.3 ms), 스크립트가 도는 동안 뷰와 피처 트리를
끝에 한 번만 그림, `verify_model`이 면·모서리를 하나씩 읽지 않음, 그림을 찍는 동안 화면 맞춤 애니메이션(0.5초)을 끔.
`CommandInProgress`는 켠 횟수만큼 꺼야 하는 값이라, 도구가 끝날 때마다 남은 것까지 모두 끔.

### 스케치 좌표

SolidWorks API로 그린 점은 화면에서 가까운 점·사분점·선에 달라붙음(오류 없음). 60 × 41 mm 윤곽과 작은 원 4개를 그려 좌표를 다시 읽음.

| 화면에 맞춰 둔 판 | 이전 버전 | 새 버전 |
|---|---|---|
| 100 × 60 mm | 원 1개가 0.3 mm 어긋남 | 모두 제자리 |
| 500 × 300 mm | 원 3개가 0.2~0.5 mm 어긋남 | 모두 제자리 |
| 2,000 × 1,000 mm | 원 1개는 0.5 mm 어긋나고, 1개는 7 mm 이상 떨어진 다른 원의 중심에 붙고, 1개는 그려지지 않음 | 모두 제자리 |

새 버전은 어떤 방식으로 불러도(`call`, `sm.CreateLine(...)`, 스크립트가 만든 함수) 데이터베이스에 바로 그림(`AddToDB`).

### 이 검증에서 고친 문제

- 도면: PDF 저장이 1을 돌려주고 뷰의 모서리가 사라짐(기본 글꼴에 한글이 없음 → 굴림). 겹치고 두 번 나오는 치수, 자리수, 구멍 깊이, 표제란.
  첫 뷰를 넣을 때 시트 척도가 바뀌어 뷰가 겹침(뷰 자동 배율을 잠시 끔).
  공차와 번호는 모델 치수에 들어 있어서 모델을 저장하지 않고 닫으면 도면에서도 사라짐 → 다른 변경이 없던 모델은 함께 저장하고, 있으면 알림.
- `cadquery`가 깔린 환경에서 `pip install -r requirements.txt`가 같은 이름의 커널 패키지를 덮어쓸 수 있었음 → 커널이 없을 때만 설치.
- 어셈블리를 만드는 스크립트를 새 파트로 잘못 보고 가설계를 요구함.
- `Dispatch()`로 연결하면 SolidWorks가 `-Embedding`으로 하나 더, 숨은 채로 켜짐(사용자가 켜는 중이어도). Standard로 켜진다는 사용자 보고가 있었음.
  이제 이미 켜진 것에만 붙고, 없으면 바탕화면에서 켜는 것처럼 Windows 셸로 켬. 꺼진 상태에서 켜 보니 15초, 프로세스 1개(부모 `explorer`),
  Premium(`GetCurrentLicenseType` = 7).

### 톱니와 2단 유성기어 감속기 (5.2.0)

- `native_check`: **32/32 OK**. 가설계의 새 단계 `teeth`(축에 붙은 평기어, 하우징 안쪽 링기어)와 `create_gear`의 스케치도 모두 완전 구속.
- 시험 모델: 25:1 (5 × 5), 모듈 1, 잇수 20/30/80, 단마다 유성기어 4개, 부품 19종 59개, Ø105 × 139 mm.
  19종 모두 첫 시도에 통과(스케치 81개 완전 구속, 부피 차이 최대 0.015%).
- 시간: 가설계 확인 44.8초, 파트 생성 116.5초, 검증·저장 9.0초, 조립·메이트·색 32.5초, 회전·간섭 검사 31.4초, 합계 3분 54초.
  파트 생성은 파트마다 약 3.2초 + 피처마다 약 0.6초(19종 회귀, r = 0.97).
- 톱니 형상 오차 Fα를 SolidWorks 모서리에서 잼: 링기어 0.003, 선기어 0.10, 유성기어 0.98 µm, `create_gear` 모듈 2 잇수 20은 0.39 µm.
  ISO 1328-1 6급 허용은 이 감속기 기어에서 10 µm.
- 메이트(기어 메이트 10개)로 입력축을 31개 자세로 돌림: 1/5, 1/25에서 벗어난 각도 0, 간섭 0. 유성기어 하나를 일부러 1° 틀면 간섭 7곳을 찾음.
- CAD 형상의 검증이고 실물 제작·측정, 유한요소 해석은 하지 않음.

### 아직 SolidWorks에서 확인하지 않은 것

어셈블리·도면 사본의 참조 바꾸기(`relink`), 실제 제품 어셈블리에서 걸리는 시간, 확정(`release`), 치수가 많은 도면의 배치(사람이 다듬어야 할 수 있음).

## 아직 검증하지 않은 범위

- 사용자 원본 부품·어셈블리의 native capture(어셈블리 components 추출 포함), 형상 수정, 어셈블리 검증.
  임시 파트 capture는 위의 Windows 실기 검증 참조.
- 원본 Walker 전체 CAD, 회사 원본 문서와 계산 코드의 재검증.
- 실제 제품의 구조·진동·피로·열·전장·센서 성능, 제조/조립/정비성, 사용자 외형 승인.
- 실제 Claude/Codex 모델이 제품 설계 한 건을 끝까지 수행하는 생성 품질 및 토큰/비용 비교.
- 일반 벡터 임베딩 검색. 현재 구현은 출처를 가진 lexical RAG임.

이 결과는 로컬 설계 시스템의 작동과 데이터/검토 규칙을 검증한 것입니다.
특정 설계가 제품 수준으로 검증·승인되었다는 의미가 아닙니다.
