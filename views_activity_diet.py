"""
views_activity_diet.py
獨立封裝兩個高互動模組（皆按需點選按鈕才執行）：
1. render_workouts_module()：籃球/羽球/匹克球/跑步紀錄 + 小米手錶 GPX/TCX/CSV 與 JSON 增量去重同步（已移除 .fit 需求）
2. render_diet_fasting_module()：AI 拍照/相簿辨識、AI 搜尋食物、手動克數微調、AI 每日營養洞察與間歇性禁食鬧鐘
"""

import inspect
import json
import time
from datetime import datetime, timedelta
from typing import Any, Dict, List

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
import streamlit.components.v1 as components

import ai_service
import analytics
import database

_HAS_CONTAINER_KEY = "key" in inspect.signature(st.container).parameters


def _hrow(key: str):
    return st.container(key=key) if _HAS_CONTAINER_KEY else st.container()


# ============================================================================
# 模組 3：運動紀錄與小米手錶增量同步（無 .fit 檔需求）
# ============================================================================

def render_workouts_module() -> None:
    if "workout_sub_view" not in st.session_state:
        st.session_state["workout_sub_view"] = "list"

    body_records = database.fetch_body_metrics()
    latest_weight = next((float(r["weight"]) for r in body_records if r["weight"]), 75.0)
    workouts = database.fetch_workouts()

    today_str = datetime.now().strftime("%Y-%m-%d")
    today_cal = sum(int(w["calories"] or 0) for w in workouts if w["date"] == today_str)
    week_days = {(datetime.now().date() - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(7)}
    week_cal = sum(int(w["calories"] or 0) for w in workouts if w["date"] in week_days)
    week_cnt = sum(1 for w in workouts if w["date"] in week_days)

    with st.container(border=True):
        st.markdown("#### 🏀 運動與小米手錶同步")
        k1, k2, k3 = st.columns(3)
        k1.metric("今日運動消耗", f"{today_cal} kcal")
        k2.metric("近 7 日消耗", f"{week_cal} kcal")
        k3.metric("近 7 日次數", f"{week_cnt} 次")
        with _hrow("fp_row_wk_sub"):
            b1, b2, b3 = st.columns(3)
            if b1.button("📋 紀錄", use_container_width=True, type="primary" if st.session_state["workout_sub_view"] == "list" else "secondary", key="w_sub_list"):
                st.session_state["workout_sub_view"] = "list"
                st.rerun()
            if b2.button("➕ 寫運動", use_container_width=True, type="primary" if st.session_state["workout_sub_view"] == "add" else "secondary", key="w_sub_add"):
                st.session_state["workout_sub_view"] = "add"
                st.rerun()
            if b3.button("⌚ 手錶同步", use_container_width=True, type="primary" if st.session_state["workout_sub_view"] == "sync" else "secondary", key="w_sub_sync"):
                st.session_state["workout_sub_view"] = "sync"
                st.rerun()

    sub = st.session_state["workout_sub_view"]

    if sub == "sync":
        with st.container(border=True):
            sync_tab1, sync_tab2, sync_tab3 = st.tabs(
                ["📂 GPX / TCX / CSV 增量匯入", "📱 手機 JSON 一鍵同步", "📘 手錶同步教學"]
            )
            with sync_tab1:
                st.caption("可多選檔案，系統依 sync_key 自動跳過已同步紀錄。")
                files = st.file_uploader(
                    "上傳運動軌跡檔（支援 .gpx / .tcx / .csv）",
                    type=["gpx", "tcx", "csv"],
                    accept_multiple_files=True,
                    key="watch_file_uploader",
                )
                if st.button("⚡ 執行檔案增量去重同步", disabled=not files, type="primary"):
                    parsed_list, errors = [], []
                    for f in files:
                        ext = f.name.split(".")[-1].lower()
                        text = f.getvalue().decode("utf-8", errors="ignore")
                        try:
                            if ext == "gpx":
                                parsed_list.append(analytics.parse_gpx(text, latest_weight))
                            elif ext == "tcx":
                                parsed_list.append(analytics.parse_tcx(text, latest_weight))
                            elif ext == "csv":
                                parsed_list.extend(analytics.parse_csv_workouts(text, latest_weight))
                        except Exception as e:
                            errors.append(f"{f.name}: {e}")
                    if parsed_list:
                        rep = database.run_incremental_sync({"workouts": parsed_list})
                        st.success(f"同步完成 ({rep['time']})：掃描 {rep['scanned']} 筆 ➔ 新增 {rep['added']} 筆 / 跳過重複 {rep['skipped']} 筆")
                    if errors:
                        st.error("部分檔案解析失敗：" + "；".join(errors))
                    if parsed_list:
                        st.rerun()

            with sync_tab2:
                st.caption("貼上 iOS 捷徑（Apple 健康 ← 小米運動健康）匯出的 JSON，一次增量同步運動＋睡眠＋晨間心率。")
                sample_bundle = {
                    "workouts": [
                        {
                            "date": today_str,
                            "start_timestamp": 1796112000,
                            "type": "匹克球",
                            "sub_type": "競技比賽",
                            "duration": 50,
                            "distance": None,
                            "avg_hr": 138,
                            "calories": 410,
                            "source": "Redmi Watch 4 增量同步",
                            "note": "透過手機健康捷徑同步",
                        }
                    ],
                    "sleep_logs": [],
                    "morning_hrs": [{"date": today_str, "morning_hr": 60, "note": "Redmi Watch 4 晨間心率"}],
                }
                bundle_str = st.text_area("貼上 JSON 同步包", height=130, placeholder=json.dumps(sample_bundle, ensure_ascii=False, indent=2))
                bc1, bc2 = st.columns(2)
                if bc1.button("⚡ 執行 JSON 增量同步", use_container_width=True, type="primary"):
                    try:
                        rep = database.run_incremental_sync(json.loads(bundle_str))
                        st.success(f"同步完成：掃描 {rep['scanned']} 筆 ➔ 新增 {rep['added']} 筆 / 跳過 {rep['skipped']} 筆")
                        st.rerun()
                    except Exception as e:
                        st.error(f"JSON 格式錯誤：{e}")
                if bc2.button("🧪 測試增量去重同步", use_container_width=True):
                    rep = database.run_incremental_sync(sample_bundle)
                    st.info(f"測試結果 ({rep['time']})：新增 {rep['added']} 筆 / 跳過重複 {rep['skipped']} 筆")
                    if rep["added"] > 0:
                        st.rerun()

            with sync_tab3:
                st.markdown(
                    """
                    **Redmi Watch 4 / 小米手錶與手機同步方式：**
                    1. **手機捷徑一鍵同步**：小米運動健康開啟同步至 **Apple 健康**（iOS）或 **Health Connect**（Android），用捷徑打包 JSON 貼入即自動去重同步。
                    2. **GPX / TCX 匯出**：小米運動健康綁定 Strava 後，下載 `.gpx` 或 `.tcx` 多選上傳即可。
                    3. **藍牙心率廣播**：在手錶 `設定 → 心率 → 開啟心率廣播`，可供標準 BLE 心率裝置 (`0x180D`) 讀取即時心率。
                    """
                )

    elif sub == "add":
        with st.container(border=True):
            st.markdown("#### ➕ 新增運動紀錄")
            sport_type = st.selectbox(
                "運動項目",
                list(analytics.SPORT_CATALOG.keys()),
                format_func=lambda k: f"{analytics.SPORT_CATALOG[k]['icon']} {k}",
            )
            sub_options = analytics.SPORT_CATALOG[sport_type]["sub_types"]
            sub_label = st.selectbox("強度 / 類型", [s[0] for s in sub_options])
            met_val = next(s[1] for s in sub_options if s[0] == sub_label)

            with st.form("workout_add_form", clear_on_submit=True):
                w_date = st.date_input("日期", value=datetime.now().date())
                c1, c2 = st.columns(2)
                duration = c1.number_input("時長 (分鐘)", min_value=1, max_value=600, value=60, step=5)
                est_cal = analytics.calc_met_calories(met_val, latest_weight, duration)
                cal_input = c2.number_input(f"消耗熱量 (0=估算約 {est_cal} kcal)", min_value=0, max_value=5000, value=0)
                c3, c4 = st.columns(2)
                dist_val = c3.number_input("距離 (km，0 表不填)", min_value=0.0, max_value=200.0, value=0.0, step=0.1)
                hr_val = c4.number_input("平均心率 (bpm，0 表不填)", min_value=0, max_value=230, value=0, step=1)
                note = st.text_input("備註（選填）", placeholder="例：全場五對五、河濱慢跑")

                if st.form_submit_button("💾 儲存運動紀錄", use_container_width=True, type="primary"):
                    final_cal = cal_input if cal_input > 0 else analytics.calc_met_calories(met_val, latest_weight, duration)
                    try:
                        database.add_workout(
                            {
                                "date": w_date.strftime("%Y-%m-%d"),
                                "start_timestamp": int(time.time()),
                                "type": sport_type,
                                "sub_type": sub_label,
                                "duration": duration,
                                "distance": dist_val if dist_val > 0 else None,
                                "avg_hr": hr_val if hr_val > 0 else None,
                                "calories": final_cal,
                                "source": "手動紀錄",
                                "note": note.strip(),
                            }
                        )
                        st.session_state["workout_sub_view"] = "list"
                        st.success(f"已新增 {sport_type} ({final_cal} kcal)！")
                        st.rerun()
                    except Exception as e:
                        st.error(f"儲存運動失敗：{e}")

    else:
        with st.container(border=True):
            st.markdown(f"#### 📋 運動紀錄清單 ({len(workouts)} 筆)")
            if workouts:
                df = pd.DataFrame(workouts)[["date", "type", "sub_type", "duration", "distance", "avg_hr", "calories", "source", "note"]]
                df.columns = ["日期", "項目", "類型", "分鐘", "距離(km)", "心率", "消耗(kcal)", "來源", "備註"]
                st.dataframe(df, use_container_width=True, hide_index=True)

                dc1, dc2 = st.columns([3, 1])
                del_id = dc1.selectbox(
                    "刪除指定運動紀錄",
                    options=[w["id"] for w in workouts],
                    format_func=lambda wid: next(
                        f"{w['date']} {w['type']} ({w['calories']} kcal)" for w in workouts if w["id"] == wid
                    ),
                )
                if dc2.button("🗑️ 刪除", key="del_wk_btn", use_container_width=True):
                    database.delete_workout(del_id)
                    st.rerun()
            else:
                st.info("尚無運動紀錄，點上方「➕ 寫運動紀錄」或「⌚ 小米手錶同步」新增。")


# ============================================================================
# 輔助元件：可手動微調克數與三大營養素的食物編輯器
# ============================================================================

def _render_editable_food_card(item: Dict[str, Any], key_prefix: str) -> Dict[str, Any]:
    """提供克數與蛋白質/碳水/脂肪手動調整，並支援按克數比例縮放與 4/4/9 自動算熱量。"""
    st.markdown(f"**編輯食材：{item.get('name', '未命名')}**")
    c_top1, c_top2, c_top3 = st.columns([3, 2, 2])
    name = c_top1.text_input("食物名稱", value=str(item.get("name", "")), key=f"{key_prefix}_name")
    auto_scale = c_top2.checkbox("改克數自動縮放", value=True, key=f"{key_prefix}_scale")
    auto_kcal = c_top3.checkbox("自動換算熱量(4/4/9)", value=True, key=f"{key_prefix}_akcal")

    orig_w = max(1.0, float(item.get("weight_g") or 100))
    c1, c2, c3, c4, c5 = st.columns(5)
    new_w = c1.number_input("重量 (g)", min_value=1, max_value=5000, value=int(orig_w), step=10, key=f"{key_prefix}_w")

    ratio = (new_w / orig_w) if (auto_scale and new_w != int(orig_w)) else 1.0
    p_default = round(float(item.get("protein_g") or 0) * ratio, 1)
    c_default = round(float(item.get("carbs_g") or 0) * ratio, 1)
    f_default = round(float(item.get("fat_g") or 0) * ratio, 1)

    new_p = c2.number_input("蛋白 (g)", min_value=0.0, max_value=500.0, value=p_default, step=0.5, key=f"{key_prefix}_p")
    new_c = c3.number_input("碳水 (g)", min_value=0.0, max_value=500.0, value=c_default, step=0.5, key=f"{key_prefix}_c")
    new_f = c4.number_input("脂肪 (g)", min_value=0.0, max_value=300.0, value=f_default, step=0.5, key=f"{key_prefix}_f")

    calc_cal = round(new_p * 4 + new_c * 4 + new_f * 9)
    cal_default = calc_cal if auto_kcal else round(float(item.get("calories") or calc_cal) * ratio)
    new_cal = c5.number_input("熱量 (kcal)", min_value=0, max_value=5000, value=int(cal_default), step=5, key=f"{key_prefix}_cal")

    return {
        "name": name,
        "weight_g": int(new_w),
        "protein_g": round(new_p, 1),
        "carbs_g": round(new_c, 1),
        "fat_g": round(new_f, 1),
        "calories": int(new_cal),
        "advice": item.get("advice", ""),
    }


# ============================================================================
# 子分頁 B：AI 每日營養深度洞察（完整對應附圖 8 大區塊）
# ============================================================================

def _render_daily_insight_view(
    date_str: str,
    day_meals: List[Dict[str, Any]],
    goals: Dict[str, Any],
    api_key: str,
) -> None:
    total_cal = round(sum(float(m["calories"]) for m in day_meals))
    total_p = round(sum(float(m["protein_g"]) for m in day_meals), 1)
    total_c = round(sum(float(m["carbs_g"]) for m in day_meals), 1)
    total_f = round(sum(float(m["fat_g"]) for m in day_meals), 1)

    cached = database.get_cached_insight(date_str)
    if cached and cached["meal_count"] == len(day_meals) and cached["total_cal"] == total_cal:
        insight = cached["data"]
    else:
        insight = analytics.build_local_daily_insight(day_meals, goals, date_str)

    top_l, top_r = st.columns([7, 3])
    top_l.markdown(f"### 🏆 AI 每日營養洞察 ({date_str})")
    top_l.caption("已由 Gemini AI 完成深度剖析" if insight.get("is_ai_generated") else "目前為即時基準估算；點擊右側按鈕即可呼叫 Gemini AI 深度分析。")
    if top_r.button("✨ 生成 / 更新 AI 每日洞察", use_container_width=True, type="primary"):
        if not day_meals:
            st.warning("今日尚無餐點紀錄，請先記錄飲食！")
        else:
            with st.spinner("Gemini AI 正在進行全營養素與風險深度洞察..."):
                ai_res = ai_service.generate_daily_insight(day_meals, goals, date_str, api_key)
                database.save_cached_insight(date_str, len(day_meals), total_cal, ai_res)
                st.success("AI 每日洞察已更新！")
                st.rerun()

    # 1. 今日概況 + 五維雷達圖 & 2. 卡路里目標 + 9 大健康專題
    col1, col2 = st.columns([5, 7], gap="large")
    with col1:
        ov = insight["overview"]
        st.markdown(f"#### 今日概況：{ov['rating']} {ov['emoji']}")
        st.info(ov["summary"])

        radar_dict = insight["radar"]
        categories = list(radar_dict.keys())
        values = list(radar_dict.values())
        fig_radar = go.Figure(
            data=go.Scatterpolar(
                r=values + [values[0]],
                theta=categories + [categories[0]],
                fill="toself",
                fillcolor="rgba(124, 101, 69, 0.22)",
                line=dict(color="#7C6545", width=2.5),
            )
        )
        fig_radar.update_layout(
            polar=dict(radialaxis=dict(visible=True, range=[0, 100], showticklabels=False)),
            showlegend=False,
            height=290,
            margin=dict(l=30, r=30, t=20, b=20),
            template="plotly_white",
            paper_bgcolor="rgba(0,0,0,0)",
        )
        st.plotly_chart(fig_radar, use_container_width=True)

    with col2:
        st.markdown("#### 🔥 卡路里與三大營養素目標")
        cal_pct = min(100, round((total_cal / max(1, goals["daily_calories"])) * 100))
        st.progress(cal_pct, text=f"{total_cal} / {goals['daily_calories']} kcal ({cal_pct}%)")
        m1, m2, m3 = st.columns(3)
        m1.metric("碳水化合物", f"{total_c}g", f"目標 {goals['carbs_target']}g")
        m2.metric("蛋白質", f"{total_p}g", f"目標 {goals['protein_target']}g")
        m3.metric("脂肪", f"{total_f}g", f"目標 {goals['fat_target']}g")
        st.success(f"💡 **今日建議**：{insight['today_advice']}")

        # 9 大健康專題切換
        nd = insight["nutrition_detail"]
        mn = insight["minerals"]
        vt = insight["vitamins"]
        health_themes = {
            "膽固醇": [("膳食纖維", nd["fiber"], 28, "g"), ("膽固醇", nd["cholesterol"], 300, "mg"), ("飽和脂肪", nd["saturated_fat"], 20, "g")],
            "血糖": [("總糖分", nd["sugar"], 40, "g"), ("膳食纖維", nd["fiber"], 28, "g"), ("碳水化合物", nd["carbs"], goals["carbs_target"], "g")],
            "心臟健康": [("鉀", mn["potassium_mg"], 3500, "mg"), ("鈉", mn["sodium_mg"], 2300, "mg"), ("飽和脂肪", nd["saturated_fat"], 20, "g")],
            "血壓": [("鈉", mn["sodium_mg"], 2000, "mg"), ("鉀", mn["potassium_mg"], 3500, "mg"), ("鎂", mn["magnesium_mg"], 380, "mg")],
            "高蛋白": [("蛋白質", nd["protein"], goals["protein_target"], "g"), ("維生素B6", vt["vitB6_mg"], 1.5, "mg"), ("鋅", mn["zinc_mg"], 12, "mg")],
            "腸道健康": [("膳食纖維", nd["fiber"], 28, "g"), ("蔬菜多樣性", insight["diversity"]["vegetables"], 3, "種"), ("水果多樣性", insight["diversity"]["fruits"], 2, "種")],
            "胃部健康": [("鈉", mn["sodium_mg"], 2000, "mg"), ("維生素C", vt["vitC_mg"], 100, "mg"), ("脂肪", nd["fat"], goals["fat_target"], "g")],
            "免疫健康": [("維生素C", vt["vitC_mg"], 100, "mg"), ("維生素D", vt["vitD_ug"], 15, "μg"), ("鋅", mn["zinc_mg"], 12, "mg")],
            "健康老化": [("維生素E", vt["vitE_mg"], 12, "mg"), ("硒", mn["selenium_ug"], 55, "μg"), ("鈣", mn["calcium_mg"], 1000, "mg")],
        }
        focus = st.radio("健康專題監控", list(health_themes.keys()), horizontal=True, key="health_focus_radio")
        for lbl, val, tgt, unit in health_themes[focus]:
            pct = min(100, round((float(val) / max(0.1, float(tgt))) * 100))
            st.progress(pct, text=f"{lbl}：{val} / {tgt}{unit}")

    # 3. 餐點熱量分配 & 4. 六大類飲食多樣性
    col3, col4 = st.columns(2, gap="large")
    with col3:
        st.markdown("#### 🍽️ 餐點熱量分配（已攝入 vs 目標）")
        mdf = pd.DataFrame(insight["meals_chart"])
        fig_m = go.Figure()
        fig_m.add_trace(go.Bar(name="已攝入", x=mdf["餐別"], y=mdf["已攝入"], marker_color="#7C6545"))
        fig_m.add_trace(go.Bar(name="目標", x=mdf["餐別"], y=mdf["目標"], marker_color="rgba(196,181,158,0.55)"))
        fig_m.update_layout(barmode="group", height=230, margin=dict(l=10, r=10, t=10, b=10), template="plotly_white", paper_bgcolor="rgba(0,0,0,0)")
        st.plotly_chart(fig_m, use_container_width=True)
        st.caption(f"“{insight['meals_comment']}”")

    with col4:
        st.markdown("#### 🥗 多樣性（六大類食物）")
        div = insight["diversity"]
        div_df = pd.DataFrame(
            {
                "類別": ["穀物", "蔬菜", "水果", "蛋白質", "乳製品", "健康脂肪"],
                "項數": [div["grains"], div["vegetables"], div["fruits"], div["protein"], div["dairy"], div["healthyFat"]],
            }
        )
        fig_d = go.Figure(go.Bar(y=div_df["類別"], x=div_df["項數"], orientation="h", marker_color="#10B981"))
        fig_d.update_layout(height=230, margin=dict(l=10, r=10, t=10, b=10), template="plotly_white", paper_bgcolor="rgba(0,0,0,0)", yaxis=dict(autorange="reversed"))
        st.plotly_chart(fig_d, use_container_width=True)
        st.caption(f"“{insight['diversity_comment']}”")

    # 5. 24 小時進食間隔 & 6. 風險評估
    col5, col6 = st.columns(2, gap="large")
    with col5:
        st.markdown("#### ⏰ 進食間隔（24 小時時間軸）")
        eh = set(insight.get("eating_hours", []))
        timeline_html = "<div style='display:grid;grid-template-columns:repeat(12,1fr);gap:6px;margin:10px 0;'>"
        for h in range(24):
            active = h in eh
            bg = "#7C6545" if active else "#E5E0D5"
            flag = "🚩" if active else ""
            timeline_html += f"<div style='text-align:center;'><div style='font-size:11px;height:16px;'>{flag}</div><div style='height:10px;border-radius:6px;background:{bg};'></div><div style='font-size:10px;color:#6B7280;'>{h:02d}</div></div>"
        timeline_html += "</div>"
        st.markdown(timeline_html, unsafe_allow_html=True)
        st.caption(f"“{insight['interval_comment']}”")

    with col6:
        st.markdown("#### 🛡️ 飲食風險評估")
        st.warning(f"“{insight['risk_comment']}”")
        rk1, rk2, rk3 = st.columns(3)
        rk1.metric("鈉含量", f"{mn['sodium_mg']} mg")
        rk2.metric("飽和脂肪", f"{nd['saturated_fat']} g")
        rk3.metric("膳食纖維", f"{nd['fiber']} g")

    # 7. 完整微營養素明細（礦物質 17 種 + 維生素 13 種）
    with st.expander("🧬 展開完整營養素明細（宏量、17 種礦物質、13 種維生素）", expanded=False):
        n1, n2, n3 = st.columns(3)
        n1.markdown(f"**碳水化合物：{nd['carbs']}g**\n- 糖：{nd['sugar']}g\n- 膳食纖維：{nd['fiber']}g")
        n2.markdown(f"**蛋白質：{nd['protein']}g**\n- 佔目標：{round((nd['protein']/max(1,goals['protein_target']))*100)}%\n- 熱量貢獻：{round(nd['protein']*4)} kcal")
        n3.markdown(f"**脂肪：{nd['fat']}g**\n- 飽和脂肪：{nd['saturated_fat']}g\n- 反式脂肪：{nd['trans_fat']}g\n- 膽固醇：{nd['cholesterol']}mg")

        st.markdown("---")
        mc, vc = st.columns(2)
        with mc:
            st.markdown("**礦物質（17 項）**")
            m_table = [
                ("鈣", f"{mn['calcium_mg']} mg"), ("磷", f"{mn['phosphorus_mg']} mg"), ("鉀", f"{mn['potassium_mg']} mg"),
                ("鈉", f"{mn['sodium_mg']} mg"), ("鎂", f"{mn['magnesium_mg']} mg"), ("硫", f"{mn['sulfur_mg']} mg"),
                ("氯化物", f"{mn['chloride_mg']} mg"), ("鐵", f"{mn['iron_mg']} mg"), ("鋅", f"{mn['zinc_mg']} mg"),
                ("銅", f"{mn['copper_mg']} mg"), ("錳", f"{mn['manganese_mg']} mg"), ("碘", f"{mn['iodine_ug']} μg"),
                ("鈷", f"{mn['cobalt_ug']} μg"), ("鉬", f"{mn['molybdenum_ug']} μg"), ("硒", f"{mn['selenium_ug']} μg"),
                ("氟化物", f"{mn['fluoride_ug']} μg"), ("鉻", f"{mn['chromium_ug']} μg"),
            ]
            st.dataframe(pd.DataFrame(m_table, columns=["礦物質", "估算攝取量"]), use_container_width=True, hide_index=True)
        with vc:
            st.markdown("**維生素（13 項）**")
            v_table = [
                ("維生素A", f"{vt['vitA_ug']} μg"), ("維生素B1", f"{vt['vitB1_mg']} mg"), ("維生素B2", f"{vt['vitB2_mg']} mg"),
                ("維生素B3", f"{vt['vitB3_mg']} mg"), ("維生素B5", f"{vt['vitB5_mg']} mg"), ("維生素B6", f"{vt['vitB6_mg']} mg"),
                ("維生素B7", f"{vt['vitB7_ug']} μg"), ("維生素B9", f"{vt['vitB9_ug']} μg"), ("維生素B12", f"{vt['vitB12_ug']} μg"),
                ("維生素C", f"{vt['vitC_mg']} mg"), ("維生素D", f"{vt['vitD_ug']} μg"), ("維生素E", f"{vt['vitE_mg']} mg"),
                ("維生素K", f"{vt['vitK_ug']} μg"),
            ]
            st.dataframe(pd.DataFrame(v_table, columns=["維生素", "估算攝取量"]), use_container_width=True, hide_index=True)
        st.caption("免責聲明：本系統不提供醫療診斷建議，所有營養分析僅供日常減脂參考。")


# ============================================================================
# 子分頁 C：間歇性禁食計時器與瀏覽器鬧鐘
# ============================================================================

def _render_fasting_alarm_view() -> None:
    fasting = database.get_setting("fasting", database.DEFAULT_FASTING)
    st.markdown("### ⏱️ 間歇性禁食計時與和弦鬧鐘")
    st.caption("倒數計時與鬧鐘鈴聲完全在瀏覽器端執行，不消耗伺服器重算資源。")

    col_timer, col_cfg = st.columns([6, 6], gap="large")
    with col_timer:
        # 嵌入輕量 JS 即時倒數與 Web Audio 鬧鐘元件（免外部音檔、零後端耗能）
        is_active = bool(fasting["is_active"] and fasting["start_time_ms"])
        start_ms = int(fasting["start_time_ms"] or 0)
        fast_hours = int(fasting["fast_hours"] or 16)
        sound_on = "true" if fasting.get("sound_enabled", True) else "false"
        alarm_on = "true" if fasting.get("alarm_enabled", True) else "false"
        pre_on = "true" if fasting.get("pre_alarm_15min", True) else "false"

        html_timer = f"""
        <div style="background:#FFFFFF;border:1px solid #E5E0D5;border-radius:16px;padding:22px;color:#1F2937;font-family:sans-serif;text-align:center;">
          <div style="font-size:13px;color:#7C6545;font-weight:bold;margin-bottom:6px;">
            方案：{fasting['plan']} ({fast_hours} 小時禁食)
          </div>
          <div id="statusLabel" style="font-size:12px;color:#6B7280;margin-bottom:4px;">
            {'計算中...' if is_active else '尚未開始禁食'}
          </div>
          <div id="clock" style="font-size:40px;font-family:monospace;font-weight:bold;letter-spacing:2px;color:#1F2937;margin:6px 0;">
            {fast_hours:02d}:00:00
          </div>
          <div id="stageBox" style="margin:12px 0;padding:10px;border-radius:10px;background:#F5F2EB;font-size:12px;color:#4B5563;">
            啟動禁食後將即時顯示身體燃脂階段（消化吸收 → 血糖平穩 → 黃金燃脂 → 深度自噬）
          </div>
          <div id="alarmBanner" style="display:none;margin:10px 0;padding:10px;border-radius:10px;background:#ECFDF5;border:1px solid #10B981;color:#065F46;font-weight:bold;font-size:13px;"></div>
          <button onclick="playChime()" style="margin-top:8px;padding:8px 18px;border-radius:999px;border:1px solid #C8BFA8;background:#FFFFFF;color:#7C6545;font-weight:bold;cursor:pointer;font-size:12px;">
            🔔 測試鬧鐘和弦鈴聲
          </button>
        </div>
        <script>
          const isActive = {'true' if is_active else 'false'};
        # 模式 1：直接拍照 / 相簿上傳 AI 辨識（升級附圖同款卡片視覺）
        if mode == "📸 直接拍照 / 上傳掃描":
            scan_res = st.session_state.get("scan_result")

            if not scan_res:
                use_cam = st.toggle("開啟即時相機拍攝（平時關閉省電）", value=False)
                img_file = st.camera_input("拍攝餐點照片") if use_cam else st.file_uploader("從相簿選擇餐點照片", type=["jpg", "jpeg", "png"])

                if img_file is not None and st.button("✨ 開始 AI 掃描辨識", type="primary", use_container_width=True):
                    raw_bytes = img_file.getvalue()
                    with st.spinner("Gemini 視覺模型辨識中..."):
                        res = ai_service.analyze_food_image(raw_bytes, api_key)
                        st.session_state["scan_result"] = res
                        st.session_state["scan_img_b64"] = ai_service.compress_image_b64(raw_bytes, 900)
                        st.session_state["scan_edit_idx"] = None
                        st.session_state["scan_edit_title"] = False
                        st.session_state["scan_show_add"] = False
                        st.session_state["scan_show_fix"] = False
                        st.session_state["scan_rev"] = st.session_state.get("scan_rev", 0) + 1
                    st.rerun()
            else:
                items = scan_res.get("items", [])
                scan_rev = st.session_state.get("scan_rev", 1)
                img_b64 = st.session_state.get("scan_img_b64", "")
                meal_title = str(scan_res.get("meal_title") or "餐點營養分析")

                # 頂部餐點照片（Hero Banner）
                if img_b64:
                    st.markdown(
                        f'<div class="fp-scan-hero"><img src="data:image/jpeg;base64,{img_b64}" alt="餐點照片" /></div>',
                        unsafe_allow_html=True,
                    )

                # 覆蓋於照片下緣的潔白圓角結果卡片
                with _hrow("fp_scan_sheet"):
                    # 1. 餐點名稱列 ＋ 右側編輯鉛筆按鈕
                    with _hrow("fp_title_line"):
                        t_l, t_r = st.columns([9, 1])
                        t_l.markdown(
                            f'<div style="font-size:1.22rem;font-weight:800;color:#111827;line-height:1.35;">{meal_title}</div>',
                            unsafe_allow_html=True,
                        )
                        if t_r.button("✎", key="scan_toggle_title_btn", help="修改餐點名稱"):
                            st.session_state["scan_edit_title"] = not st.session_state.get("scan_edit_title", False)
                            st.rerun()

                    if st.session_state.get("scan_edit_title", False):
                        nt_c1, nt_c2 = st.columns([4, 1])
                        new_title = nt_c1.text_input("修改餐點名稱", value=meal_title, label_visibility="collapsed", key=f"scan_title_in_{scan_rev}")
                        if nt_c2.button("確認", key="scan_title_ok", type="primary", use_container_width=True):
                            scan_res["meal_title"] = new_title.strip() or meal_title
                            st.session_state["scan_result"] = scan_res
                            st.session_state["scan_edit_title"] = False
                            st.rerun()

                    # 2. 四張馬卡龍色營養總覽卡片（卡路里 / 碳水 / 蛋白質 / 脂肪）
                    sum_cal = round(sum(float(i.get("calories") or 0) for i in items))
                    sum_carb = round(sum(float(i.get("carbs_g") or 0) for i in items), 1)
                    sum_prot = round(sum(float(i.get("protein_g") or 0) for i in items), 1)
                    sum_fat = round(sum(float(i.get("fat_g") or 0) for i in items), 1)

                    st.markdown(
                        f"""
                        <div class="fp-macro-grid">
                          <div class="fp-macro-card cal">
                            <div class="fp-macro-label">卡路里</div>
                            <div class="fp-macro-val">{sum_cal} kcal</div>
                          </div>
                          <div class="fp-macro-card carb">
                            <div class="fp-macro-label">碳水</div>
                            <div class="fp-macro-val">{sum_carb:.1f} g</div>
                          </div>
                          <div class="fp-macro-card prot">
                            <div class="fp-macro-label">蛋白質</div>
                            <div class="fp-macro-val">{sum_prot:.1f} g</div>
                          </div>
                          <div class="fp-macro-card fat">
                            <div class="fp-macro-label">脂肪</div>
                            <div class="fp-macro-val">{sum_fat:.1f} g</div>
                          </div>
                        </div>
                        """,
                        unsafe_allow_html=True,
                    )

                    # 3. 單行清爽食材清單（點擊右側「›」展開該項克數與營養微調）
                    editing_idx = st.session_state.get("scan_edit_idx")
                    live_edited_item = None

                    for idx, it in enumerate(items):
                        it_name = str(it.get("name", "未命名食物"))
                        it_cal = round(float(it.get("calories") or 0))
                        it_w = float(it.get("weight_g") or 0)

                        with _hrow(f"fp_item_line_{idx}"):
                            row_l, row_r = st.columns([9, 1])
                            row_l.markdown(
                                f'<div class="fp-food-row"><span class="fp-food-name">{it_name}</span>'
                                f'<span class="fp-food-meta">{it_cal} kcal / {it_w:.1f} g</span></div>',
                                unsafe_allow_html=True,
                            )
                            chevron = "⌄" if editing_idx == idx else "›"
                            if row_r.button(chevron, key=f"scan_item_btn_{scan_rev}_{idx}", help="調整克數或刪除"):
                                st.session_state["scan_edit_idx"] = None if editing_idx == idx else idx
                                st.rerun()

                        if editing_idx == idx:
                            with st.container(border=True):
                                live_edited_item = _render_editable_food_card(it, f"scan_ed_{scan_rev}_{idx}")
                                with _hrow(f"fp_row_scan_ed_act_{idx}"):
                                    ec1, ec2 = st.columns(2)
                                    if ec1.button("✓ 套用修改", key=f"scan_apply_{scan_rev}_{idx}", type="primary", use_container_width=True):
                                        items[idx] = live_edited_item
                                        scan_res["items"] = items
                                        st.session_state["scan_result"] = scan_res
                                        st.session_state["scan_edit_idx"] = None
                                        st.session_state["scan_rev"] = scan_rev + 1
                                        st.rerun()
                                    if ec2.button("🗑️ 移除此項", key=f"scan_rm_{scan_rev}_{idx}", use_container_width=True):
                                        items.pop(idx)
                                        scan_res["items"] = items
                                        st.session_state["scan_result"] = scan_res
                                        st.session_state["scan_edit_idx"] = None
                                        st.session_state["scan_rev"] = scan_rev + 1
                                        st.rerun()

                    if scan_res.get("advice"):
                        st.caption(f"💡 {scan_res['advice']}")

                    st.write("")

                    # 4. 虛線「⊕ 更多食物」按鈕與展開加點面板
                    with _hrow("fp_btn_add_more"):
                        if st.button("⊕ 更多食物", key="scan_more_food_btn", use_container_width=True):
                            st.session_state["scan_show_add"] = not st.session_state.get("scan_show_add", False)
                            st.rerun()

                    if st.session_state.get("scan_show_add", False):
                        with st.container(border=True):
                            add_t1, add_t2 = st.tabs(["🔍 AI 搜尋加點", "✍️ 手動輸入"])
                            with add_t1:
                                q_add = st.text_input("輸入食物名稱與份量", placeholder="例：無糖豆漿 1杯、茶葉蛋 1顆", key=f"scan_add_q_{scan_rev}")
                                if st.button("✨ AI 查詢並加入", key="scan_add_ai_btn", type="primary", use_container_width=True) and q_add.strip():
                                    with st.spinner("AI 查詢營養成分中..."):
                                        extra_it = ai_service.search_food_nutrition(q_add.strip(), api_key)
                                    items.append(extra_it)
                                    scan_res["items"] = items
                                    st.session_state["scan_result"] = scan_res
                                    st.session_state["scan_show_add"] = False
                                    st.session_state["scan_rev"] = scan_rev + 1
                                    st.rerun()
                            with add_t2:
                                custom_new = _render_editable_food_card(
                                    {"name": "新食材", "weight_g": 100, "protein_g": 10.0, "carbs_g": 10.0, "fat_g": 3.0, "calories": 107},
                                    f"scan_add_man_{scan_rev}",
                                )
                                if st.button("➕ 加入清單", key="scan_add_man_btn", type="primary", use_container_width=True):
                                    items.append(custom_new)
                                    scan_res["items"] = items
                                    st.session_state["scan_result"] = scan_res
                                    st.session_state["scan_show_add"] = False
                                    st.session_state["scan_rev"] = scan_rev + 1
                                    st.rerun()

                    # 5. AI 快速修正連結（「看到什麼不對勁了嗎？讓我們知道」）
                    with _hrow("fp_btn_fix_link"):
                        if st.button("看到什麼不對勁了嗎？讓我們知道 ✎", key="scan_fix_toggle", use_container_width=True):
                            st.session_state["scan_show_fix"] = not st.session_state.get("scan_show_fix", False)
                            st.rerun()

                    if st.session_state.get("scan_show_fix", False):
                        with st.container(border=True):
                            fix_cmd = st.text_input(
                                "告訴 AI 哪裡需要修正",
                                placeholder="例：把石斑魚改成香煎雞腿排，白飯只吃一半",
                                key=f"scan_fix_in_{scan_rev}",
                            )
                            if st.button("✨ 立即由 AI 修正", key="scan_fix_run", type="primary", use_container_width=True) and fix_cmd.strip():
                                with st.spinner("AI 重新修正餐點中..."):
                                    adj = ai_service.adjust_meal_with_ai(items, fix_cmd.strip(), api_key)
                                scan_res["items"] = adj.get("items", items)
                                scan_res["advice"] = adj.get("advice", scan_res.get("advice", ""))
                                st.session_state["scan_result"] = scan_res
                                st.session_state["scan_show_fix"] = False
                                st.session_state["scan_edit_idx"] = None
                                st.session_state["scan_rev"] = scan_rev + 1
                                st.rerun()

                    # 6. 醒目藍色圓角「保存到餐點」主按鈕
                    with _hrow("fp_btn_save_blue"):
                        if st.button("保存到餐點", key="scan_save_meal_btn", use_container_width=True):
                            final_items = list(items)
                            if editing_idx is not None and live_edited_item is not None and 0 <= editing_idx < len(final_items):
                                final_items[editing_idx] = live_edited_item
                            if not final_items:
                                st.warning("清單內沒有食材，請先新增至少一項食物！")
                            else:
                                raw_adv = scan_res.get("advice", "")
                                full_advice = f"【{meal_title}】{raw_adv}" if meal_title else raw_adv
                                database.add_meal(date_str, meal_type, meal_time, final_items, full_advice)
                                for k in ("scan_result", "scan_img_b64", "scan_edit_idx", "scan_edit_title", "scan_show_add", "scan_show_fix"):
                                    st.session_state.pop(k, None)
                                st.success(f"已保存「{meal_title}」至 {meal_type}！")
                                st.rerun()

                    if st.button("← 放棄並重新拍照 / 選圖", key="scan_reset_btn", use_container_width=True):
                        for k in ("scan_result", "scan_img_b64", "scan_edit_idx", "scan_edit_title", "scan_show_add", "scan_show_fix"):
                            st.session_state.pop(k, None)
                        st.rerun()

        # 模式 2：AI 搜尋食物營養成分 + 可手動微調克數
        elif mode == "🔍 AI 搜尋食物營養":
            q_col1, q_col2 = st.columns([4, 1])
            query = q_col1.text_input("輸入食物名稱與份量", placeholder="例：7-11 舒肥雞胸肉 1包", key="ai_food_q")
            if q_col2.button("搜尋", type="primary", use_container_width=True) and query.strip():
                with st.spinner("AI 查詢營養成分中..."):
                    st.session_state["searched_food"] = ai_service.search_food_nutrition(query.strip(), api_key)

            st.caption("快速搜尋常用減脂食物：")
            tag_cols = st.columns(4)
            for idx, tag in enumerate(analytics.QUICK_FOOD_TAGS):
                if tag_cols[idx % 4].button(tag, key=f"qtag_{idx}", use_container_width=True):
                    with st.spinner(f"查詢「{tag}」..."):
                        st.session_state["searched_food"] = ai_service.search_food_nutrition(tag, api_key)

            found = st.session_state.get("searched_food")
            if found:
                with st.container(border=True):
                    edited_found = _render_editable_food_card(found, "search_res")
                    if found.get("advice"):
                        st.caption(f"💡 {found['advice']}")
                    sc1, sc2 = st.columns(2)
                    if sc1.button("➕ 加入待儲存組合", use_container_width=True):
                        cart = st.session_state.get("meal_cart", [])
                        cart.append(edited_found)
                        st.session_state["meal_cart"] = cart
                        st.session_state.pop("searched_food", None)
                        st.rerun()
                    if sc2.button(f"💾 直接存為{meal_type}", type="primary", use_container_width=True):
                        database.add_meal(date_str, meal_type, meal_time, [edited_found], found.get("advice", ""))
                        st.session_state.pop("searched_food", None)
                        st.success("已記錄餐點！")
                        st.rerun()

            cart = st.session_state.get("meal_cart", [])
            if cart:
                with st.container(border=True):
                    st.markdown(f"**🛒 待儲存組合 ({len(cart)} 項 · 共 {round(sum(i['calories'] for i in cart))} kcal)**")
                    for ci in cart:
                        st.write(f"- {ci['name']} ({ci['weight_g']}g) — {ci['calories']} kcal · P{ci['protein_g']}/C{ci['carbs_g']}/F{ci['fat_g']}")
                    cc1, cc2 = st.columns(2)
                    if cc1.button("清空組合", use_container_width=True):
                        st.session_state["meal_cart"] = []
                        st.rerun()
                    if cc2.button(f"💾 一併存為「{meal_type}」", type="primary", use_container_width=True):
                        database.add_meal(date_str, meal_type, meal_time, cart, "多項食物組合紀錄")
                        st.session_state["meal_cart"] = []
                        st.success("已儲存組合餐點！")
                        st.rerun()

        # 模式 3：手動克數輸入
        else:
            manual_default = {"name": "自訂減脂餐", "weight_g": 150, "protein_g": 25.0, "carbs_g": 20.0, "fat_g": 6.0, "calories": 234}
            edited_manual = _render_editable_food_card(manual_default, "manual_food")
            if st.button(f"💾 儲存手動餐點至「{meal_type}」", type="primary", use_container_width=True):
                database.add_meal(date_str, meal_type, meal_time, [edited_manual], "手動精準克數紀錄")
                st.success("已儲存手動餐點！")
                st.rerun()

    # 下方：當日飲食紀錄卡片清單
    with st.container(border=True):
        st.markdown(f"#### 📋 {date_str} 飲食紀錄 ({len(day_meals)} 餐)")
        if not day_meals:
            st.info("今日尚未記錄任何餐點。")
        for m in day_meals:
            with st.container(border=True):
                h1, h2 = st.columns([7, 3])
                h1.markdown(f"**{m['meal_type']}** `{m['meal_time']}` · 🔥 **{m['calories']} kcal**")
                h1.caption(f"蛋白 {m['protein_g']}g · 碳水 {m['carbs_g']}g · 脂肪 {m['fat_g']}g")
                if h2.button("🗑️ 刪除", key=f"del_m_{m['id']}", use_container_width=True):
                    database.delete_meal(m["id"])
                    st.rerun()

                for it in m.get("items", []):
                    st.write(f"• {it['name']} ({it['weight_g']}g) — {it['calories']} kcal (P{it['protein_g']}/C{it['carbs_g']}/F{it['fat_g']})")
                if m.get("advice"):
                    st.caption(f"💡 {m['advice']}")

                with st.expander("🪄 編輯克數 / AI 自然語言微調 / AI 加點"):
                    ai_cmd = st.text_input("AI 自然語言調整指令（例：地瓜只吃一半，多加一顆茶葉蛋）", key=f"ai_adj_in_{m['id']}")
                    if st.button("✨ 套用 AI 調整", key=f"ai_adj_btn_{m['id']}") and ai_cmd.strip():
                        with st.spinner("AI 重算餐點中..."):
                            adj = ai_service.adjust_meal_with_ai(m["items"], ai_cmd.strip(), api_key)
                            database.update_meal(m["id"], m["meal_type"], m["meal_time"], adj["items"], adj.get("advice", m["advice"]))
                            st.success("已套用 AI 調整！")
                            st.rerun()

                    add_q = st.text_input("AI 搜尋並加點食物到此餐", key=f"ai_add_in_{m['id']}", placeholder="例：無糖豆漿 1杯")
                    if st.button("➕ AI 搜尋並加點", key=f"ai_add_btn_{m['id']}") and add_q.strip():
                        with st.spinner("AI 搜尋中..."):
                            extra = ai_service.search_food_nutrition(add_q.strip(), api_key)
                            database.update_meal(m["id"], m["meal_type"], m["meal_time"], m["items"] + [extra], m["advice"])
                            st.success(f"已加點「{extra['name']}」！")
                            st.rerun()

                    st.markdown("**手動精細微調克數與營養素：**")
                    mod_items = [_render_editable_food_card(it, f"ed_{m['id']}_{i_idx}") for i_idx, it in enumerate(m.get("items", []))]
                    if st.button("💾 儲存克數修改", key=f"save_ed_{m['id']}", type="primary"):
                        database.update_meal(m["id"], m["meal_type"], m["meal_time"], mod_items, m["advice"])
                        st.success("已儲存修改！")
                        st.rerun()
