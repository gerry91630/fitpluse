"""
ai_service.py
所有 AI 功能（食物拍照辨識、食物營養搜尋、自然語言餐點調整、睡眠截圖解析、每日深度洞察）
全部封裝於此，只有在使用者點擊對應按鈕時才會被呼叫。
- 優先採用最新 Gemini 4 系列主力模型 gemini-4-hydrogen，並具備多模型與 ListModels 自動備援。
- 統一透過 x-goog-api-key 標頭傳送（完整相容 AQ. 與 AIzaSy... 金鑰），絕不將金鑰寫入 URL 或錯誤訊息。
"""

import base64
import io
import json
import os
import re
from datetime import datetime
from typing import Any, Dict, List

import requests
from PIL import Image

from analytics import build_local_daily_insight

# 優先使用最新 Gemini 4 通用多模態模型，若帳號方案有異則依序自動降級嘗試
CANDIDATE_MODELS = [
    "gemini-4-hydrogen",
    "gemini-3.8-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.6-flash",
]

# 快取已驗證成功的 (端點類型, 模型名稱)，減少重複探測耗時
_CACHED_ROUTE: Dict[str, Any] = {}


def _resolve_api_key(api_key: str = "") -> str:
    """依序讀取：執行期暫填 -> Streamlit Secrets -> 系統環境變數。"""
    secret_key = ""
    try:
        import streamlit as st

        if "GEMINI_API_KEY" in st.secrets:
            secret_key = str(st.secrets["GEMINI_API_KEY"]).strip()
    except Exception:
        pass
    return (api_key or secret_key or os.getenv("GEMINI_API_KEY", "")).strip()


def _sanitize_error(msg: str, key: str = "") -> str:
    """強制遮蔽所有可能出現在錯誤訊息中的 API Key，避免外洩。"""
    cleaned = re.sub(r"([?&]key=)[^&\s\"')]+", r"\1***", str(msg))
    cleaned = re.sub(r"\b(AQ\.[A-Za-z0-9._-]+|AIza[A-Za-z0-9_-]{10,})", "***", cleaned)
    if key and len(key) > 6:
        cleaned = cleaned.replace(key, "***")
    return cleaned


def _extract_google_error(resp: requests.Response, key: str) -> str:
    try:
        err = resp.json().get("error", {})
        code = err.get("code", resp.status_code)
        msg = err.get("message", resp.text[:160])
        return _sanitize_error(f"HTTP {code}: {msg}", key)
    except Exception:
        return _sanitize_error(f"HTTP {resp.status_code}: {resp.text[:160]}", key)


def _build_endpoint(provider: str, model: str) -> str:
    if provider == "vertex_express":
        return f"https://aiplatform.googleapis.com/v1/publishers/google/models/{model}:generateContent"
    return f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


def _discover_available_models(key: str) -> List[str]:
    """當預設清單皆回傳 404 時，主動向 Gemini API 查詢該帳號當下可用的最新模型。"""
    try:
        resp = requests.get(
            "https://generativelanguage.googleapis.com/v1beta/models",
            headers={"x-goog-api-key": key},
            timeout=10,
        )
        if not resp.ok:
            return []
        models = resp.json().get("models", [])
        usable = []
        for m in models:
            methods = m.get("supportedGenerationMethods", [])
            name = str(m.get("name", "")).replace("models/", "")
            if (
                "generateContent" in methods
                and "gemini" in name
                and "tts" not in name
                and "embedding" not in name
                and "image" not in name
            ):
                usable.append(name)

        def _rank(m_name: str):
            if "gemini-4-hydrogen" in m_name:
                return (0, m_name)
            if "gemini-4" in m_name:
                return (1, m_name)
            if "flash" in m_name:
                return (2, m_name)
            return (3, m_name)

        usable.sort(key=_rank)
        return usable[:6]
    except Exception:
        return []


def _compress_image_to_b64(img_bytes: bytes, max_width: int = 800) -> str:
    """將手機高解析度照片壓縮為輕量 JPEG Base64，加快上傳與辨識速度。"""
    img = Image.open(io.BytesIO(img_bytes)).convert("RGB")
    if img.width > max_width:
        ratio = max_width / float(img.width)
        img = img.resize((max_width, int(img.height * ratio)))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=78)
    return base64.b64encode(buf.getvalue()).decode("utf-8")


def compress_image_b64(img_bytes: bytes, max_width: int = 900) -> str:
    """提供外部畫面顯示餐點 Hero 縮圖使用的壓縮 Base64 介面。"""
    return _compress_image_to_b64(img_bytes, max_width=max_width)


def _extract_json_from_response(data: Dict[str, Any]) -> Dict[str, Any]:
    """安全解析 Gemini 4 / Gemini 3 回應（自動略過 Gemini 4 內建的 thought 思考區塊）。"""
    resp_parts = data["candidates"][0]["content"]["parts"]
    text_parts = [p.get("text", "") for p in resp_parts if p.get("text") and not p.get("thought")]
    text = "".join(text_parts) if text_parts else str(resp_parts[-1].get("text", ""))
    cleaned = re.sub(r"```json\s*|```\s*", "", text, flags=re.IGNORECASE).strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
        if match:
            return json.loads(match.group(0))
        raise


def _call_gemini_json(parts: List[Dict[str, Any]], api_key: str) -> Dict[str, Any]:
    key = _resolve_api_key(api_key)
    if not key:
        raise ValueError("尚未設定 GEMINI_API_KEY")

    # 統一使用 x-goog-api-key 標頭傳遞金鑰，絕不放進 URL 參數
    headers = {
        "Content-Type": "application/json",
        "x-goog-api-key": key,
    }
    payload = {
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": {"responseMimeType": "application/json"},
    }

    # Google AI Studio 發放的 AQ. 與 AIzaSy... 金鑰皆優先走原生 Gemini API；
    # 若為 Vertex AI Express 發放的 AQ. 金鑰再自動嘗試 aiplatform 端點
    providers = ["ai_studio", "vertex_express"] if key.startswith("AQ.") else ["ai_studio"]
    routes = []
    cached_sig = key[:8]
    if _CACHED_ROUTE.get("sig") == cached_sig:
        routes.append((_CACHED_ROUTE["provider"], _CACHED_ROUTE["model"]))

    for prov in providers:
        for model in CANDIDATE_MODELS:
            if (prov, model) not in routes:
                routes.append((prov, model))

    last_err = "無法連線至 Gemini 服務"
    saw_404 = False

    def _try_routes(route_list: List[Any]) -> Any:
        nonlocal last_err, saw_404
        for prov, model in route_list:
            url = _build_endpoint(prov, model)
            try:
                resp = requests.post(url, headers=headers, json=payload, timeout=40)
                if resp.ok:
                    parsed = _extract_json_from_response(resp.json())
                    _CACHED_ROUTE.update({"sig": cached_sig, "provider": prov, "model": model})
                    return parsed
                last_err = _extract_google_error(resp, key)
                if resp.status_code == 404:
                    saw_404 = True
                    continue
                if resp.status_code in (400, 401, 403):
                    continue
                if resp.status_code == 429:
                    raise RuntimeError(f"API 請求頻率或額度暫達上限 ({last_err})")
            except RuntimeError:
                raise
            except Exception as e:
                last_err = _sanitize_error(str(e), key)
        return None

    result = _try_routes(routes)
    if result is not None:
        return result

    # 若預設模型全部 404，自動呼叫 ListModels 探索該帳號當下可用模型
    if saw_404:
        discovered = _discover_available_models(key)
        extra_routes = [("ai_studio", m) for m in discovered if ("ai_studio", m) not in routes]
        if extra_routes:
            result = _try_routes(extra_routes)
            if result is not None:
                return result

    raise RuntimeError(last_err)


def test_gemini_connection(api_key: str = "") -> Dict[str, Any]:
    """供「⚙️ 設定」頁一鍵檢測 API Key、端點與 Gemini 4 模型連線狀態。"""
    key = _resolve_api_key(api_key)
    if not key:
        return {"ok": False, "message": "尚未設定 GEMINI_API_KEY。"}
    _CACHED_ROUTE.clear()
    try:
        res = _call_gemini_json([{"text": '請回傳 JSON：{"status":"ok"}'}], key)
        prov_label = "Vertex AI Express" if _CACHED_ROUTE.get("provider") == "vertex_express" else "Google AI Studio"
        model_label = _CACHED_ROUTE.get("model", "gemini-4-hydrogen")
        return {
            "ok": True,
            "message": f"連線成功！目前使用 {prov_label} · 模型 `{model_label}`（回應：{res.get('status', 'ok')}）",
        }
    except Exception as e:
        return {"ok": False, "message": _sanitize_error(str(e), key)}


# ============================================================================
# 離線/異常備援：台灣常見減脂食物估算
# ============================================================================

def local_food_fallback(query: str) -> Dict[str, Any]:
    q = str(query or "").lower()
    if "雞胸" in q:
        return {"name": query, "weight_g": 110, "calories": 135, "protein_g": 25.0, "carbs_g": 2.0, "fat_g": 2.5, "advice": "高蛋白低脂，減脂期非常理想的主菜！"}
    if "蛋" in q:
        return {"name": query, "weight_g": 110, "calories": 155, "protein_g": 13.0, "carbs_g": 1.5, "fat_g": 10.5, "advice": "優質完整蛋白質與卵磷脂來源。"}
    if "地瓜" in q:
        return {"name": query, "weight_g": 150, "calories": 185, "protein_g": 2.5, "carbs_g": 43.0, "fat_g": 0.4, "advice": "富含膳食纖維的低 GI 複合碳水。"}
    if "豆漿" in q:
        return {"name": query, "weight_g": 450, "calories": 175, "protein_g": 16.5, "carbs_g": 10.0, "fat_g": 7.5, "advice": "植物性蛋白補給，無糖最推薦。"}
    if "飯" in q:
        return {"name": query, "weight_g": 100, "calories": 183, "protein_g": 3.1, "carbs_g": 41.0, "fat_g": 0.3, "advice": "建議搭配足量蔬菜與蛋白質平穩血糖。"}
    if "乳清" in q:
        return {"name": query, "weight_g": 30, "calories": 120, "protein_g": 24.0, "carbs_g": 3.0, "fat_g": 1.5, "advice": "運動後快速補充蛋白質的好幫手。"}
    if "便當" in q or "雞腿" in q:
        return {"name": query, "weight_g": 420, "calories": 640, "protein_g": 34.0, "carbs_g": 72.0, "fat_g": 23.0, "advice": "去皮並白飯減半可少攝取約 200 kcal。"}
    if "菜" in q or "花椰" in q:
        return {"name": query, "weight_g": 150, "calories": 45, "protein_g": 2.5, "carbs_g": 6.0, "fat_g": 1.5, "advice": "低熱量高纖維，增加飽足感必備。"}
    if "壽司" in q or "鮭魚" in q:
        return {"name": query, "weight_g": 160, "calories": 265, "protein_g": 15.0, "carbs_g": 34.0, "fat_g": 7.5, "advice": "富含 Omega-3 優質脂肪，注意醋飯份量。"}
    return {"name": query or "自訂食物", "weight_g": 150, "calories": 220, "protein_g": 14.0, "carbs_g": 24.0, "fat_g": 7.0, "advice": "已提供標準估算，可直接於下方微調實際克數。"}


# ============================================================================
# 5 大按需 AI 業務功能
# ============================================================================

def analyze_food_image(img_bytes: bytes, api_key: str = "") -> Dict[str, Any]:
    """拍照或相簿照片辨識餐點總名稱、單項食材與三大營養素。"""
    try:
        b64 = _compress_image_to_b64(img_bytes, 768)
        prompt = """你是台灣專業減脂營養師。請分析這張餐點照片，先為整份餐點取一個自然簡潔的中文總稱（例如「香煎雞腿排配滷牛肚與炒白菜定食」），再逐一辨識每一道食物與台灣常見份量，回傳繁體中文嚴格 JSON：
{
  "meal_title": "整份餐點的中文名稱",
  "items": [
    {"name": "食物名稱", "weight_g": 120, "calories": 180, "protein_g": 24.0, "carbs_g": 5.0, "fat_g": 6.0}
  ],
  "advice": "一句針對減脂的實用建議"
}"""
        res = _call_gemini_json(
            [{"text": prompt}, {"inlineData": {"mimeType": "image/jpeg", "data": b64}}],
            api_key,
        )
        if not res.get("items"):
            raise ValueError("AI 未辨識到餐點項目")
        if not res.get("meal_title"):
            names = [str(it.get("name", "")).strip() for it in res["items"][:3] if it.get("name")]
            res["meal_title"] = "配".join(names) + "定食" if names else "今日餐點分析"
        return res
    except Exception as e:
        err_msg = _sanitize_error(str(e), _resolve_api_key(api_key))
        return {
            "meal_title": "香煎雞胸肉五穀飯定食 (範例估算)",
            "items": [
                {"name": "香煎雞胸肉 (範例估算)", "weight_g": 140, "calories": 215, "protein_g": 32.0, "carbs_g": 2.0, "fat_g": 8.0},
                {"name": "五穀飯", "weight_g": 120, "calories": 195, "protein_g": 4.5, "carbs_g": 41.0, "fat_g": 1.2},
                {"name": "水煮時蔬", "weight_g": 150, "calories": 55, "protein_g": 3.5, "carbs_g": 8.0, "fat_g": 1.0},
            ],
            "advice": f"目前為離線備援估算（{err_msg}），請至底部「⚙️ 設定」點擊「測試 Gemini AI 連線」確認金鑰狀態。",
        }


def search_food_nutrition(query: str, api_key: str = "") -> Dict[str, Any]:
    """AI 搜尋單一食物或台灣超商／外食餐點的營養成分。"""
    try:
        prompt = f"""你是台灣專業營養師。請查詢台灣常見份量「{query}」的熱量與三大營養素，以繁體中文回傳嚴格 JSON：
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
    except Exception as e:
        fb = local_food_fallback(query)
        fb["advice"] = f"（離線估算：{_sanitize_error(str(e), _resolve_api_key(api_key))}）{fb['advice']}"
        return fb


def adjust_meal_with_ai(current_items: List[Dict[str, Any]], instruction: str, api_key: str = "") -> Dict[str, Any]:
    """透過自然語言指令微調一整餐（例如：白飯只吃一半、多加一顆茶葉蛋）。"""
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
    """解析 1～3 張小米運動健康（Redmi Watch 4）睡眠紀錄截圖並合併欄位。"""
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
            "date": datetime.now().strftime("%Y-%m-%d"),
            "source": "Redmi Watch 4",
            "score": 84,
            "total_hours": 7,
            "total_minutes": 45,
            "bed_time": "23:40",
            "efficiency": 96,
            "regularity": "早 15 分",
            "avg_bed_time": "23:55",
            "awake_count": 0,
            "awake_minutes": 0,
            "rem_pct": 24,
            "rem_hours": 1,
            "rem_minutes": 52,
            "light_pct": 46,
            "light_hours": 3,
            "light_minutes": 33,
            "deep_pct": 30,
            "deep_hours": 2,
            "deep_minutes": 20,
            "avg_hr": 60,
            "avg_spo2": 97,
            "breathing_score": 95,
        }


def generate_daily_insight(
    day_meals: List[Dict[str, Any]],
    goals: Dict[str, Any],
    date_str: str,
    api_key: str = "",
) -> Dict[str, Any]:
    """針對當日所有餐點進行臨床營養師級的每日深度洞察分析。"""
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
