"""요약 에이전트: 문서 길이에 따라 1회 요약 또는 map-reduce 요약을 수행하고 결과를 기록한다.

    짧은 문서 : 원문 ──────────────────────────→ JSON 요약
    긴 문서   : 원문 → 청크 N개 → (map) 청크별 요약 → (reduce) JSON 요약
"""
import hashlib
import json
from datetime import datetime

import pandas as pd

from .collect import append_jsonl, load_manifest
from .evaluate import compression, number_precision
from .llm import FATAL_ERRORS, call_llm, check_available
from .schema import JSON_EXAMPLE, parse_summary

SYSTEM = "당신은 한국 금융기관(한국은행, 금융감독원) 보고서를 분석하는 금융 전문 애널리스트입니다."

FINAL_PROMPT = """다음 {kind}을(를) 읽고 아래 JSON 형식으로만 답하세요. JSON 외의 텍스트는 쓰지 마세요.

규칙:
- summary: 핵심 내용 3~5문장, 한국어
- key_figures: 본문에 실제로 나온 수치만 (추정 금지)
- tone: 통화·감독 기조의 방향. -1(완화·낙관) ~ +1(긴축·경계), 중립은 0
- risk_topics: 언급된 리스크 주제 (짧은 명사)

형식 예시:
{example}

[기관] {institution}
[제목] {title}
[날짜] {date}

{text}"""

CHUNK_PROMPT = """다음은 금융 보고서의 일부입니다. 핵심 내용과 수치를 빠짐없이 5줄 이내 bullet로 요약하세요.

{text}"""


def split_chunks(text: str, size: int) -> list[str]:
    """문단 경계를 유지하며 size 글자 이하로 자른다."""
    chunks, current = [], ""
    for para in text.split("\n\n"):
        if current and len(current) + len(para) > size:
            chunks.append(current)
            current = ""
        current += para + "\n\n"
    return chunks + [current] if current.strip() else chunks


def merge_metrics(calls: list[dict]) -> dict:
    """한 문서에 대한 여러 번의 호출(map-reduce) 측정값을 하나로 합친다."""
    def total(key):
        vals = [c[key] for c in calls]
        return None if None in vals else round(sum(vals), 6)

    def mean(key):
        vals = [c[key] for c in calls if c[key] is not None]
        return round(sum(vals) / len(vals), 1) if vals else None

    def peak(key):
        vals = [c[key] for c in calls if c[key] is not None]
        return max(vals) if vals else None

    latency = total("latency_s")
    out_tokens = total("output_tokens")
    return {
        "n_calls": len(calls), "truncated": any(c["truncated"] for c in calls), "latency_s": latency,
        "input_tokens": total("input_tokens"), "output_tokens": out_tokens,
        "output_tok_per_s": round(out_tokens / latency, 1) if latency else None,
        "cost_usd": total("cost_usd"), "energy_wh": total("energy_wh"),
        "cpu_avg_pct": mean("cpu_avg_pct"), "gpu_avg_pct": mean("gpu_avg_pct"),
        "power_avg_w": mean("power_avg_w"),
        "ram_peak_mb": peak("ram_peak_mb"), "vram_peak_mb": peak("vram_peak_mb"),
    }


def _mock_json(doc_id: str, model: str) -> str:
    """--mock 실행용 가짜 응답. 시계열 단계도 점검할 수 있도록 tone을 문서·모델별로 다르게 만든다."""
    h = int(hashlib.md5(f"{doc_id}{model}".encode()).hexdigest(), 16)
    data = json.loads(JSON_EXAMPLE)
    data["tone"] = round((h % 200) / 100 - 1, 2)
    data["risk_topics"] = [["가계부채", "환율", "부동산PF", "물가"][h % 4]]
    return json.dumps(data, ensure_ascii=False)


def _messages(user_prompt: str) -> list[dict]:
    """OpenAI API용 메시지 포맷. system + user만 사용한다. 이전 대화 기록은 전달하지 않는다."""
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user_prompt}]


def summarize_document(spec, meta: dict, text: str, settings: dict, pricing: dict, mock: bool):
    """문서 1건 요약 → (최종 응답 텍스트, 호출별 측정값 리스트)"""
    calls, kind = [], "보고서"
    chunks = split_chunks(text, settings["chunk_chars"])
    if len(chunks) > 1:  # map: 청크별 요약 후 이어붙여 reduce 입력으로 사용
        partials = []
        for chunk in chunks:
            reply, m = call_llm(spec, _messages(CHUNK_PROMPT.format(text=chunk)), settings, pricing,
                                mock_response="- (mock) 부분 요약" if mock else None)
            partials.append(reply)
            calls.append(m)
        text, kind = "\n\n".join(partials), "보고서의 부분 요약 모음"

    prompt = FINAL_PROMPT.format(kind=kind, example=JSON_EXAMPLE, text=text, **meta)
    reply, m = call_llm(spec, _messages(prompt), settings, pricing,
                        mock_response=_mock_json(meta["doc_id"], spec.name) if mock else None)
    calls.append(m)
    return reply, calls


def evaluate_one(spec, meta: dict, source: str, trial: int, run_id: str, mock: bool, cfg) -> tuple[dict, dict]:
    """문서 1건 × 모델 1개 × 1회 실행 → (runs.csv 행, summaries.jsonl 레코드)"""
    reply, calls = summarize_document(spec, meta, source, cfg.summarize, cfg.pricing, mock)
    parsed = parse_summary(reply)
    # 수치 정확도는 사실 서술 부분만 대상으로 한다 (tone 같은 모델의 판단값은 원문에 없으므로 제외)
    summary_text = parsed.factual_text() if parsed else reply
    keys = {"run_id": run_id, "model": spec.name, "doc_id": meta["doc_id"],
            "institution": meta["institution"], "date": meta["date"], "trial": trial}
    row = {
        **keys, "source_chars": len(source), "json_valid": parsed is not None,
        "number_precision": number_precision(summary_text, source),
        "compression": compression(summary_text, source),
        **merge_metrics(calls),
    }
    record = {**keys, "title": meta["title"],
              "result": parsed.model_dump() if parsed else None,
              "raw": None if parsed else reply}  # JSON 파싱 실패 시 원문 응답 보관
    return row, record


def _run_model(spec, docs: list[dict], run_id: str, mock: bool, cfg) -> list[dict]:
    """모델 1개로 모든 문서 × 반복 실행. 결과는 한 건씩 바로 파일에 추가해 중간에 멈춰도 남는다."""
    runs_csv, rows = cfg.results_dir / "runs.csv", []
    for meta in docs:
        source = (cfg.parsed_dir / f"{meta['doc_id']}.md").read_text(encoding="utf-8")
        for trial in range(cfg.summarize["trials"]):
            try:
                row, record = evaluate_one(spec, meta, source, trial, run_id, mock, cfg)
            except FATAL_ERRORS as e:  # 인증·권한·모델 없음·결제 문제: 이후 문서도 모두 실패하므로 중단
                print(f"[stop] {spec.name}: {type(e).__name__} → 이 모델 실행 중단 ({e.message[:100]})")
                return rows
            except Exception as e:  # 한 건 실패가 전체 실험을 멈추지 않도록
                print(f"[error] {spec.name} / {meta['doc_id']}: {type(e).__name__}: {e}")
                continue

            pd.DataFrame([row]).to_csv(runs_csv, mode="a", header=not runs_csv.exists(),
                                       index=False, encoding="utf-8-sig")
            append_jsonl(cfg.results_dir / "summaries.jsonl", record)
            rows.append(row)
            print(f"[done] {spec.name:30s} {meta['doc_id']:16s} {row['latency_s']:6.1f}s  "
                  f"tok {row['input_tokens']}/{row['output_tokens']}  "
                  f"json={'OK' if row['json_valid'] else 'FAIL'}"
                  f"{'  ⚠ 출력 한도 도달(max_tokens)' if row['truncated'] else ''}")
    return rows


def run_benchmark(cfg, model_filter: list[str] | None, limit: int | None, mock: bool) -> pd.DataFrame:
    """모델 × 문서 × 반복 실행 후 이번 실행의 결과를 DataFrame으로 반환한다."""
    docs = [m for m in load_manifest(cfg.manifest_path).values()
            if (cfg.parsed_dir / f"{m['doc_id']}.md").exists()]
    docs = sorted(docs, key=lambda m: m["date"])[:limit]
    if not docs:
        raise SystemExit("요약할 문서가 없습니다. collect, parse를 먼저 실행하세요.")

    run_id = datetime.now().strftime("%Y%m%d-%H%M%S")
    cfg.results_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    # 모델을 바깥 루프로 둔다: 로컬 모델을 GPU에 한 번만 올리고 문서를 연속 처리하기 위함
    for spec in cfg.models:
        if model_filter and spec.name not in model_filter:
            continue
        # 사전 점검: 키·모델 확인 + 짧은 실호출. 로컬 모델은 이 호출로 GPU 로딩(warm-up)이 끝나
        # 첫 문서의 측정값에 모델 로딩 시간이 섞이지 않는다.
        if not mock and (reason := check_available(spec, cfg.summarize)):
            print(f"[skip] {spec.name}: {reason}")
            continue
        rows += _run_model(spec, docs, run_id, mock, cfg)
    return pd.DataFrame(rows)
