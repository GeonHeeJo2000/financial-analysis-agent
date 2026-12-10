"""축적된 요약(summaries.jsonl)을 시계열 패널 데이터로 바꾸고 기초 분석을 수행한다.

출력 (results/timeseries/):
- tone_monthly.csv     : 월 × 모델 평균 tone (+ 전월 대비 변화, 한국은행 기준금리)
- model_agreement.csv  : 같은 문서에 대한 모델 간 tone 상관계수 (모델 간 일관성)
- risk_topics.csv      : 월 × 리스크 토픽 언급 횟수
"""
import json

import pandas as pd

from .collect import fetch_ecos


def load_summaries(cfg) -> pd.DataFrame:
    path = cfg.results_dir / "summaries.jsonl"
    if not path.exists():
        raise SystemExit("summaries.jsonl이 없습니다. summarize를 먼저 실행하세요.")
    records = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]
    rows = [{**{k: r[k] for k in ("model", "doc_id", "institution", "date", "trial")},
             "tone": r["result"]["tone"], "risk_topics": r["result"]["risk_topics"]}
            for r in records if r["result"] and r["date"]]
    if not rows:
        raise SystemExit("JSON 파싱에 성공했고 날짜가 있는 요약이 없습니다.")
    df = pd.DataFrame(rows)
    df["month"] = df["date"].str[:7]  # "2026-12"
    return df


def base_rate_by_month(months: list[str]) -> pd.Series | None:
    """ECOS에서 한국은행 기준금리(722Y001 / 0101000, 월별)를 가져온다. 실패하면 None."""
    start, end = min(months).replace("-", ""), max(months).replace("-", "")
    try:
        rows = fetch_ecos("722Y001", "M", start, end, "0101000")
    except Exception as e:
        print(f"[timeseries] ECOS 조회 실패(건너뜀): {e}")
        return None
    return pd.Series({f"{t[:4]}-{t[4:]}": v for t, v in rows}, name="base_rate")


def analyze(cfg) -> dict[str, pd.DataFrame]:
    df = load_summaries(cfg)
    out_dir = cfg.results_dir / "timeseries"
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1) 월별 평균 tone: 모델마다 하나의 시계열
    tone = df.pivot_table(index="month", columns="model", values="tone", aggfunc="mean").sort_index()
    tone_delta = tone.diff().add_suffix(" (Δ)")  # 전월 대비 변화: 큰 값이 기조 변화 후보
    monthly = tone.join(tone_delta)
    rate = base_rate_by_month(list(tone.index))
    if rate is not None:
        monthly = monthly.join(rate)

    # 2) 모델 간 일관성: 같은 문서에 매긴 tone이 얼마나 비슷한가
    per_doc = df.pivot_table(index="doc_id", columns="model", values="tone", aggfunc="mean")
    agreement = per_doc.corr() if per_doc.shape[1] > 1 else pd.DataFrame()

    # 3) 리스크 토픽 빈도
    topics = df.explode("risk_topics").dropna(subset=["risk_topics"])
    topic_counts = pd.crosstab(topics["month"], topics["risk_topics"])

    results = {"tone_monthly": monthly, "model_agreement": agreement, "risk_topics": topic_counts}
    for name, table in results.items():
        table.to_csv(out_dir / f"{name}.csv", encoding="utf-8-sig")
        print(f"\n== {name} ==\n{table.round(3).to_string() if not table.empty else '(데이터 부족)'}")
    return results
