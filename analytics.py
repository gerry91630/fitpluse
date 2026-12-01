"""
analytics.py
包含：
1. 運動 MET 熱量資料庫（籃球、羽球、匹克球、跑步等）
2. 心率與睡眠個人基準標準差引擎（>1σ 需要注意、>2σ 需及時關心及調整）
3. 小米手錶運動檔案解析器（GPX / TCX / CSV，已移除 .fit 需求）
4. 每日營養洞察即時估算引擎（五維雷達、9大健康專題、多樣性、24小時進食間隔、17礦物質、13維生素）
"""

import csv
import io
import math
import re
import xml.etree.ElementTree as ET
from datetime import datetime
from typing import Any, Dict, List, Optional

SPORT_CATALOG = {
    "籃球": {"icon": "🏀", "sub_types": [("全場比賽", 8.0), ("半場鬥牛", 6.5), ("投籃練習", 4.5)]},
    "羽球": {"icon": "🏸", "sub_types": [("單打競技", 7.0), ("雙打對練", 5.5), ("休閒拉球", 4.5)]},
    "匹克球": {"icon": "🏓", "sub_types": [("競技比賽", 6.8), ("雙打對打", 5.2), ("休閒練習", 4.2)]},
    "跑步": {"icon": "🏃", "sub_types": [("輕鬆有氧跑 (6:30/km)", 8.3), ("配速跑 (5:30/km)", 9.8), ("間歇衝刺", 11.5)]},
    "重訓": {"icon": "🏋️", "sub_types": [("肌肥大訓練", 5.0), ("高強度循環", 6.5)]},
    "腳踏車": {"icon": "🚴", "sub_types": [("休閒騎行", 6.0), ("中強度公路", 8.0)]},
    "游泳": {"icon": "🏊", "sub_types": [("蛙式 / 輕鬆游", 6.0), ("自由式訓練", 8.5)]},
    "快走": {"icon": "🚶", "sub_types": [("健走 (5.5 km/h)", 4.3), ("坡度快走", 5.5)]},
}

MEAL_TYPES = ["早餐", "午餐", "晚餐", "運動後補充", "點心"]

QUICK_FOOD_TAGS = [
    "7-11 舒肥雞胸肉 1包",
    "無糖高纖豆漿 450ml",
    "茶葉蛋 2顆",
    "烤地瓜 150g",
    "滷雞腿便當(飯半)",
    "水煮花椰菜 150g",
    "乳清蛋白 1匙",
    "鮭魚握壽司 4貫",
]

FASTING_PLANS = {
    "14:10": {"label": "14:10 輕斷食", "fast_hours": 14, "desc": "新手入門，溫和控糖"},
    "16:8": {"label": "16:8 黃金減脂", "fast_hours": 16, "desc": "最推薦減脂節奏"},
    "18:6": {"label": "18:6 進階燃脂", "fast_hours": 18, "desc": "延長脂肪氧化時間"},
    "20:4": {"label": "20:4 戰士斷食", "fast_hours": 20, "desc": "高階間歇斷食"},
}


def calc_met_calories(met: float, weight_kg: float, duration_min: float) -> int:
    return max(1, round(float(met) * float(weight_kg) * (float(duration_min) / 60.0)))


def get_sleep_total_hours(sleep_rec: Optional[Dict[str, Any]]) -> Optional[float]:
    if not sleep_rec:
        return None
    hrs = (float(sleep_rec.get("total_hours") or 0)) + (float(sleep_rec.get("total_minutes") or 0)) / 60.0
    return round(hrs, 2)


# ============================================================================
# 個人基準平均值與標準差 (Mean ± SD) 異常判定引擎
# ============================================================================

def calc_stats(values: List[Any], decimals: int = 1) -> Optional[Dict[str, Any]]:
    nums = [float(v) for v in values if v is not None and v != "" and not math.isnan(float(v))]
    n = len(nums)
    if n == 0:
        return None
    mean = sum(nums) / n
    variance = sum((x - mean) ** 2 for x in nums) / n
    sd = math.sqrt(variance)
    return {
        "count": n,
        "mean": round(mean, decimals),
        "sd": round(sd, decimals),
        "plus1": round(mean + sd, decimals),
        "minus1": round(mean - sd, decimals),
        "plus2": round(mean + 2 * sd, decimals),
        "minus2": round(mean - 2 * sd, decimals),
    }


def evaluate_sd_status(value: Any, stats: Optional[Dict[str, Any]], unit: str = "") -> Dict[str, Any]:
    """
    分級規則：
    - ±1σ 內：正常
    - 超過 1 個標準差 (>1σ)：需要注意 (severity=1)
    - 超過 2 個標準差 (>2σ)：需及時關心及調整 (severity=2)
    """
    if value is None or value == "":
        return {
            "level": "none",
            "severity": 0,
            "z_text": "--",
            "short_label": "尚無數據",
            "label": "尚無數據",
            "detail": "尚未記錄數據",
            "color": "#64748B",
        }
    if not stats or stats["count"] < 2:
        return {
            "level": "insufficient",
            "severity": 0,
            "z_text": "--",
            "short_label": "累積基準中",
            "label": "需至少 2 筆建立標準差",
            "detail": "累積 2 筆以上紀錄後將自動計算個人平均與標準差",
            "color": "#64748B",
        }

    v = float(value)
    diff = v - stats["mean"]
    z = diff / stats["sd"] if stats["sd"] > 0 else 0.0
    abs_z = abs(z)
    z_text = f"{'+' if z >= 0 else ''}{z:.2f}σ"
    dir_text = "高於平均" if diff > 0 else ("低於平均" if diff < 0 else "與平均一致")
    diff_text = f"{'+' if diff >= 0 else ''}{diff:.1f}{unit}"

    if abs_z > 2:
        return {
            "level": "critical",
            "severity": 2,
            "z_text": z_text,
            "short_label": f"🔴 >2σ 及時調整 ({z_text})",
            "label": f"超過 2 個標準差 ({z_text})・需及時關心及調整",
            "detail": f"{dir_text} {diff_text}，已超出個人基準 ±2σ，請及時關心身體狀態並調整作息或訓練量。",
            "color": "#F43F5E",
        }
    if abs_z > 1:
        return {
            "level": "warning",
            "severity": 1,
            "z_text": z_text,
            "short_label": f"🟡 >1σ 需要注意 ({z_text})",
            "label": f"超過 1 個標準差 ({z_text})・需要注意",
            "detail": f"{dir_text} {diff_text}，已超出個人基準 ±1σ，建議留意疲勞累積與恢復狀況。",
            "color": "#F59E0B",
        }
    return {
        "level": "normal",
        "severity": 0,
        "z_text": z_text,
        "short_label": f"🟢 正常 ({z_text})",
        "label": f"正常基準內 ({z_text})",
        "detail": "落在個人正常基準 (±1σ) 範圍內，狀態穩定。",
        "color": "#10B981",
    }


def get_morning_hr_zone(hr: Optional[int]) -> str:
    if not hr:
        return "-"
    if hr < 60:
        return "運動員水準"
    if hr <= 75:
        return "正常良好"
    if hr <= 80:
        return "略高留意"
    return "偏高注意疲勞"


# ============================================================================
# 運動檔案解析器 (支援 .GPX / .TCX / .CSV，已移除 .FIT)
# ============================================================================

def map_sport_name(raw_name: str = ""):
    s = str(raw_name).lower()
    if "run" in s or "跑" in s:
        return "跑步", "輕鬆有氧跑 (6:30/km)"
    if "basket" in s or "籃球" in s:
        return "籃球", "全場比賽"
    if "badminton" in s or "羽球" in s:
        return "羽球", "雙打對練"
    if "pickle" in s or "匹克" in s:
        return "匹克球", "雙打對打"
    if "cycl" in s or "bike" in s or "車" in s:
        return "腳踏車", "休閒騎行"
    if "swim" in s or "泳" in s:
        return "游泳", "蛙式 / 輕鬆游"
    if "walk" in s or "走" in s:
        return "快走", "健走 (5.5 km/h)"
    return "重訓", "肌肥大訓練"


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = (
        math.sin(dlat / 2) ** 2
        + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(dlon / 2) ** 2
    )
    return r * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def parse_gpx(xml_text: str, user_weight: float = 75.0) -> Dict[str, Any]:
    root = ET.fromstring(xml_text)
    pts = [el for el in root.iter() if el.tag.endswith("trkpt")]
    name_el = next((el.text for el in root.iter() if el.tag.endswith("name") and el.text), "")
    type_el = next((el.text for el in root.iter() if el.tag.endswith("type") and el.text), name_el)
    sport_type, sub_type = map_sport_name(type_el)

    total_km = 0.0
    times: List[datetime] = []
    hrs: List[int] = []
    prev_coord = None

    for pt in pts:
        try:
            lat = float(pt.attrib.get("lat", ""))
            lon = float(pt.attrib.get("lon", ""))
            if prev_coord:
                total_km += _haversine_km(prev_coord[0], prev_coord[1], lat, lon)
            prev_coord = (lat, lon)
        except ValueError:
            pass

        for child in pt.iter():
            if child.tag.endswith("time") and child.text:
                try:
                    t = datetime.fromisoformat(child.text.replace("Z", "+00:00"))
                    times.append(t)
                except ValueError:
                    pass
            elif child.tag.endswith("hr") and child.text:
                try:
                    v = int(child.text)
                    if 30 < v < 240:
                        hrs.append(v)
                except ValueError:
                    pass

    duration_min = max(1, round((times[-1] - times[0]).total_seconds() / 60)) if len(times) >= 2 else 30
    date_str = times[0].strftime("%Y-%m-%d") if times else datetime.now().strftime("%Y-%m-%d")
    start_ts = int(times[0].timestamp()) if times else None
    avg_hr = round(sum(hrs) / len(hrs)) if hrs else None
    met = SPORT_CATALOG[sport_type]["sub_types"][0][1]
    calories = calc_met_calories(met, user_weight, duration_min)

    return {
        "date": date_str,
        "start_timestamp": start_ts,
        "type": sport_type,
        "sub_type": sub_type,
        "duration": duration_min,
        "distance": round(total_km, 2) if total_km > 0.05 else None,
        "avg_hr": avg_hr,
        "calories": calories,
        "source": "小米手錶 GPX 匯入",
        "note": f"匯入自 GPX：{name_el}" if name_el else "匯入自 GPX 檔",
    }


def parse_tcx(xml_text: str, user_weight: float = 75.0) -> Dict[str, Any]:
    root = ET.fromstring(xml_text)
    act = next((el for el in root.iter() if el.tag.endswith("Activity")), None)
    sport_attr = act.attrib.get("Sport", "") if act is not None else ""
    sport_type, sub_type = map_sport_name(sport_attr)

    id_text = next((el.text for el in root.iter() if el.tag.endswith("Id") and el.text), "")
    date_str = id_text[:10] if len(id_text) >= 10 else datetime.now().strftime("%Y-%m-%d")

    total_sec = sum(float(el.text) for el in root.iter() if el.tag.endswith("TotalTimeSeconds") and el.text)
    total_m = sum(float(el.text) for el in root.iter() if el.tag.endswith("DistanceMeters") and el.text)
    total_cal = sum(float(el.text) for el in root.iter() if el.tag.endswith("Calories") and el.text)

    hrs = []
    for hr_el in root.iter():
        if hr_el.tag.endswith("HeartRateBpm"):
            val_el = next((c for c in hr_el if c.tag.endswith("Value") and c.text), None)
            if val_el is not None:
                try:
                    v = int(float(val_el.text))
                    if 30 < v < 240:
                        hrs.append(v)
                except ValueError:
                    pass

    duration_min = max(1, round(total_sec / 60)) if total_sec > 0 else 30
    avg_hr = round(sum(hrs) / len(hrs)) if hrs else None
    met = SPORT_CATALOG[sport_type]["sub_types"][0][1]
    calories = round(total_cal) if total_cal > 0 else calc_met_calories(met, user_weight, duration_min)

    return {
        "date": date_str,
        "start_timestamp": id_text or date_str,
        "type": sport_type,
        "sub_type": sub_type,
        "duration": duration_min,
        "distance": round(total_m / 1000, 2) if total_m > 50 else None,
        "avg_hr": avg_hr,
        "calories": calories,
        "source": "小米手錶 TCX 匯入",
        "note": f"匯入自 TCX ({sport_attr or 'Redmi Watch'})",
    }


def parse_csv_workouts(csv_text: str, user_weight: float = 75.0) -> List[Dict[str, Any]]:
    reader = csv.DictReader(io.StringIO(csv_text.strip()))
    workouts = []
    for row in reader:
        lower = {k.strip().lower(): (v or "").strip() for k, v in row.items() if k}

        def pick(keys):
            for k, v in lower.items():
                if any(kw in k for kw in keys) and v:
                    return v
            return ""

        raw_date = pick(["date", "time", "日期"])
        date_str = raw_date[:10] if re.match(r"^\d{4}-\d{2}-\d{2}", raw_date) else datetime.now().strftime("%Y-%m-%d")
        sport_type, sub_type = map_sport_name(pick(["sport", "type", "運動"]))
        duration = max(1, int(float(pick(["duration", "min", "時長"]) or 30)))
        dist_raw = pick(["dist", "km", "距離"])
        distance = round(float(dist_raw), 2) if dist_raw else None
        hr_raw = pick(["hr", "heart", "心率"])
        avg_hr = int(float(hr_raw)) if hr_raw else None
        cal_raw = pick(["cal", "kcal", "熱量"])
        met = SPORT_CATALOG[sport_type]["sub_types"][0][1]
        calories = int(float(cal_raw)) if cal_raw else calc_met_calories(met, user_weight, duration)

        workouts.append(
            {
                "date": date_str,
                "type": sport_type,
                "sub_type": sub_type,
                "duration": duration,
                "distance": distance,
                "avg_hr": avg_hr,
                "calories": calories,
                "source": "小米手錶 CSV 匯入",
                "note": "匯入自 CSV 運動紀錄",
            }
        )
    return workouts


# ============================================================================
# 每日營養深度洞察（即時基準計算引擎）
# ============================================================================

def build_local_daily_insight(
    day_meals: List[Dict[str, Any]],
    goals: Dict[str, Any],
    date_str: str,
) -> Dict[str, Any]:
    all_items = []
    for m in day_meals:
        for it in m.get("items", []):
            all_items.append({**it, "meal_type": m.get("meal_type"), "meal_time": m.get("meal_time")})

    total_cal = round(sum(float(m.get("calories") or 0) for m in day_meals))
    total_p = round(sum(float(m.get("protein_g") or 0) for m in day_meals), 1)
    total_c = round(sum(float(m.get("carbs_g") or 0) for m in day_meals), 1)
    total_f = round(sum(float(m.get("fat_g") or 0) for m in day_meals), 1)

    diversity = {"grains": 0, "vegetables": 0, "fruits": 0, "protein": 0, "dairy": 0, "healthyFat": 0}
    risk_items = []
    for it in all_items:
        n = str(it.get("name", ""))
        if re.search(r"飯|麵|地瓜|燕麥|麵包|吐司|饅頭|藜麥|玉米|馬鈴薯|穀", n):
            diversity["grains"] += 1
        if re.search(r"菜|花椰|沙拉|菇|番茄|菠菜|高麗|蘿蔔|蔬菜|蔬|海帶|木耳", n):
            diversity["vegetables"] += 1
        if re.search(r"果|蘋果|香蕉|芭樂|奇異果|莓|橘|葡萄|木瓜|梨", n):
            diversity["fruits"] += 1
        if re.search(r"雞|蛋|魚|牛|豬|蝦|豆|豆腐|豆漿|乳清|肉|海鮮|鮪|鮭", n):
            diversity["protein"] += 1
        if re.search(r"奶|優格|起司|乳酪|鮮乳|牛乳", n):
            diversity["dairy"] += 1
        if re.search(r"堅果|酪梨|橄欖油|杏仁|核桃|鮭魚|亞麻|奇亞", n):
            diversity["healthyFat"] += 1
        if re.search(r"滷|炸|香腸|培根|火腿|鹹酥|鍋貼|泡麵|牛肚|內臟|醬|洋芋片|珍奶", n):
            risk_items.append(f"{it.get('weight_g', 100)}克{n}")

    has_food = len(all_items) > 0
    cal_ratio = max(0.25, total_cal / max(1200, goals["daily_calories"])) if has_food else 0.0

    sugar = round(total_c * 0.22 + diversity["fruits"] * 6.5, 1) if has_food else 0.0
    fiber = round(diversity["vegetables"] * 4.2 + diversity["grains"] * 2.5 + diversity["fruits"] * 3.0 + 1.5, 1) if has_food else 0.0
    sat_fat = round(total_f * 0.36, 1) if has_food else 0.0
    trans_fat = round(0.2 * len(risk_items), 1) if (has_food and risk_items) else 0.0
    has_egg = any("蛋" in str(i.get("name", "")) for i in all_items)
    chol = round(diversity["protein"] * 78 + (140 if has_egg else 25)) if has_food else 0

    minerals = {
        "calcium_mg": round(95 * cal_ratio + diversity["dairy"] * 210 + diversity["vegetables"] * 45) if has_food else 0,
        "phosphorus_mg": round(total_p * 8.8) if has_food else 0,
        "potassium_mg": round(850 * cal_ratio + diversity["vegetables"] * 340 + diversity["fruits"] * 260) if has_food else 0,
        "sodium_mg": round(980 * cal_ratio + len(risk_items) * 520) if has_food else 0,
        "magnesium_mg": round(95 * cal_ratio + diversity["vegetables"] * 35 + diversity["healthyFat"] * 45) if has_food else 0,
        "sulfur_mg": round(total_p * 6.1) if has_food else 0,
        "chloride_mg": round(420 * cal_ratio + len(risk_items) * 240) if has_food else 0,
        "iron_mg": round(3.2 * cal_ratio + diversity["protein"] * 1.4, 1) if has_food else 0.0,
        "zinc_mg": round(2.6 * cal_ratio + diversity["protein"] * 1.6, 1) if has_food else 0.0,
        "copper_mg": round(0.22 * cal_ratio + diversity["grains"] * 0.12, 2) if has_food else 0.0,
        "manganese_mg": round(0.75 * cal_ratio + diversity["grains"] * 0.48, 2) if has_food else 0.0,
        "iodine_ug": round(45 * cal_ratio + diversity["protein"] * 16) if has_food else 0,
        "cobalt_ug": round(1.5 * cal_ratio + 1) if has_food else 0,
        "molybdenum_ug": round(4 * cal_ratio + diversity["grains"] * 2) if has_food else 0,
        "selenium_ug": round(total_p * 1.15) if has_food else 0,
        "fluoride_ug": round(18 * cal_ratio + 4) if has_food else 0,
        "chromium_ug": round(2 * cal_ratio + diversity["vegetables"]) if has_food else 0,
    }

    vitamins = {
        "vitA_ug": round(180 * cal_ratio + diversity["vegetables"] * 190) if has_food else 0,
        "vitB1_mg": round(0.14 * cal_ratio + diversity["grains"] * 0.18, 2) if has_food else 0.0,
        "vitB2_mg": round(0.26 * cal_ratio + diversity["protein"] * 0.15 + diversity["dairy"] * 0.22, 2) if has_food else 0.0,
        "vitB3_mg": round(total_p * 0.19, 1) if has_food else 0.0,
        "vitB5_mg": round(2.4 * cal_ratio + diversity["protein"] * 0.6, 1) if has_food else 0.0,
        "vitB6_mg": round(0.55 * cal_ratio + diversity["protein"] * 0.28, 2) if has_food else 0.0,
        "vitB7_ug": round(5 * cal_ratio + (10 if has_egg else 2)) if has_food else 0,
        "vitB9_ug": round(55 * cal_ratio + diversity["vegetables"] * 65) if has_food else 0,
        "vitB12_ug": round(diversity["protein"] * 1.9, 1) if has_food else 0.0,
        "vitC_mg": round(18 * cal_ratio + diversity["vegetables"] * 24 + diversity["fruits"] * 38) if has_food else 0,
        "vitD_ug": round(diversity["protein"] * 1.8 + diversity["dairy"] * 2.5, 1) if has_food else 0.0,
        "vitE_mg": round(2.1 * cal_ratio + diversity["healthyFat"] * 3.8, 1) if has_food else 0.0,
        "vitK_ug": round(15 * cal_ratio + diversity["vegetables"] * 38) if has_food else 0,
    }

    buckets = {
        "早餐": {"consumed": 0, "target": round(goals["daily_calories"] * 0.25)},
        "午餐": {"consumed": 0, "target": round(goals["daily_calories"] * 0.35)},
        "晚餐": {"consumed": 0, "target": round(goals["daily_calories"] * 0.30)},
        "小吃": {"consumed": 0, "target": round(goals["daily_calories"] * 0.10)},
    }
    default_hour = {"早餐": 8, "午餐": 12, "晚餐": 19, "運動後補充": 17, "點心": 15}
    hours = set()
    for m in day_meals:
        mt = m.get("meal_type", "小吃")
        key = mt if mt in ("早餐", "午餐", "晚餐") else "小吃"
        buckets[key]["consumed"] += round(float(m.get("calories") or 0))
        mtime = str(m.get("meal_time") or "")
        if re.match(r"^\d{1,2}:\d{2}", mtime):
            hours.add(min(23, max(0, int(mtime.split(":")[0]))))
        else:
            hours.add(default_hour.get(mt, 12))

    eating_hours = sorted(hours)
    cal_diff = abs(total_cal - goals["daily_calories"]) / max(1, goals["daily_calories"])
    cal_score = max(25, min(100, round(100 - cal_diff * 85))) if has_food else 0
    div_filled = sum(1 for v in diversity.values() if v > 0)
    div_score = min(100, round((div_filled / 6) * 100)) if has_food else 0
    p_ratio = min(1.0, total_p / max(1, goals["protein_target"]))
    f_ratio = min(1.0, fiber / 25.0)
    nut_score = round((p_ratio * 0.65 + f_ratio * 0.35) * 100) if has_food else 0
    span = (eating_hours[-1] - eating_hours[0]) if len(eating_hours) > 1 else 0
    int_score = 0 if not has_food else (58 if len(eating_hours) == 1 else (90 if span <= 10 else 72))
    risk_score = 0 if not has_food else max(40, 95 - len(risk_items) * 18 - (15 if minerals["sodium_mg"] > 2200 else 0))

    avg_score = round((cal_score + div_score + nut_score + int_score + risk_score) / 5) if has_food else 0
    rating = "尚無紀錄" if not has_food else ("優秀" if avg_score >= 82 else ("良好" if avg_score >= 60 else "需加強"))
    emoji = "📝" if not has_food else ("🌟" if avg_score >= 82 else ("😉" if avg_score >= 60 else "💪"))

    missing_meals = [k for k in ("早餐", "午餐", "晚餐") if buckets[k]["consumed"] == 0]
    missing_groups = [
        lbl
        for key, lbl in [
            ("grains", "全穀雜糧"),
            ("vegetables", "深色蔬菜"),
            ("fruits", "低糖水果"),
            ("protein", "優質蛋白"),
            ("dairy", "低脂乳製品"),
            ("healthyFat", "堅果或酪梨等健康脂肪"),
        ]
        if diversity[key] == 0
    ]

    return {
        "date": date_str,
        "is_ai_generated": False,
        "overview": {
            "rating": rating,
            "emoji": emoji,
            "summary": (
                "今日尚未記錄餐點，新增飲食後即可檢視每日洞察！"
                if not has_food
                else (
                    f"今日尚缺少{'、'.join(missing_meals)}紀錄，若採 16:8 斷食請於進食窗口內補足蛋白質與微量營養素。"
                    if missing_meals
                    else "今日三餐紀錄完整，熱量與營養節奏穩定！"
                )
            ),
        },
        "radar": {
            "卡路里": cal_score,
            "間隔": int_score,
            "風險": risk_score,
            "多樣性": div_score,
            "營養": nut_score,
        },
        "today_advice": (
            "先記錄第一餐即可啟動減脂赤字分析。"
            if not has_food
            else (
                "今日總熱量攝取偏低，請補足優質蛋白質與複合碳水以維持代謝率。"
                if total_cal < goals["daily_calories"] * 0.6
                else (
                    "今日熱量略高於目標，晚餐建議改為清爽高蛋白蔬菜並搭配有氧運動。"
                    if total_cal > goals["daily_calories"] * 1.08
                    else f"熱量落在理想減脂區間！目前蛋白質已達目標 {round(p_ratio * 100)}%。"
                )
            )
        ),
        "meals_chart": [
            {"餐別": k, "已攝入": buckets[k]["consumed"], "目標": buckets[k]["target"]}
            for k in ("早餐", "午餐", "晚餐", "小吃")
        ],
        "meals_comment": (
            "尚未有各餐次熱量資料。"
            if not has_food
            else (
                f"您今日目前缺少{'與'.join(missing_meals)}，建議合理分配熱量以平穩血糖並避免夜間過度飢餓。"
                if len(missing_meals) >= 2
                else "各餐熱量分配均衡，建議運動前後安排適度碳水、晚餐以高蛋白高纖維為主。"
            )
        ),
        "diversity": diversity,
        "diversity_comment": (
            "記錄餐點後將自動統計六大類多樣性。"
            if not has_food
            else (
                f"今日較缺乏{'、'.join(missing_groups[:3])}，建議在後續餐次中補充以提升必需脂肪酸與鈣質攝取。"
                if missing_groups
                else "今日六大類食物皆有攝取，飲食多樣性極佳！"
            )
        ),
        "eating_hours": eating_hours,
        "interval_comment": (
            "尚未記錄進食時間。"
            if not has_food
            else (
                f"目前於 {eating_hours[0]:02d}:00 進食，可搭配下方禁食鬧鐘精準控制 16:8 窗口。"
                if len(eating_hours) == 1
                else f"今日進食窗口約 {eating_hours[0]:02d}:00 ～ {eating_hours[-1]:02d}:00（跨度 {span} 小時）。"
            )
        ),
        "risk_comment": (
            "記錄餐點後將自動偵測高鈉、加工滷製肉品與飽和脂肪風險。"
            if not has_food
            else (
                f"本次攝入的 {'、'.join(risk_items)} 屬於加工、滷製或高鈉類型，建議減少頻率、多補充水分與豆製品/深綠色蔬菜平衡負擔。"
                if risk_items
                else (
                    f"原型食物比例高，但膳食纖維估算約 {fiber}g（建議 25–28g），可再增加一份蔬菜。"
                    if fiber < 15
                    else "今日餐點原型度高，鈉與飽和脂肪控制良好！"
                )
            )
        ),
        "nutrition_detail": {
            "carbs": total_c,
            "sugar": sugar,
            "fiber": fiber,
            "protein": total_p,
            "fat": total_f,
            "saturated_fat": sat_fat,
            "trans_fat": trans_fat,
            "cholesterol": chol,
        },
        "minerals": minerals,
        "vitamins": vitamins,
    }