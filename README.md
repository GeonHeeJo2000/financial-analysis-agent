# financial-analysis-agent

금융 데이터 분석을 위한 AI 에이전트입니다. 현재 단계는 한국은행·금융감독원 보도자료를 수집·요약하는 PoC입니다.
상용 LLM(Claude, GPT)과 오픈소스 LLM(Qwen, Gemma)을 같은 조건에서 실행해 **요약 품질과 시스템 자원(토큰·시간·비용·GPU·CPU·RAM·전력)**을 비교하고, 축적된 요약 결과로 시계열 분석을 수행합니다.

## 처리 흐름

```
한국은행 / 금융감독원 보도자료
   │ ① collect     PDF 다운로드 + 메타데이터 (manifest.jsonl)
   ▼
   │ ② parse       PDF → Markdown (pymupdf4llm)
   ▼
   │ ③ summarize   LiteLLM으로 모델별 요약 (긴 문서는 분할 요약 후 통합)
   │               → 구조화 JSON(요약·핵심 포인트·주요 수치·어조·리스크 주제)
   │               → 실행마다 GPU·VRAM·CPU·RAM·전력·토큰·시간·비용 측정
   ▼
   ├ ④ report      모델별 품질·속도·자원·비용 비교표
   └ ⑤ timeseries  월별 어조·리스크 주제 추이 + ECOS 기준금리 결합
```

## 구성

```
main.py              CLI (collect / parse / summarize / report / timeseries / check)
config.yaml          실험 설정 (비교할 모델 목록, 모델별 파라미터, 분할 기준 등)
.env.example         API 키 템플릿 (.env로 복사해서 사용)
finsum/
  config.py          config.yaml + .env 로드
  collect.py         보도자료 수집, ECOS API 조회
  parse.py           PDF → Markdown 변환
  schema.py          요약 JSON 스키마 (Pydantic)
  llm.py             LiteLLM 호출, 모델 사용 가능 여부 검증, 비용 계산
  monitor.py         GPU·CPU·RAM·전력 측정
  summarize.py       요약 에이전트와 실험 루프
  evaluate.py        품질 지표 (수치 일치율, 압축률)
  timeseries.py      시계열 분석
docs/
  POC_GUIDE.md       코드 상세 설명서
  PoC_status_report  진행 현황 보고서 (.md / .pdf)
```

`data/`, `results/`, `logs/`는 실행 중에 생성되며 git에 포함하지 않습니다.

## 설치

개발 환경은 Python 3.14, Ubuntu(WSL2), NVIDIA GPU입니다. GPU가 없어도 상용 모델과 `--mock` 실행은 가능합니다.

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env      # 필요한 API 키를 .env에 입력
```

| `.env` 항목 | 용도 | 비워두면 |
|---|---|---|
| `ANTHROPIC_API_KEY` | Claude 모델 | Claude 모델을 건너뜀 |
| `OPENAI_API_KEY` | GPT 모델 | GPT 모델을 건너뜀 |
| `ECOS_API_KEY` | 한국은행 ECOS 기준금리 조회 | `sample` 키로 최대 10건만 조회 |
| `OLLAMA_API_BASE` | 로컬 Ollama 서버 주소 | 기본값 `http://localhost:11434` |

로컬 오픈소스 모델은 [Ollama](https://ollama.com)를 설치한 뒤 내려받습니다.

```bash
ollama pull qwen3.5:9b
ollama pull gemma4:12b
```

## 실행

```bash
python main.py check                    # 모델별 사용 가능 여부 (키 유효성·모델 권한)
python main.py check --deep             # + 짧은 실제 호출로 크레딧·한도까지 확인

python main.py collect --pages 2 --limit 20   # 기관별 최대 20건 수집
python main.py parse                    # PDF → Markdown
python main.py summarize                # 사용 가능한 모든 모델로 요약 + 측정
python main.py summarize --models ollama_chat/qwen3.5:9b --limit 10
python main.py report                   # 모델별 비교표
python main.py timeseries               # 시계열 분석
```

API 키나 Ollama 없이 파이프라인 전체를 점검하려면 `--mock`을 붙입니다. 결과는 `results/mock/`에 따로 저장됩니다.

```bash
python main.py summarize --mock
python main.py report --mock
python main.py timeseries --mock
```

## 결과 파일

| 파일 | 내용 |
|---|---|
| `results/runs.csv` | 문서 × 모델 × 반복 1회당 1행: 시간, 토큰, 비용, 자원, 품질 지표 |
| `results/summaries.jsonl` | 모델별 구조화 요약 결과 |
| `results/timeseries/tone_monthly.csv` | 모델별 월평균 어조 + 기준금리 |
| `results/timeseries/model_agreement.csv` | 같은 문서에 대한 모델 간 어조 상관 |
| `results/timeseries/risk_topics.csv` | 월별 리스크 주제 빈도 |

## 문서

- [docs/POC_GUIDE.md](docs/POC_GUIDE.md): 모듈별 동작 원리, 모델 선택 방식, 측정 지표, 주의사항
- [docs/PoC_status_report.md](docs/PoC_status_report.md): 구조도, 데이터 현황, 요약 예시, 중간 결과
