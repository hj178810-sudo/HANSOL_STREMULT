import streamlit as st
import yfinance as yf
import pandas as pd
import plotly.graph_objects as go
from datetime import datetime, timedelta
from openai import OpenAI
import pdfplumber
import io
import requests
import xml.etree.ElementTree as ET
import html
import re
import smtplib
import os
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

st.set_page_config(page_title="국내 주식 대시보드", layout="wide")

STOCKS = {
    "삼성전자":      "005930.KS",
    "SK하이닉스":    "000660.KS",
    "LG에너지솔루션": "373220.KS",
    "삼성바이오로직스": "207940.KS",
    "현대차":        "005380.KS",
    "기아":          "000270.KS",
    "POSCO홀딩스":   "005490.KS",
    "카카오":        "035720.KS",
    "NAVER":         "035420.KS",
    "셀트리온":      "068270.KS",
}

DART_DEFAULT_API_KEY = st.secrets.get("DART_API_KEY", "")

# ── corpcode.csv 로드 ─────────────────────────────────────
@st.cache_data
def load_corp_codes():
    candidates = [
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "corpcode.csv"),
        r"C:\Users\Hansol\Desktop\corpcode.csv",
    ]
    for csv_path in candidates:
        try:
            df = pd.read_csv(csv_path, dtype=str, encoding="utf-8-sig")
            return df
        except Exception:
            continue
    return pd.DataFrame()

CORP_DF = load_corp_codes()

STOCK_CODES = {
    "삼성전자":      "005930",
    "SK하이닉스":    "000660",
    "LG에너지솔루션": "373220",
    "삼성바이오로직스": "207940",
    "현대차":        "005380",
    "기아":          "000270",
    "POSCO홀딩스":   "005490",
    "카카오":        "035720",
    "NAVER":         "035420",
    "셀트리온":      "068270",
}

def get_corp_code(stock_name):
    stock_code = STOCK_CODES.get(stock_name)
    if stock_code is None or CORP_DF.empty:
        return None
    row = CORP_DF[CORP_DF["stock_code"] == stock_code]
    return row.iloc[0]["corp_code"] if not row.empty else None

DART_REPORT_TYPES = {
    "전체": "",
    "사업보고서": "A001",
    "반기보고서": "A002",
    "분기보고서": "A003",
    "주요사항보고서": "B001",
    "발행공시": "D001",
    "지분공시": "E001",
    "기타공시": "F001",
}

SMTP_PROVIDERS = {
    "Gmail":   ("smtp.gmail.com", 587),
    "Naver":   ("smtp.naver.com", 587),
    "Kakao":   ("smtp.kakao.com", 587),
    "Outlook": ("smtp.office365.com", 587),
}

# ── API 함수들 ────────────────────────────────────────────
@st.cache_data(ttl=300)
def load_stock_data(ticker, period):
    stock = yf.Ticker(ticker)
    hist = stock.history(period=period)
    info = stock.info
    return hist, info

@st.cache_data(ttl=600)
def fetch_naver_news(keyword, display=5):
    url = f"https://news.google.com/rss/search?q={requests.utils.quote(keyword + ' 주식')}&hl=ko&gl=KR&ceid=KR:ko"
    try:
        resp = requests.get(url, timeout=5, headers={"User-Agent": "Mozilla/5.0"})
        root = ET.fromstring(resp.content)
        items = root.findall(".//item")[:display]
        news_list = []
        for item in items:
            title = html.unescape(item.findtext("title", ""))
            link = item.findtext("link", "")
            pub_date = item.findtext("pubDate", "")
            description = html.unescape(item.findtext("description", ""))
            description = re.sub(r"<[^>]+>", "", description).strip()
            news_list.append({
                "제목": title,
                "링크": link,
                "날짜": pub_date[:16] if pub_date else "",
                "요약": description[:120] + "..." if len(description) > 120 else description,
            })
        return news_list
    except Exception:
        return []

@st.cache_data(ttl=600)
def fetch_dart_disclosures(corp_code, api_key, bgn_de, end_de, pblntf_ty="", page_count=15):
    url = "https://opendart.fss.or.kr/api/list.json"
    params = {
        "crtfc_key": api_key,
        "corp_code": corp_code,
        "bgn_de": bgn_de,
        "end_de": end_de,
        "page_no": 1,
        "page_count": page_count,
    }
    if pblntf_ty:
        params["pblntf_ty"] = pblntf_ty
    try:
        resp = requests.get(url, params=params, timeout=10)
        data = resp.json()
        if data.get("status") == "000":
            return data.get("list", [])
        return []
    except Exception:
        return []

@st.cache_data(ttl=600)
def fetch_dart_company_info(corp_code, api_key):
    url = "https://opendart.fss.or.kr/api/company.json"
    params = {"crtfc_key": api_key, "corp_code": corp_code}
    try:
        resp = requests.get(url, params=params, timeout=10)
        data = resp.json()
        if data.get("status") == "000":
            return data
        return {}
    except Exception:
        return {}

# ── 컨텍스트 빌더 ─────────────────────────────────────────
def build_stock_context(summary_list):
    lines = ["[주식 데이터]"]
    for s in summary_list:
        lines.append(
            f"- {s['종목명']}: 현재가 {s['현재가']}, 전일대비 {s['전일대비']} ({s['등락률']}), "
            f"52주 최고 {s['52주 최고']}, 52주 최저 {s['52주 최저']}, 최근 거래량 {s['거래량(최근)']}"
        )
    return "\n".join(lines)

def build_news_context(news_list, stock_name):
    if not news_list:
        return ""
    lines = [f"[{stock_name} 관련 최신 뉴스]"]
    for i, n in enumerate(news_list, 1):
        lines.append(f"{i}. {n['제목']} ({n['날짜']})\n   요약: {n['요약']}")
    return "\n".join(lines)

def build_dart_context(disclosures, stock_name):
    if not disclosures:
        return ""
    lines = [f"[{stock_name} 최근 공시 목록]"]
    for i, d in enumerate(disclosures[:10], 1):
        lines.append(
            f"{i}. [{d.get('rcept_dt','')[:10]}] "
            f"{d.get('pblntf_ty_nm','')} - {d.get('report_nm','')} "
            f"(제출: {d.get('flr_nm','')})"
        )
    return "\n".join(lines)

def build_dart_full_context(disclosures, stock_name):
    lines = [
        f"당신은 {stock_name}의 전자공시(DART) 전문 분석 AI입니다.",
        f"아래는 {stock_name}의 최근 공시 목록입니다. 이 데이터를 바탕으로 사용자 질문에 한국어로 정확하게 답변하세요.",
        "투자 권유가 아닌 공시 데이터 기반 정보 제공임을 필요 시 안내하세요.",
        "",
        f"=== {stock_name} 공시 목록 ({len(disclosures)}건) ===",
    ]
    for i, d in enumerate(disclosures, 1):
        lines.append(
            f"\n[{i}] 공시일: {d.get('rcept_dt','')[:10]}"
            f"\n    유형: {d.get('pblntf_ty_nm','')}"
            f"\n    제목: {d.get('report_nm','')}"
            f"\n    제출인: {d.get('flr_nm','')}"
            f"\n    접수번호: {d.get('rcept_no','')}"
            f"\n    DART 링크: https://dart.fss.or.kr/dsaf001/main.do?rcpNo={d.get('rcept_no','')}"
        )
    return "\n".join(lines)

def extract_pdf_text(file) -> str:
    text_parts = []
    with pdfplumber.open(io.BytesIO(file.read())) as pdf:
        for page in pdf.pages:
            text = page.extract_text()
            if text:
                text_parts.append(text)
    return "\n\n".join(text_parts)

def generate_report(client, summary_list, news_list, news_stock, period_label,
                    dart_disclosures=None, dart_stock=""):
    stock_ctx = build_stock_context(summary_list)
    news_ctx  = build_news_context(news_list, news_stock)
    dart_ctx  = build_dart_context(dart_disclosures or [], dart_stock)
    prompt = f"""다음 주식 데이터, 뉴스, 공시 정보를 바탕으로 전문적인 주식 시장 보고서를 작성해주세요.

{stock_ctx}

{news_ctx}

{dart_ctx}

보고서 형식:
1. 시장 요약 (전체 종목 동향 개요)
2. 주요 등락 종목 분석 (상위 상승/하락 종목)
3. {news_stock} 뉴스 분석 (수집된 뉴스 기반 동향)
4. 공시 정보 분석 (주요 공시 내용 및 시사점)
5. 투자 시사점 및 주의사항

조회 기간: {period_label}
작성일: {datetime.now().strftime('%Y년 %m월 %d일')}

보고서는 한국어로 작성하고, 각 섹션을 명확히 구분해주세요.
마지막에 '본 보고서는 투자 권유가 아닌 정보 제공 목적임을 안내합니다.' 문구를 포함하세요."""
    response = client.chat.completions.create(
        model="gpt-4o-mini",
        messages=[{"role": "user", "content": prompt}],
        temperature=0.5,
    )
    return response.choices[0].message.content

def report_to_html(report_text, period_label):
    paragraphs = report_text.replace("\n\n", "</p><p>").replace("\n", "<br>")
    return f"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="UTF-8">
<style>
  body {{ font-family: 'Malgun Gothic', Arial, sans-serif; max-width: 800px; margin: 0 auto; padding: 24px; color: #222; }}
  h1 {{ color: #1e3a5f; border-bottom: 2px solid #1e3a5f; padding-bottom: 8px; }}
  p {{ line-height: 1.8; }}
  .meta {{ color: #888; font-size: 13px; margin-bottom: 20px; }}
  .footer {{ margin-top: 40px; padding-top: 12px; border-top: 1px solid #ddd; color: #999; font-size: 12px; }}
</style>
</head>
<body>
<h1>📈 국내 주식 시장 보고서</h1>
<p class="meta">조회 기간: {period_label} &nbsp;|&nbsp; 작성일: {datetime.now().strftime('%Y년 %m월 %d일 %H:%M')}</p>
<p>{paragraphs}</p>
<div class="footer">본 보고서는 Yahoo Finance / Google News / OpenDART 데이터를 기반으로 AI가 자동 생성하였습니다.</div>
</body>
</html>"""

def send_email(smtp_host, smtp_port, sender, app_password, receiver, subject, html_body):
    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"]    = sender
    msg["To"]      = receiver
    msg.attach(MIMEText(html_body, "html", "utf-8"))
    with smtplib.SMTP(smtp_host, smtp_port) as server:
        server.ehlo()
        server.starttls()
        server.login(sender, app_password)
        server.sendmail(sender, receiver, msg.as_string())

# ═══════════════════════════════════════════════════════════
# UI 시작
# ═══════════════════════════════════════════════════════════
st.title("📈 국내 주식 대시보드")
st.markdown("---")

# ── 사이드바 ──────────────────────────────────────────────
st.sidebar.header("설정")
period_options = {"1개월": "1mo", "3개월": "3mo", "6개월": "6mo", "1년": "1y", "2년": "2y"}
selected_period_label = st.sidebar.selectbox("조회 기간", list(period_options.keys()), index=2)
selected_period = period_options[selected_period_label]

selected_stocks = st.sidebar.multiselect(
    "종목 선택", list(STOCKS.keys()), default=list(STOCKS.keys())[:5],
)

# ── 주가 현황 카드 ────────────────────────────────────────
st.subheader("📊 종목 현황")
all_summary = []

for name in STOCKS:
    ticker = STOCKS[name]
    try:
        hist, info = load_stock_data(ticker, selected_period)
        if not hist.empty:
            current    = hist["Close"].iloc[-1]
            prev       = hist["Close"].iloc[-2] if len(hist) > 1 else current
            change     = current - prev
            change_pct = (change / prev) * 100
            all_summary.append({
                "종목명":     name,
                "현재가":     f"{current:,.0f}원",
                "전일대비":   f"{change:+,.0f}원",
                "등락률":     f"{change_pct:+.2f}%",
                "52주 최고":  f"{hist['High'].max():,.0f}원",
                "52주 최저":  f"{hist['Low'].min():,.0f}원",
                "거래량(최근)": f"{hist['Volume'].iloc[-1]:,.0f}",
                "_change_pct": change_pct,
            })
    except Exception:
        pass

for row_start in range(0, len(all_summary), 5):
    cols = st.columns(5)
    for j, summary in enumerate(all_summary[row_start:row_start + 5]):
        with cols[j]:
            color = "🔴" if summary["_change_pct"] >= 0 else "🔵"
            st.metric(
                label=f"{color} {summary['종목명']}",
                value=summary["현재가"],
                delta=summary["등락률"],
            )

st.markdown("---")

# ── 차트 ──────────────────────────────────────────────────
if selected_stocks:
    st.subheader(f"📉 주가 차트 ({selected_period_label})")
    fig = go.Figure()
    for name in selected_stocks:
        try:
            hist, _ = load_stock_data(STOCKS[name], selected_period)
            if not hist.empty:
                fig.add_trace(go.Scatter(
                    x=hist.index, y=hist["Close"], mode="lines", name=name,
                    hovertemplate=f"{name}<br>날짜: %{{x|%Y-%m-%d}}<br>종가: %{{y:,.0f}}원<extra></extra>",
                ))
        except Exception:
            st.warning(f"{name} 데이터를 불러올 수 없습니다.")
    fig.update_layout(
        xaxis_title="날짜", yaxis_title="주가 (원)", hovermode="x unified",
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
        height=500,
    )
    st.plotly_chart(fig, use_container_width=True)

    st.subheader("📊 수익률 비교 (기간 시작 대비 %)")
    fig2 = go.Figure()
    for name in selected_stocks:
        try:
            hist, _ = load_stock_data(STOCKS[name], selected_period)
            if not hist.empty:
                norm = (hist["Close"] / hist["Close"].iloc[0] - 1) * 100
                fig2.add_trace(go.Scatter(
                    x=hist.index, y=norm, mode="lines", name=name,
                    hovertemplate=f"{name}<br>날짜: %{{x|%Y-%m-%d}}<br>수익률: %{{y:.2f}}%<extra></extra>",
                ))
        except Exception:
            pass
    fig2.add_hline(y=0, line_dash="dash", line_color="gray")
    fig2.update_layout(
        xaxis_title="날짜", yaxis_title="수익률 (%)", hovermode="x unified",
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
        height=400,
    )
    st.plotly_chart(fig2, use_container_width=True)

st.markdown("---")

# ── 요약 테이블 ───────────────────────────────────────────
st.subheader("📋 전체 종목 요약 테이블")
if all_summary:
    df_summary = pd.DataFrame([{k: v for k, v in s.items() if k != "_change_pct"} for s in all_summary])
    st.dataframe(df_summary, use_container_width=True, hide_index=True)

st.markdown("---")

# ── 기업 뉴스 ─────────────────────────────────────────────
st.subheader("📰 기업 관련 뉴스")

news_col1, news_col2 = st.columns([1, 3])
with news_col1:
    news_stock    = st.selectbox("뉴스 조회 종목", list(STOCKS.keys()), key="news_stock")
    news_count    = st.slider("기사 수", 3, 10, 5)
    refresh_news  = st.button("🔄 뉴스 새로고침")

if refresh_news:
    st.cache_data.clear()

news_items = fetch_naver_news(news_stock, news_count)
st.session_state["_news_items"] = news_items
st.session_state["_news_stock"] = news_stock

with news_col2:
    if news_items:
        for news in news_items:
            with st.expander(f"**{news['제목']}**  `{news['날짜']}`"):
                st.markdown(f"📝 {news['요약']}")
                st.markdown(f"[🔗 원문 보기]({news['링크']})")
    else:
        st.info("뉴스를 불러올 수 없습니다. 잠시 후 다시 시도해주세요.")

st.markdown("---")

# ── DART 공시 정보 ────────────────────────────────────────
st.subheader("🏛️ 기업 공시 정보 (OpenDART)")

dart_col1, dart_col2 = st.columns([1, 3])

with dart_col1:
    dart_api_key = st.text_input(
        "OpenDART API Key", type="password",
        value=DART_DEFAULT_API_KEY,
        key="dart_api_key",
        help="https://opendart.fss.or.kr 에서 무료 발급 가능",
    )
    dart_stock       = st.selectbox("조회 종목", list(STOCKS.keys()), key="dart_stock")
    dart_report_type = st.selectbox("공시 유형", list(DART_REPORT_TYPES.keys()), key="dart_report_type")
    dart_period      = st.selectbox("조회 기간", ["1개월", "3개월", "6개월", "1년"], index=1, key="dart_period")
    dart_count       = st.slider("조회 건수", 5, 30, 15, key="dart_count")
    dart_btn         = st.button("🔍 공시 조회", use_container_width=True, key="dart_btn")

with dart_col2:
    if dart_btn:
        if not dart_api_key:
            st.warning("OpenDART API Key를 입력해주세요.")
        else:
            corp_code = get_corp_code(dart_stock)
            if not corp_code:
                st.error(f"{dart_stock}의 corp_code를 찾을 수 없습니다.")
            else:
                period_days = {"1개월": 30, "3개월": 90, "6개월": 180, "1년": 365}
                end_dt = datetime.now()
                bgn_dt = end_dt - timedelta(days=period_days[dart_period])
                bgn_de = bgn_dt.strftime("%Y%m%d")
                end_de = end_dt.strftime("%Y%m%d")
                pblntf_ty = DART_REPORT_TYPES[dart_report_type]

                with st.spinner("기업 정보 불러오는 중..."):
                    company_info = fetch_dart_company_info(corp_code, dart_api_key)

                if company_info:
                    ci = company_info
                    ic = st.columns(4)
                    ic[0].metric("법인 구분", ci.get("corp_cls_nm", "-"))
                    ic[1].metric("대표자",    ci.get("ceo_nm", "-"))
                    ic[2].metric("설립일",    ci.get("est_dt", "-"))
                    ic[3].metric("상장일",    ci.get("list_de", "-"))
                    with st.expander("📋 기업 상세 정보 보기"):
                        st.table(pd.DataFrame({
                            "항목": ["회사명","영문명","종목코드","업종","본사 주소","홈페이지","IR 담당자","전화번호"],
                            "내용": [
                                ci.get("corp_name","-"), ci.get("corp_name_eng","-"),
                                ci.get("stock_code","-"), ci.get("induty_code","-"),
                                ci.get("adres","-"), ci.get("hm_url","-"),
                                ci.get("ir_nm","-"), ci.get("phn_no","-"),
                            ],
                        }).set_index("항목"))

                with st.spinner("공시 목록 불러오는 중..."):
                    disclosures = fetch_dart_disclosures(
                        corp_code, dart_api_key, bgn_de, end_de, pblntf_ty, dart_count
                    )

                st.session_state["_dart_disclosures"] = disclosures
                st.session_state["_dart_stock"]       = dart_stock

                if dart_btn and st.session_state.get("dart_messages"):
                    st.session_state["dart_messages"] = []

                if disclosures:
                    st.success(f"✅ {dart_stock} 공시 {len(disclosures)}건 조회 완료 ({bgn_de} ~ {end_de})")
                    for d in disclosures:
                        url = f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={d.get('rcept_no','')}"
                        with st.expander(
                            f"**{d.get('rcept_dt','')[:10]}** · "
                            f"{d.get('pblntf_ty_nm','')} · "
                            f"{d.get('report_nm','')}"
                        ):
                            st.markdown(f"- **제출인:** {d.get('flr_nm','')}")
                            st.markdown(f"- **접수번호:** {d.get('rcept_no','')}")
                            st.markdown(f"- [🔗 DART 원문 바로가기]({url})")
                else:
                    st.info("해당 기간에 조회된 공시가 없습니다.")
    else:
        st.info("왼쪽에서 종목과 조건을 선택한 후 [공시 조회] 버튼을 눌러주세요.")

st.markdown("---")

# ── 공시 기반 AI 챗봇 ─────────────────────────────────────
st.subheader("🤖 공시 정보 AI 챗봇")

dart_chat_disclosures = st.session_state.get("_dart_disclosures", [])
dart_chat_stock       = st.session_state.get("_dart_stock", "")

if not dart_chat_disclosures:
    st.info("👆 위에서 공시를 먼저 조회하면 해당 공시 내용을 기반으로 AI가 답변합니다.")
else:
    st.caption(f"📂 현재 **{dart_chat_stock}** 공시 **{len(dart_chat_disclosures)}건** 기반으로 답변합니다.")

    dart_chat_api_key = st.text_input(
        "OpenAI API Key", type="password", placeholder="sk-...",
        key="dart_chat_api_key",
        help="공시 챗봇에 사용할 OpenAI API Key",
    )

    if dart_chat_api_key:
        dart_system_prompt = build_dart_full_context(dart_chat_disclosures, dart_chat_stock)

        if "dart_messages" not in st.session_state:
            st.session_state["dart_messages"] = []

        dart_chat_container = st.container(height=420)
        with dart_chat_container:
            if not st.session_state["dart_messages"]:
                with st.chat_message("assistant"):
                    st.markdown(
                        f"안녕하세요! **{dart_chat_stock}** 공시 **{len(dart_chat_disclosures)}건**을 분석할 준비가 됐습니다. 🏛️\n\n"
                        "**예시 질문:**\n"
                        "- 최근 공시 중 주요 내용을 요약해줘\n"
                        "- 주요사항보고서는 어떤 내용인가요?\n"
                        "- 최근 지분 변동 공시가 있었나요?\n"
                        "- 이 공시들이 주가에 미칠 영향은?"
                    )
            for msg in st.session_state["dart_messages"]:
                with st.chat_message(msg["role"]):
                    st.markdown(msg["content"])

        dcol1, dcol2 = st.columns([5, 1])
        with dcol1:
            dart_user_input = st.chat_input(
                f"{dart_chat_stock} 공시에 대해 무엇이든 물어보세요.",
                key="dart_chat_input",
            )
        with dcol2:
            if st.button("대화 초기화", key="dart_chat_reset"):
                st.session_state["dart_messages"] = []
                st.rerun()

        if dart_user_input:
            st.session_state["dart_messages"].append({"role": "user", "content": dart_user_input})
            with dart_chat_container:
                with st.chat_message("user"):
                    st.markdown(dart_user_input)
            with dart_chat_container:
                with st.chat_message("assistant"):
                    with st.spinner("공시 분석 중..."):
                        try:
                            client  = OpenAI(api_key=dart_chat_api_key)
                            resp    = client.chat.completions.create(
                                model="gpt-4o-mini",
                                messages=[
                                    {"role": "system", "content": dart_system_prompt},
                                    *[{"role": m["role"], "content": m["content"]}
                                      for m in st.session_state["dart_messages"]],
                                ],
                                temperature=0.4,
                            )
                            answer = resp.choices[0].message.content
                            st.markdown(answer)
                            st.session_state["dart_messages"].append({"role": "assistant", "content": answer})
                        except Exception as e:
                            st.error(f"오류 발생: {e}")
    else:
        st.info("OpenAI API Key를 입력하면 공시 기반 AI 답변을 받을 수 있습니다.")

st.markdown("---")

# ── 보고서 생성 & 메일 발송 ───────────────────────────────
st.subheader("📧 보고서 생성 및 이메일 발송")

rpt_col1, rpt_col2 = st.columns([1, 1])

with rpt_col1:
    st.markdown("**🔑 OpenAI & 메일 설정**")
    rpt_api_key    = st.text_input("OpenAI API Key", type="password", placeholder="sk-...", key="rpt_api_key")
    smtp_provider  = st.selectbox("메일 서비스", list(SMTP_PROVIDERS.keys()), key="smtp_provider")
    sender_email   = st.text_input("발신자 이메일", placeholder="example@gmail.com", key="sender_email")
    app_password   = st.text_input("앱 비밀번호", type="password", placeholder="앱 비밀번호 16자리", key="app_password",
                        help="Gmail: Google 계정 → 보안 → 앱 비밀번호")
    receiver_email = st.text_input("수신자 이메일", placeholder="receiver@example.com", key="receiver_email")

with rpt_col2:
    st.markdown("**📄 보고서 미리보기**")
    generate_btn = st.button("✨ 보고서 생성", use_container_width=True, type="primary")

    if generate_btn:
        if not rpt_api_key:
            st.warning("OpenAI API Key를 입력해주세요.")
        elif not all_summary:
            st.warning("주식 데이터가 없습니다.")
        else:
            with st.spinner("GPT-4o-mini로 보고서 작성 중..."):
                try:
                    client = OpenAI(api_key=rpt_api_key)
                    report = generate_report(
                        client, all_summary,
                        st.session_state.get("_news_items", []),
                        st.session_state.get("_news_stock", ""),
                        selected_period_label,
                        dart_disclosures=st.session_state.get("_dart_disclosures", []),
                        dart_stock=st.session_state.get("_dart_stock", ""),
                    )
                    st.session_state["_report"] = report
                    st.success("보고서가 생성되었습니다.")
                except Exception as e:
                    st.error(f"보고서 생성 오류: {e}")

    if st.session_state.get("_report"):
        st.text_area("보고서 내용", st.session_state["_report"], height=320, key="report_preview")

        send_btn = st.button("📨 이메일 발송", use_container_width=True)
        if send_btn:
            email_pattern = re.compile(r"^[^@\s,;]+@[^@\s,;]+\.[^@\s,;]+$")
            if not all([sender_email, app_password, receiver_email]):
                st.warning("발신자 이메일, 앱 비밀번호, 수신자 이메일을 모두 입력해주세요.")
            elif not email_pattern.match(sender_email.strip()):
                st.error(f"발신자 이메일 형식이 올바르지 않습니다: `{sender_email}`")
            elif not email_pattern.match(receiver_email.strip()):
                st.error(f"수신자 이메일 형식이 올바르지 않습니다: `{receiver_email}`\n\n쉼표(,) 대신 점(.)을 사용했는지 확인해주세요.")
            else:
                with st.spinner("이메일 발송 중..."):
                    try:
                        host, port = SMTP_PROVIDERS[smtp_provider]
                        html_body  = report_to_html(st.session_state["_report"], selected_period_label)
                        subject    = f"[주식 보고서] {datetime.now().strftime('%Y-%m-%d')} 국내 주식 시장 동향"
                        send_email(host, port, sender_email.strip(), app_password,
                                   receiver_email.strip(), subject, html_body)
                        st.success(f"✅ {receiver_email.strip()} 로 이메일이 발송되었습니다.")
                    except smtplib.SMTPAuthenticationError:
                        st.error("인증 실패: 이메일 주소 또는 앱 비밀번호를 확인해주세요.")
                    except Exception as e:
                        st.error(f"발송 오류: {e}")

st.caption(f"데이터 출처: Yahoo Finance / Google News / OpenDART  |  마지막 업데이트: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")

# ═══════════════════════════════════════════════════════════
# AI 챗봇 사이드바
# ═══════════════════════════════════════════════════════════
st.sidebar.markdown("---")
st.sidebar.subheader("🤖 AI 주식 어시스턴트")

api_key = st.sidebar.text_input(
    "OpenAI API Key", type="password", placeholder="sk-...",
    help="입력한 키는 브라우저 세션에만 유지되며 저장되지 않습니다.",
)
uploaded_pdf = st.sidebar.file_uploader("📄 PDF 파일 업로드 (선택)", type=["pdf"])

if api_key:
    pdf_text = ""
    if uploaded_pdf:
        pdf_key = f"pdf_{uploaded_pdf.name}_{uploaded_pdf.size}"
        if st.session_state.get("pdf_key") != pdf_key:
            with st.spinner("PDF 텍스트 추출 중..."):
                try:
                    extracted = extract_pdf_text(uploaded_pdf)
                    st.session_state["pdf_text"] = extracted[:8000]
                    st.session_state["pdf_key"]  = pdf_key
                    st.session_state["pdf_name"] = uploaded_pdf.name
                    st.sidebar.success(f"✅ {uploaded_pdf.name} 로드 완료 ({len(extracted):,}자)")
                except Exception as e:
                    st.sidebar.error(f"PDF 읽기 오류: {e}")
        else:
            st.sidebar.success(f"✅ {st.session_state.get('pdf_name', '')} 로드됨")
        pdf_text = st.session_state.get("pdf_text", "")
    else:
        for key in ("pdf_key", "pdf_text", "pdf_name"):
            st.session_state.pop(key, None)

    current_news       = st.session_state.get("_news_items", [])
    current_news_stock = st.session_state.get("_news_stock", "")
    dart_disclosures   = st.session_state.get("_dart_disclosures", [])
    dart_stock_name    = st.session_state.get("_dart_stock", "")

    system_parts = [
        "당신은 국내 주식 및 문서 분석 전문 AI 어시스턴트입니다.",
        "사용자의 질문에 한국어로 친절하고 명확하게 답변하세요.",
        "투자 권유가 아닌 데이터 기반의 정보 제공임을 필요 시 안내하세요.",
        "",
        build_stock_context(all_summary),
    ]
    news_ctx = build_news_context(current_news, current_news_stock)
    if news_ctx:
        system_parts += ["", news_ctx]
    dart_ctx = build_dart_context(dart_disclosures, dart_stock_name)
    if dart_ctx:
        system_parts += ["", dart_ctx]
    if pdf_text:
        system_parts += ["", f"[업로드된 PDF: {st.session_state.get('pdf_name', '')}]", pdf_text]

    SYSTEM_PROMPT = "\n".join(system_parts)

    badges = ["📊 주식"]
    if current_news:
        badges.append(f"📰 {current_news_stock} 뉴스")
    if dart_disclosures:
        badges.append(f"🏛️ {dart_stock_name} 공시")
    if pdf_text:
        badges.append("📄 PDF")
    st.sidebar.caption("참조 중: " + " · ".join(badges))

    if "messages" not in st.session_state:
        st.session_state.messages = []

    chat_container = st.sidebar.container(height=360)
    with chat_container:
        for msg in st.session_state.messages:
            with st.chat_message(msg["role"]):
                st.markdown(msg["content"])

    parts = ["주식", "뉴스", "공시"]
    if pdf_text:
        parts.append("PDF")
    if user_input := st.sidebar.chat_input(f"{'·'.join(parts)}에 대해 물어보세요."):
        st.session_state.messages.append({"role": "user", "content": user_input})
        with chat_container:
            with st.chat_message("user"):
                st.markdown(user_input)
        with chat_container:
            with st.chat_message("assistant"):
                with st.spinner("답변 생성 중..."):
                    try:
                        client = OpenAI(api_key=api_key)
                        response = client.chat.completions.create(
                            model="gpt-4o-mini",
                            messages=[
                                {"role": "system", "content": SYSTEM_PROMPT},
                                *[{"role": m["role"], "content": m["content"]}
                                  for m in st.session_state.messages],
                            ],
                            temperature=0.7,
                        )
                        answer = response.choices[0].message.content
                        st.markdown(answer)
                        st.session_state.messages.append({"role": "assistant", "content": answer})
                    except Exception as e:
                        st.error(f"오류 발생: {e}")

    if st.session_state.get("messages"):
        if st.sidebar.button("대화 초기화"):
            st.session_state.messages = []
            st.rerun()
else:
    st.sidebar.info("API Key를 입력하면 챗봇을 사용할 수 있습니다.")
