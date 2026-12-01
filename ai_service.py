"""
ai_service.py
所有 AI 功能（食物拍照辨識、食物營養搜尋、自然語言餐點調整、睡眠截圖解析、每日深度洞察）
全部封裝於此，只有在使用者點擊對應按鈕時才會被呼叫。
未填寫 API Key 或離線時自動啟用台灣減脂食物備援估算，不中斷操作。
"""

import base64
import io
import json
import os
import re
from typing import Any, Dict, List

import requests
from PIL import Image

from analytics import build_local_daily_insight

GEMINI_MODEL = "gemini-2.5-flash"


def _compress_image_to_b64(img_bytes: bytes, max_width: int = 800) -> str:
    img = Image.open(io.BytesIO(img_bytes)).convert("RGB")
    if img.width > max_width:
        ratio = max_width / float(img.width)
        img = img.resize((max_width, int(img.height * ratio)))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=78)
    return base64.b64encode(buf.getvalue()).decode("utf-8")


def _call_gemini_json(parts: List[Dict[str, Any]], api_key: str) -> Dict[str, Any]:
    secret_key = ""
    try:
        import streamlit as st

        if "GEMINI_API_KEY" in st.secrets:
            secret_key = str(st.secrets["GEMINI_API_KEY"]).strip()
    except Exception:
        pass
    key = (api_key or secret_key or os.getenv("GEMINI_API_KEY", "")).strip()
    if not key:
        raise ValueError("未設定 GEMINI_API_KEY")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent?key={key}"
    payload = {
        "contents": [{"parts": parts}],
        "generationConfig": {"responseMimeType": "application/json"},
    }
    resp = requests.post(url, json=payload, timeout=35)
    resp.raise_for_status()
    data = resp.json()
    text = data["candidates"][0]["content"]["parts"][0]["text"]
    cleaned = re.sub(r"```json\s*|```\s*", "", text, flags=re.IGNORECASE).strip()
    return json.loads(cleaned)


def local_food_fallback(query: str) -> Dict[str, Any]:
    q = query.lower()
    if "雞胸" in q:
        return {"name": query, "weight_g": 110, "calories": 135, "protein_g": 25.0, "carbs_g": 2.0, "fat_g": 2.5, "advice": "高蛋白低脂，減脂首選！"}
    if "蛋" in q:
        return {"name": query, "weight_g": 110, "calories": 155, "protein_g": 13.0, "carbs_g": 1.5, "fat_g": 10.5, "advice": "優質完整蛋白質來源。"}
    if "地瓜" in q:
        return {"name": query, "weight_g": 150, "calories": 185, "protein_g": 2.5, "carbs_g": 43.0, "fat_g": 0.4, "advice": "富含膳食纖維的低 GI 複合碳水。"}
    if "豆漿" in q:
        return {"name": query, "weight_g": 450, "calories": 175, "protein_g": 16.5, "carbs_g": 10.0, "fat_g": 7.5, "advice": "植物性高纖蛋白，無糖最佳。"}
    if "飯" in q:
        return {"name": query, "weight_g": 100, "calories": 183, "protein_g": 3.1, "carbs_g": 41.0, "fat_g": 0.3, "advice": "建議搭配蛋白質與蔬菜穩定血糖。"}
    if "乳清" in q:
        return {"name": query, "weight_g": 30, "calories": 120, "protein_g": 24.0, "carbs_g": 3.0, "fat_g": 1.5, "advice": "運動後快速吸收蛋白質。"}
    if "便當" in q or "雞腿" in q:
        return {"name": query, "weight_g": 420, "calories": 640, "protein_g": 34.0, "carbs_g": 72.0, "fat_g": 23.0, "advice": "去皮並減半白飯可省下約 200 kcal。"}
    if "青菜" in q or "花椰" in q or "蔬菜" in q:
        return {"name": query, "weight_g": 150, "calories": 45, "protein_g": 2.5, "carbs_g": 6.0, "fat_g": 1.5, "advice": "低熱量高飽足感纖維來源。"}
    if "鮭魚" in q or "壽司" in q:
        return {"name": query, "weight_g": 140, "calories": 250, "protein_g": 15.0, "carbs_g": 32.0, "fat_g": 6.5, "advice": "富含 Omega-3 健康脂肪。"}
    return {"name": query, "weight_g": 150, "calories": 220, "protein_g": 14.0, "carbs_g": 24.0, "fat_g": 7.0, "advice": "（離線估算模式）可於下方手動微調實際克數。"}


def analyze_food_image(img_bytes: bytes, api_key: str = "") -> Dict[str, Any]:
    try:
        b64 = _compress_image_to_b64(img_bytes, max_width=720)
        prompt = """你是台灣專業減脂營養師。請分析這張餐點照片，辨識每一道食物與估算重量，回傳繁體中文嚴格 JSON：
{
  "items": [
    {"name": "食物名稱", "weight_g": 120, "calories": 180, "protein_g": 24.0, "carbs_g": 5.0, "fat_g": 6.0}
  ],
  "advice": "一句減脂建議"
}"""
        return _call_gemini_json(
            [{"text": prompt}, {"inlineData": {"mimeType": "image/jpeg", "data": b64}}],
            api_key,
        )
    except Exception as e:
        return {
            "items": [
                {"name": "香煎雞胸肉 (範例估算)", "weight_g": 140, "calories": 215, "protein_g": 32.0, "carbs_g": 2.0, "fat_g": 8.0},
                {"name": "五穀飯", "weight_g": 120, "calories": 195, "protein_g": 4.5, "carbs_g": 41.0, "fat_g": 1.2},
                {"name": "水煮時蔬", "weight_g": 150, "calories": 55, "protein_g": 3.5, "carbs_g": 8.0, "fat_g": 1.0},
            ],
            "advice": f"目前為離線備援估算（{e}），於側邊欄輸入 Gemini API Key 即可啟用真實視覺掃描。",
        }


def search_food_nutrition(query: str, api_key: str = "") -> Dict[str, Any]:
    try:
        prompt = f"""你是台灣專業營養師。請查詢台灣常見份量「{query}」的營養成分，回傳繁體中文嚴格 JSON：
{{
  "name": "標準化食物名稱",
  "weight_g": 100,
  "calories": 150,
  "protein_g": 15.0,
  "carbs_g": 10.0,
  "fat_g": 5.0,
  "advice": "一句減脂評語"
}}"""
        return _call_gemini_json([{"text": prompt}], api_key)
    except Exception:
        return local_food_fallback(query)


def adjust_meal_with_ai(current_items: List[Dict[str, Any]], instruction: str, api_key: str = "") -> Dict[str, Any]:
    try:
        prompt = f"""你是台灣專業減脂營養師。目前餐點清單 JSON：
{json.dumps(current_items, ensure_ascii=False)}
使用者微調指令：「{instruction}」
請依指令增減項目或調整克數與三大營養素，回傳嚴格 JSON：
{{
  "items": [
    {{"name": "食物名稱", "weight_g": 100, "calories": 150, "protein_g": 15.0, "carbs_g": 10.0, "fat_g": 5.0}}
  ],
  "advice": "調整後的一句建議"
}}"""
        return _call_gemini_json([{"text": prompt}], api_key)
    except Exception:
        next_items = []
        for it in current_items:
            if "一半" in instruction and (it["name"][:2] in instruction or "飯" in instruction):
                next_items.append(
                    {
                        **it,
                        "weight_g": round(float(it.get("weight_g") or 100) * 0.5),
                        "calories": round(float(it.get("calories") or 0) * 0.5),
                        "protein_g": round(float(it.get("protein_g") or 0) * 0.5, 1),
                        "carbs_g": round(float(it.get("carbs_g") or 0) * 0.5, 1),
                        "fat_g": round(float(it.get("fat_g") or 0) * 0.5, 1),
                    }
                )
            else:
                next_items.append(it)
        if "加" in instruction:
            added_name = instruction.split("加")[-1].strip()
            if added_name:
                next_items.append(local_food_fallback(added_name))
        return {"items": next_items, "advice": "已套用本機快速估算調整，可再微調精準克數。"}


def analyze_sleep_screenshots(images_bytes: List[bytes], api_key: str = "") -> Dict[str, Any]:
    try:
        parts: List[Dict[str, Any]] = [
            {
                "text": """請解析這些小米運動健康 (Redmi Watch 4) 睡眠紀錄截圖，合併所有數值並回傳嚴格 JSON：
{
  "date": "YYYY-MM-DD",
  "source": "Redmi Watch 4",
  "score": 84,
  "total_hours": 11,
  "total_minutes": 6,
  "bed_time": "23:42",
  "efficiency": 100,
  "regularity": "早 57 分",
  "avg_bed_time": "00:39",
  "awake_count": 0,
  "awake_minutes": 0,
  "rem_pct": 28,
  "rem_hours": 3,
  "rem_minutes": 3,
  "light_pct": 40,
  "light_hours": 4,
  "light_minutes": 30,
  "deep_pct": 32,
  "deep_hours": 3,
  "deep_minutes": 33,
  "avg_hr": 62,
  "avg_spo2": 96,
  "breathing_score": 95
}"""
            }
        ]
        for raw in images_bytes[:3]:
            parts.append({"inlineData": {"mimeType": "image/jpeg", "data": _compress_image_to_b64(raw, 900)}})
        return _call_gemini_json(parts, api_key)
    except Exception:
        return {
            "date": "2026-12-01",
            "source": "Redmi Watch 4",
            "score": 84,
            "total_hours": 11,
            "total_minutes": 6,
            "bed_time": "23:42",
            "efficiency": 100,
            "regularity": "早 57 分",
            "avg_bed_time": "00:39",
            "awake_count": 0,
            "awake_minutes": 0,
            "rem_pct": 28,
            "rem_hours": 3,
            "rem_minutes": 3,
            "light_pct": 40,
            "light_hours": 4,
            "light_minutes": 30,
            "deep_pct": 32,
            "deep_hours": 3,
            "deep_minutes": 33,
            "avg_hr": 62,
            "avg_spo2": 96,
            "breathing_score": 95,
        }


def generate_daily_insight(
    day_meals: List[Dict[str, Any]],
    goals: Dict[str, Any],
    date_str: str,
    api_key: str = "",
) -> Dict[str, Any]:
    baseline = build_local_daily_insight(day_meals, goals, date_str)
    if not day_meals:
        return baseline
    try:
        summary = [
            {
                "meal_type": m["meal_type"],
                "meal_time": m["meal_time"],
                "items": m.get("items", []),
            }
            for m in day_meals
        ]
        prompt = f"""你是台灣臨床營養師與運動減脂顧問。請針對 {date_str} 的飲食紀錄進行「每日洞察」深度分析。
目標：熱量 {goals['daily_calories']} kcal、蛋白質 {goals['protein_target']}g、碳水 {goals['carbs_target']}g、脂肪 {goals['fat_target']}g。
飲食紀錄：{json.dumps(summary, ensure_ascii=False)}

請回傳繁體中文嚴格 JSON（數值不得為 null）：
{{
  "overview": {{"rating": "優秀|良好|需加強", "emoji": "😉", "summary": "一句簡短總評"}},
  "radar": {{"卡路里": 75, "間隔": 70, "風險": 80, "多樣性": 65, "營養": 72}},
  "today_advice": "熱量與減脂代謝建議",
  "meals_comment": "三餐分配與血糖波動建議",
  "diversity": {{"grains": 1, "vegetables": 1, "fruits": 0, "protein": 2, "dairy": 0, "healthyFat": 0}},
  "diversity_comment": "缺乏種類與補充建議",
  "interval_comment": "進食窗口與斷食建議",
  "risk_comment": "高鈉/加工/飽和脂肪風險分析",
  "nutrition_detail": {{"sugar": 15.7, "fiber": 5.0, "saturated_fat": 7.0, "trans_fat": 0.0, "cholesterol": 182}},
  "minerals": {{
    "calcium_mg": 122, "phosphorus_mg": 595, "potassium_mg": 1513, "sodium_mg": 1600,
    "magnesium_mg": 135, "sulfur_mg": 400, "chloride_mg": 500, "iron_mg": 5.0,
    "zinc_mg": 5.3, "copper_mg": 0.25, "manganese_mg": 1.26, "iodine_ug": 62,
    "cobalt_ug": 2, "molybdenum_ug": 4, "selenium_ug": 78, "fluoride_ug": 20, "chromium_ug": 2
  }},
  "vitamins": {{
    "vitA_ug": 341, "vitB1_mg": 0.15, "vitB2_mg": 0.31, "vitB3_mg": 12.5,
    "vitB5_mg": 3.1, "vitB6_mg": 1.05, "vitB7_ug": 6, "vitB9_ug": 74,
    "vitB12_ug": 5.0, "vitC_mg": 64, "vitD_ug": 10.0, "vitE_mg": 3.1, "vitK_ug": 32
  }}
}}"""
        ai = _call_gemini_json([{"text": prompt}], api_key)
        merged = dict(baseline)
        merged["is_ai_generated"] = True
        for k in ("overview", "radar", "diversity", "nutrition_detail", "minerals", "vitamins"):
            if isinstance(ai.get(k), dict):
                merged[k] = {**baseline[k], **ai[k]}
        for k in ("today_advice", "meals_comment", "diversity_comment", "interval_comment", "risk_comment"):
            if ai.get(k):
                merged[k] = ai[k]
        return merged
    except Exception:
        baseline["is_ai_generated"] = False
        return baseline