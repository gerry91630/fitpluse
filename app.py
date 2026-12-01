"""
app.py
FitPulse 減脂監控中心主程式（Streamlit + SQLite 多檔案模組化架構）
設計原則：
- 頂部 5 大功能按鈕按需執行：只有點選該功能按鈕時，才會載入並運算該模組。
- 所有 AI 辨識/搜尋/洞察皆須手動點擊按鈕觸發，不背景空轉浪費運算資源。
執行方式：
  pip install -r requirements.txt
  streamlit run app.py
"""

from datetime import datetime, timedelta

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import analytics
import database
import views_activity_diet
import views_health

st.set_page_config(
    page_title="FitPulse 減脂監控中心",
    page_icon="⚡",
    layout="wide",
    initial_sidebar_state="collapsed",
)

# 初始化資料庫
database.init_db()


def render_dashboard_module() -> None:
    """總覽儀表板：整合體態、心率/睡眠標準差警戒與今日熱量進度。"""
    goals = database.get_setting("goals", database.DEFAULT_GOALS)
    body = database.fetch_body_metrics()
    sleeps = database.fetch_sleep_logs()
    workouts = database.fetch_workouts()
    today_str = datetime.now().strftime("%Y-%m-%d")
    today_meals = database.fetch_meals(today_str)

    latest_w = next((r["weight"] for r in body if r["weight"]), None)
    latest_bf = next((r["body_fat"] for r in body if r["body_fat"]), None)
    latest_hr_rec = next((r for r in body if r["morning_hr"]), None)
    latest_sleep = sleeps[0] if sleeps else None

    today_wk_cal = sum(int(w["calories"] or 0) for w in workouts if w["date"] == today_str)
    today_in_cal = sum(int(m["calories"] or 0) for m in today_meals)
    today_p = round(sum(float(m["protein_g"] or 0) for m in today_meals), 1)
    budget = goals["daily_calories"] + today_wk_cal
    remaining = budget - today_in_cal

    # 計算心率與睡眠標準差警示
    hr_stats = analytics.calc_stats([r["morning_hr"] for r in body if r["morning_hr"]], 1)
    slp_dur_stats = analytics.calc_stats([analytics.get_sleep_total_hours(s) for s in sleeps], 2)
    slp_score_stats = analytics.calc_stats([s["score"] for s in sleeps if s["score"]], 1)
    slp_hr_stats = analytics.calc_stats([s["avg_hr"] for s in sleeps if s["avg_hr"]], 1)

    alerts = []
    if latest_hr_rec:
        ev = analytics.evaluate_sd_status(latest_hr_rec["morning_hr"], hr_stats, " bpm")
        if ev["severity"] >= 1:
            alerts.append(("晨間靜息心率", f"{latest_hr_rec['morning_hr']} bpm", ev))
    if latest_sleep:
        for title, val, st_obj, unit in [
            ("睡眠總時長", analytics.get_sleep_total_hours(latest_sleep), slp_dur_stats, " 小時"),
            ("睡眠品質分數", latest_sleep["score"], slp_score_stats, " 分"),
            ("睡眠平均心率", latest_sleep["avg_hr"], slp_hr_stats, " bpm"),
        ]:
            ev = analytics.evaluate_sd_status(val, st_obj, unit)
            if ev["severity"] >= 1:
                alerts.append((title, f"{val}{unit}", ev))

    st.subheader(f"📊 減脂與恢復總覽 ({today_str})")

    # 優先顯示超過 1σ / 2σ 的即時警示橫幅
    if alerts:
        for title, val_txt, ev in sorted(alerts, key=lambda x: -x[2]["severity"]):
            msg = f"**{title}：{val_txt}** — {ev['label']}（{ev['detail']}）"
            if ev["severity"] >= 2:
                st.error(f"🚨 {msg}")
            else:
                st.warning(f"⚠️ {msg}")

    # 5 大重點 KPI
    k1, k2, k3, k4, k5 = st.columns(5)
    k1.metric("最新體重", f"{latest_w} kg" if latest_w else "--", f"目標 {goals['target_weight']} kg")
    k2.metric("最新體脂", f"{latest_bf}%" if latest_bf else "--", f"目標 {goals['target_body_fat']}%")
    k3.metric("晨間心率", f"{latest_hr_rec['morning_hr']} bpm" if latest_hr_rec else "--", analytics.get_morning_hr_zone(latest_hr_rec["morning_hr"]) if latest_hr_rec else "")
    k4.metric("昨晚睡眠", f"{latest_sleep['total_hours']}h {latest_sleep['total_minutes']}m" if latest_sleep else "--", f"分數 {latest_sleep['score']}" if latest_sleep else "")
    k5.metric("今日剩餘熱量", f"{remaining} kcal", f"已吃 {today_in_cal} / 可用 {budget}")

    # 今日蛋白質與熱量進度條
    st.progress(min(100, round(today_in_cal / max(1, budget) * 100)), text=f"今日熱量攝取：{today_in_cal} / {budget} kcal（含運動消耗 {today_wk_cal} kcal）")
    st.progress(min(100, round(today_p / max(1, goals["protein_target"]) * 100)), text=f"今日蛋白質：{today_p} / {goals['protein_target']} g")

    # 近 7 日運動消耗簡易圖表
    c1, c2 = st.columns(2, gap="large")
    with c1:
        st.markdown("#### 🏃 近 7 日運動消耗 (kcal)")
        days = [(datetime.now().date() - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(6, -1, -1)]
        cals = [sum(int(w["calories"] or 0) for w in workouts if w["date"] == ds) for ds in days]
        fig_w = go.Figure(go.Bar(x=[d[5:] for d in days], y=cals, marker_color="#06B6D4"))
        fig_w.update_layout(height=260, margin=dict(l=10, r=10, t=10, b=10), template="plotly_dark", paper_bgcolor="rgba(0,0,0,0)")
        st.plotly_chart(fig_w, use_container_width=True)

    with c2:
        st.markdown("#### ⚖️ 體重變化趨勢 (kg)")
        w_df = pd.DataFrame([r for r in body if r["weight"]]).sort_values("date") if body else pd.DataFrame()
        if not w_df.empty:
            fig_b = go.Figure(go.Scatter(x=w_df["date"], y=w_df["weight"], mode="lines+markers", line=dict(color="#10B981", width=3)))
            fig_b.update_layout(height=260, margin=dict(l=10, r=10, t=10, b=10), template="plotly_dark", paper_bgcolor="rgba(0,0,0,0)")
            st.plotly_chart(fig_b, use_container_width=True)
        else:
            st.info("尚未記錄體重，可打開左上角側邊欄點擊「載入範例資料」快速體驗！")


# ============================================================================
# 側邊欄：API Key、個人目標設定、範例資料與手機部署說明
# ============================================================================

with st.sidebar:
    st.title("⚡ FitPulse 設定")

    # 雲端 / 本機資料庫狀態顯示（採快取避免每次點擊重複連線檢測）
    if "db_status_cache" not in st.session_state:
        st.session_state["db_status_cache"] = database.check_db_status()
    db_stat = st.session_state["db_status_cache"]
    if db_stat["ok"] and db_stat["mode"] == "supabase":
        st.success(f"**{db_stat['label']}**\n\n{db_stat['detail']}")
    elif not db_stat["ok"]:
        st.error(f"**{db_stat['label']}**\n\n{db_stat['detail']}")
    else:
        st.info(f"**{db_stat['label']}**\n\n{db_stat['detail']}")

    if st.button("🔄 重新檢測資料庫連線", use_container_width=True):
        st.session_state["db_status_cache"] = database.check_db_status()
        st.rerun()

    st.markdown("---")
    api_key = st.text_input(
        "Gemini API Key（選填）",
        type="password",
        help="若已在 Streamlit Secrets 設定 GEMINI_API_KEY 可留空；未設定則使用離線估算模式。",
    )

    st.markdown("---")
    st.markdown("### 🎯 個人減脂目標")
    g = database.get_setting("goals", database.DEFAULT_GOALS)
    with st.form("goals_sidebar_form"):
        tw = st.number_input("目標體重 (kg)", 30.0, 200.0, float(g["target_weight"]), 0.5)
        tbf = st.number_input("目標體脂 (%)", 5.0, 50.0, float(g["target_body_fat"]), 0.5)
        dcal = st.number_input("每日熱量目標 (kcal)", 1000, 5000, int(g["daily_calories"]), 50)
        tp = st.number_input("蛋白質目標 (g)", 30, 400, int(g["protein_target"]), 5)
        tc = st.number_input("碳水目標 (g)", 20, 600, int(g["carbs_target"]), 5)
        tf = st.number_input("脂肪目標 (g)", 15, 200, int(g["fat_target"]), 5)
        if st.form_submit_button("💾 儲存目標", use_container_width=True):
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
            st.success("已儲存個人目標！")
            st.rerun()

    st.markdown("---")
    st.markdown("### 🗄️ 資料管理")
    if st.button("📦 載入範例資料（含 Redmi Watch 4）", use_container_width=True):
        res = database.load_sample_data()
        st.success(f"已載入 {res['added']} 筆範例資料！")
        st.rerun()

    st.download_button(
        label="⬇️ 匯出全部資料備份 (JSON)",
        data=database.export_all_data_json(),
        file_name=f"fitpulse_backup_{datetime.now().strftime('%Y%m%d')}.json",
        mime="application/json",
        use_container_width=True,
    )

    if st.button("🗑️ 清空全部資料", use_container_width=True):
        database.clear_all_data()
        st.warning("已清空所有紀錄！")
        st.rerun()

    st.markdown("---")
    with st.expander("📱 手機當作 App 使用教學"):
        st.markdown(
            """
            1. 將這 7 個檔案上傳至 GitHub，免費部署至 **Streamlit Community Cloud**（會提供 HTTPS 網址，支援手機相機拍照）。
            2. **iPhone (Safari)**：開啟網址 → 分享 →「加入主畫面」。
            3. **Android (Chrome)**：開啟網址 → 右上角 `⋮` →「加到主畫面」。
            """
        )


# ============================================================================
# 主畫面：按需執行功能按鈕列（點哪個按鈕才執行該模組）
# ============================================================================

st.markdown("## ⚡ FitPulse 減脂監控中心（多檔案按需執行版）")

if "active_module" not in st.session_state:
    st.session_state["active_module"] = "dashboard"

MODULES = [
    ("dashboard", "📊 總覽儀表板"),
    ("body", "⚖️ 身體與晨間心率"),
    ("sleep", "🌙 睡眠監控"),
    ("workouts", "🏀 運動與手錶同步"),
    ("diet", "🍽️ AI 飲食・洞察・鬧鐘"),
]

btn_cols = st.columns(len(MODULES))
for idx, (mod_id, mod_label) in enumerate(MODULES):
    is_cur = st.session_state["active_module"] == mod_id
    if btn_cols[idx].button(
        mod_label,
        key=f"nav_btn_{mod_id}",
        use_container_width=True,
        type="primary" if is_cur else "secondary",
    ):
        st.session_state["active_module"] = mod_id
        st.rerun()

st.markdown("---")

# 嚴格按需路由：只執行目前點選的單一模組
active = st.session_state["active_module"]
if active == "dashboard":
    render_dashboard_module()
elif active == "body":
    views_health.render_body_hr_module()
elif active == "sleep":
    views_health.render_sleep_module(api_key=api_key)
elif active == "workouts":
    views_activity_diet.render_workouts_module()
elif active == "diet":
    views_activity_diet.render_diet_fasting_module(api_key=api_key)