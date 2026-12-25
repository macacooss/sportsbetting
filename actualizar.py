import json
import os
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any

import requests

try:
    from zoneinfo import ZoneInfo
    TZ_LOCAL = ZoneInfo("Europe/Madrid")
except Exception:
    TZ_LOCAL = timezone.utc

# =========================
# Configuración del motor +EV
# =========================
# En cuotas reales frente a consenso sin margen (de-vig), las ventajas suelen estar entre +1% y +6%.
MIN_EV = 0.01          # +1.0% EV mínimo para recomendar
MAX_EV = 0.25          # +25% tope: valores superiores se descartan como posible error/anomalía
MAX_RECOMENDADAS = 5   # 1 apuesta por partido, hasta 5 por deporte
ODDS_REGIONS = "eu"    # Casas europeas (Pinnacle, Betfair, Unibet, 1xBet, etc.)
ODDS_MARKETS = "h2h,spreads,totals"  # 3 mercados x 1 región = 3 créditos por liga activa
VENTANA_HORAS=24       # 1 = solo hoy; 2 = hoy + mañana (mismo coste de créditos por liga)

BASE_DIR = Path(__file__).resolve().parent
DATOS_PATH = BASE_DIR / "datos.json"
HISTORIAL_PATH = BASE_DIR / "historial.json"
ODDS_BASE = "https://api.the-odds-api.com/v4"

ODDS_API_KEY = os.environ.get("ODDS_API_KEY", "").strip()
DATA_FEED_URL = os.environ.get("DATA_FEED_URL", "").strip()

# Claves conocidas de The Odds API (el resto se detecta automáticamente vía /v4/sports/)
LIGAS_CONOCIDAS = {
    "soccer_spain_la_liga": ("futbol", "LaLiga", True),
    "soccer_epl": ("futbol", "Premier League", False),
    "americanfootball_nfl": ("americano", "NFL", True),
    "americanfootball_ncaaf": ("americano", "NCAA", False),
}

SPORT_KEY_TO_NAME = {
    "futbol": "Fútbol",
    "americano": "Fútbol americano",
    "balonmano": "Balonmano",
}

cuota_api: dict[str, str | None] = {"remaining": None, "used": None}


# =========================
# Fechas (Europe/Madrid -> ISO UTC sin milisegundos)
# =========================
def parse_iso_utc(fecha_iso: str) -> datetime | None:
    try:
        return datetime.fromisoformat(str(fecha_iso).replace("Z", "+00:00"))
    except ValueError:
        return None


def fecha_madrid_str(fecha_iso: str) -> str:
    dt = parse_iso_utc(fecha_iso)
    return dt.astimezone(TZ_LOCAL).date().isoformat() if dt else ""

def esta_en_rango_24h(fecha_iso: str, ahora_utc: datetime, horas: int = VENTANA_HORAS) -> bool:
    dt = parse_iso_utc(fecha_iso)
    if dt is None:
        return False
    dt_utc = dt.astimezone(timezone.utc)
    return ahora_utc <= dt_utc <= (ahora_utc + timedelta(hours=horas))


def fmt_odds_iso(dt_utc: datetime) -> str:
    return dt_utc.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def actualizar_headers_cuota(resp: requests.Response) -> None:
    rem = resp.headers.get("x-requests-remaining")
    used = resp.headers.get("x-requests-used")
    if rem is not None:
        cuota_api["remaining"] = rem
    if used is not None:
        cuota_api["used"] = used


# =========================
# Cálculo de probabilidad justa (de-vig) y +EV
# =========================
def devig_dict(odds_map: dict[str, float]) -> dict[str, float]:
    raw = {k: 1.0 / v for k, v in odds_map.items()}
    total = sum(raw.values())
    if total <= 0:
        return {}
    return {k: p / total for k, p in raw.items()}


def consenso_fair_probs(
    books_odds: list[dict[str, Any]],
    claves: list[str],
) -> tuple[dict[str, float], str]:
    """
    Calcula la probabilidad justa (sin margen).
    Si Pinnacle está presente junto a al menos otra casa, usa Pinnacle como referencia sharp;
    en caso contrario, usa la media sin margen de todas las casas válidas.
    """
    if not books_odds:
        return {}, "Sin casas válidas"

    pinnacle = next((b for b in books_odds if b["key"] == "pinnacle"), None)
    if pinnacle and len(books_odds) >= 2:
        return devig_dict(pinnacle["odds"]), "Referencia sin margen: Pinnacle"

    acum = {k: 0.0 for k in claves}
    validas = 0
    for b in books_odds:
        dv = devig_dict(b["odds"])
        if not dv:
            continue
        for k in claves:
            acum[k] += dv.get(k, 0.0)
        validas += 1

    if validas == 0:
        return {}, "Sin casas válidas"
    return {k: v / validas for k, v in acum.items()}, f"Consenso sin margen ({validas} casas)"


def evaluar_opcion(
    seleccion: str,
    prob_win: float,
    cuota: float | None,
    casa: str,
    meta_verificacion: dict[str, Any],
    link: str = "",
    prob_push: float = 0.0,
) -> dict[str, Any]:
    prob_win = max(0.0, min(1.0, prob_win))
    prob_push = max(0.0, min(1.0 - prob_win, prob_push))
    prob_loss = max(0.0, 1.0 - prob_win - prob_push)
    cuota_minima = round(1.0 + (prob_loss / prob_win), 2) if prob_win > 0 else None

    etiqueta_sel = f"{seleccion} ({casa})" if casa and cuota else seleccion

    if cuota is None or float(cuota) <= 1.0:
        return {
            "seleccion": etiqueta_sel,
            "prob_estimada": round(prob_win, 4),
            "prob_push": round(prob_push, 4),
            "cuota": None,
            "prob_implicita": None,
            "ev": None,
            "cuota_minima": cuota_minima,
            "etiqueta": "Sin cuota",
            "casa": casa,
            "link": link,
            "meta_verificacion": meta_verificacion,
        }

    cuota_f = float(cuota)
    prob_implicita = 1.0 / cuota_f
    ev = prob_win * (cuota_f - 1.0) - prob_loss

    if ev > MAX_EV:
        etiqueta = "Anomalía >25%"
    elif ev >= MIN_EV:
        etiqueta = "Recomendada"
    elif ev > 0:
        etiqueta = "Valor bajo"
    else:
        etiqueta = "Sin ventaja"

    return {
        "seleccion": etiqueta_sel,
        "prob_estimada": round(prob_win, 4),
        "prob_push": round(prob_push, 4),
        "cuota": round(cuota_f, 2),
        "prob_implicita": round(prob_implicita, 4),
        "ev": round(ev, 4),
        "cuota_minima": cuota_minima,
        "etiqueta": etiqueta,
        "casa": casa,
        "link": link,
        "meta_verificacion": meta_verificacion,
    }


def seleccionar_mejor_del_partido(mercados: list[dict[str, Any]]) -> dict[str, Any]:
    mercados_totales = len(mercados)
    mercados_activos = sum(1 for m in mercados if m.get("estado") == "OK")

    validas: list[tuple[str, dict[str, Any]]] = []
    con_cuota: list[tuple[str, dict[str, Any]]] = []
    excluidas_anomalia: list[tuple[str, dict[str, Any]]] = []

    for m in mercados:
        nombre_m = m["nombre"]
        for o in m.get("opciones", []):
            if o["cuota"] is not None:
                con_cuota.append((nombre_m, o))
            if o["etiqueta"] == "Anomalía >25%":
                excluidas_anomalia.append((nombre_m, o))
            elif o["etiqueta"] == "Recomendada":
                validas.append((nombre_m, o))

    opciones_evaluadas = len(con_cuota)

    if validas:
        validas.sort(key=lambda pair: (pair[1]["ev"], pair[1]["prob_estimada"]), reverse=True)
        m_top, o_top = validas[0]

        otras = [
            (m, o)
            for m, o in con_cuota
            if not (m == m_top and o["seleccion"] == o_top["seleccion"]) and o["etiqueta"] != "Anomalía >25%"
        ]
        otras.sort(key=lambda pair: (pair[1]["ev"], pair[1]["prob_estimada"]), reverse=True)
        otras_distinto = [(m, o) for m, o in otras if m != m_top]
        rival = otras_distinto[0] if otras_distinto else (otras[0] if otras else None)

        margen_pp = (o_top["prob_estimada"] - o_top["prob_implicita"]) * 100.0
        motivo = (
            f"Con cuota {o_top['cuota']:.2f} (prob. implícita {o_top['prob_implicita']*100:.1f}%), "
            f"el consenso sin margen estima {o_top['prob_estimada']*100:.1f}% de acierto "
            f"({margen_pp:+.1f} pp de ventaja → {o_top['ev']*100:+.1f}% EV)."
        )
        if rival:
            m_r, o_r = rival
            motivo += (
                f" Supera al resto de mercados del partido; la siguiente opción fue "
                f"{m_r} ({o_r['seleccion']}, cuota {o_r['cuota']:.2f}, EV {o_r['ev']*100:+.1f}%)."
            )
        if excluidas_anomalia:
            motivo += f" Descartadas {len(excluidas_anomalia)} opciones >25% EV."

        return {
            "estado": "Recomendada",
            "mercado": m_top,
            "seleccion": o_top["seleccion"],
            "cuota": o_top["cuota"],
            "prob_estimada": o_top["prob_estimada"],
            "prob_implicita": o_top["prob_implicita"],
            "prob_push": o_top["prob_push"],
            "ev": o_top["ev"],
            "cuota_minima": o_top["cuota_minima"],
            "mercados_activos": mercados_activos,
            "mercados_totales": mercados_totales,
            "opciones_evaluadas": opciones_evaluadas,
            "motivo": motivo,
            "link": o_top.get("link", ""),
            "meta_verificacion": o_top["meta_verificacion"],
        }

    if excluidas_anomalia:
        return {
            "estado": "No apostar",
            "mercados_activos": mercados_activos,
            "mercados_totales": mercados_totales,
            "opciones_evaluadas": opciones_evaluadas,
            "motivo": f"No apostar: las únicas opciones positivas superan el 25% EV ({len(excluidas_anomalia)} descartadas).",
        }

    return {
        "estado": "No apostar",
        "mercados_activos": mercados_activos,
        "mercados_totales": mercados_totales,
        "opciones_evaluadas": opciones_evaluadas,
        "motivo": f"No apostar: evaluadas {opciones_evaluadas} opciones en {mercados_activos} mercados y ninguna alcanza +{MIN_EV*100:.1f}% EV.",
    }


# =========================
# Conexión real con The Odds API v4
# =========================
def descubrir_ligas_activas() -> tuple[list[dict[str, Any]], str]:
    """Consulta /v4/sports/ (0 créditos) y devuelve solo las ligas objetivo que están activas."""
    resp = requests.get(f"{ODDS_BASE}/sports/", params={"apiKey": ODDS_API_KEY}, timeout=20)
    actualizar_headers_cuota(resp)
    if resp.status_code == 401:
        raise RuntimeError("Clave ODDS_API_KEY inválida (HTTP 401).")
    if resp.status_code == 429:
        raise RuntimeError("Límite de peticiones o créditos agotado en The Odds API (HTTP 429).")
    if not resp.ok:
        raise RuntimeError(f"Error HTTP {resp.status_code} al consultar /v4/sports/.")

    sports = resp.json()
    seleccionadas: list[dict[str, Any]] = []
    vistas: set[str] = set()

    for s in sports:
        if not s.get("active") or s.get("has_outrights"):
            continue
        key = str(s.get("key", ""))
        if key in vistas:
            continue
        group = str(s.get("group", "")).lower()
        title = str(s.get("title", "")).lower()
        desc = str(s.get("description", "")).lower()
        blob = f"{key.lower()} {title} {desc}"

        if key in LIGAS_CONOCIDAS:
            dep, nombre, dest = LIGAS_CONOCIDAS[key]
            seleccionadas.append({"sport_key": key, "deporte": dep, "liga": nombre, "destacada": dest})
            vistas.add(key)
        elif group == "soccer" and "women" not in blob:
            if "champions league" in blob and "uefa" in blob:
                seleccionadas.append({"sport_key": key, "deporte": "futbol", "liga": "Champions League", "destacada": True})
                vistas.add(key)
            elif "europa league" in blob and "conference" not in blob:
                seleccionadas.append({"sport_key": key, "deporte": "futbol", "liga": "Europa League", "destacada": False})
                vistas.add(key)
        elif ("handball" in group or "handball" in key.lower()) and "women" not in blob:
            if "bundesliga" in blob:
                seleccionadas.append({"sport_key": key, "deporte": "balonmano", "liga": "Bundesliga", "destacada": False})
                vistas.add(key)
            elif "champions" in blob:
                seleccionadas.append({"sport_key": key, "deporte": "balonmano", "liga": "EHF Champions League", "destacada": True})
                vistas.add(key)
            elif "asobal" in blob:
                seleccionadas.append({"sport_key": key, "deporte": "balonmano", "liga": "Liga Asobal", "destacada": False})
                vistas.add(key)

    resumen = ", ".join(x["liga"] for x in seleccionadas) or "ninguna liga objetivo activa ahora"
    return seleccionadas, resumen


def _mejor_cuota(books: list[dict[str, Any]], clave: str) -> tuple[float | None, str, str]:
    mejor_precio = None
    mejor_casa = ""
    mejor_link = ""
    for b in books:
        p = b["odds"].get(clave)
        if p is not None and (mejor_precio is None or p > mejor_precio):
            mejor_precio = p
            mejor_casa = b["title"]
            mejor_link = b.get("links", {}).get(clave, "")
    return mejor_precio, mejor_casa, mejor_link


def analizar_h2h(ev: dict[str, Any], deporte_key: str, sport_key: str) -> tuple[dict[str, Any], list[dict[str, str]], int]:
    home = ev["home_team"]
    away = ev["away_team"]
    admite_empate = deporte_key in ("futbol", "balonmano")

    books_3way, books_2way = [], []
    for bm in ev.get("bookmakers", []):
        mkt = next((m for m in bm.get("markets", []) if m.get("key") == "h2h"), None)
        if not mkt:
            continue
        odds_map: dict[str, float] = {}
        links_map: dict[str, str] = {}
        for out in mkt.get("outcomes", []):
            price = out.get("price")
            if price is None or float(price) <= 1.0:
                continue
            name = out.get("name")
            if name == home:
                odds_map["local"] = float(price)
                links_map["local"] = out.get("link") or bm.get("link") or ""
            elif name == away:
                odds_map["visitante"] = float(price)
                links_map["visitante"] = out.get("link") or bm.get("link") or ""
            elif name == "Draw":
                odds_map["empate"] = float(price)
                links_map["empate"] = out.get("link") or bm.get("link") or ""

        if admite_empate and {"local", "empate", "visitante"}.issubset(odds_map):
            books_3way.append({"key": bm["key"], "title": bm["title"], "odds": odds_map, "links": links_map})
        elif not admite_empate and {"local", "visitante"}.issubset(odds_map):
            books_2way.append({"key": bm["key"], "title": bm["title"], "odds": odds_map, "links": links_map})

    books = books_3way if admite_empate else books_2way
    claves = ["local", "empate", "visitante"] if admite_empate else ["local", "visitante"]

    if not books:
        return (
            {"nombre": "Ganador del partido", "estado": "Sin datos", "nota": "Sin cuotas H2H completas.", "opciones": []},
            [],
            0,
        )

    fair, metodo = consenso_fair_probs(books, claves)
    opciones = []
    resumen_stats = []

    etiquetas = {"local": home, "empate": "Empate", "visitante": away}
    mejor_h = mejor_a = None
    for k in claves:
        best_p, best_casa, best_link = _mejor_cuota(books, k)
        if k == "local":
            mejor_h = best_p
        elif k == "visitante":
            mejor_a = best_p
        meta = {"tipo": "1x2", "pick": k, "sport_key": sport_key, "home_team": home, "away_team": away}
        opciones.append(evaluar_opcion(etiquetas[k], fair[k], best_p, best_casa, meta, link=best_link))

    resumen_stats.append({
        "label": "Prob. justa (sin margen)",
        "local": f"{fair['local']*100:.1f}%",
        "visitante": f"{fair['visitante']*100:.1f}%",
    })
    if admite_empate:
        resumen_stats.append({"label": "Prob. justa empate", "local": f"{fair['empate']*100:.1f}%", "visitante": "—"})
    resumen_stats.append({
        "label": "Mejor cuota H2H",
        "local": f"{mejor_h:.2f}" if mejor_h else "—",
        "visitante": f"{mejor_a:.2f}" if mejor_a else "—",
    })
    resumen_stats.append({"label": "Casas comparadas", "local": str(len(books)), "visitante": "—"})

    return (
        {"nombre": "Ganador del partido", "estado": "OK", "nota": metodo, "opciones": opciones},
        resumen_stats,
        len(books),
    )


def analizar_totals(ev: dict[str, Any], deporte_key: str, sport_key: str) -> dict[str, Any]:
    nombre_mercado = {
        "futbol": "Más/menos de 2,5 goles",
        "americano": "Over/Under total de puntos",
        "balonmano": "Over/Under total de goles",
    }[deporte_key]

    por_linea: dict[float, list[dict[str, Any]]] = {}
    for bm in ev.get("bookmakers", []):
        mkt = next((m for m in bm.get("markets", []) if m.get("key") == "totals"), None)
        if not mkt:
            continue
        over_by_pt: dict[float, tuple[float, str]] = {}
        under_by_pt: dict[float, tuple[float, str]] = {}
        for out in mkt.get("outcomes", []):
            pt = out.get("point")
            price = out.get("price")
            if pt is None or price is None or float(price) <= 1.0:
                continue
            pt_f = round(float(pt), 2)
            link = out.get("link") or bm.get("link") or ""
            if out.get("name") == "Over":
                over_by_pt[pt_f] = (float(price), link)
            elif out.get("name") == "Under":
                under_by_pt[pt_f] = (float(price), link)

        for pt_f in set(over_by_pt) & set(under_by_pt):
            por_linea.setdefault(pt_f, []).append({
                "key": bm["key"],
                "title": bm["title"],
                "odds": {"over": over_by_pt[pt_f][0], "under": under_by_pt[pt_f][0]},
                "links": {"over": over_by_pt[pt_f][1], "under": under_by_pt[pt_f][1]},
            })

    if not por_linea:
        return {"nombre": nombre_mercado, "estado": "Sin datos", "nota": "Ninguna casa ofreció línea de totales.", "opciones": []}

    # En fútbol priorizar 2.5 exacto si está disponible; en el resto elegir la línea con más casas
    if deporte_key == "futbol" and 2.5 in por_linea:
        linea = 2.5
    else:
        linea = max(por_linea.keys(), key=lambda pt: len(por_linea[pt]))

    books = por_linea[linea]
    fair, metodo = consenso_fair_probs(books, ["over", "under"])
    if deporte_key == "futbol" and linea != 2.5:
        nombre_mercado = f"Más/menos de {linea:g} goles"

    nota = f"Línea principal {linea:g} · {metodo}."
    if float(linea).is_integer():
        nota += " Línea entera: prob. condicional si no hay push."

    metrica = "puntos" if deporte_key == "americano" else "goles"
    p_o, c_o, l_o = _mejor_cuota(books, "over")
    p_u, c_u, l_u = _mejor_cuota(books, "under")

    return {
        "nombre": nombre_mercado,
        "estado": "OK",
        "nota": nota,
        "opciones": [
            evaluar_opcion(f"Más de {linea:g}", fair["over"], p_o, c_o, {"tipo": "total", "metrica": metrica, "lado": "over", "linea": linea, "sport_key": sport_key, "home_team": ev["home_team"], "away_team": ev["away_team"]}, link=l_o),
            evaluar_opcion(f"Menos de {linea:g}", fair["under"], p_u, c_u, {"tipo": "total", "metrica": metrica, "lado": "under", "linea": linea, "sport_key": sport_key, "home_team": ev["home_team"], "away_team": ev["away_team"]}, link=l_u),
        ],
    }


def analizar_spreads(ev: dict[str, Any], sport_key: str) -> dict[str, Any]:
    home = ev["home_team"]
    away = ev["away_team"]
    por_linea_local: dict[float, list[dict[str, Any]]] = {}

    for bm in ev.get("bookmakers", []):
        mkt = next((m for m in bm.get("markets", []) if m.get("key") == "spreads"), None)
        if not mkt:
            continue
        h_out = next((o for o in mkt.get("outcomes", []) if o.get("name") == home), None)
        a_out = next((o for o in mkt.get("outcomes", []) if o.get("name") == away), None)
        if not h_out or not a_out:
            continue
        hp, ap = h_out.get("point"), a_out.get("point")
        hpr, apr = h_out.get("price"), a_out.get("price")
        if None in (hp, ap, hpr, apr) or float(hpr) <= 1.0 or float(apr) <= 1.0:
            continue
        if abs(float(hp) + float(ap)) > 0.01:
            continue
        key_pt = round(float(hp), 2)
        por_linea_local.setdefault(key_pt, []).append({
            "key": bm["key"],
            "title": bm["title"],
            "odds": {"local": float(hpr), "visitante": float(apr)},
            "links": {"local": h_out.get("link") or bm.get("link") or "", "visitante": a_out.get("link") or bm.get("link") or ""},
        })

    if not por_linea_local:
        return {"nombre": "Hándicap", "estado": "Sin datos", "nota": "Ninguna casa ofreció línea de hándicap.", "opciones": []}

    linea_local = max(por_linea_local.keys(), key=lambda pt: len(por_linea_local[pt]))
    books = por_linea_local[linea_local]
    fair, metodo = consenso_fair_probs(books, ["local", "visitante"])
    nota = f"Línea principal {home} {linea_local:+g} · {metodo}."
    if float(linea_local).is_integer():
        nota += " Línea entera: prob. condicional si no hay push."

    p_h, c_h, l_h = _mejor_cuota(books, "local")
    p_a, c_a, l_a = _mejor_cuota(books, "visitante")

    return {
        "nombre": "Hándicap",
        "estado": "OK",
        "nota": nota,
        "opciones": [
            evaluar_opcion(f"{home} {linea_local:+g}", fair["local"], p_h, c_h, {"tipo": "handicap", "lado": "local", "linea": linea_local, "sport_key": sport_key, "home_team": home, "away_team": away}, link=l_h),
            evaluar_opcion(f"{away} {-linea_local:+g}", fair["visitante"], p_a, c_a, {"tipo": "handicap", "lado": "visitante", "linea": -linea_local, "sport_key": sport_key, "home_team": home, "away_team": away}, link=l_a),
        ],
    }


def construir_partido_real(ev: dict[str, Any], info_liga: dict[str, Any], ahora_utc: datetime) -> dict[str, Any]:
    dep = info_liga["deporte"]
    sport_key = info_liga["sport_key"]

    m_h2h, stats_resumen, _ = analizar_h2h(ev, dep, sport_key)
    m_tot = analizar_totals(ev, dep, sport_key)
    m_sp = analizar_spreads(ev, sport_key)

    if dep == "futbol":
        mercados = [
            m_h2h,
            {"nombre": "Ambos marcan", "estado": "Sin datos", "nota": "Requiere llamada extra por evento (/events/{id}/odds) en The Odds API.", "opciones": []},
            m_tot,
            {"nombre": "Cantidad de córners", "estado": "Sin datos", "nota": "Requiere proveedor externo de estadísticas de córners.", "opciones": []},
            {"nombre": "Cantidad de tarjetas (amarillas y rojas)", "estado": "Sin datos", "nota": "Requiere proveedor externo de estadísticas de tarjetas.", "opciones": []},
        ]
    elif dep == "americano":
        mercados = [
            m_h2h,
            m_sp,
            m_tot,
            {"nombre": "Anotador de touchdown", "estado": "Sin datos", "nota": "Requiere props de jugadores por evento y API de stats.", "opciones": []},
            {"nombre": "Yardas de pase", "estado": "Sin datos", "nota": "Requiere props de jugadores por evento y API de stats.", "opciones": []},
            {"nombre": "Yardas de recepción", "estado": "Sin datos", "nota": "Requiere props de jugadores por evento y API de stats.", "opciones": []},
            {"nombre": "Yardas de rushing", "estado": "Sin datos", "nota": "Requiere props de jugadores por evento y API de stats.", "opciones": []},
        ]
    else:  # balonmano
        mercados = [
            m_h2h,
            m_tot,
            m_sp,
            {"nombre": "Margen de victoria", "estado": "Sin datos", "nota": "No incluido en los mercados básicos de The Odds API.", "opciones": []},
            {"nombre": "Goleador del partido", "estado": "Sin datos", "nota": "Requiere estadísticas reales de goleadores.", "opciones": []},
        ]

    mejor = seleccionar_mejor_del_partido(mercados)
    f_mad = fecha_madrid_str(ev["commence_time"])
    return {
        "id": ev["id"],
        "liga": info_liga["liga"],
        "destacada": info_liga["destacada"],
        "local": ev["home_team"],
        "visitante": ev["away_team"],
        "fecha_utc": ev["commence_time"],
        "fecha_madrid": f_mad,
        "es_hoy": esta_en_rango_24h(ev["commence_time"], ahora_utc),
        "estadisticas_resumen": stats_resumen,
        "jugadores": [],
        "mejor_apuesta": mejor,
        "mercados": mercados,
        "fuente_url": mejor.get("link", ""),
    }


def obtener_desde_the_odds_api(ahora_utc: datetime, sports_pendientes: set[str]) -> tuple[dict[str, list[dict[str, Any]]], dict[str, Any], list[dict[str, Any]]]:
    por_deporte: dict[str, list[dict[str, Any]]] = {"futbol": [], "americano": [], "balonmano": []}
    resultados_finales: dict[str, Any] = {}
    notas_fuente: list[str] = []

    ligas, resumen_ligas = descubrir_ligas_activas()
    ts_from = fmt_odds_iso(ahora_utc)
    ts_to = fmt_odds_iso(ahora_utc + timedelta(hours=VENTANA_HORAS))

    total_ev = 0
    for info in ligas:
        sk = info["sport_key"]
        params = {
            "apiKey": ODDS_API_KEY,
            "regions": ODDS_REGIONS,
            "markets": ODDS_MARKETS,
            "oddsFormat": "decimal",
            "includeLinks": "true",
            "commenceTimeFrom": ts_from,
            "commenceTimeTo": ts_to,
        }
        resp = requests.get(f"{ODDS_BASE}/sports/{sk}/odds/", params=params, timeout=25)
        actualizar_headers_cuota(resp)
        if not resp.ok:
            notas_fuente.append(f"{info['liga']}: HTTP {resp.status_code}")
            continue
        eventos = resp.json()
        total_ev += len(eventos)
        for ev in eventos:
            por_deporte[info["deporte"]].append(construir_partido_real(ev, info, ahora_utc))

    # Solo consultar /scores/ para ligas que tengan apuestas Pendientes en historial.json
    for sk in sorted(sports_pendientes):
        resp = requests.get(
            f"{ODDS_BASE}/sports/{sk}/scores/",
            params={"apiKey": ODDS_API_KEY, "daysFrom": 3},
            timeout=20,
        )
        actualizar_headers_cuota(resp)
        if not resp.ok:
            continue
        for ev in resp.json():
            if not ev.get("completed") or not ev.get("scores"):
                continue
            home_name, away_name = ev.get("home_team"), ev.get("away_team")
            sc_h = sc_a = None
            for item in ev["scores"]:
                if item.get("name") == home_name and item.get("score") is not None:
                    sc_h = int(float(item["score"]))
                elif item.get("name") == away_name and item.get("score") is not None:
                    sc_a = int(float(item["score"]))
            if sc_h is not None and sc_a is not None:
                resultados_finales[ev["id"]] = {"local": sc_h, "visitante": sc_a, "fuente_url": ""}

    rem_txt = f" | Créditos restantes: {cuota_api['remaining']}" if cuota_api["remaining"] is not None else ""
    nota = f"Ligas activas detectadas: {resumen_ligas}. Partidos cargados (próximas {VENTANA_HORAS}h): {total_ev}{rem_txt}."
    if notas_fuente:
        nota += " Avisos: " + "; ".join(notas_fuente)

    fuentes = [
        {
            "nombre": "The Odds API (v4)",
            "tipo": "Partidos + Cuotas + Marcadores",
            "cobertura": "Fútbol (LaLiga, Premier, UCL/UEL si activas), NFL, NCAA y Bundesliga balonmano",
            "estado": "Conectada",
            "variable_entorno": "ODDS_API_KEY",
            "nota": nota,
        },
        {
            "nombre": "API de estadísticas (córners, tarjetas, jugadores)",
            "tipo": "Estadísticas avanzadas",
            "cobertura": "BTTS, córners, tarjetas, props NFL/NCAA, Asobal/EHF CL",
            "estado": "Por conectar",
            "variable_entorno": "API_SPORTS_KEY / HIGHLIGHTLY_API_KEY",
            "nota": "Mientras no se conecte un proveedor de estadísticas, esos mercados aparecen como Sin datos.",
        },
    ]
    return por_deporte, resultados_finales, fuentes


# =========================
# Top 5 recomendadas por deporte
# =========================
def extraer_top_recomendadas(partidos: list[dict[str, Any]], etiqueta_ambito: str) -> tuple[list[dict[str, Any]], dict[str, int]]:
    candidatas = []
    for p in partidos:
        m = p["mejor_apuesta"]
        if m["estado"] == "Recomendada":
            candidatas.append({
                "partido_id": p["id"],
                "liga": p["liga"],
                "destacada": p["destacada"],
                "local": p["local"],
                "visitante": p["visitante"],
                "fecha_utc": p["fecha_utc"],
                "es_hoy": p["es_hoy"],
                "mercado": m["mercado"],
                "seleccion": m["seleccion"],
                "cuota": m["cuota"],
                "prob_estimada": m["prob_estimada"],
                "prob_implicita": m["prob_implicita"],
                "prob_push": m.get("prob_push", 0.0),
                "ev": m["ev"],
                "cuota_minima": m["cuota_minima"],
                "mercados_activos": m.get("mercados_activos", 0),
                "mercados_totales": m.get("mercados_totales", 0),
                "opciones_evaluadas": m.get("opciones_evaluadas", 0),
                "motivo": m["motivo"],
                "fuente_url": m.get("link") or p.get("fuente_url", ""),
                "meta_verificacion": m.get("meta_verificacion", {}),
            })

    candidatas.sort(key=lambda r: (r["ev"], r["prob_estimada"]), reverse=True)
    top = candidatas[:MAX_RECOMENDADAS]
    corte = candidatas[MAX_RECOMENDADAS] if len(candidatas) > MAX_RECOMENDADAS else None

    for idx, rec in enumerate(top, start=1):
        extra = f"Puesto #{idx} de {len(candidatas)} partidos con +EV ({etiqueta_ambito})."
        if corte:
            extra += f" Superó el corte del Top 5 frente a {corte['local']} vs {corte['visitante']} ({corte['mercado']}: {corte['ev']*100:+.1f}% EV)."
        rec["ranking_detalle"] = extra

    dist: dict[str, int] = {}
    for r in top:
        dist[r["mercado"]] = dist.get(r["mercado"], 0) + 1
    return top, dist


# =========================
# Verificación e historial
# =========================
def cargar_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return default


def verificar_apuesta(meta: dict[str, Any], resultado: dict[str, Any]) -> str:
    tipo = meta.get("tipo")
    h, a = resultado.get("local"), resultado.get("visitante")
    if h is None or a is None:
        return "Sin verificar"
    if tipo == "1x2":
        ganador = "local" if h > a else ("visitante" if h < a else "empate")
        return "Acertada" if meta.get("pick") == ganador else "Fallada"
    if tipo == "total":
        linea, lado = float(meta["linea"]), meta["lado"]
        total = h + a
        if total == linea:
            return "Nula"
        return "Acertada" if (total > linea if lado == "over" else total < linea) else "Fallada"
    if tipo == "handicap":
        linea, lado = float(meta["linea"]), meta["lado"]
        ajustado = (h + linea) - a if lado == "local" else (a + linea) - h
        if ajustado == 0:
            return "Nula"
        return "Acertada" if ajustado > 0 else "Fallada"
    return "Sin verificar"


def recalcular_resumen(registros: list[dict[str, Any]]) -> dict[str, Any]:
    def bloque(items: list[dict[str, Any]]) -> dict[str, Any]:
        acert = sum(1 for r in items if r["estado"] == "Acertada")
        fall = sum(1 for r in items if r["estado"] == "Fallada")
        nulas = sum(1 for r in items if r["estado"] == "Nula")
        pend = sum(1 for r in items if r["estado"] == "Pendiente")
        sin_ver = sum(1 for r in items if r["estado"] == "Sin verificar")
        resueltas = acert + fall
        unidades = round(sum(float(r.get("unidades") or 0.0) for r in items if r["estado"] in ("Acertada", "Fallada", "Nula")), 2)
        return {
            "acertadas": acert,
            "falladas": fall,
            "nulas": nulas,
            "pendientes": pend,
            "sin_verificar": sin_ver,
            "tasa_acierto_pct": round((acert / resueltas) * 100, 1) if resueltas > 0 else None,
            "unidades_netas": unidades,
            "roi_pct": round((unidades / resueltas) * 100, 1) if resueltas > 0 else None,
        }

    return {
        "futbol": bloque([r for r in registros if r["deporte"] == "Fútbol"]),
        "americano": bloque([r for r in registros if r["deporte"] == "Fútbol americano"]),
        "balonmano": bloque([r for r in registros if r["deporte"] == "Balonmano"]),
        "total": bloque(registros),
    }


def actualizar_historial(
    recs_por_deporte: dict[str, list[dict[str, Any]]],
    resultados_finales: dict[str, Any],
    ahora_iso: str,
) -> dict[str, Any]:
    historial = cargar_json(HISTORIAL_PATH, {"registros": []})
    # Limpia automáticamente cualquier fila de modo demo al entrar en modo real
    registros: list[dict[str, Any]] = [r for r in historial.get("registros", []) if not r.get("es_demo")]
    existentes = {r["partido_id"] for r in registros}

    for nombre_dep, recs in recs_por_deporte.items():
        for rec in recs:
            if rec["partido_id"] in existentes:
                continue
            registros.append({
                "partido_id": rec["partido_id"],
                "deporte": nombre_dep,
                "liga": rec["liga"],
                "local": rec["local"],
                "visitante": rec["visitante"],
                "fecha_utc": rec["fecha_utc"],
                "mercado": rec["mercado"],
                "seleccion": rec["seleccion"],
                "cuota_prepartido": rec["cuota"],
                "prob_estimada": rec["prob_estimada"],
                "ev_prepartido": rec["ev"],
                "marcador": None,
                "estado": "Pendiente",
                "unidades": None,
                "fuente_url": rec.get("fuente_url", ""),
                "meta_verificacion": rec.get("meta_verificacion", {}),
                "es_demo": False,
            })
            existentes.add(rec["partido_id"])

    for reg in registros:
        if reg["estado"] != "Pendiente":
            continue
        res = resultados_finales.get(reg["partido_id"])
        if not res:
            continue
        reg["marcador"] = f"{res['local']} - {res['visitante']}"
        estado = verificar_apuesta(reg.get("meta_verificacion", {}), res)
        reg["estado"] = estado
        if estado == "Acertada" and reg.get("cuota_prepartido"):
            reg["unidades"] = round(float(reg["cuota_prepartido"]) - 1.0, 2)
        elif estado == "Fallada":
            reg["unidades"] = -1.0
        elif estado == "Nula":
            reg["unidades"] = 0.0

    return {
        "ultima_actualizacion": ahora_iso,
        "modo_demo": False,
        "resumen": recalcular_resumen(registros),
        "registros": sorted(registros, key=lambda r: r.get("fecha_utc", ""), reverse=True),
    }


def main() -> None:
    ahora_utc = datetime.now(timezone.utc)
    ahora_iso = ahora_utc.isoformat().replace("+00:00", "Z")
    hoy_date = ahora_utc.astimezone(TZ_LOCAL).date()
    hoy_str = hoy_date.isoformat()

    if not ODDS_API_KEY:
        datos_error = {
            "ultima_actualizacion": ahora_iso,
            "fecha_hoy_madrid": hoy_str,
            "zona_horaria": "Europe/Madrid",
            "modo_demo": False,
            "config": {"min_ev_pct": MIN_EV * 100, "max_ev_pct": MAX_EV * 100, "max_recomendadas": MAX_RECOMENDADAS},
            "fuentes": [{
                "nombre": "The Odds API (v4)",
                "tipo": "Partidos + Cuotas",
                "cobertura": "Fútbol, NFL, NCAA y Bundesliga balonmano",
                "estado": "Error",
                "variable_entorno": "ODDS_API_KEY",
                "nota": "No se detectó el secret ODDS_API_KEY en GitHub Actions. Créalo en Settings → Secrets and variables → Actions.",
            }],
            "deportes": {
                k: {"nombre": n, "imagen": f"img/{img}", "partidos_hoy_count": 0, "partidos_total_count": 0, "recomendadas": [], "mercados_en_top": {}, "recomendadas_todos": [], "mercados_en_top_todos": {}, "partidos": []}
                for k, n, img in [("futbol", "Fútbol", "futbol.jpg"), ("americano", "Fútbol americano", "nfl.jpg"), ("balonmano", "Balonmano", "balonmano.jpg")]
            },
        }
        DATOS_PATH.write_text(json.dumps(datos_error, ensure_ascii=False, indent=2), encoding="utf-8")
        print("Falta el secret ODDS_API_KEY.")
        return

    # Detectar qué sport_keys tienen apuestas pendientes para consultar /scores/ solo en ellas
    hist_actual = cargar_json(HISTORIAL_PATH, {"registros": []})
    sports_pendientes = {
        r.get("meta_verificacion", {}).get("sport_key")
        for r in hist_actual.get("registros", [])
        if not r.get("es_demo") and r.get("estado") == "Pendiente" and r.get("meta_verificacion", {}).get("sport_key")
    }

    try:
        por_deporte, resultados_finales, fuentes = obtener_desde_the_odds_api(ahora_utc, sports_pendientes)
    except Exception as exc:
        # Mensaje seguro sin volcar URLs ni apiKey
        msg = str(exc) if isinstance(exc, RuntimeError) else "Error de red al conectar con The Odds API."
        datos_actual = cargar_json(DATOS_PATH, {})
        datos_actual["ultima_actualizacion"] = ahora_iso
        datos_actual["fuentes"] = [{
            "nombre": "The Odds API (v4)",
            "tipo": "Partidos + Cuotas",
            "cobertura": "Fútbol, NFL, NCAA y Bundesliga balonmano",
            "estado": "Error",
            "variable_entorno": "ODDS_API_KEY",
            "nota": msg,
        }]
        DATOS_PATH.write_text(json.dumps(datos_actual, ensure_ascii=False, indent=2), encoding="utf-8")
        print(msg)
        raise SystemExit(1)

    bloque_deportes = {}
    recs_para_historial = {}
    for key, imagen in [("futbol", "img/futbol.jpg"), ("americano", "img/nfl.jpg"), ("balonmano", "img/balonmano.jpg")]:
        nombre = SPORT_KEY_TO_NAME[key]
        partidos = por_deporte[key]
        partidos_hoy = [p for p in partidos if p["es_hoy"]]
        recs_hoy, dist_hoy = extraer_top_recomendadas(partidos_hoy, "próximas 24h")
        recs_todos, dist_todos = extraer_top_recomendadas(partidos, "próximas 24h")
        recs_para_historial[nombre] = recs_hoy

        bloque_deportes[key] = {
            "nombre": nombre,
            "imagen": imagen,
            "partidos_hoy_count": len(partidos_hoy),
            "partidos_total_count": len(partidos),
            "recomendadas": recs_hoy,
            "mercados_en_top": dist_hoy,
            "recomendadas_todos": recs_todos,
            "mercados_en_top_todos": dist_todos,
            "partidos": partidos,
        }

    historial_nuevo = actualizar_historial(recs_para_historial, resultados_finales, ahora_iso)

    for data_d in bloque_deportes.values():
        for lista_r in (data_d["recomendadas"], data_d["recomendadas_todos"]):
            for r in lista_r:
                r.pop("meta_verificacion", None)
        for p in data_d["partidos"]:
            for m in p.get("mercados", []):
                for o in m.get("opciones", []):
                    o.pop("meta_verificacion", None)
            p["mejor_apuesta"].pop("meta_verificacion", None)

    datos_nuevo = {
        "ultima_actualizacion": ahora_iso,
        "fecha_hoy_madrid": hoy_str,
        "zona_horaria": "Europe/Madrid",
        "modo_demo": False,
        "config": {
            "min_ev_pct": MIN_EV * 100,
            "max_ev_pct": MAX_EV * 100,
            "max_recomendadas": MAX_RECOMENDADAS,
        },
        "fuentes": fuentes,
        "deportes": bloque_deportes,
    }

    DATOS_PATH.write_text(json.dumps(datos_nuevo, ensure_ascii=False, indent=2), encoding="utf-8")
    HISTORIAL_PATH.write_text(json.dumps(historial_nuevo, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        f"SportsBetting REAL actualizado ({hoy_str}) | "
        f"Fútbol: {len(por_deporte['futbol'])}, NFL/NCAA: {len(por_deporte['americano'])}, "
        f"Balonmano: {len(por_deporte['balonmano'])} | "
        f"Créditos restantes: {cuota_api['remaining']}"
    )


if __name__ == "__main__":
    main()
