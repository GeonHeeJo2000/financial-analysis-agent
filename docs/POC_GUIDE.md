# 금융 보고서 요약 AI 에이전트 PoC 가이드

한국은행·금융감독원 보도자료를 수집해 여러 LLM(상용 + 오픈소스)으로 요약하고,
**요약 품질·토큰·지연·비용·GPU/CPU/메모리·전력**을 같은 기준으로 측정한 뒤,
쌓인 요약을 **시계열**로 분석하는 전체 흐름을 빠르게 돌려보기 위한 PoC입니다.

---

## 1. 빠른 시작

```bash
cd ~/analysis_ai_agent
source .venv/bin/activate
pip install -r requirements.txt          # (이미 설치됨)

# 1) .env에 API 키 입력 (비어 있는 공급자의 모델은 자동으로 건너뜀)
# 2) 로컬 모델을 쓰려면 Ollama 설치 + 모델 다운로드 (아래 2장 참고)

python main.py check                      # 키 유효성·모델 접근 권한 확인 (무료)
python main.py check --deep               # + 짧은 실제 생성 요청 (크레딧·한도 문제까지 확인)
python main.py collect --limit 5          # 한은·금감원 보도자료 PDF 각 5건 수집
python main.py parse                      # PDF → Markdown
python main.py summarize                  # 사용 가능한 모든 모델로 요약 + 측정
python main.py report                     # 모델별 비교표
python main.py timeseries                 # 시계열 분석
```

API 키나 Ollama 없이 **파이프라인 전체를 점검**하려면 `--mock`을 붙입니다.
mock 모드는 LiteLLM의 `mock_response` 기능으로 가짜 응답을 받아 나머지 단계(파싱·평가·기록·시계열)를 모두 실행하며,
결과는 `results/mock/`에 따로 저장되어 실제 실험 결과와 섞이지 않습니다.

```bash
python main.py summarize --mock
python main.py report --mock
python main.py timeseries --mock
```

---

## 2. 준비물: API 키와 로컬 모델

### 2.1 `.env` 항목

| 변수 | 필요한 경우 | 발급처 | 비고 |
|---|---|---|---|
| `ANTHROPIC_API_KEY` | Claude 모델 사용 시 | https://console.anthropic.com | 유료(선불 크레딧) |
| `OPENAI_API_KEY` | GPT 모델 사용 시 | https://platform.openai.com | 유료 |
| `ECOS_API_KEY` | 시계열 분석에서 기준금리 등 통계를 붙일 때 | https://ecos.bok.or.kr/api | 무료. 비워두면 `sample` 키로 **최대 10건**만 조회 |
| `OLLAMA_API_BASE` | 로컬 모델 사용 시 | (설치만 하면 됨) | 기본값 `http://localhost:11434` |

**API 키가 필요 없는 것**
- 한국은행·금감원 보도자료 수집: 게시판 HTML을 직접 파싱합니다 ([finsum/collect.py](../finsum/collect.py)).
- 로컬 Ollama 모델: 내 PC에서 도는 서버라 인증이 없습니다.

> 정정: 이전에 "금감원 보도자료는 API가 없다"고 안내했는데, 금감원은 **보도자료 Open API**를 제공합니다
> (금감원 홈페이지 하단 *Open API* 메뉴 → `보도자료 API`, 별도 인증키 신청 필요).
> 이 PoC는 키 없이 바로 돌릴 수 있도록 게시판 파싱 방식을 썼으며, 장기 운영 시에는 공식 API로 바꾸는 것이 안정적입니다.

### 2.2 Ollama (로컬 오픈소스 모델)

```bash
curl -fsSL https://ollama.com/install.sh | sh   # sudo 권한 필요
ollama pull qwen3.5:9b
ollama pull gemma4:12b
python main.py check                            # OK로 바뀌는지 확인
```

- 이 PC의 GPU는 RTX 5060 Ti 16GB입니다. 9B~12B 모델의 기본(4bit 양자화) 버전이 적당합니다.
- 모델 목록: https://ollama.com/library/qwen3.5 , https://ollama.com/library/gemma4

---

## 3. 전체 구조

```
analysis_ai_agent/
├── .env                  # API 키 (git 제외)
├── config.yaml           # 비교할 모델 목록, 요약 설정
├── main.py               # CLI 진입점 (collect / parse / summarize / report / timeseries / check)
├── requirements.txt
├── finsum/
│   ├── config.py         # config.yaml + .env 로딩
│   ├── collect.py        # 한은·금감원 PDF 수집, ECOS API
│   ├── parse.py          # PDF → Markdown
│   ├── schema.py         # 요약 JSON 스키마(Pydantic) + 응답 파싱
│   ├── llm.py            # LiteLLM 호출 + 토큰/지연/비용 측정
│   ├── monitor.py        # GPU/CPU/RAM/전력 백그라운드 측정
│   ├── summarize.py      # 요약 에이전트(map-reduce) + 실험 루프
│   ├── evaluate.py       # 참조 요약 없이 쓰는 평가 지표
│   └── timeseries.py     # 요약 → 시계열 패널 → 분석
├── data/                 # (자동 생성, git 제외)
│   ├── raw/manifest.jsonl, raw/bok/*.pdf, raw/fss/*.pdf
│   └── parsed/{doc_id}.md
└── results/              # (자동 생성, git 제외)
    ├── runs.csv          # 실행 1건 = 1행 (측정값)
    ├── summaries.jsonl   # 요약 결과 원본
    ├── timeseries/*.csv
    └── mock/             # --mock 실행 결과
```

### 데이터 흐름

```
[collect]  한국은행 listCont.do ─┐
           금감원 list.do ───────┴→ PDF → data/raw/{bok,fss}/  + manifest.jsonl(메타데이터)
[parse]    pymupdf4llm → data/parsed/{doc_id}.md
[summarize]
   for 모델 in config.yaml:                         ← 모델이 바깥 루프 (로컬 모델을 GPU에 한 번만 로드)
       사용 가능 확인(check_available) → 로컬이면 warm-up
       for 문서, for 반복(trials):
           짧은 문서: 1회 호출 → JSON
           긴 문서:   청크별 요약(map) → 통합 요약(reduce) → JSON
           ResourceMonitor로 호출 동안 GPU/CPU/RAM/전력 샘플링
           JSON 검증(Pydantic) + 수치 정확도 평가
           → runs.csv / summaries.jsonl에 즉시 추가
[report]     runs.csv를 모델별로 집계
[timeseries] summaries.jsonl → 월×모델 tone, 모델 간 일관성, 리스크 토픽 빈도, + ECOS 기준금리
```

---

## 4. 모듈별 설명

### 4.1 `config.yaml`과 모델 선택 원리 — [finsum/config.py](../finsum/config.py)

```yaml
models:
  - name: anthropic/claude-sonnet-5-5
  - name: openai/gpt-6.1-terra
  - name: ollama_chat/qwen3.5:9b
    params: {num_ctx: 16384, temperature: 0}
```

- `name`은 **LiteLLM 모델 문자열**입니다. `/` 앞이 공급자, 뒤가 모델명입니다.
  LiteLLM은 접두어를 보고 어느 API로 보낼지 결정합니다
  (`anthropic/` → Anthropic API, `openai/` → OpenAI API, `ollama_chat/` → 로컬 Ollama 서버).
- `params`는 `litellm.completion()`에 그대로 전달됩니다.
  - `num_ctx`: Ollama의 기본 컨텍스트 길이가 작아서 설정하지 않으면 **긴 보고서가 경고 없이 잘립니다.**
  - `temperature`: **최신 Claude(5.5)·GPT(6.x)는 `temperature=0`을 거부합니다**
    (PoC 검증 중 `UnsupportedParamsError`로 확인). 그래서 전역 설정에서 빼고 모델별로만 지정합니다.
    상용 모델은 기본값으로 두고 `trials`를 3 이상으로 늘려 출력 편차를 측정하는 것을 권장합니다.
- 모델을 추가·삭제하려면 이 목록만 고치면 되고, 일부만 돌리려면 `--models`를 씁니다.
  ```bash
  python main.py summarize --models ollama_chat/qwen3.5:9b anthropic/claude-haiku-5-5
  ```

### 4.2 수집 — [finsum/collect.py](../finsum/collect.py)

| 함수 | 동작 |
|---|---|
| [`list_bok`](../finsum/collect.py#L44) | 한국은행 보도자료 목록은 JS로 불러오는 `listCont.do`를 직접 호출해 `li.bbsRowCls`를 읽고, 각 글의 상세 페이지에서 `/fileSrc/...pdf` 링크를 찾습니다. |
| [`list_fss`](../finsum/collect.py#L75) | 금감원 목록 표(`table tr`)에 첨부파일 링크가 함께 있어 상세 페이지 없이 PDF 링크를 얻습니다. HWP만 있는 글은 제외합니다. |
| [`collect`](../finsum/collect.py#L112) | PDF를 `data/raw/{bok,fss}/{날짜}_{doc_id}.pdf`로 저장하고 `manifest.jsonl`에 메타데이터(기관·제목·날짜·부서·URL)를 추가합니다. 이미 받은 문서(`doc_id`)는 건너뜁니다. |
| [`fetch_ecos`](../finsum/collect.py#L140) | ECOS `StatisticSearch` API. 예: 기준금리 = 통계표 `722Y001`, 항목 `0101000`, 월별(`M`). |

- 요청 사이에 `delay_sec`(기본 1초)만큼 쉬어 서버 부담을 줄입니다.
- 사이트 HTML 구조가 바뀌면 CSS 선택자(`li.bbsRowCls`, `td.title a`, `ul.list-board-attach-file a`)만 고치면 됩니다.
- 다른 게시판(예: 한은 *통화정책방향*, *금융안정보고서*)을 쓰려면 `config.yaml`의 `bok_menu_no`를 해당 게시판의 `menuNo`로 바꿉니다(브라우저 주소창에서 확인).
- **직접 받은 PDF**도 `data/raw/<폴더명>/YYYY-MM-DD_이름.pdf`로 넣으면 `parse` 단계에서 자동 등록됩니다(날짜는 파일명에서 추정).

### 4.3 파싱 — [finsum/parse.py](../finsum/parse.py)

- [pymupdf4llm](https://github.com/pymupdf/pymupdf4llm)으로 PDF를 Markdown으로 변환합니다(표는 Markdown 표로 변환).
- 기관 보도자료는 텍스트 PDF라 `use_ocr=False`로 OCR을 끕니다. 스캔본을 다룰 때만 켜면 됩니다.
- **알려진 한계**: 일부 PDF에서 한글 띄어쓰기가 사라집니다(예: `개최하여최근의물가상황과`).
  LLM 요약에는 큰 문제가 없지만, ROUGE처럼 단어 단위로 비교하는 지표를 쓸 때는 형태소 분석기(Kiwi)로 토큰화해야 합니다.
  표 구조가 중요해지면 [docling](https://github.com/docling-project/docling)이나 Upstage Document Parse를 대안으로 검토합니다.

### 4.4 요약 스키마 — [finsum/schema.py](../finsum/schema.py)

```python
class ReportSummary(BaseModel):
    summary: str               # 3~5문장 요약
    key_points: list[str]      # 핵심 포인트
    key_figures: list[KeyFigure]  # {"name": "기준금리", "value": 2.5, "unit": "%"}
    tone: float                # -1(완화·낙관) ~ +1(긴축·경계)
    risk_topics: list[str]     # "가계부채", "환율" ...
```

- 자유 텍스트 요약만 쌓으면 나중에 시계열로 수치화하기 어렵습니다. 그래서 **어조·수치·토픽을 처음부터 구조화된 필드로** 받습니다.
- [`parse_summary`](../finsum/schema.py#L41)는 모델 응답에서 `<think>...</think>`(추론 모델의 사고 과정)와 ```` ```json ```` 코드 블록을 걷어내고 JSON을 찾아 Pydantic으로 검증합니다.
  검증 실패(필드 누락, tone 범위 초과 등)면 `None` → `json_valid=False`로 기록되고, 원문 응답은 `summaries.jsonl`의 `raw`에 남습니다.
- 공급자별 "구조화 출력" 기능(Anthropic tool use, OpenAI `response_format`, Ollama `format`)을 쓰지 않고 프롬프트 + 검증 방식을 택한 이유:
  **모든 모델을 같은 조건으로 비교**하고, "모델이 형식을 얼마나 잘 지키는가"(`json_valid`) 자체를 지표로 쓰기 위해서입니다.

### 4.5 LLM 호출 — [finsum/llm.py](../finsum/llm.py)

[LiteLLM](https://github.com/BerriAI/litellm)은 **LLM을 내장한 라이브러리가 아니라**, 여러 공급자의 API를 같은 함수로 부르게 해주는 어댑터입니다.

```
litellm.completion(model="anthropic/claude-haiku-5-5", messages=...)
  → 환경변수 ANTHROPIC_API_KEY로 api.anthropic.com 호출
  → 응답을 OpenAI 형식으로 통일 (response.choices[0].message.content, response.usage.prompt_tokens ...)

litellm.completion(model="ollama_chat/qwen3.5:9b", api_base="http://localhost:11434", ...)
  → 내 PC의 Ollama 서버 호출
```

| 함수 | 동작 |
|---|---|
| `check_available` | 모델을 쓸 수 있는지 2단계로 확인 (아래 4.5.1) |
| [`call_llm`](../finsum/llm.py#L50) | `ResourceMonitor`로 감싼 채 1회 호출 → 응답 텍스트 + 측정값(지연, 입력/출력 토큰, 초당 출력 토큰, 비용, 리소스) |
| [`_cost_usd`](../finsum/llm.py#L36) | ① `config.yaml`의 `pricing` → ② LiteLLM 내장 가격표 순으로 계산. 둘 다 없으면 **0이 아니라 `None`**(빈 값)으로 기록해 결과 왜곡을 막음. Ollama는 0 |

#### 4.5.1 모델 사용 가능 여부 검증

키가 "적혀 있는지"가 아니라 **실제로 쓸 수 있는지**를 확인합니다.

| 단계 | 방법 | 잡아내는 문제 | 비용 |
|---|---|---|---|
| 1단계 (항상) | 상용: 공급자의 *모델 조회 API* (`GET /v1/models/{모델명}`) 호출<br>로컬: Ollama `/api/tags` 조회 | 키 없음·잘못된 키(401), 모델 권한 없음(403), 모델명 오타·미지원(404), Ollama 서버 꺼짐, 모델 미설치 | 무료 (토큰 소모 없음) |
| 2단계 (`check --deep`, `summarize` 시작 시) | 짧은 실제 생성 요청 (`max_tokens=16`) | **크레딧 부족**, 사용 한도, 파라미터 미지원(예: temperature=0 거부) 등 실제로 생성해 봐야만 드러나는 문제 | 상용 모델은 수십 토큰 |

- 1단계만으로는 부족한 실제 사례: 이 PoC의 OpenAI 키는 1단계(모델 조회)를 통과했지만, 2단계에서
  `RateLimitError: You have no credits remaining`으로 실패했습니다. 키는 유효하지만 크레딧이 없는 상태였습니다.
- `summarize`는 모델마다 시작 전에 1·2단계를 모두 수행하고, 실패한 모델은 이유를 출력하고 건너뜁니다.
  로컬 모델은 이 2단계 호출이 GPU에 모델을 올리는 warm-up도 겸하므로, 첫 문서의 측정값에 로딩 시간이 섞이지 않습니다.
- 실행 도중에도 인증·권한·모델 없음·결제 오류(`AuthenticationError`, `PermissionDeniedError`, `NotFoundError`, `PaymentRequiredError`)가
  나면 이후 문서도 모두 실패하므로 그 모델만 중단합니다. 그 밖의 오류(타임아웃 등)는 해당 문서만 건너뛰고 계속합니다.

> LiteLLM 내장 가격표는 라이브러리 버전에 따라 갱신이 늦을 수 있습니다. 논문·보고서에 쓸 비용은
> 공식 가격 페이지에서 단가를 확인해 `config.yaml`의 `pricing`에 직접 적는 것을 권장합니다.

### 4.6 리소스 측정 — [finsum/monitor.py](../finsum/monitor.py)

```python
with ResourceMonitor() as mon:      # 0.2초마다 백그라운드 스레드가 샘플링
    response = litellm.completion(...)
mon.stats()  # cpu_avg_pct, ram_peak_mb, gpu_avg_pct, vram_peak_mb, power_avg_w, energy_wh
```

- GPU는 [nvidia-ml-py(pynvml)](https://pypi.org/project/nvidia-ml-py/), CPU·RAM은 [psutil](https://github.com/giampaolo/psutil)로 측정합니다.
- **시스템 전체** 사용량을 잽니다. 로컬 모델은 Ollama 서버(별도 프로세스)가 GPU를 쓰기 때문입니다.
  그래서 측정 중에는 다른 GPU 작업(브라우저 영상, 다른 학습 등)을 끄는 것이 좋습니다.
- `energy_wh = 평균 전력(W) × 시간(h)`. 이 PC(WSL2 + RTX 5060 Ti)에서 전력 값이 읽히는 것을 확인했습니다.
- 상용 API 호출 중에는 GPU가 유휴 수준으로 나옵니다. 이것 자체가 "로컬 자원 부담 없음"이라는 비교 데이터입니다.
- 더 정밀한 에너지 측정이 필요하면 [Zeus](https://github.com/ml-energy/zeus), [CodeCarbon](https://github.com/mlco2/codecarbon)을 검토합니다.

### 4.7 요약 에이전트와 실험 루프 — [finsum/summarize.py](../finsum/summarize.py)

| 함수 | 동작 |
|---|---|
| [`split_chunks`](../finsum/summarize.py#L42) | 문단(`\n\n`) 경계를 지키며 `chunk_chars`(기본 12,000자) 이하로 자름 |
| [`summarize_document`](../finsum/summarize.py#L93) | 청크가 1개면 바로 JSON 요약. 여러 개면 **map**(청크별 bullet 요약) → **reduce**(합쳐서 JSON 요약) |
| [`merge_metrics`](../finsum/summarize.py#L53) | map-reduce로 여러 번 호출한 측정값을 문서 단위로 합침(토큰·지연·비용·에너지는 합계, 사용률은 평균, VRAM·RAM은 최댓값) |
| [`_warmup`](../finsum/summarize.py#L113) | 로컬 모델은 첫 호출에 모델 로딩 시간이 섞이므로, 기록하지 않는 짧은 호출을 먼저 함 |
| [`evaluate_one`](../finsum/summarize.py#L118) | 문서 1건 × 모델 1개 × 1회 → 요약 + 평가 → `runs.csv` 행과 `summaries.jsonl` 레코드 생성 |
| [`_run_model`](../finsum/summarize.py#L138) | 한 모델로 전체 문서를 처리. **결과를 한 건씩 바로 파일에 추가**하므로 중간에 멈춰도 결과가 남음. API 키 인증 실패 시 그 모델만 중단 |
| [`run_benchmark`](../finsum/summarize.py#L163) | 모델을 바깥 루프로 돌림(로컬 모델이 GPU에 한 번만 로드되도록) |

프롬프트(`SYSTEM`, `FINAL_PROMPT`, `CHUNK_PROMPT`)는 파일 상단에 상수로 모아두었습니다. 프롬프트 실험은 이 부분만 고치면 됩니다.

### 4.8 평가 — [finsum/evaluate.py](../finsum/evaluate.py)

참조 요약(정답) 없이 바로 계산할 수 있는 지표만 넣었습니다.

| 지표 | 의미 |
|---|---|
| `json_valid` | 요구한 JSON 형식을 지켰는가 (형식 준수율) |
| `number_precision` | 요약(요약문·핵심 포인트·수치)에 나온 숫자 중 **원문에도 있는 숫자의 비율**. 금융 요약에서 가장 위험한 수치 환각을 잡는 용도. `tone`처럼 모델이 판단한 값은 제외 |
| `compression` | 요약 길이 / 원문 길이 |

**다음 단계 평가** (참조 요약 20~30건을 만든 뒤):
- ROUGE: [rouge-score](https://github.com/google-research/google-research/tree/master/rouge) + 한국어 형태소 토큰화([Kiwi](https://github.com/bab2min/kiwipiepy))
- BERTScore: https://github.com/Tiiiger/bert_score
- G-Eval (LLM-as-judge): https://github.com/nlpyang/geval , 논문 *G-Eval* (Liu et al., 2023)
- 사실 일관성: SummaC https://github.com/tingofurro/summac , AlignScore https://github.com/yuh-zha/AlignScore
- 실무형 프레임워크: DeepEval https://github.com/confident-ai/deepeval

### 4.9 시계열 분석 — [finsum/timeseries.py](../finsum/timeseries.py)

| 출력 | 내용 | 해석 |
|---|---|---|
| `tone_monthly.csv` | 월 × 모델 평균 tone, 전월 대비 변화(Δ), 한국은행 기준금리 | Δ가 큰 달 = 기조 변화 후보. 기준금리와 함께 놓고 선행·후행 관계 확인 |
| `model_agreement.csv` | 같은 문서에 매긴 tone의 모델 간 상관계수 | 낮으면 그 모델의 요약을 분석 데이터로 쓰기 어렵다는 근거 |
| `risk_topics.csv` | 월 × 리스크 토픽 언급 횟수 | 리스크 관심사의 변화 추이 |

- 시계열 분석은 **수개월~수년치 문서**가 있어야 의미가 있습니다. `collect --pages 20 --limit 200`처럼 과거 글을 넉넉히 수집하세요.
- ECOS `sample` 키는 10건까지만 돌려주므로, 실제 분석에는 무료 키를 발급받아 `.env`에 넣으세요.
- 다음 단계 도구:
  - 변화점 탐지: [ruptures](https://github.com/deepcharles/ruptures)
  - 토픽 변화: [BERTopic](https://github.com/MaartenGr/BERTopic)의 `topics_over_time`
  - 인과·분해: [statsmodels](https://www.statsmodels.org/)(Granger 인과 검정, STL 분해)
  - 한국 통화정책 어조 사전: [eKoNLPy](https://github.com/entelecheia/eKoNLPy) — LLM이 매긴 `tone`을 사전 기반 점수로 교차 검증
  - 참고 연구: *Trillion Dollar Words* (Shah et al., ACL 2023) https://github.com/gtfintechlab/fomc-hawkish-dovish

---

## 5. 결과 파일 컬럼

### `results/runs.csv` (실행 1건 = 1행)

| 컬럼 | 설명 |
|---|---|
| `run_id` | 실행 시각 (`YYYYMMDD-HHMMSS`). `report --run-id`로 특정 실행만 집계 |
| `model`, `doc_id`, `institution`, `date`, `trial` | 실험 조건 |
| `source_chars` | 원문 글자 수 |
| `json_valid`, `number_precision`, `compression` | 품질 지표 (4.8) |
| `n_calls` | LLM 호출 횟수 (map-reduce면 청크 수 + 1) |
| `truncated` | 출력이 `max_tokens`에 걸려 잘렸는지 (추론형 모델 점검용) |
| `latency_s` | 총 응답 시간(초) |
| `input_tokens`, `output_tokens` | 토큰 수 (각 모델의 토크나이저 기준) |
| `output_tok_per_s` | 초당 출력 토큰 (생성 속도) |
| `cost_usd` | API 비용. 가격을 모르면 빈 값 |
| `energy_wh`, `power_avg_w` | GPU 에너지·평균 전력 |
| `gpu_avg_pct`, `vram_peak_mb`, `cpu_avg_pct`, `ram_peak_mb` | 시스템 리소스 |

### `python main.py report`

모델별 평균을 표로 출력합니다. 추가로 **`tokens_per_1k_chars`(원문 1,000자당 입력 토큰)**를 계산합니다.
한국어는 토크나이저마다 토큰 수 차이가 커서, 토큰 수를 그대로 비교하면 공정하지 않기 때문입니다.

---

## 6. 실험할 때 주의할 점

1. **반복 측정**: `trials`를 3 이상으로 두고 평균과 표준편차(`latency_std`)를 함께 봅니다.
2. **상용 API는 GPU를 측정할 수 없습니다.** 비교 축을 둘로 나누세요.
   - 공통 축: 문서 1건당 지연·토큰·비용·품질
   - 로컬 전용 축: GPU·VRAM·전력 → 전기요금으로 환산하면 상용 API 비용과 같은 단위로 비교 가능
3. **네트워크 지연**: 상용 API의 `latency_s`에는 네트워크 왕복 시간이 포함됩니다.
4. **추론(thinking) 모델**: Qwen3.5·Gemma4는 Ollama에서 **thinking이 기본으로 켜져 있습니다.**
   실측 결과, 켠 상태에서는 사고 과정에 `max_tokens`(2,048)를 모두 써버려 **답이 빈 문자열**로 나왔습니다.
   그래서 `config.yaml`에서 `reasoning_effort: none`으로 끕니다. LiteLLM이 이 값을 Ollama의 `think: false`로 바꿔 전달합니다.
   thinking을 켠 조건도 비교하려면 `reasoning_effort`를 뺀 항목을 하나 더 추가하고 `max_tokens`를 넉넉히 주세요.
   출력이 한도에 걸려 잘린 경우는 `runs.csv`의 `truncated` 컬럼과 실행 로그의 `⚠ 출력 한도 도달`로 확인할 수 있습니다.
5. **측정 중 다른 GPU 작업 금지**: 시스템 전체 사용량을 측정하기 때문입니다.
6. **크롤링 예의**: `delay_sec`를 1초 이상 유지하고, 대량 수집 전 각 사이트의 이용약관을 확인하세요.

---

## 7. 검증 내역 (작성 시점)

| 항목 | 방법 | 결과 |
|---|---|---|
| 한국은행·금감원 수집 | 실제 사이트에서 각 2건 다운로드, 재실행 시 중복 건너뜀 | ✅ |
| PDF 파싱 | 수집한 4건 변환 (2,700~8,000자) | ✅ |
| 직접 넣은 PDF 등록 | `data/raw/manual/YYYY-MM-DD_*.pdf` → 메타데이터 자동 생성 | ✅ |
| ECOS API | `sample` 키로 2025년 기준금리 조회 | ✅ |
| 리소스 측정 | GPU 사용률·VRAM·전력·CPU·RAM 샘플링 | ✅ |
| 요약 → 평가 → 기록 → report → timeseries | 5개 모델 × 4문서 mock 실행 | ✅ |
| map-reduce 경로 | `chunk_chars=2000`으로 5개 청크 → 6회 호출 합산 | ✅ |
| 비용 계산 | LiteLLM 가격표 / `pricing` 직접 지정 모두 | ✅ |
| 잘못된 API 키 (`1234`) | 1단계에서 "API 키가 유효하지 않음"으로 걸러짐 | ✅ |
| 없는 모델명 | 1단계에서 404 / `ollama pull` 안내 | ✅ |
| 크레딧 없는 유효 키 | 1단계 통과, 2단계(`--deep`)에서 `RateLimitError: no credits`로 걸러짐 | ✅ |
| 정적 검사 | pyflakes (미사용 import·정의되지 않은 이름) | ✅ 경고 없음 |
| 로컬 모델 실제 요약 | qwen3.5:9b, gemma4:12b × 4문서: JSON 형식 준수 100%, 잘림 0건 | ✅ |
| 상용 모델 실제 요약 | Anthropic 키 미입력, OpenAI 크레딧 없음 | ⏳ 키·크레딧 준비 후 확인 필요 |

---

## 8. 참고 자료

| 분류 | 자료 |
|---|---|
| LLM 통합 | LiteLLM https://github.com/BerriAI/litellm (공급자 목록: https://docs.litellm.ai/docs/providers) |
| 로컬 LLM | Ollama https://github.com/ollama/ollama |
| PDF 파싱 | pymupdf4llm https://github.com/pymupdf/pymupdf4llm , docling https://github.com/docling-project/docling |
| 데이터 API | 한국은행 ECOS https://ecos.bok.or.kr/api , 금감원 Open API(홈페이지 하단 Open API 메뉴) |
| 에이전트 확장 | LangGraph https://github.com/langchain-ai/langgraph |
| 관측·추적 | Langfuse https://github.com/langfuse/langfuse |
| 성능 벤치마크 | LLMPerf https://github.com/ray-project/llmperf (TTFT 측정), GuideLLM https://github.com/vllm-project/guidellm |
| 요약 연구 | Chain of Density (Adams et al., 2023), ECTSum (Mukherjee et al., EMNLP 2022) https://github.com/rajdeep345/ECTSum |
| 효율성 평가 | HELM (Liang et al., 2022), ML.ENERGY Leaderboard https://ml.energy/leaderboard |

## 9. 다음 단계 제안

1. `.env`에 키 입력 + Ollama 설치 → `python main.py summarize --limit 2`로 실제 응답 확인
2. `trials: 3`, 문서 20~30건으로 본 비교 실험
3. 참조 요약 작성 → ROUGE / BERTScore / G-Eval 추가
4. 스트리밍 호출로 **TTFT(첫 토큰까지 시간)** 측정 추가
5. 과거 2~5년치 수집 → 시계열 분석에 ruptures·Granger 검정 추가
