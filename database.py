"""
database.py
FitPulse 減脂監控中心資料庫層（雙模式自動切換）：
1. 雲端模式（優先）：偵測到 SUPABASE_URL 與 SUPABASE_KEY（來自 Streamlit Secrets 或環境變數）時，
   透過標準 HTTPS REST API 讀寫免費的 Supabase PostgreSQL，永久保存且跨裝置同步。
2. 本機備援模式：未設定 Supabase 金鑰時，自動使用本機 SQLite (fitpulse.db)，確保開箱即用。
"""

import json
import os
import sqlite3
import time
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

import requests

DB_PATH = "fitpulse.db"

# 重用 HTTPS TCP/TLS 連線池，大幅降低每次存取 Supabase 的延遲
_HTTP_SESSION = requests.Session()
_CACHE_TTL_SEC = 60

DEFAULT_GOALS = {
    "target_weight": 70.0,
    "target_body_fat": 15.0,
    "daily_calories": 1900,
    "protein_target": 150,
    "carbs_target": 180,
    "fat_target": 60,
}

DEFAULT_FASTING = {
    "is_active": False,
    "plan": "16:8",
    "fast_hours": 16,
    "start_time_ms": None,
    "alarm_enabled": True,
    "pre_alarm_15min": True,
    "daily_start_time": "20:00",
    "sound_enabled": True,
}


# ============================================================================
# Session 記憶體快取（切換頁面與按鈕時 0 網路請求，寫入後自動失效）
# ============================================================================

def _get_cache_store() -> Optional[Dict[str, Any]]:
    try:
        import streamlit as st

        if "_fp_db_cache" not in st.session_state:
            st.session_state["_fp_db_cache"] = {}
        return st.session_state["_fp_db_cache"]
    except Exception:
        return None


def _cache_get(cache_key: str, ttl: int = _CACHE_TTL_SEC) -> Any:
    store = _get_cache_store()
    if store is None or cache_key not in store:
        return None
    entry = store[cache_key]
    if time.time() - entry["ts"] > ttl:
        store.pop(cache_key, None)
        return None
    data = entry["data"]
    if isinstance(data, list):
        return [dict(item) if isinstance(item, dict) else item for item in data]
    if isinstance(data, dict):
        return dict(data)
    return data


def _cache_set(cache_key: str, data: Any) -> None:
    store = _get_cache_store()
    if store is not None:
        store[cache_key] = {"ts": time.time(), "data": data}


def clear_cache(prefix: Optional[str] = None) -> None:
    """清除指定前綴或全部的記憶體快取，確保資料異動後立即讀到最新狀態。"""
    store = _get_cache_store()
    if store is None:
        return
    if prefix is None:
        store.clear()
        return
    for k in [k for k in list(store.keys()) if k.startswith(prefix)]:
        store.pop(k, None)


# ============================================================================
# 雲端憑證讀取與 Supabase REST 工具
# ============================================================================

def _get_secret_value(name: str) -> str:
    """依序從 Streamlit Secrets 與系統環境變數讀取設定值。"""
    try:
        import streamlit as st

        if name in st.secrets:
            return str(st.secrets[name]).strip()
    except Exception:
        pass
    return os.getenv(name, "").strip()


def _get_supabase_creds() -> Tuple[str, str]:
    url = _get_secret_value("SUPABASE_URL").rstrip("/")
    key = _get_secret_value("SUPABASE_KEY")
    return url, key


def is_cloud_enabled() -> bool:
    url, key = _get_supabase_creds()
    return bool(url and key)


def _sb_headers(extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    _, key = _get_supabase_creds()
    headers = {
        "apikey": key,
        "Content-Type": "application/json",
    }
    # Supabase 新版金鑰 (sb_publishable_ / sb_secret_) 不是 JWT，不可放入 Authorization: Bearer；
    # 僅舊版 JWT 金鑰 (eyJ...) 才附帶 Authorization 標頭，避免 POST 寫入被拒 (401/403)。
    if key and not key.startswith("sb_"):
        headers["Authorization"] = f"Bearer {key}"
    if extra:
        headers.update(extra)
    return headers


def _check_sb_resp(resp: requests.Response, action: str) -> None:
    """將 Supabase HTTP 錯誤轉為清楚的中文提示（不含機密金鑰），避免 Streamlit Cloud 遮蔽錯誤內容。"""
    if resp.ok:
        return
    detail = ""
    try:
        err_json = resp.json()
        parts = [str(err_json.get(k) or "").strip() for k in ("code", "message", "hint")]
        detail = " | ".join(p for p in parts if p)
    except Exception:
        detail = resp.text[:200]
    if resp.status_code in (401, 403):
        raise RuntimeError(
            f"{action}被 Supabase 拒絕 (HTTP {resp.status_code})：{detail}。"
            "請確認已在 Supabase SQL Editor 執行 supabase_schema.sql 最下方的關閉 RLS 與 GRANT 權限指令。"
        )
    raise RuntimeError(f"{action}失敗 (HTTP {resp.status_code})：{detail}")


def _sb_request(
    method: str,
    table: str,
    params: Optional[Dict[str, Any]] = None,
    json_body: Any = None,
    extra_headers: Optional[Dict[str, str]] = None,
    timeout: int = 15,
) -> requests.Response:
    url, _ = _get_supabase_creds()
    endpoint = f"{url}/rest/v1/{table}"
    return _HTTP_SESSION.request(
        method=method,
        url=endpoint,
        headers=_sb_headers(extra_headers),
        params=params,
        json=json_body,
        timeout=timeout,
    )


def check_db_status() -> Dict[str, Any]:
    """檢測目前資料庫模式與雲端連線健康狀態。"""
    if not is_cloud_enabled():
        return {
            "mode": "sqlite",
            "ok": True,
            "label": "💾 本機模式 (SQLite)",
            "detail": "尚未設定 SUPABASE_URL / SUPABASE_KEY，目前資料暫存於本機 fitpulse.db。",
        }
    try:
        resp = _sb_request("GET", "settings", params={"select": "key", "limit": 1}, timeout=8)
        if resp.status_code == 200:
            return {
                "mode": "supabase",
                "ok": True,
                "label": "☁️ 雲端資料庫：Supabase 已連線",
                "detail": "所有減脂、心率、睡眠與飲食紀錄皆永久保存於雲端 PostgreSQL。",
            }
        if resp.status_code in (401, 403):
            return {
                "mode": "supabase",
                "ok": False,
                "label": "⚠️ Supabase 金鑰驗證失敗",
                "detail": "請檢查 Secrets 中的 SUPABASE_URL 與 SUPABASE_KEY 是否正確。",
            }
        if resp.status_code == 404 or "PGRST205" in resp.text or "does not exist" in resp.text:
            return {
                "mode": "supabase",
                "ok": False,
                "label": "⚠️ Supabase 尚未建表",
                "detail": "請先到 Supabase SQL Editor 貼上並執行 supabase_schema.sql。",
            }
        return {
            "mode": "supabase",
            "ok": False,
            "label": f"⚠️ Supabase 回應異常 ({resp.status_code})",
            "detail": resp.text[:160],
        }
    except Exception as e:
        return {
            "mode": "supabase",
            "ok": False,
            "label": "⚠️ 無法連線至 Supabase",
            "detail": str(e),
        }


# ============================================================================
# SQLite 本機初始化（雲端未啟用時使用）
# ============================================================================

def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    """初始化本機 SQLite（雲端模式則跳過本機建表以節省啟動資源）。"""
    if is_cloud_enabled():
        return
    with get_conn() as conn:
        c = conn.cursor()
        c.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value_json TEXT NOT NULL)")
        c.execute(
            """
            CREATE TABLE IF NOT EXISTS body_metrics (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                date TEXT NOT NULL,
                weight REAL,
                body_fat REAL,
                waist REAL,
                morning_hr INTEGER,
                note TEXT DEFAULT '',
                sync_key TEXT UNIQUE,
                created_at INTEGER
            )
            """
        )
        c.execute(
            """
            CREATE TABLE IF NOT EXISTS sleep_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                date TEXT NOT NULL,
                source TEXT DEFAULT 'Redmi Watch 4',
                score INTEGER DEFAULT 0,
                total_hours INTEGER DEFAULT 0,
                total_minutes INTEGER DEFAULT 0,
                bed_time TEXT DEFAULT '23:30',
                efficiency INTEGER DEFAULT 95,
                regularity TEXT DEFAULT '',
                avg_bed_time TEXT DEFAULT '',
                awake_count INTEGER DEFAULT 0,
                awake_minutes INTEGER DEFAULT 0,
                rem_pct INTEGER DEFAULT 0,
                rem_hours INTEGER DEFAULT 0,
                rem_minutes INTEGER DEFAULT 0,
                light_pct INTEGER DEFAULT 0,
                light_hours INTEGER DEFAULT 0,
                light_minutes INTEGER DEFAULT 0,
                deep_pct INTEGER DEFAULT 0,
                deep_hours INTEGER DEFAULT 0,
                deep_minutes INTEGER DEFAULT 0,
                avg_hr INTEGER DEFAULT 0,
                avg_spo2 INTEGER DEFAULT 0,
                breathing_score INTEGER DEFAULT 0,
                sync_key TEXT UNIQUE,
                created_at INTEGER
            )
            """
        )
        c.execute(
            """
            CREATE TABLE IF NOT EXISTS workouts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                date TEXT NOT NULL,
                type TEXT NOT NULL,
                sub_type TEXT DEFAULT '',
                duration INTEGER DEFAULT 30,
                distance REAL,
                avg_hr INTEGER,
                calories INTEGER DEFAULT 0,
                source TEXT DEFAULT '手動紀錄',
                note TEXT DEFAULT '',
                sync_key TEXT UNIQUE,
                created_at INTEGER
            )
            """
        )
        c.execute(
            """
            CREATE TABLE IF NOT EXISTS meals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                date TEXT NOT NULL,
                meal_type TEXT NOT NULL,
                meal_time TEXT DEFAULT '12:00',
                items_json TEXT NOT NULL,
                calories INTEGER DEFAULT 0,
                protein_g REAL DEFAULT 0,
                carbs_g REAL DEFAULT 0,
                fat_g REAL DEFAULT 0,
                advice TEXT DEFAULT '',
                created_at INTEGER
            )
            """
        )
        c.execute(
            """
            CREATE TABLE IF NOT EXISTS daily_insights (
                date TEXT PRIMARY KEY,
                meal_count INTEGER DEFAULT 0,
                total_cal INTEGER DEFAULT 0,
                insight_json TEXT NOT NULL,
                updated_at INTEGER
            )
            """
        )
        conn.commit()


# ============================================================================
# 增量去重指紋產生器
# ============================================================================

def make_sync_key(category: str, data: Dict[str, Any]) -> str:
    if data.get("sync_key"):
        return str(data["sync_key"])
    if category == "workout":
        ts = data.get("start_timestamp") or data.get("date")
        return f"wk_{ts}_{data.get('type', 'other')}_{int(data.get('duration') or 0)}_{int(data.get('calories') or 0)}"
    if category == "sleep":
        return f"slp_{data.get('date')}_{data.get('bed_time', '00:00')}_{int(data.get('total_hours') or 0)}h{int(data.get('total_minutes') or 0)}m"
    if category == "morning_hr":
        return f"mhr_{data.get('date')}_{int(data.get('morning_hr') or 0)}"
    return f"{category}_{int(time.time() * 1000)}"


# ============================================================================
# Settings (Goals / Fasting)
# ============================================================================

def get_setting(key: str, default: Dict[str, Any]) -> Dict[str, Any]:
    ck = f"setting:{key}"
    cached = _cache_get(ck)
    if cached is not None:
        return cached

    result = dict(default)
    if is_cloud_enabled():
        try:
            resp = _sb_request("GET", "settings", params={"select": "value_json", "key": f"eq.{key}"})
            if resp.status_code == 200 and resp.json():
                result.update(json.loads(resp.json()[0]["value_json"]))
        except Exception:
            pass
        _cache_set(ck, result)
        return dict(result)

    with get_conn() as conn:
        row = conn.execute("SELECT value_json FROM settings WHERE key = ?", (key,)).fetchone()
        if row:
            try:
                result.update(json.loads(row["value_json"]))
            except Exception:
                pass
    _cache_set(ck, result)
    return dict(result)


def save_setting(key: str, value: Dict[str, Any]) -> None:
    val_str = json.dumps(value, ensure_ascii=False)
    if is_cloud_enabled():
        resp = _sb_request(
            "POST",
            "settings",
            params={"on_conflict": "key"},
            json_body={"key": key, "value_json": val_str},
            extra_headers={"Prefer": "resolution=merge-duplicates,return=minimal"},
        )
        _check_sb_resp(resp, "儲存系統設定")
        _cache_set(f"setting:{key}", dict(value))
        return

    with get_conn() as conn:
        conn.execute("INSERT OR REPLACE INTO settings (key, value_json) VALUES (?, ?)", (key, val_str))
        conn.commit()
    _cache_set(f"setting:{key}", dict(value))


# ============================================================================
# Body Metrics & Morning HR CRUD
# ============================================================================

def fetch_body_metrics() -> List[Dict[str, Any]]:
    cached = _cache_get("body_metrics")
    if cached is not None:
        return cached

    rows_data: List[Dict[str, Any]] = []
    if is_cloud_enabled():
        try:
            resp = _sb_request(
                "GET",
                "body_metrics",
                params={"select": "*", "order": "date.desc,created_at.desc,id.desc"},
            )
            if resp.status_code == 200:
                rows_data = resp.json()
        except Exception:
            pass
    else:
        with get_conn() as conn:
            rows = conn.execute("SELECT * FROM body_metrics ORDER BY date DESC, created_at DESC, id DESC").fetchall()
            rows_data = [dict(r) for r in rows]

    _cache_set("body_metrics", rows_data)
    return [dict(r) for r in rows_data]


def add_body_metric(data: Dict[str, Any]) -> bool:
    """回傳 True 代表新增成功，False 代表 sync_key 重複已自動跳過。"""
    def _to_float(v: Any) -> Optional[float]:
        return float(v) if v is not None and v != "" else None

    def _to_int(v: Any) -> Optional[int]:
        return int(round(float(v))) if v is not None and v != "" else None

    payload: Dict[str, Any] = {
        "date": str(data["date"]),
        "weight": _to_float(data.get("weight")),
        "body_fat": _to_float(data.get("body_fat")),
        "waist": _to_float(data.get("waist")),
        "morning_hr": _to_int(data.get("morning_hr")),
        "note": str(data.get("note") or ""),
        "created_at": int(time.time()),
    }
    if data.get("sync_key"):
        payload["sync_key"] = str(data["sync_key"])

    if is_cloud_enabled():
        resp = _sb_request("POST", "body_metrics", json_body=payload, extra_headers={"Prefer": "return=minimal"})
        if resp.status_code == 409:
            return False
        _check_sb_resp(resp, "寫入身體與心率紀錄")
        clear_cache("body_metrics")
        return True

    with get_conn() as conn:
        try:
            conn.execute(
                """
                INSERT INTO body_metrics (date, weight, body_fat, waist, morning_hr, note, sync_key, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    payload["date"],
                    payload["weight"],
                    payload["body_fat"],
                    payload["waist"],
                    payload["morning_hr"],
                    payload["note"],
                    payload.get("sync_key"),
                    payload["created_at"],
                ),
            )
            conn.commit()
            clear_cache("body_metrics")
            return True
        except sqlite3.IntegrityError:
            return False


def delete_body_metric(record_id: int) -> None:
    if is_cloud_enabled():
        resp = _sb_request("DELETE", "body_metrics", params={"id": f"eq.{record_id}"})
        _check_sb_resp(resp, "刪除身體與心率紀錄")
    else:
        with get_conn() as conn:
            conn.execute("DELETE FROM body_metrics WHERE id = ?", (record_id,))
            conn.commit()
    clear_cache("body_metrics")


# ============================================================================
# Sleep Logs CRUD
# ============================================================================

def fetch_sleep_logs() -> List[Dict[str, Any]]:
    cached = _cache_get("sleep_logs")
    if cached is not None:
        return cached

    rows_data: List[Dict[str, Any]] = []
    if is_cloud_enabled():
        try:
            resp = _sb_request(
                "GET",
                "sleep_logs",
                params={"select": "*", "order": "date.desc,created_at.desc,id.desc"},
            )
            if resp.status_code == 200:
                rows_data = resp.json()
        except Exception:
            pass
    else:
        with get_conn() as conn:
            rows = conn.execute("SELECT * FROM sleep_logs ORDER BY date DESC, created_at DESC, id DESC").fetchall()
            rows_data = [dict(r) for r in rows]

    _cache_set("sleep_logs", rows_data)
    return [dict(r) for r in rows_data]


def add_sleep_log(data: Dict[str, Any]) -> bool:
    payload = {
        "date": data.get("date"),
        "source": data.get("source", "Redmi Watch 4"),
        "score": int(data.get("score") or 0),
        "total_hours": int(data.get("total_hours") or 0),
        "total_minutes": int(data.get("total_minutes") or 0),
        "bed_time": str(data.get("bed_time") or "23:30"),
        "efficiency": int(data.get("efficiency") or 95),
        "regularity": str(data.get("regularity") or ""),
        "avg_bed_time": str(data.get("avg_bed_time") or ""),
        "awake_count": int(data.get("awake_count") or 0),
        "awake_minutes": int(data.get("awake_minutes") or 0),
        "rem_pct": int(data.get("rem_pct") or 0),
        "rem_hours": int(data.get("rem_hours") or 0),
        "rem_minutes": int(data.get("rem_minutes") or 0),
        "light_pct": int(data.get("light_pct") or 0),
        "light_hours": int(data.get("light_hours") or 0),
        "light_minutes": int(data.get("light_minutes") or 0),
        "deep_pct": int(data.get("deep_pct") or 0),
        "deep_hours": int(data.get("deep_hours") or 0),
        "deep_minutes": int(data.get("deep_minutes") or 0),
        "avg_hr": int(data.get("avg_hr") or 0),
        "avg_spo2": int(data.get("avg_spo2") or 0),
        "breathing_score": int(data.get("breathing_score") or 0),
        "sync_key": make_sync_key("sleep", data),
        "created_at": int(time.time()),
    }

    if is_cloud_enabled():
        resp = _sb_request("POST", "sleep_logs", json_body=payload, extra_headers={"Prefer": "return=minimal"})
        if resp.status_code == 409:
            return False
        _check_sb_resp(resp, "寫入睡眠紀錄")
        clear_cache("sleep_logs")
        return True

    with get_conn() as conn:
        try:
            cols = list(payload.keys())
            placeholders = ", ".join(["?"] * len(cols))
            conn.execute(
                f"INSERT INTO sleep_logs ({', '.join(cols)}) VALUES ({placeholders})",
                tuple(payload[k] for k in cols),
            )
            conn.commit()
            clear_cache("sleep_logs")
            return True
        except sqlite3.IntegrityError:
            return False


def delete_sleep_log(record_id: int) -> None:
    if is_cloud_enabled():
        resp = _sb_request("DELETE", "sleep_logs", params={"id": f"eq.{record_id}"})
        _check_sb_resp(resp, "刪除睡眠紀錄")
    else:
        with get_conn() as conn:
            conn.execute("DELETE FROM sleep_logs WHERE id = ?", (record_id,))
            conn.commit()
    clear_cache("sleep_logs")


# ============================================================================
# Workouts CRUD
# ============================================================================

def fetch_workouts() -> List[Dict[str, Any]]:
    cached = _cache_get("workouts")
    if cached is not None:
        return cached

    rows_data: List[Dict[str, Any]] = []
    if is_cloud_enabled():
        try:
            resp = _sb_request(
                "GET",
                "workouts",
                params={"select": "*", "order": "date.desc,created_at.desc,id.desc"},
            )
            if resp.status_code == 200:
                rows_data = resp.json()
        except Exception:
            pass
    else:
        with get_conn() as conn:
            rows = conn.execute("SELECT * FROM workouts ORDER BY date DESC, created_at DESC, id DESC").fetchall()
            rows_data = [dict(r) for r in rows]

    _cache_set("workouts", rows_data)
    return [dict(r) for r in rows_data]


def add_workout(data: Dict[str, Any]) -> bool:
    payload = {
        "date": data["date"],
        "type": data["type"],
        "sub_type": data.get("sub_type", ""),
        "duration": int(data.get("duration") or 30),
        "distance": data.get("distance"),
        "avg_hr": data.get("avg_hr"),
        "calories": int(data.get("calories") or 0),
        "source": data.get("source", "手動紀錄"),
        "note": data.get("note", ""),
        "sync_key": make_sync_key("workout", data),
        "created_at": int(time.time()),
    }

    if is_cloud_enabled():
        resp = _sb_request("POST", "workouts", json_body=payload, extra_headers={"Prefer": "return=minimal"})
        if resp.status_code == 409:
            return False
        _check_sb_resp(resp, "寫入運動紀錄")
        clear_cache("workouts")
        return True

    with get_conn() as conn:
        try:
            cols = list(payload.keys())
            placeholders = ", ".join(["?"] * len(cols))
            conn.execute(
                f"INSERT INTO workouts ({', '.join(cols)}) VALUES ({placeholders})",
                tuple(payload[k] for k in cols),
            )
            conn.commit()
            clear_cache("workouts")
            return True
        except sqlite3.IntegrityError:
            return False


def delete_workout(record_id: int) -> None:
    if is_cloud_enabled():
        resp = _sb_request("DELETE", "workouts", params={"id": f"eq.{record_id}"})
        _check_sb_resp(resp, "刪除運動紀錄")
    else:
        with get_conn() as conn:
            conn.execute("DELETE FROM workouts WHERE id = ?", (record_id,))
            conn.commit()
    clear_cache("workouts")


# ============================================================================
# Meals & Daily Insights CRUD
# ============================================================================

def _hydrate_meals(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    result = []
    for r in rows:
        d = dict(r)
        try:
            d["items"] = json.loads(d.get("items_json") or "[]")
        except Exception:
            d["items"] = []
        result.append(d)
    return result


def fetch_meals(date_str: Optional[str] = None) -> List[Dict[str, Any]]:
    ck = f"meals:{date_str or 'all'}"
    cached = _cache_get(ck)
    if cached is not None:
        return cached

    rows_data: List[Dict[str, Any]] = []
    if is_cloud_enabled():
        try:
            params: Dict[str, Any] = {"select": "*"}
            if date_str:
                params["date"] = f"eq.{date_str}"
                params["order"] = "meal_time.asc,id.desc"
            else:
                params["order"] = "date.desc,meal_time.desc,id.desc"
            resp = _sb_request("GET", "meals", params=params)
            if resp.status_code == 200:
                rows_data = _hydrate_meals(resp.json())
        except Exception:
            pass
    else:
        with get_conn() as conn:
            if date_str:
                rows = conn.execute(
                    "SELECT * FROM meals WHERE date = ? ORDER BY meal_time ASC, id DESC",
                    (date_str,),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM meals ORDER BY date DESC, meal_time DESC, id DESC").fetchall()
            rows_data = _hydrate_meals([dict(r) for r in rows])

    _cache_set(ck, rows_data)
    return [dict(r) for r in rows_data]


def add_meal(
    date_str: str,
    meal_type: str,
    meal_time: str,
    items: List[Dict[str, Any]],
    advice: str = "",
) -> None:
    payload = {
        "date": date_str,
        "meal_type": meal_type,
        "meal_time": meal_time,
        "items_json": json.dumps(items, ensure_ascii=False),
        "calories": round(sum(float(i.get("calories") or 0) for i in items)),
        "protein_g": round(sum(float(i.get("protein_g") or 0) for i in items), 1),
        "carbs_g": round(sum(float(i.get("carbs_g") or 0) for i in items), 1),
        "fat_g": round(sum(float(i.get("fat_g") or 0) for i in items), 1),
        "advice": advice,
        "created_at": int(time.time()),
    }

    if is_cloud_enabled():
        resp = _sb_request("POST", "meals", json_body=payload, extra_headers={"Prefer": "return=minimal"})
        _check_sb_resp(resp, "寫入飲食紀錄")
        clear_cache("meals:")
        clear_cache("insight:")
        return

    with get_conn() as conn:
        cols = list(payload.keys())
        placeholders = ", ".join(["?"] * len(cols))
        conn.execute(f"INSERT INTO meals ({', '.join(cols)}) VALUES ({placeholders})", tuple(payload[k] for k in cols))
        conn.commit()
    clear_cache("meals:")
    clear_cache("insight:")


def update_meal(
    meal_id: int,
    meal_type: str,
    meal_time: str,
    items: List[Dict[str, Any]],
    advice: str = "",
) -> None:
    payload = {
        "meal_type": meal_type,
        "meal_time": meal_time,
        "items_json": json.dumps(items, ensure_ascii=False),
        "calories": round(sum(float(i.get("calories") or 0) for i in items)),
        "protein_g": round(sum(float(i.get("protein_g") or 0) for i in items), 1),
        "carbs_g": round(sum(float(i.get("carbs_g") or 0) for i in items), 1),
        "fat_g": round(sum(float(i.get("fat_g") or 0) for i in items), 1),
        "advice": advice,
    }

    if is_cloud_enabled():
        resp = _sb_request(
            "PATCH",
            "meals",
            params={"id": f"eq.{meal_id}"},
            json_body=payload,
            extra_headers={"Prefer": "return=minimal"},
        )
        _check_sb_resp(resp, "更新飲食紀錄")
        clear_cache("meals:")
        clear_cache("insight:")
        return

    with get_conn() as conn:
        conn.execute(
            """
            UPDATE meals
            SET meal_type = ?, meal_time = ?, items_json = ?, calories = ?, protein_g = ?, carbs_g = ?, fat_g = ?, advice = ?
            WHERE id = ?
            """,
            (
                payload["meal_type"],
                payload["meal_time"],
                payload["items_json"],
                payload["calories"],
                payload["protein_g"],
                payload["carbs_g"],
                payload["fat_g"],
                payload["advice"],
                meal_id,
            ),
        )
        conn.commit()
    clear_cache("meals:")
    clear_cache("insight:")


def delete_meal(meal_id: int) -> None:
    if is_cloud_enabled():
        resp = _sb_request("DELETE", "meals", params={"id": f"eq.{meal_id}"})
        _check_sb_resp(resp, "刪除飲食紀錄")
    else:
        with get_conn() as conn:
            conn.execute("DELETE FROM meals WHERE id = ?", (meal_id,))
            conn.commit()
    clear_cache("meals:")
    clear_cache("insight:")


def get_cached_insight(date_str: str) -> Optional[Dict[str, Any]]:
    ck = f"insight:{date_str}"
    cached = _cache_get(ck)
    if cached is not None:
        return cached

    res = None
    if is_cloud_enabled():
        try:
            resp = _sb_request("GET", "daily_insights", params={"select": "*", "date": f"eq.{date_str}"})
            if resp.status_code == 200 and resp.json():
                row = resp.json()[0]
                res = {
                    "meal_count": row["meal_count"],
                    "total_cal": row["total_cal"],
                    "data": json.loads(row["insight_json"]),
                }
        except Exception:
            pass
    else:
        with get_conn() as conn:
            row = conn.execute("SELECT * FROM daily_insights WHERE date = ?", (date_str,)).fetchone()
            if row:
                res = {
                    "meal_count": row["meal_count"],
                    "total_cal": row["total_cal"],
                    "data": json.loads(row["insight_json"]),
                }

    if res is not None:
        _cache_set(ck, res)
    return res


def save_cached_insight(date_str: str, meal_count: int, total_cal: int, data: Dict[str, Any]) -> None:
    payload = {
        "date": date_str,
        "meal_count": meal_count,
        "total_cal": total_cal,
        "insight_json": json.dumps(data, ensure_ascii=False),
        "updated_at": int(time.time()),
    }
    if is_cloud_enabled():
        resp = _sb_request(
            "POST",
            "daily_insights",
            params={"on_conflict": "date"},
            json_body=payload,
            extra_headers={"Prefer": "resolution=merge-duplicates,return=minimal"},
        )
        _check_sb_resp(resp, "儲存 AI 每日洞察快取")
        clear_cache("insight:")
        return

    with get_conn() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO daily_insights (date, meal_count, total_cal, insight_json, updated_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                payload["date"],
                payload["meal_count"],
                payload["total_cal"],
                payload["insight_json"],
                payload["updated_at"],
            ),
        )
        conn.commit()
    clear_cache("insight:")


# ============================================================================
# 手錶全數據增量去重同步引擎 & 備份工具
# ============================================================================

def run_incremental_sync(bundle: Dict[str, List[Dict[str, Any]]]) -> Dict[str, Any]:
    """比對 sync_key：只寫入尚未同步的新數據，已同步紀錄自動跳過。"""
    scanned = 0
    added = 0
    skipped = 0

    for wk in bundle.get("workouts", []):
        scanned += 1
        if add_workout(wk):
            added += 1
        else:
            skipped += 1

    for slp in bundle.get("sleep_logs", []):
        scanned += 1
        if add_sleep_log(slp):
            added += 1
        else:
            skipped += 1

    for hr in bundle.get("morning_hrs", []):
        scanned += 1
        payload = {
            "date": hr.get("date") or datetime.now().strftime("%Y-%m-%d"),
            "weight": None,
            "body_fat": None,
            "waist": None,
            "morning_hr": int(hr.get("morning_hr") or 0),
            "note": hr.get("note", "手錶增量同步"),
        }
        payload["sync_key"] = make_sync_key("morning_hr", payload)
        if add_body_metric(payload):
            added += 1
        else:
            skipped += 1

    return {
        "scanned": scanned,
        "added": added,
        "skipped": skipped,
        "time": datetime.now().strftime("%H:%M:%S"),
    }


def export_all_data_json() -> str:
    """匯出所有健康紀錄為 JSON 字串，方便隨時備份。"""
    data = {
        "exported_at": datetime.now().isoformat(),
        "backend": "supabase" if is_cloud_enabled() else "sqlite",
        "goals": get_setting("goals", DEFAULT_GOALS),
        "body_metrics": fetch_body_metrics(),
        "sleep_logs": fetch_sleep_logs(),
        "workouts": fetch_workouts(),
        "meals": fetch_meals(),
    }
    return json.dumps(data, ensure_ascii=False, indent=2)


def clear_all_data() -> None:
    if is_cloud_enabled():
        for tbl in ("body_metrics", "sleep_logs", "workouts", "meals"):
            resp = _sb_request("DELETE", tbl, params={"id": "gt.0"})
            _check_sb_resp(resp, f"清空 {tbl}")
        resp = _sb_request("DELETE", "daily_insights", params={"date": "not.is.null"})
        _check_sb_resp(resp, "清空 daily_insights")
        clear_cache()
        return

    with get_conn() as conn:
        for tbl in ("body_metrics", "sleep_logs", "workouts", "meals", "daily_insights"):
            conn.execute(f"DELETE FROM {tbl}")
        conn.commit()
    clear_cache()


def load_sample_data() -> Dict[str, int]:
    """載入包含 Redmi Watch 4 睡眠詳情、心率標準差示範與減脂飲食的完整範例資料。"""
    today = datetime.now().date()
    d = lambda offset: (today + timedelta(days=offset)).strftime("%Y-%m-%d")

    sample_body = [
        {"date": d(-10), "weight": 77.2, "body_fat": 20.9, "waist": 87.0, "morning_hr": 60, "note": "基準期開始", "sync_key": "sample_b1"},
        {"date": d(-8), "weight": 76.9, "body_fat": 20.7, "waist": 86.7, "morning_hr": 59, "note": "恢復穩定", "sync_key": "sample_b2"},
        {"date": d(-6), "weight": 76.8, "body_fat": 20.6, "waist": 86.5, "morning_hr": 61, "note": "減脂第一週", "sync_key": "sample_b3"},
        {"date": d(-4), "weight": 76.2, "body_fat": 20.3, "waist": 86.0, "morning_hr": 60, "note": "羽球後恢復良好", "sync_key": "sample_b4"},
        {"date": d(-2), "weight": 75.7, "body_fat": 19.9, "waist": 85.4, "morning_hr": 59, "note": "晨間心率穩定", "sync_key": "sample_b5"},
        {"date": d(0), "weight": 75.3, "body_fat": 19.6, "waist": 84.9, "morning_hr": 65, "note": "高強度比賽隔日（示範 >1σ/2σ 警示）", "sync_key": "sample_b6"},
    ]

    sample_sleep = [
        {"date": d(-5), "source": "Redmi Watch 4", "score": 83, "total_hours": 7, "total_minutes": 25, "bed_time": "23:40", "efficiency": 96, "regularity": "早 10 分", "avg_bed_time": "23:50", "awake_count": 1, "awake_minutes": 5, "rem_pct": 24, "rem_hours": 1, "rem_minutes": 46, "light_pct": 47, "light_hours": 3, "light_minutes": 29, "deep_pct": 29, "deep_hours": 2, "deep_minutes": 10, "avg_hr": 60, "avg_spo2": 97, "breathing_score": 95},
        {"date": d(-4), "source": "Redmi Watch 4", "score": 85, "total_hours": 7, "total_minutes": 42, "bed_time": "23:32", "efficiency": 97, "regularity": "早 18 分", "avg_bed_time": "23:50", "awake_count": 0, "awake_minutes": 0, "rem_pct": 25, "rem_hours": 1, "rem_minutes": 55, "light_pct": 45, "light_hours": 3, "light_minutes": 28, "deep_pct": 30, "deep_hours": 2, "deep_minutes": 19, "avg_hr": 59, "avg_spo2": 97, "breathing_score": 96},
        {"date": d(-3), "source": "Redmi Watch 4", "score": 81, "total_hours": 7, "total_minutes": 15, "bed_time": "00:05", "efficiency": 95, "regularity": "晚 15 分", "avg_bed_time": "23:50", "awake_count": 1, "awake_minutes": 7, "rem_pct": 23, "rem_hours": 1, "rem_minutes": 40, "light_pct": 49, "light_hours": 3, "light_minutes": 33, "deep_pct": 28, "deep_hours": 2, "deep_minutes": 2, "avg_hr": 61, "avg_spo2": 96, "breathing_score": 94},
        {"date": d(-2), "source": "Redmi Watch 4", "score": 79, "total_hours": 7, "total_minutes": 18, "bed_time": "00:15", "efficiency": 94, "regularity": "晚 20 分", "avg_bed_time": "23:55", "awake_count": 1, "awake_minutes": 8, "rem_pct": 22, "rem_hours": 1, "rem_minutes": 36, "light_pct": 50, "light_hours": 3, "light_minutes": 39, "deep_pct": 28, "deep_hours": 2, "deep_minutes": 3, "avg_hr": 62, "avg_spo2": 96, "breathing_score": 93},
        {"date": d(-1), "source": "Redmi Watch 4", "score": 86, "total_hours": 7, "total_minutes": 48, "bed_time": "23:35", "efficiency": 98, "regularity": "早 18 分", "avg_bed_time": "23:53", "awake_count": 0, "awake_minutes": 0, "rem_pct": 25, "rem_hours": 1, "rem_minutes": 57, "light_pct": 45, "light_hours": 3, "light_minutes": 30, "deep_pct": 30, "deep_hours": 2, "deep_minutes": 21, "avg_hr": 60, "avg_spo2": 97, "breathing_score": 96},
        {"date": d(0), "source": "Redmi Watch 4", "score": 84, "total_hours": 11, "total_minutes": 6, "bed_time": "23:42", "efficiency": 100, "regularity": "早 57 分", "avg_bed_time": "00:39", "awake_count": 0, "awake_minutes": 0, "rem_pct": 28, "rem_hours": 3, "rem_minutes": 3, "light_pct": 40, "light_hours": 4, "light_minutes": 30, "deep_pct": 32, "deep_hours": 3, "deep_minutes": 33, "avg_hr": 62, "avg_spo2": 96, "breathing_score": 95},
    ]

    sample_workouts = [
        {"date": d(-5), "type": "籃球", "sub_type": "全場比賽", "duration": 60, "distance": None, "avg_hr": 152, "calories": 630, "source": "手動紀錄", "note": "週三晚間籃球局"},
        {"date": d(-3), "type": "羽球", "sub_type": "雙打對練", "duration": 90, "distance": None, "avg_hr": 141, "calories": 650, "source": "小米手錶 GPX 匯入", "note": "球館雙打對練"},
        {"date": d(-1), "type": "匹克球", "sub_type": "競技比賽", "duration": 50, "distance": None, "avg_hr": 136, "calories": 445, "source": "手動紀錄", "note": "週末匹克球局"},
        {"date": d(0), "type": "跑步", "sub_type": "輕鬆有氧跑 (6:30/km)", "duration": 35, "distance": 5.3, "avg_hr": 146, "calories": 380, "source": "小米手錶 GPX 匯入", "note": "河濱晨跑 5K"},
    ]

    added = 0
    for b in sample_body:
        if add_body_metric(b):
            added += 1
    for s in sample_sleep:
        if add_sleep_log(s):
            added += 1
    for w in sample_workouts:
        if add_workout(w):
            added += 1

    if len(fetch_meals(d(0))) == 0:
        add_meal(
            d(0),
            "午餐",
            "12:20",
            [
                {"name": "7-11 舒肥雞胸肉", "weight_g": 110, "calories": 135, "protein_g": 25.0, "carbs_g": 2.0, "fat_g": 2.5},
                {"name": "滷牛肚", "weight_g": 60, "calories": 110, "protein_g": 16.0, "carbs_g": 1.5, "fat_g": 4.2},
                {"name": "烤地瓜", "weight_g": 150, "calories": 185, "protein_g": 2.5, "carbs_g": 43.0, "fat_g": 0.4},
                {"name": "燙青菜", "weight_g": 150, "calories": 45, "protein_g": 2.5, "carbs_g": 6.0, "fat_g": 1.5},
            ],
            advice="高蛋白組合，但滷牛肚鈉含量偏高，建議多補水與深色蔬菜。",
        )
        added += 1

    return {"added": added}
