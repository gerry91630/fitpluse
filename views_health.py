"""
views_health.py
溫潤極簡卡片＋按鈕分流設計：
- 預設只顯示輕量化的數值與紀錄卡片（不預先繪製重型圖表）
- 點擊「➕ 寫紀錄」或「📈 看趨勢圖」按鈕才載入對應表單或 Plotly 圖表，操作極速流暢
"""

from datetime import datetime
import inspect

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import ai_service
import analytics
import database

_HAS_CONTAINER_KEY = "key" in inspect.signature(st.container).parameters


def _hrow(key: str):
    return st.container(key=key) if _HAS_CONTAINER_KEY else st.container()


def _add_sd_lines(fig: go.Figure, stats: dict, unit: str = "") -> None:
    """在亮色主題圖表上繪製個人平均線與 ±1σ（注意）、±2σ（及時調整）警戒參考線。"""
    if not stats or stats["count"] < 2:
        return
    fig.add_hrect(
        y0=stats["minus1"],
        y1=stats["plus1"],
        fillcolor="rgba(16, 185, 129, 0.12)",
        line_width=0,
    )
    fig.add_hline(y=stats["mean"], line_dash="dot", line_color="#64748B", annotation_text=f"平均 {stats['mean']}{unit}")
    fig.add_hline(y=stats["plus1"], line_dash="dash", line_color="#D97706", annotation_text="+1σ 注意")
    fig.add_hline(y=stats["minus1"], line_dash="dash", line_color="#D97706", annotation_text="-1σ 注意")
    fig.add_hline(y=stats["plus2"], line_dash="dash", line_color="#E11D48", annotation_text="+2σ 及時調整")
    if stats["minus2"] > 0:
        fig.add_hline(y=stats["minus2"], line_dash="dash", line_color="#E11D48", annotation_text="-2σ 及時調整")


def render_health_hub(api_key: str = "") -> None:
    """整合身體心率與睡眠監控的頂部切換樞紐。"""
    if "health_tab" not in st.session_state:
        st.session_state["health_tab"] = "body"

    with _hrow("fp_row_health_hub"):
        t1, t2 = st.columns(2)
        if t1.button(
            "⚖️ 身體心率",
            use_container_width=True,
            type="primary" if st.session_state["health_tab"] == "body" else "secondary",
            key="hub_tab_body",
        ):
            st.session_state["health_tab"] = "body"
            st.rerun()
        if t2.button(
            "🌙 睡眠監控",
            use_container_width=True,
            type="primary" if st.session_state["health_tab"] == "sleep" else "secondary",
            key="hub_tab_sleep",
        ):
            st.session_state["health_tab"] = "sleep"
            st.rerun()

    st.write("")
    if st.session_state["health_tab"] == "body":
        render_body_hr_module()
    else:
        render_sleep_module(api_key=api_key)


# ============================================================================
# 模組 1：身體數據與晨間心率（按鈕分流：總覽紀錄 / 寫紀錄 / 看趨勢圖）
# ============================================================================

def render_body_hr_module() -> None:
    if "body_sub_view" not in st.session_state:
        st.session_state["body_sub_view"] = "list"

    records = database.fetch_body_metrics()
    hr_stats = analytics.calc_stats([r["morning_hr"] for r in records if r["morning_hr"] is not None], 1)

    # 頂部快速狀態卡片 + 三顆操作按鈕
    with st.container(border=True):
        st.markdown("#### ⚖️ 身體與晨間心率")
        latest_w = next((r["weight"] for r in records if r["weight"]), None)
        latest_bf = next((r["body_fat"] for r in records if r["body_fat"]), None)
        latest_waist = next((r["waist"] for r in records if r["waist"]), None)
        latest_hr_rec = next((r for r in records if r["morning_hr"] is not None), None)

        k1, k2, k3, k4 = st.columns(4)
        k1.metric("體重", f"{latest_w} kg" if latest_w else "--")
        k2.metric("體脂率", f"{latest_bf}%" if latest_bf else "--")
        k3.metric("腰圍", f"{latest_waist} cm" if latest_waist else "--")
        k4.metric("晨間心率", f"{latest_hr_rec['morning_hr']} bpm" if latest_hr_rec else "--")

        if latest_hr_rec and hr_stats and hr_stats["count"] >= 2:
            sd_eval = analytics.evaluate_sd_status(latest_hr_rec["morning_hr"], hr_stats, " bpm")
            summary_txt = f"個人心率基準 `{hr_stats['mean']} ± {hr_stats['sd']} bpm` ｜ {sd_eval['label']}"
            if sd_eval["severity"] >= 2:
                st.error(f"🚨 {summary_txt}\n\n{sd_eval['detail']}")
            elif sd_eval["severity"] == 1:
                st.warning(f"⚠️ {summary_txt}\n\n{sd_eval['detail']}")
            else:
                st.success(f"✅ {summary_txt}")
        with _hrow("fp_row_body_sub"):
            b1, b2, b3 = st.columns(3)
            if b1.button("📋 紀錄", use_container_width=True, type="primary" if st.session_state["body_sub_view"] == "list" else "secondary", key="b_sub_list"):
                st.session_state["body_sub_view"] = "list"
                st.rerun()
            if b2.button("➕ 寫紀錄", use_container_width=True, type="primary" if st.session_state["body_sub_view"] == "add" else "secondary", key="b_sub_add"):
                st.session_state["body_sub_view"] = "add"
                st.rerun()
            if b3.button("📈 趨勢圖", use_container_width=True, type="primary" if st.session_state["body_sub_view"] == "chart" else "secondary", key="b_sub_chart"):
                st.session_state["body_sub_view"] = "chart"
                st.rerun()

    sub = st.session_state["body_sub_view"]

    if sub == "add":
        with st.container(border=True):
            with st.form("body_hr_form", clear_on_submit=True):
                st.markdown("#### ➕ 新增身體與晨間心率")
                date_val = st.date_input("日期", value=datetime.now().date())
                c1, c2 = st.columns(2)
                weight_val = c1.number_input("體重 (kg，0 表不填)", min_value=0.0, max_value=250.0, value=0.0, step=0.1)
                fat_val = c2.number_input("體脂率 (%，0 表不填)", min_value=0.0, max_value=60.0, value=0.0, step=0.1)
                c3, c4 = st.columns(2)
                waist_val = c3.number_input("腰圍 (cm，0 表不填)", min_value=0.0, max_value=180.0, value=0.0, step=0.1)
                hr_val = c4.number_input("晨間靜息心率 (bpm，0 表不填)", min_value=0, max_value=180, value=0, step=1)
                note_val = st.text_input("備註（選填）", placeholder="例：起床空腹測量、昨日高強度籃球")

                if st.form_submit_button("💾 儲存紀錄", use_container_width=True, type="primary"):
                    if weight_val == 0 and fat_val == 0 and waist_val == 0 and hr_val == 0:
                        st.error("請至少填寫一項數據！")
                    else:
                        try:
                            database.add_body_metric(
                                {
                                    "date": date_val.strftime("%Y-%m-%d"),
                                    "weight": weight_val if weight_val > 0 else None,
                                    "body_fat": fat_val if fat_val > 0 else None,
                                    "waist": waist_val if waist_val > 0 else None,
                                    "morning_hr": int(hr_val) if hr_val > 0 else None,
                                    "note": note_val.strip(),
                                }
                            )
                            st.session_state["body_sub_view"] = "list"
                            st.success("已儲存身體與晨間心率紀錄！")
                            st.rerun()
                        except Exception as e:
                            st.error(f"儲存失敗：{e}")

    elif sub == "chart":
        with st.container(border=True):
            metric_choice = st.radio(
                "切換趨勢指標",
                ["morning_hr", "weight", "body_fat", "waist"],
                format_func=lambda x: {
                    "morning_hr": "❤️ 晨間心率 (含±1σ/2σ)",
                    "weight": "⚖️ 體重 (kg)",
                    "body_fat": "🔥 體脂率 (%)",
                    "waist": "📏 腰圍 (cm)",
                }[x],
                horizontal=True,
            )
            df = pd.DataFrame(records)
            if not df.empty and metric_choice in df.columns:
                plot_df = df.dropna(subset=[metric_choice]).sort_values("date")
                if not plot_df.empty:
                    fig = go.Figure()
                    fig.add_trace(
                        go.Scatter(
                            x=plot_df["date"],
                            y=plot_df[metric_choice],
                            mode="lines+markers",
                            line=dict(color="#E11D48" if metric_choice == "morning_hr" else "#7C6545", width=3),
                            marker=dict(size=8),
                            name=metric_choice,
                        )
                    )
                    if metric_choice == "morning_hr":
                        _add_sd_lines(fig, hr_stats, " bpm")
                    fig.update_layout(
                        height=320,
                        margin=dict(l=10, r=10, t=20, b=10),
                        template="plotly_white",
                        paper_bgcolor="rgba(0,0,0,0)",
                        plot_bgcolor="rgba(245,242,235,0.45)",
                    )
                    st.plotly_chart(fig, use_container_width=True)
                else:
                    st.info("此指標尚無紀錄。")
            else:
                st.info("尚無身體紀錄。")

    else:
        with st.container(border=True):
            st.markdown(f"#### 📋 歷史紀錄 ({len(records)} 筆)")
            if records:
                table_rows = []
                for r in records:
                    sd_tag = (
                        analytics.evaluate_sd_status(r["morning_hr"], hr_stats, " bpm")["short_label"]
                        if r["morning_hr"] is not None
                        else "-"
                    )
                    table_rows.append(
                        {
                            "日期": r["date"],
                            "體重(kg)": r["weight"],
                            "體脂(%)": r["body_fat"],
                            "腰圍(cm)": r["waist"],
                            "晨間心率": r["morning_hr"],
                            "標準差判定": sd_tag,
                            "備註": r["note"],
                        }
                    )
                st.dataframe(pd.DataFrame(table_rows), use_container_width=True, hide_index=True)

                del_c1, del_c2 = st.columns([3, 1])
                del_id = del_c1.selectbox(
                    "刪除指定紀錄",
                    options=[r["id"] for r in records],
                    format_func=lambda rid: next(
                        f"{r['date']} · 體重:{r['weight']} · 心率:{r['morning_hr']}" for r in records if r["id"] == rid
                    ),
                )
                if del_c2.button("🗑️ 刪除", key="del_body_btn", use_container_width=True):
                    database.delete_body_metric(del_id)
                    st.rerun()
            else:
                st.info("尚無紀錄，點上方「➕ 寫紀錄」開始建立你的減脂基準！")


# ============================================================================
# 模組 2：Redmi Watch 4 睡眠監控（按鈕分流：總覽 / 寫紀錄與AI截圖 / 看趨勢圖）
# ============================================================================

def render_sleep_module(api_key: str = "") -> None:
    if "sleep_sub_view" not in st.session_state:
        st.session_state["sleep_sub_view"] = "overview"

    logs = database.fetch_sleep_logs()
    dur_stats = analytics.calc_stats([analytics.get_sleep_total_hours(s) for s in logs], 2)
    score_stats = analytics.calc_stats([s["score"] for s in logs if s["score"]], 1)
    hr_stats = analytics.calc_stats([s["avg_hr"] for s in logs if s["avg_hr"]], 1)
    latest = logs[0] if logs else None

    with st.container(border=True):
        st.markdown("#### 🌙 睡眠監控與標準差警戒 (Mean ± SD)")
        sc1, sc2, sc3 = st.columns(3)
        for col, title, stats, val, unit in [
            (sc1, "睡眠總時長", dur_stats, analytics.get_sleep_total_hours(latest), " 小時"),
            (sc2, "睡眠品質分數", score_stats, latest["score"] if latest else None, " 分"),
            (sc3, "睡眠平均心率", hr_stats, latest["avg_hr"] if latest else None, " bpm"),
        ]:
            with col:
                if stats and stats["count"] >= 2 and val is not None:
                    ev = analytics.evaluate_sd_status(val, stats, unit)
                    st.metric(title, f"{val}{unit}", f"基準 {stats['mean']}±{stats['sd']}")
                    if ev["severity"] >= 2:
                        st.error(ev["short_label"])
                    elif ev["severity"] == 1:
                        st.warning(ev["short_label"])
                    else:
                        st.success(ev["short_label"])
                else:
                    st.metric(title, f"{val}{unit}" if val is not None else "--", "需 2 筆建立標準差")
        with _hrow("fp_row_sleep_sub"):
            b1, b2, b3 = st.columns(3)
            if b1.button("🛏️ 詳情", use_container_width=True, type="primary" if st.session_state["sleep_sub_view"] == "overview" else "secondary", key="s_sub_ov"):
                st.session_state["sleep_sub_view"] = "overview"
                st.rerun()
            if b2.button("➕ 寫/截圖", use_container_width=True, type="primary" if st.session_state["sleep_sub_view"] == "add" else "secondary", key="s_sub_add"):
                st.session_state["sleep_sub_view"] = "add"
                st.rerun()
            if b3.button("📈 趨勢圖", use_container_width=True, type="primary" if st.session_state["sleep_sub_view"] == "chart" else "secondary", key="s_sub_chart"):
                st.session_state["sleep_sub_view"] = "chart"
                st.rerun()

    sub = st.session_state["sleep_sub_view"]

    if sub == "overview":
        with st.container(border=True):
            if not logs:
                st.info("尚無睡眠紀錄，點上方「➕ 寫紀錄 / AI截圖」新增或匯入 Redmi Watch 4 數據。")
                return
            sel_id = st.selectbox(
                "選擇檢視日期",
                options=[s["id"] for s in logs],
                format_func=lambda sid: next(
                    f"{s['date']} · {s['total_hours']}小時{s['total_minutes']}分 · 分數 {s['score']} · {s['source']}"
                    for s in logs
                    if s["id"] == sid
                ),
            )
            detail = next(s for s in logs if s["id"] == sel_id)

            k1, k2, k3, k4 = st.columns(4)
            k1.metric("品質分數", f"{detail['score']} 分")
            k2.metric("總時長", f"{detail['total_hours']}h {detail['total_minutes']}m")
            k3.metric("入睡時間", detail["bed_time"])
            k4.metric("睡眠效率", f"{detail['efficiency']}%")

            st.markdown("**睡眠結構比例（對照標準參考區間）**")
            st.progress(min(100, detail["rem_pct"]), text=f"快速動眼 REM：{detail['rem_pct']}% ({detail['rem_hours']}h {detail['rem_minutes']}m) · 參考 10–30%")
            st.progress(min(100, detail["light_pct"]), text=f"淺眠：{detail['light_pct']}% ({detail['light_hours']}h {detail['light_minutes']}m) · 參考 20–60%")
            st.progress(min(100, detail["deep_pct"]), text=f"深眠：{detail['deep_pct']}% ({detail['deep_hours']}h {detail['deep_minutes']}m) · 參考 20–40%")

            v1, v2, v3, v4 = st.columns(4)
            v1.metric("清醒次數", f"{detail['awake_count']} 次")
            v2.metric("平均心率", f"{detail['avg_hr']} bpm")
            v3.metric("平均血氧", f"{detail['avg_spo2']}%")
            v4.metric("呼吸品質", f"{detail['breathing_score']} 分")

            if st.button("🗑️ 刪除此筆睡眠紀錄", key="del_sleep_btn"):
                database.delete_sleep_log(detail["id"])
                st.rerun()

    elif sub == "chart":
        with st.container(border=True):
            st.markdown("#### 📈 睡眠時長趨勢與 ±1σ / ±2σ 警戒線")
            if not logs:
                st.info("尚無睡眠資料。")
                return
            recent = list(reversed(logs[:10]))
            dates = [s["date"] for s in recent]
            deep_h = [round(s["deep_hours"] + s["deep_minutes"] / 60, 2) for s in recent]
            light_h = [round(s["light_hours"] + s["light_minutes"] / 60, 2) for s in recent]
            rem_h = [round(s["rem_hours"] + s["rem_minutes"] / 60, 2) for s in recent]

            fig = go.Figure()
            fig.add_trace(go.Bar(name="深眠(h)", x=dates, y=deep_h, marker_color="#4F46E5"))
            fig.add_trace(go.Bar(name="淺眠(h)", x=dates, y=light_h, marker_color="#3B82F6"))
            fig.add_trace(go.Bar(name="REM(h)", x=dates, y=rem_h, marker_color="#38BDF8"))
            _add_sd_lines(fig, dur_stats, "h")
            fig.update_layout(
                barmode="stack",
                height=340,
                margin=dict(l=10, r=10, t=20, b=10),
                template="plotly_white",
                paper_bgcolor="rgba(0,0,0,0)",
                plot_bgcolor="rgba(245,242,235,0.45)",
            )
            st.plotly_chart(fig, use_container_width=True)

    else:
        with st.container(border=True):
            st.markdown("#### 📸 AI 一鍵解析小米睡眠截圖")
            uploads = st.file_uploader(
                "一次選取 1～3 張小米運動健康睡眠截圖",
                type=["png", "jpg", "jpeg"],
                accept_multiple_files=True,
                key="sleep_img_uploader",
            )
            if st.button("✨ 開始 AI 解析截圖", disabled=not uploads, type="primary"):
                with st.spinner("Gemini AI 正在解析截圖..."):
                    st.session_state["sleep_draft"] = ai_service.analyze_sleep_screenshots(
                        [u.getvalue() for u in uploads], api_key
                    )
                    st.success("解析完成！數據已自動填入下方表單，請確認後儲存。")

        draft = st.session_state.get("sleep_draft", {})
        with st.container(border=True):
            st.markdown("#### ✍️ 新增 / 確認睡眠紀錄")
            with st.form("sleep_manual_form"):
                r1 = st.columns(4)
                s_date = r1[0].text_input("日期", value=draft.get("date", datetime.now().strftime("%Y-%m-%d")))
                s_score = r1[1].number_input("品質分數", 0, 100, int(draft.get("score", 84)))
                s_th = r1[2].number_input("總時長(時)", 0, 24, int(draft.get("total_hours", 7)))
                s_tm = r1[3].number_input("總時長(分)", 0, 59, int(draft.get("total_minutes", 30)))

                r2 = st.columns(4)
                s_bed = r2[0].text_input("入睡時間", value=str(draft.get("bed_time", "23:30")))
                s_eff = r2[1].number_input("睡眠效率(%)", 0, 100, int(draft.get("efficiency", 96)))
                s_awake = r2[2].number_input("清醒次數", 0, 30, int(draft.get("awake_count", 0)))
                s_reg = r2[3].text_input("入睡規律性", value=str(draft.get("regularity", "早 15 分")))

                r3 = st.columns(3)
                s_deep = r3[0].number_input("深眠(%)", 0, 100, int(draft.get("deep_pct", 30)))
                s_light = r3[1].number_input("淺眠(%)", 0, 100, int(draft.get("light_pct", 46)))
                s_rem = r3[2].number_input("REM(%)", 0, 100, int(draft.get("rem_pct", 24)))

                r4 = st.columns(3)
                s_hr = r4[0].number_input("睡眠心率(bpm)", 30, 150, int(draft.get("avg_hr", 60)))
                s_spo2 = r4[1].number_input("平均血氧(%)", 70, 100, int(draft.get("avg_spo2", 97)))
                s_breath = r4[2].number_input("呼吸品質分", 0, 100, int(draft.get("breathing_score", 95)))

                if st.form_submit_button("💾 儲存睡眠紀錄", use_container_width=True, type="primary"):
                    total_min = s_th * 60 + s_tm
                    dh, dm = divmod(round(total_min * s_deep / 100), 60)
                    lh, lm = divmod(round(total_min * s_light / 100), 60)
                    rh, rm = divmod(round(total_min * s_rem / 100), 60)
                    try:
                        ok = database.add_sleep_log(
                            {
                                "date": s_date,
                                "source": draft.get("source", "Redmi Watch 4"),
                                "score": s_score,
                                "total_hours": s_th,
                                "total_minutes": s_tm,
                                "bed_time": s_bed,
                                "efficiency": s_eff,
                                "regularity": s_reg,
                                "avg_bed_time": draft.get("avg_bed_time", "23:45"),
                                "awake_count": s_awake,
                                "awake_minutes": int(draft.get("awake_minutes", 0)),
                                "deep_pct": s_deep,
                                "deep_hours": draft.get("deep_hours", dh),
                                "deep_minutes": draft.get("deep_minutes", dm),
                                "light_pct": s_light,
                                "light_hours": draft.get("light_hours", lh),
                                "light_minutes": draft.get("light_minutes", lm),
                                "rem_pct": s_rem,
                                "rem_hours": draft.get("rem_hours", rh),
                                "rem_minutes": draft.get("rem_minutes", rm),
                                "avg_hr": s_hr,
                                "avg_spo2": s_spo2,
                                "breathing_score": s_breath,
                            }
                        )
                        st.session_state.pop("sleep_draft", None)
                        st.session_state["sleep_sub_view"] = "overview"
                        if ok:
                            st.success("已儲存睡眠紀錄！")
                        else:
                            st.warning("偵測到完全相同的睡眠紀錄，已自動跳過。")
                        st.rerun()
                    except Exception as e:
                        st.error(f"儲存失敗：{e}")
