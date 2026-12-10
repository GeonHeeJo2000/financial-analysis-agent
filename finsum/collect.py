"""한국은행·금융감독원 보도자료 PDF 수집, 한국은행 ECOS 통계 조회.

- 한국은행/금감원 보도자료: 공개 API가 없어 게시판 HTML을 파싱한다 (API 키 불필요).
- ECOS: 공식 Open API (ECOS_API_KEY, 비어 있으면 'sample' 키로 최대 10건).
"""
import json
import os
import re
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from urllib.parse import parse_qs, urljoin, urlparse

import requests
from bs4 import BeautifulSoup

HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; finsum-poc/0.1)"}
BOK_BASE = "https://www.bok.or.kr" # 한국은행
FSS_BASE = "https://www.fss.or.kr" # 금융감독은행원


@dataclass
class ReportMeta:
    doc_id: str        # 예: "bok_11067364"
    institution: str   # "한국은행" | "금융감독원"
    title: str
    date: str          # "YYYY-MM-DD"
    department: str
    pdf_url: str
    path: str = ""     # 다운로드된 로컬 경로 (data_dir 기준 상대경로)


def _get(url: str, **params) -> requests.Response:
    resp = requests.get(url, params=params or None, headers=HEADERS, timeout=30)
    resp.raise_for_status()
    return resp


def _text(node) -> str:
    return node.get_text(" ", strip=True) if node else ""


# ---------------------------------------------------------------- 한국은행
def list_bok(menu_no: int, page: int, delay: float) -> list[ReportMeta]:
    """보도자료 목록 1페이지 → 각 글의 상세 페이지에서 첫 번째 PDF 링크를 찾는다."""
    html = _get(f"{BOK_BASE}/portal/singl/newsData/listCont.do",
                menuNo=menu_no, pageIndex=page, targetDepth=3, syncMenuChekKey=1).text
    items = []
    for li in BeautifulSoup(html, "html.parser").select("li.bbsRowCls"):
        link = li.select_one("a.title")
        if not link:
            continue
        view_url = urljoin(BOK_BASE, link["href"])
        ntt_id = parse_qs(urlparse(view_url).query).get("nttId", ["?"])[0]
        # '등록일' 같은 화면낭독기용 텍스트를 제외하고 날짜만 추출
        date = re.search(r"\d{4}\.\d{2}\.\d{2}", _text(li.select_one(".date")))
        dept = li.select_one(".depart")
        if dept and dept.span:
            dept.span.extract()

        time.sleep(delay)
        detail = BeautifulSoup(_get(view_url).text, "html.parser")
        pdf = detail.select_one('a[href^="/fileSrc/"][href$=".pdf"]')
        if not pdf:
            continue  # PDF 첨부가 없는 글(공지 등)은 제외
        items.append(ReportMeta(
            doc_id=f"bok_{ntt_id}", institution="한국은행", title=_text(link),
            date=date.group().replace(".", "-") if date else "",
            department=_text(dept), pdf_url=urljoin(BOK_BASE, pdf["href"]),
        ))
    return items


# ---------------------------------------------------------------- 금융감독원
def list_fss(menu_no: int, page: int, delay: float) -> list[ReportMeta]:
    """보도자료 목록 1페이지. 목록 표에 첨부파일 링크가 함께 있어 상세 페이지 방문이 필요 없다."""
    html = _get(f"{FSS_BASE}/fss/bbs/B0000188/list.do", menuNo=menu_no, pageIndex=page).text
    items = []
    for tr in BeautifulSoup(html, "html.parser").select("table tr"):
        cells = tr.find_all("td")
        link = tr.select_one("td.title a")
        if len(cells) < 5 or not link:
            continue
        ntt_id = parse_qs(urlparse(link["href"]).query).get("nttId", ["?"])[0]
        pdf_url = next((urljoin(FSS_BASE, a["href"])
                        for a in tr.select("ul.list-board-attach-file a")
                        if _text(a).lower().endswith(".pdf")), None)
        if not pdf_url:
            continue  # HWP만 있는 글은 제외 (PoC에서는 PDF만 처리)
        items.append(ReportMeta(
            doc_id=f"fss_{ntt_id}", institution="금융감독원", title=_text(link),
            date=_text(cells[3]), department=_text(cells[2]), pdf_url=pdf_url,
        ))
    time.sleep(delay)
    return items


# ---------------------------------------------------------------- 공통
def load_manifest(path: Path) -> dict[str, dict]:
    """manifest.jsonl → {doc_id: 메타데이터}"""
    if not path.exists():
        return {}
    lines = path.read_text(encoding="utf-8").splitlines()
    return {r["doc_id"]: r for r in map(json.loads, filter(None, lines))}


def append_jsonl(path: Path, record: dict) -> None:
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def collect(cfg, sources: list[str], pages: int, limit: int) -> list[ReportMeta]:
    """목록을 조회해 PDF를 data/raw/{기관코드}/ 에 저장하고 manifest.jsonl에 메타데이터를 추가한다."""
    c = cfg.collect
    listers = {
        "bok": lambda p: list_bok(c["bok_menu_no"], p, c["delay_sec"]),
        "fss": lambda p: list_fss(c["fss_menu_no"], p, c["delay_sec"]),
    }
    manifest = load_manifest(cfg.manifest_path)
    cfg.raw_dir.mkdir(parents=True, exist_ok=True)

    saved = []
    for src in sources:
        found = [m for p in range(1, pages + 1) for m in listers[src](p)][:limit]
        print(f"[collect] {src}: PDF가 있는 글 {len(found)}건")
        for meta in found:
            if meta.doc_id in manifest:
                continue  # 이미 받은 문서
            out = cfg.raw_dir / src / f"{meta.date}_{meta.doc_id}.pdf"
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(_get(meta.pdf_url).content)
            meta.path = str(out.relative_to(cfg.data_dir))
            append_jsonl(cfg.manifest_path, asdict(meta))
            saved.append(meta)
            print(f"  + {meta.date} {meta.title[:50]}")
            time.sleep(c["delay_sec"])
    return saved


def fetch_ecos(stat_code: str, cycle: str, start: str, end: str, item_code: str):
    """ECOS 통계 조회 → [(시점, 값)]. 예: 기준금리 = ("722Y001", "M", "202401", "202412", "0101000")"""
    key = os.getenv("ECOS_API_KEY") or "sample"
    rows = 10 if key == "sample" else 10000  # sample 키는 최대 10건
    url = (f"https://ecos.bok.or.kr/api/StatisticSearch/{key}/json/kr/1/{rows}/"
           f"{stat_code}/{cycle}/{start}/{end}/{item_code}")
    body = _get(url).json()
    if "StatisticSearch" not in body:
        raise RuntimeError(f"ECOS 오류: {body}")
    return [(r["TIME"], float(r["DATA_VALUE"])) for r in body["StatisticSearch"]["row"]]
