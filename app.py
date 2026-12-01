"""
app.py
FitPulse 減脂監控中心（極速快取＋溫潤極簡卡片＋底部導覽切換版）
設計特點：
1. 視覺風格：暖米白底色 (#F5F2EB) ＋ 潔白圓角卡片 ＋ 大地棕藥丸按鈕 (#7C6545) ＋ 底部固定導覽列。
2. 極速切換：搭配 database.py 60 秒快取與連線池，並移除原本每次點擊都重跑的側邊欄備份查詢。
3. 按需執行：首頁「今天」不畫重型圖表，透過卡片內的「寫紀錄 / 看」按鈕精準直達目標功能。
"""

import inspect
from datetime import datetime, timedelta

import streamlit as st

import analytics
import database
import views_activity_diet
import views_health

st.set_page_config(
    page_title="FitPulse 減脂監控",
    page_icon="⚡",
    layout="centered",
    initial_sidebar_state="collapsed",
)

# 初始化（雲端模式下會自動跳過 SQLite 建表）
database.init_db()

# 檢查 Streamlit 版本是否支援 st.container(key=...) 以固定底部導覽列
_HAS_CONTAINER_KEY = "key" in inspect.signature(st.container).parameters


# ============================================================================
# 1. 全域極簡暖米白卡片＋藥丸按鈕＋固定底部導覽列樣式
# ============================================================================

st.markdown(
    """
    <style>
    /* 隱藏預設側邊欄與雜訊，打造乾淨手機/桌機 Web App 體驗 */
    [data-testid="stSidebar"], [data-testid="collapsedControl"] {
        display: none !important;
    }
    header[data-testid="stHeader"] {
        background: transparent !important;
    }

    /* 主畫面暖米白底色與置中容器 */
    .stApp {
        background-color: #F5F2EB !important;
        color: #1F2937 !important;
    }
    .block-container {
        max-width: 820px !important;
        padding-top: 1.5rem !important;
        padding-bottom: 6.5rem !important;
        padding-left: 1.1rem !important;
        padding-right: 1.1rem !important;
    }

    /* 標題與內文字體色彩 */
    h1, h2, h3, h4, p, span, label, div {
        color: #1F2937;
    }
    [data-testid="stCaptionContainer"] p {
        color: #6B7280 !important;
    }

    /* 潔白圓角卡片容器 */
    [data-testid="stVerticalBlockBorderWrapper"] {
        background-color: #FFFFFF !important;
        border: 1px solid #E5E0D5 !important;
        border-radius: 16px !important;
        padding: 16px 18px !important;
        box-shadow: 0 2px 10px rgba(45, 38, 28, 0.03) !important;
        margin-bottom: 12px !important;
    }

    /* 藥丸按鈕樣式（對應附圖大地棕實心 / 米白描邊） */
    .stButton > button, .stFormSubmitButton > button, .stDownloadButton > button {
        border-radius: 999px !important;
        font-weight: 600 !important;
        font-size: 0.86rem !important;
        padding: 0.42rem 1.05rem !important;
        transition: all 0.15s ease !important;
    }
    .stButton > button[kind="primary"], .stFormSubmitButton > button[kind="primary"] {
        background-color: #7C6545 !important;
        border: 1px solid #7C6545 !important;
        color: #FFFFFF !important;
    }
    .stButton > button[kind="primary"] p, .stFormSubmitButton > button[kind="primary"] p {
        color: #FFFFFF !important;
    }
    .stButton > button[kind="primary"]:hover, .stFormSubmitButton > button[kind="primary"]:hover {
        background-color: #655136 !important;
        border-color: #655136 !important;
    }
    .stButton > button[kind="secondary"], .stDownloadButton > button {
        background-color: #FFFFFF !important;
        border: 1px solid #C8BFA8 !important;
        color: #5C4B33 !important;
    }
    .stButton > button[kind="secondary"] p, .stDownloadButton > button p {
        color: #5C4B33 !important;
    }
    .stButton > button[kind="secondary"]:hover {
        background-color: #F8F5EE !important;
        border-color: #7C6545 !important;
    }

    /* Metric 指標樣式微調 */
    [data-testid="stMetricValue"] {
        font-size: 1.45rem !important;
        font-weight: 700 !important;
        color: #1F2937 !important;
    }
    [data-testid="stMetricLabel"] p {
        font-size: 0.78rem !important;
        color: #6B7280 !important;
    }

    /* 底部固定導覽列（對應附圖底部「今天 / 行事曆 / 客戶」列） */
    .st-key-fp_bottom_nav {
        position: fixed !important;
        bottom: 0 !important;
        left: 0 !important;
        right: 0 !important;
        z-index: 999 !important;
        background: rgba(255, 255, 255, 0.96) !important;
        backdrop-filter: blur(12px) !important;
        border-top: 1px solid #E5E0D5 !important;
        padding: 8px 12px 10px 12px !important;
        box-shadow: 0 -4px 18px rgba(45, 38, 28, 0.06) !important;
    }
    .st-key-fp_bottom_nav > div {
        max-width: 820px !important;
        margin: 0 auto !important;
    }
    .st-key-fp_bottom_nav [data-testid="stHorizontalBlock"] {
        display: flex !important;
        flex-direction: row !important;
        flex-wrap: nowrap !important;
        gap: 6px !important;
    }
    .st-key-fp_bottom_nav [data-testid="column"] {
        min-width: 0 !important;
        flex: 1 1 0 !important;
    }
    .st-key-fp_bottom_nav .stButton > button {
        border-radius: 12px !important;
        padding: 0.42rem 0.25rem !important;
        font-size: 0.78rem !important;
        border: none !important;
        background-color: transparent !important;
        color: #6B7280 !important;
        white-space: nowrap !important;
    }
    .st-key-fp_bottom_nav .stButton > button p {
        color: #6B7280 !important;
        font-size: 0.78rem !important;
    }
    .st-key-fp_bottom_nav .stButton > button[kind="primary"] {
        background-color: #F3EEE4 !important;
        color: #7C6545 !important;
    }
    .st-key-fp_bottom_nav .stButton > button[kind="primary"] p {
        color: #7C6545 !important;
        font-weight: 700 !important;
    }

    /* 頁首品牌列 */
    .fp-topbar {
        display: flex;
        justify-content: space-between;
        align-items: center;
        padding-bottom: 10px;
        margin-bottom: 8px;
        border-bottom: 1px solid #E5E0D5;
    }
    .fp-brand-title {
        font-size: 1.05rem;
        font-weight: 800;
        color: #5C4B33;
        letter-spacing: 0.5px;
    }
    .fp-brand-sub {
        font-size: 0.72rem;
        color: #8C7A60;
    }
    .fp-greeting-sub {
        font-size: 0.82rem;
        color: #6B7280;
        margin-bottom: 2px;
    }
    .fp-greeting-main {
        font-size: 1.7rem;
        font-weight: 800;
        color: #1F2937;
        margin-bottom: 14px;
        letter-spacing: 0.5px;
    }
    .fp-badge-ok {
        display: inline-block;
        padding: 2px 10px;
        border-radius: 999px;
        font-size: 0.72rem;
        font-weight: 600;
        background: #ECFDF5;
        color: #047857;
        border: 1px solid #A7F3D0;
    }
    .fp-badge-warn {
        display: inline-block;
        padding: 2px 10px;
        border-radius: 999px;
        font-size: 0.72rem;
        font-weight: 600;
        background: #FFFBEB;
        color: #B45309;
        border: 1px solid #FDE68A;
    }
    .fp-badge-err {
        display: inline-block;
        padding: 2px 10px;
        border-radius: 999px;
        font-size: 0.72rem;
        font-weight: 600;
        background: #FFF1F2;
        color: #BE123C;
        border: 1px solid #FECDD3;
    }
    </style>
    """,
    unsafe_allow_html=True,
)


# ============================================================================
# 2. 快速跳轉輔助函式
# ============================================================================

def _nav_to(module_id: str, **sub_states) -> None:
    st.session_state["active_module"] = module_id
    for k, v in sub_states.items():
        st.session_state[k] = v
    st.rerun()


def _get_greeting() -> str:
    hr = datetime.now().hour
    if hr < 11:
        return "早安"
    if hr < 18:
        return "午安"
    return "晚安"


# ============================================================================
# 3. 畫面 A：「☀️ 今天」極速輕量首頁（對應附圖卡片與藥丸按鈕）
# ============================================================================

def render_today_home() -> None:
    goals = database.get_setting("goals", database.DEFAULT_GOALS)
    fasting = database.get_setting("fasting", database.DEFAULT_FASTING)
    body = database.fetch_body_metrics()
    sleeps = database.fetch_sleep_logs()
    workouts = database.fetch_workouts()
    today_str = datetime.now().strftime("%Y-%m-%d")
    today_meals = database.fetch_meals(today_str)

    # 問候語標題（對應附圖「晚安 / 今天也辛苦了」）
    st.markdown(
        f"""
        <div class="fp-greeting-sub">{_get_greeting()} · {today_str}</div>
        <div class="fp-greeting-main">今天也辛苦了，穩穩減脂中</div>
        """,
        unsafe_allow_html=True,
    )

    # 計算今日統計與標準差狀態
    today_wk = [w for w in workouts if w["date"] == today_str]
    today_wk_cal = sum(int(w["calories"] or 0) for w in today_wk)
    today_in_cal = sum(int(m["calories"] or 0) for m in today_meals)
    today_p = round(sum(float(m["protein_g"] or 0) for m in today_meals), 1)
    budget = goals["daily_calories"] + today_wk_cal
    remaining = budget - today_in_cal

    latest_w = next((r["weight"] for r in body if r["weight"]), None)
    latest_bf = next((r["body_fat"] for r in body if r["body_fat"]), None)
    latest_hr_rec = next((r for r in body if r["morning_hr"]), None)
    latest_sleep = sleeps[0] if sleeps else None

    hr_stats = analytics.calc_stats([r["morning_hr"] for r in body if r["morning_hr"]], 1)
    slp_dur_stats = analytics.calc_stats([analytics.get_sleep_total_hours(s) for s in sleeps], 2)
    slp_score_stats = analytics.calc_stats([s["score"] for s in sleeps if s["score"]], 1)
    slp_hr_stats = analytics.calc_stats([s["avg_hr"] for s in sleeps if s["avg_hr"]], 1)

    hr_ev = analytics.evaluate_sd_status(latest_hr_rec["morning_hr"], hr_stats, " bpm") if latest_hr_rec else None
    slp_worst_ev = None
    if latest_sleep:
        evs = [
            analytics.evaluate_sd_status(analytics.get_sleep_total_hours(latest_sleep), slp_dur_stats, " 小時"),
            analytics.evaluate_sd_status(latest_sleep["score"], slp_score_stats, " 分"),
            analytics.evaluate_sd_status(latest_sleep["avg_hr"], slp_hr_stats, " bpm"),
        ]
        slp_worst_ev = max(evs, key=lambda x: x["severity"])

    # --- 卡片 1：今天的飲食與熱量赤字 ---
    with st.container(border=True):
        h_l, h_r = st.columns([6, 4])
        h_l.markdown(f"**今天的熱量與營養 ({len(today_meals)} 餐)**")
        if h_r.button("看每日洞察 →", key="home_go_insight", use_container_width=True):
            _nav_to("diet", diet_sub_view="insight")

        c1, c2, c3 = st.columns([4, 3, 3])
        c1.markdown(
            f"**剩餘 {remaining} kcal**  \n"
            f"<span style='font-size:0.8rem;color:#6B7280;'>已吃 {today_in_cal} / 可用 {budget} · 蛋白 {today_p}/{goals['protein_target']}g</span>",
            unsafe_allow_html=True,
        )
        if c2.button("📸 記飲食", key="home_btn_diet_cam", type="primary", use_container_width=True):
            _nav_to("diet", diet_sub_view="log", diet_mode_jump=0)
        if c3.button("🔍 搜食物", key="home_btn_diet_search", use_container_width=True):
            _nav_to("diet", diet_sub_view="log", diet_mode_jump=1)

        st.progress(min(100, round(today_in_cal / max(1, budget) * 100)))

    # --- 卡片 2：身體、心率與睡眠恢復（含標準差即時標籤） ---
    with st.container(border=True):
        st.markdown("**身體與恢復監控（±1σ 注意 · ±2σ 及時調整）**")

        # 列 1：體態與晨間心率
        r1_info, r1_b1, r1_b2 = st.columns([6, 2, 2])
        hr_badge_html = ""
        if hr_ev and hr_stats and hr_stats["count"] >= 2:
            cls = "fp-badge-err" if hr_ev["severity"] >= 2 else ("fp-badge-warn" if hr_ev["severity"] == 1 else "fp-badge-ok")
            hr_badge_html = f" <span class='{cls}'>{hr_ev['short_label']}</span>"
        r1_info.markdown(
            f"**體重 {latest_w or '--'} kg · 體脂 {latest_bf or '--'}%**  \n"
            f"<span style='font-size:0.82rem;color:#6B7280;'>晨間心率：{latest_hr_rec['morning_hr'] if latest_hr_rec else '--'} bpm</span>{hr_badge_html}",
            unsafe_allow_html=True,
        )
        if r1_b1.button("寫紀錄", key="home_body_add", type="primary", use_container_width=True):
            _nav_to("health", health_tab="body", body_sub_view="add")
        if r1_b2.button("看", key="home_body_view", use_container_width=True):
            _nav_to("health", health_tab="body", body_sub_view="chart")

        st.divider()

        # 列 2：昨晚睡眠
        r2_info, r2_b1, r2_b2 = st.columns([6, 2, 2])
        slp_badge_html = ""
        if slp_worst_ev and slp_dur_stats and slp_dur_stats["count"] >= 2:
            cls = "fp-badge-err" if slp_worst_ev["severity"] >= 2 else ("fp-badge-warn" if slp_worst_ev["severity"] == 1 else "fp-badge-ok")
            slp_badge_html = f" <span class='{cls}'>{slp_worst_ev['short_label']}</span>"
        slp_txt = (
            f"{latest_sleep['total_hours']}小時{latest_sleep['total_minutes']}分 · 分數 {latest_sleep['score']}"
            if latest_sleep
            else "尚未紀錄"
        )
        r2_info.markdown(
            f"**昨晚睡眠：{slp_txt}**  \n"
            f"<span style='font-size:0.82rem;color:#6B7280;'>來源：{latest_sleep['source'] if latest_sleep else 'Redmi Watch 4'}</span>{slp_badge_html}",
            unsafe_allow_html=True,
        )
        if r2_b1.button("寫紀錄", key="home_slp_add", type="primary", use_container_width=True):
            _nav_to("health", health_tab="sleep", sleep_sub_view="add")
        if r2_b2.button("看", key="home_slp_view", use_container_width=True):
            _nav_to("health", health_tab="sleep", sleep_sub_view="overview")

        st.divider()

        # 列 3：今日與近期運動
        r3_info, r3_b1, r3_b2 = st.columns([6, 2, 2])
        last_wk = workouts[0] if workouts else None
        wk_sub = (
            f"最近：{last_wk['date']} {last_wk['type']} {last_wk['duration']}分 ({last_wk['calories']} kcal)"
            if last_wk
            else "尚未有運動紀錄"
        )
        r3_info.markdown(
            f"**今日運動消耗：{today_wk_cal} kcal ({len(today_wk)} 筆)**  \n"
            f"<span style='font-size:0.82rem;color:#6B7280;'>{wk_sub}</span>",
            unsafe_allow_html=True,
        )
        if r3_b1.button("寫紀錄", key="home_wk_add", type="primary", use_container_width=True):
            _nav_to("workouts", workout_sub_view="add")
        if r3_b2.button("同步", key="home_wk_sync", use_container_width=True):
            _nav_to("workouts", workout_sub_view="sync")

    # --- 卡片 3：禁食鬧鐘狀態 ---
    with st.container(border=True):
        f_l, f_r = st.columns([7, 3])
        if fasting.get("is_active") and fasting.get("start_time_ms"):
            end_dt = datetime.fromtimestamp(fasting["start_time_ms"] / 1000) + timedelta(hours=int(fasting["fast_hours"]))
            rem_sec = max(0, int((end_dt - datetime.now()).total_seconds()))
            rh, rm = divmod(rem_sec // 60, 60)
            status_line = f"進行中（{fasting['plan']}）· 距開吃還剩 **{rh} 小時 {rm} 分**（預計 {end_dt.strftime('%m/%d %H:%M')}）"
        else:
            status_line = f"目前未啟動禁食（方案 {fasting['plan']} · 每日預計 {fasting['daily_start_time']} 開始）"
        f_l.markdown(f"**⏱️ 禁食鬧鐘**  \n<span style='font-size:0.82rem;color:#6B7280;'>{status_line}</span>", unsafe_allow_html=True)
        if f_r.button("打開鬧鐘", key="home_go_fast", use_container_width=True):
            _nav_to("diet", diet_sub_view="fasting")

    # --- 底部快捷大藥丸按鈕（對應附圖「+ 新客戶建檔與評估 / 排固定課程」） ---
    q1, q2 = st.columns(2)
    if q1.button("➕ 快速新增體重 / 晨間心率", type="primary", use_container_width=True, key="home_quick_body"):
        _nav_to("health", health_tab="body", body_sub_view="add")
    if q2.button("📸 直接拍照記錄這餐", use_container_width=True, key="home_quick_photo"):
        _nav_to("diet", diet_sub_view="log", diet_mode_jump=0)


# ============================================================================
# 4. 畫面 E：「⚙️ 設定」獨立頁面（按需載入，不拖慢日常操作）
# ============================================================================

def render_settings_page() -> None:
    st.markdown("### ⚙️ 系統設定與雲端資料庫")

    # 雲端資料庫狀態卡
    with st.container(border=True):
        st.markdown("#### ☁️ 資料庫連線狀態")
        if "db_status_cache" not in st.session_state:
            st.session_state["db_status_cache"] = database.check_db_status()
        db_stat = st.session_state["db_status_cache"]
        if db_stat["ok"] and db_stat["mode"] == "supabase":
            st.success(f"**{db_stat['label']}**\n\n{db_stat['detail']}")
        elif not db_stat["ok"]:
            st.error(f"**{db_stat['label']}**\n\n{db_stat['detail']}")
        else:
            st.info(f"**{db_stat['label']}**\n\n{db_stat['detail']}")

        c1, c2 = st.columns(2)
        if c1.button("🔄 重新檢測連線並同步最新雲端資料", use_container_width=True, type="primary"):
            database.clear_cache()
            st.session_state["db_status_cache"] = database.check_db_status()
            st.success("已清除快取並重新同步雲端！")
            st.rerun()
        if c2.button("📦 載入範例資料（Redmi Watch 4）", use_container_width=True):
            res = database.load_sample_data()
            st.success(f"已載入 {res['added']} 筆範例資料！")
            st.rerun()

    # Gemini API Key 設定
    with st.container(border=True):
        st.markdown("#### ✨ Gemini AI 金鑰（選填）")
        st.caption("若已在 Streamlit Cloud Secrets 設定 GEMINI_API_KEY 可留空；未設定則使用離線估算模式。")
        st.text_input(
            "臨時輸入 API Key",
            type="password",
            key="runtime_api_key",
            placeholder="AIzaSy...",
        )

    # 個人減脂目標
    with st.container(border=True):
        st.markdown("#### 🎯 個人減脂目標")
        g = database.get_setting("goals", database.DEFAULT_GOALS)
        with st.form("goals_page_form"):
            r1 = st.columns(3)
            tw = r1[0].number_input("目標體重 (kg)", 30.0, 200.0, float(g["target_weight"]), 0.5)
            tbf = r1[1].number_input("目標體脂 (%)", 5.0, 50.0, float(g["target_body_fat"]), 0.5)
            dcal = r1[2].number_input("每日熱量目標 (kcal)", 1000, 5000, int(g["daily_calories"]), 50)
            r2 = st.columns(3)
            tp = r2[0].number_input("蛋白質 (g)", 30, 400, int(g["protein_target"]), 5)
            tc = r2[1].number_input("碳水 (g)", 20, 600, int(g["carbs_target"]), 5)
            tf = r2[2].number_input("脂肪 (g)", 15, 200, int(g["fat_target"]), 5)
            if st.form_submit_button("💾 儲存減脂目標", use_container_width=True, type="primary"):
                database.save_setting(
                    "goals",
                    {
                        "target_weight": tw,
                        "target_body_fat": tbf,
                        "daily_calories": dcal,
                        "protein_target": tp,
                        "carbs_target": tc,
                        "fat_target": tf,
                    },
                )
                st.success("已更新個人減脂目標！")
                st.rerun()

    # 按需備份與清除（只有點擊按鈕才產生備份 JSON，完全不拖慢其他頁面）
    with st.container(border=True):
        st.markdown("#### 🗄️ 資料備份與重置")
        b1, b2 = st.columns(2)
        if b1.button("📦 產生完整 JSON 備份檔", use_container_width=True):
            st.session_state["backup_json_ready"] = database.export_all_data_json()
        if b2.button("🗑️ 清空全部紀錄", use_container_width=True):
            database.clear_all_data()
            st.session_state.pop("backup_json_ready", None)
            st.warning("已清空全部紀錄！")
            st.rerun()

        if "backup_json_ready" in st.session_state:
            st.download_button(
                label="⬇️ 下載 JSON 備份檔",
                data=st.session_state["backup_json_ready"],
                file_name=f"fitpulse_backup_{datetime.now().strftime('%Y%m%d')}.json",
                mime="application/json",
                use_container_width=True,
            )


# ============================================================================
# 5. 頂部輕量品牌列 ＋ 主路由 ＋ 固定底部導覽列
# ============================================================================

if "active_module" not in st.session_state:
    st.session_state["active_module"] = "today"

# 頂部極簡品牌列（對應附圖頂部 Logo 與右上角功能鈕）
tb_left, tb_sync = st.columns([8, 2])
tb_left.markdown(
    """
    <div style="padding-top:4px;">
      <span class="fp-brand-title">⚡ FitPulse 減脂監控</span>
      <span class="fp-brand-sub"> · Rebuild Body Lab</span>
    </div>
    """,
    unsafe_allow_html=True,
)
if tb_sync.button("🔄 同步", key="top_sync_btn", use_container_width=True):
    database.clear_cache()
    st.rerun()

st.markdown("<hr style='margin:6px 0 16px 0;border:none;border-top:1px solid #E5E0D5;'>", unsafe_allow_html=True)

# 嚴格按需路由：只渲染目前選中的單一頁面
active = st.session_state["active_module"]
runtime_api_key = st.session_state.get("runtime_api_key", "")

if active == "today":
    render_today_home()
elif active == "health":
    views_health.render_health_hub(api_key=runtime_api_key)
elif active == "workouts":
    views_activity_diet.render_workouts_module()
elif active == "diet":
    views_activity_diet.render_diet_fasting_module(api_key=runtime_api_key)
elif active == "settings":
    render_settings_page()

# 底部固定導覽列（對應附圖底部按鈕切換列）
NAV_ITEMS = [
    ("today", "☀️ 今天"),
    ("health", "❤️ 身體睡眠"),
    ("workouts", "🏀 運動"),
    ("diet", "🍽️ 飲食洞察"),
    ("settings", "⚙️ 設定"),
]


def _render_nav_buttons() -> None:
    cols = st.columns(len(NAV_ITEMS))
    for idx, (mod_id, label) in enumerate(NAV_ITEMS):
        if cols[idx].button(
            label,
            key=f"bottom_nav_{mod_id}",
            use_container_width=True,
            type="primary" if active == mod_id else "secondary",
        ):
            st.session_state["active_module"] = mod_id
            st.rerun()


if _HAS_CONTAINER_KEY:
    with st.container(key="fp_bottom_nav"):
        _render_nav_buttons()
else:
    st.markdown("---")
    _render_nav_buttons()
