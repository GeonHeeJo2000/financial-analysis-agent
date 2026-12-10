"""금융 보고서 요약 PoC 실행 진입점.

    python main.py collect --source bok fss --limit 3   # 보도자료 PDF 수집
    python main.py parse                                 # PDF → Markdown
    python main.py summarize                             # 모델별 요약 + 리소스 측정
    python main.py summarize --mock                      # API 키 없이 파이프라인 점검 (results/mock/에 저장)
    python main.py report                                # 모델별 측정 결과 비교표
    python main.py timeseries                            # 시계열 분석
    python main.py check [--deep]                        # 키 유효성·모델 권한 확인 (--deep: 실호출)
"""
import argparse

import pandas as pd

from finsum.config import load_config


def cmd_collect(cfg, args):
    from finsum.collect import collect
    saved = collect(cfg, args.source, args.pages, args.limit)
    print(f"새로 받은 문서: {len(saved)}건 → {cfg.raw_dir}")


def cmd_parse(cfg, args):
    from finsum.parse import parse_all
    print(f"변환한 문서: {parse_all(cfg, force=args.force)}건 → {cfg.parsed_dir}")


def cmd_summarize(cfg, args):
    from finsum.summarize import run_benchmark
    df = run_benchmark(cfg, args.models, args.limit, args.mock)
    print(f"\n기록 {len(df)}건 → {cfg.results_dir / 'runs.csv'}")


def cmd_report(cfg, args):
    """runs.csv를 모델별로 집계해 비교표를 출력한다."""
    path = cfg.results_dir / "runs.csv"
    if not path.exists():
        raise SystemExit(f"{path}가 없습니다. summarize를 먼저 실행하세요.")
    runs = pd.read_csv(path)
    if args.run_id:
        runs = runs[runs["run_id"] == args.run_id]
    table = runs.groupby("model").agg(
        docs=("doc_id", "nunique"), runs=("doc_id", "size"),
        json_valid=("json_valid", "mean"), truncated=("truncated", "mean"),
        number_precision=("number_precision", "mean"),
        latency_s=("latency_s", "mean"), latency_std=("latency_s", "std"),
        input_tokens=("input_tokens", "mean"), output_tokens=("output_tokens", "mean"),
        output_tok_per_s=("output_tok_per_s", "mean"), cost_usd=("cost_usd", "mean"),
        energy_wh=("energy_wh", "mean"), vram_peak_mb=("vram_peak_mb", "max"),
        gpu_avg_pct=("gpu_avg_pct", "mean"), cpu_avg_pct=("cpu_avg_pct", "mean"),
    )
    # 한국어는 토크나이저마다 토큰 수 차이가 커서 '원문 1,000자당 입력 토큰'으로 정규화
    table["tokens_per_1k_chars"] = (runs.groupby("model")["input_tokens"].sum()
                                    / runs.groupby("model")["source_chars"].sum() * 1000)
    pd.set_option("display.width", 250)
    print(table.round(3).T.to_string())


def cmd_timeseries(cfg, args):
    from finsum.timeseries import analyze
    analyze(cfg)


def cmd_check(cfg, args):
    """기본: 키 유효성·모델 접근 권한 확인(무료). --deep: 짧은 실제 생성 요청까지 수행."""
    from finsum.llm import check_available
    for spec in cfg.models:
        reason = check_available(spec, cfg.summarize if args.deep else None)
        print(f"{'OK  ' if reason is None else 'FAIL'} {spec.name:32s} {reason or ''}")


def main():
    parser = argparse.ArgumentParser(description="금융 보고서 요약 PoC")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("collect", help="한국은행/금감원 보도자료 PDF 수집")
    p.add_argument("--source", nargs="+", choices=["bok", "fss"], default=["bok", "fss"])
    p.add_argument("--pages", type=int, default=1, help="목록 페이지 수 (1페이지 ≈ 10건)")
    p.add_argument("--limit", type=int, default=5, help="기관별 최대 다운로드 수")
    p.set_defaults(func=cmd_collect)

    p = sub.add_parser("parse", help="PDF → Markdown")
    p.add_argument("--force", action="store_true", help="이미 변환한 문서도 다시 변환")
    p.set_defaults(func=cmd_parse)

    # --mock: 가짜 응답으로 점검. 결과는 results/mock/에 따로 저장해 실제 실험 결과와 섞이지 않게 한다
    mock_help = "실제 API 호출 없이 가짜 응답으로 점검 (results/mock/ 사용)"

    p = sub.add_parser("summarize", help="모델별 요약 + 리소스 측정")
    p.add_argument("--models", nargs="+", help="config.yaml 중 일부 모델만 실행")
    p.add_argument("--limit", type=int, help="문서 수 제한")
    p.add_argument("--mock", action="store_true", help=mock_help)
    p.set_defaults(func=cmd_summarize)

    p = sub.add_parser("report", help="모델별 측정 결과 비교표")
    p.add_argument("--run-id", help="특정 실행만 집계")
    p.add_argument("--mock", action="store_true", help=mock_help)
    p.set_defaults(func=cmd_report)

    p = sub.add_parser("timeseries", help="요약 결과 시계열 분석")
    p.add_argument("--mock", action="store_true", help=mock_help)
    p.set_defaults(func=cmd_timeseries)

    p = sub.add_parser("check", help="모델별 사용 가능 여부 확인 (키 유효성·모델 권한)")
    p.add_argument("--deep", action="store_true",
                   help="짧은 실제 생성 요청까지 보내 크레딧·한도 문제도 확인 (상용 모델은 소량 과금)")
    p.set_defaults(func=cmd_check)

    args = parser.parse_args()
    cfg = load_config()
    if getattr(args, "mock", False):
        cfg.results_dir = cfg.results_dir / "mock"
    args.func(cfg, args)


if __name__ == "__main__":
    main()
