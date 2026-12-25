import json
import math
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# Configuración del motor +EV
MIN_EV = 0.02          # +2% EV mínimo para recomendar
MAX_EV = 0.25          # +25% tope: EV superior se descarta como posible anomalía del modelo
MAX_RECOMENDADAS = 5   # Tope por deporte (1 apuesta máximo por partido)

BASE_DIR = Path(__file__).resolve().parent
DATOS_PATH = BASE_DIR / "datos.json"
HISTORIAL_PATH = BASE_DIR / "historial.json"

# Claves privadas leídas desde GitHub Secrets (nunca las escribas aquí)
ODDS_API_KEY = os.environ.get("ODDS_API_KEY")
API_SPORTS_KEY = os.environ.get("API_SPORTS_KEY")
CFBD_API_KEY = os.environ.get("CFBD_API_KEY")
HIGHLIGHTLY_API_KEY = os.environ.get("HIGHLIGHTLY_API_KEY")


# =========================
# Funciones matemáticas
# =========================
def poisson_pmf(k: int, lam: float) -> float:
    if lam <= 0 or k < 0:
        return 1.0 if k == 0 else 0.0
    return math.exp(-lam) * (lam ** k) / math.factorial(k)


def poisson_cdf(k_max: int, lam: float) -> float:
    if k_max < 0:
        return 0.0
    return sum(poisson_pmf(k, lam) for k in range(0, k_max + 1))


def normal_cdf(x: float, mu: float, sigma: float) -> float:
    if sigma <= 0:
        return 1.0 if x >= mu else 0.0
    return 0.5 * (1.0 + math.erf((x - mu) / (sigma * math.sqrt(2.0))))


def _evaluar_linea_normal(mu: float, sigma: float, linea: float) -> tuple[float, float, float]:
    """Devuelve (prob_over, prob_under, prob_push) con corrección de continuidad para líneas enteras."""
    if float(linea).is_integer():
        p_under = normal_cdf(linea - 0.5, mu, sigma)
        p_over = 1.0 - normal_cdf(linea + 0.5, mu, sigma)
        p_push = max(0.0, 1.0 - p_over - p_under)
        return p_over, p_under, p_push
    p_under = normal_cdf(linea, mu, sigma)
    return 1.0 - p_under, p_under, 0.0


def evaluar_opcion(
    seleccion: str,
    prob_win: float,
    cuota: float | None,
    meta_verificacion: dict[str, Any],
    prob_push: float = 0.0,
) -> dict[str, Any]:
    prob_win = max(0.0, min(1.0, prob_win))
    prob_push = max(0.0, min(1.0 - prob_win, prob_push))
    prob_loss = max(0.0, 1.0 - prob_win - prob_push)
    cuota_minima = round(1.0 + (prob_loss / prob_win), 2) if prob_win > 0 else None

    if cuota is None or cuota <= 1.0:
        return {
            "seleccion": seleccion,
            "prob_estimada": round(prob_win, 4),
            "prob_push": round(prob_push, 4),
            "cuota": None,
            "prob_implicita": None,
            "ev": None,
            "cuota_minima": cuota_minima,
            "etiqueta": "Sin cuota",
            "meta_verificacion": meta_verificacion,
        }

    prob_implicita = 1.0 / cuota
    ev = prob_win * (cuota - 1.0) - prob_loss

    if ev > MAX_EV:
        etiqueta = "Anomalía >25%"
    elif ev >= MIN_EV:
        etiqueta = "Recomendada"
    elif ev > 0:
        etiqueta = "Valor bajo"
    else:
        etiqueta = "Sin ventaja"

    return {
        "seleccion": seleccion,
        "prob_estimada": round(prob_win, 4),
        "prob_push": round(prob_push, 4),
        "cuota": round(float(cuota), 2),
        "prob_implicita": round(prob_implicita, 4),
        "ev": round(ev, 4),
        "cuota_minima": cuota_minima,
        "etiqueta": etiqueta,
        "meta_verificacion": meta_verificacion,
    }


def seleccionar_mejor_del_partido(mercados: list[dict[str, Any]]) -> dict[str, Any]:
    validas: list[tuple[str, dict[str, Any]]] = []
    candidatas_sin_cuota: list[tuple[str, dict[str, Any]]] = []
    excluidas_anomalia = 0

    for m in mercados:
        for o in m.get("opciones", []):
            if o["etiqueta"] == "Anomalía >25%":
                excluidas_anomalia += 1
            elif o["etiqueta"] == "Recomendada":
                validas.append((m["nombre"], o))
            elif o["etiqueta"] == "Sin cuota" and o["prob_estimada"] > 0:
                candidatas_sin_cuota.append((m["nombre"], o))

    if validas:
        validas.sort(key=lambda pair: (pair[1]["ev"], pair[1]["prob_estimada"]), reverse=True)
        m_top, o_top = validas[0]

        if len(validas) > 1:
            m_seg, o_seg = validas[1]
            motivo = (
                f"Mayor +EV válido ({o_top['ev']*100:+.1f}% frente a {o_seg['ev']*100:+.1f}% en "
                f"{m_seg}: {o_seg['seleccion']}), con {o_top['prob_estimada']*100:.1f}% de prob. estimada."
            )
        else:
            motivo = (
                f"Única opción con valor positivo en rango ({o_top['ev']*100:+.1f}% EV "
                f"y {o_top['prob_estimada']*100:.1f}% de prob. estimada)."
            )

        if excluidas_anomalia:
            motivo += f" Se descartaron {excluidas_anomalia} opciones >25% EV por posible anomalía del modelo."

        return {
            "estado": "Recomendada",
            "mercado": m_top,
            "seleccion": o_top["seleccion"],
            "cuota": o_top["cuota"],
            "prob_estimada": o_top["prob_estimada"],
            "prob_implicita": o_top["prob_implicita"],
            "ev": o_top["ev"],
            "cuota_minima": o_top["cuota_minima"],
            "motivo": motivo,
            "meta_verificacion": o_top["meta_verificacion"],
        }

    if excluidas_anomalia:
        return {
            "estado": "No apostar",
            "motivo": f"No apostar: las únicas cuotas positivas superan el 25% EV ({excluidas_anomalia} descartadas).",
        }

    if candidatas_sin_cuota and not any(o["cuota"] for m in mercados for o in m.get("opciones", [])):
        candidatas_sin_cuota.sort(key=lambda pair: pair[1]["prob_estimada"], reverse=True)
        m_c, o_c = candidatas_sin_cuota[0]
        return {
            "estado": "Sin cuota",
            "mercado": m_c,
            "seleccion": o_c["seleccion"],
            "cuota": None,
            "prob_estimada": o_c["prob_estimada"],
            "prob_implicita": None,
            "ev": None,
            "cuota_minima": o_c["cuota_minima"],
            "motivo": f"Sin cuota cargada. Compensaría a partir de cuota {o_c['cuota_minima']:.2f}.",
            "meta_verificacion": o_c["meta_verificacion"],
        }

    return {
        "estado": "No apostar",
        "motivo": "No apostar: ninguna cuota ofrece valor esperado suficiente (+EV ≥ 2%).",
    }


def limpiar_meta(partido: dict[str, Any]) -> None:
    for m in partido.get("mercados", []):
        for o in m.get("opciones", []):
            o.pop("meta_verificacion", None)


# =========================
# Modelos por deporte
# =========================
def construir_partido_futbol(raw: dict[str, Any]) -> dict[str, Any]:
    xg_h = float(raw["xg_local"])
    xg_a = float(raw["xg_visitante"])
    cuotas = raw.get("cuotas", {})

    max_g = 10
    pmf_h = [poisson_pmf(i, xg_h) for i in range(max_g + 1)]
    pmf_a = [poisson_pmf(j, xg_a) for j in range(max_g + 1)]
    p_home = p_draw = p_away = 0.0
    for i in range(max_g + 1):
        for j in range(max_g + 1):
            p = pmf_h[i] * pmf_a[j]
            if i > j:
                p_home += p
            elif i == j:
                p_draw += p
            else:
                p_away += p
    norm = p_home + p_draw + p_away
    if norm > 0:
        p_home, p_draw, p_away = p_home / norm, p_draw / norm, p_away / norm

    p_btts_si = (1.0 - math.exp(-xg_h)) * (1.0 - math.exp(-xg_a))
    lam_total = xg_h + xg_a
    p_under_25 = poisson_cdf(2, lam_total)
    p_over_25 = 1.0 - p_under_25

    c_1x2 = cuotas.get("1x2", {})
    c_btts = cuotas.get("btts", {})
    c_ou = cuotas.get("ou_25", {})

    mercados = [
        {
            "nombre": "Ganador del partido",
            "estado": "OK",
            "nota": f"Poisson por equipo ({xg_h:.2f} vs {xg_a:.2f} goles esperados).",
            "opciones": [
                evaluar_opcion(raw["local"], p_home, c_1x2.get("local"), {"tipo": "1x2", "pick": "local"}),
                evaluar_opcion("Empate", p_draw, c_1x2.get("empate"), {"tipo": "1x2", "pick": "empate"}),
                evaluar_opcion(raw["visitante"], p_away, c_1x2.get("visitante"), {"tipo": "1x2", "pick": "visitante"}),
            ],
        },
        {
            "nombre": "Ambos marcan",
            "estado": "OK",
            "nota": "Probabilidad independiente de anotar de cada equipo.",
            "opciones": [
                evaluar_opcion("Sí", p_btts_si, c_btts.get("si"), {"tipo": "btts", "pick": "si"}),
                evaluar_opcion("No", 1.0 - p_btts_si, c_btts.get("no"), {"tipo": "btts", "pick": "no"}),
            ],
        },
        {
            "nombre": "Más/menos de 2,5 goles",
            "estado": "OK",
            "nota": f"Total esperado del partido: {lam_total:.2f} goles.",
            "opciones": [
                evaluar_opcion("Más de 2,5", p_over_25, c_ou.get("over"), {"tipo": "total", "metrica": "goles", "lado": "over", "linea": 2.5}),
                evaluar_opcion("Menos de 2,5", p_under_25, c_ou.get("under"), {"tipo": "total", "metrica": "goles", "lado": "under", "linea": 2.5}),
            ],
        },
    ]

    if raw.get("corners_esperados") is not None and raw.get("linea_corners") is not None:
        lam_c, linea_c = float(raw["corners_esperados"]), float(raw["linea_corners"])
        p_u_c = poisson_cdf(math.floor(linea_c), lam_c)
        c_cor = cuotas.get("corners", {})
        mercados.append({
            "nombre": "Cantidad de córners",
            "estado": "OK",
            "nota": f"Media esperada: {lam_c:.1f} córners.",
            "opciones": [
                evaluar_opcion(f"Más de {linea_c}", 1.0 - p_u_c, c_cor.get("over"), {"tipo": "total", "metrica": "corners", "lado": "over", "linea": linea_c}),
                evaluar_opcion(f"Menos de {linea_c}", p_u_c, c_cor.get("under"), {"tipo": "total", "metrica": "corners", "lado": "under", "linea": linea_c}),
            ],
        })
    else:
        mercados.append({"nombre": "Cantidad de córners", "estado": "Sin datos", "nota": "Requiere media y línea de córners.", "opciones": []})

    if raw.get("tarjetas_esperadas") is not None and raw.get("linea_tarjetas") is not None:
        lam_t, linea_t = float(raw["tarjetas_esperadas"]), float(raw["linea_tarjetas"])
        p_u_t = poisson_cdf(math.floor(linea_t), lam_t)
        c_tar = cuotas.get("tarjetas", {})
        mercados.append({
            "nombre": "Cantidad de tarjetas (amarillas y rojas)",
            "estado": "OK",
            "nota": f"Media esperada: {lam_t:.1f}. Cuenta 1 por amarilla y 1 por roja.",
            "opciones": [
                evaluar_opcion(f"Más de {linea_t}", 1.0 - p_u_t, c_tar.get("over"), {"tipo": "total", "metrica": "tarjetas", "lado": "over", "linea": linea_t}),
                evaluar_opcion(f"Menos de {linea_t}", p_u_t, c_tar.get("under"), {"tipo": "total", "metrica": "tarjetas", "lado": "under", "linea": linea_t}),
            ],
        })
    else:
        mercados.append({"nombre": "Cantidad de tarjetas (amarillas y rojas)", "estado": "Sin datos", "nota": "Requiere media y línea de tarjetas.", "opciones": []})

    return {
        "id": raw["id"],
        "liga": raw["liga"],
        "destacada": raw.get("destacada", False),
        "local": raw["local"],
        "visitante": raw["visitante"],
        "fecha_utc": raw["fecha_utc"],
        "estadisticas_resumen": [
            {"label": "Goles esperados", "local": f"{xg_h:.2f}", "visitante": f"{xg_a:.2f}"},
            {"label": "Córners esperados (total)", "local": f"{raw['corners_esperados']:.1f}" if raw.get("corners_esperados") is not None else "Sin datos", "visitante": "—"},
            {"label": "Tarjetas esperadas (total)", "local": f"{raw['tarjetas_esperadas']:.1f}" if raw.get("tarjetas_esperadas") is not None else "Sin datos", "visitante": "—"},
        ],
        "jugadores": [],
        "mejor_apuesta": seleccionar_mejor_del_partido(mercados),
        "mercados": mercados,
        "fuente_url": raw.get("fuente_url", ""),
    }


def construir_partido_americano(raw: dict[str, Any]) -> dict[str, Any]:
    pts_h, pts_a = float(raw["pts_local"]), float(raw["pts_visitante"])
    sigma_diff = float(raw.get("sigma_diff", 13.5))
    sigma_tot = float(raw.get("sigma_total", 13.5))
    cuotas = raw.get("cuotas", {})
    mu_diff, mu_tot = pts_h - pts_a, pts_h + pts_a

    p_home_ml = 1.0 - normal_cdf(0.0, mu_diff, sigma_diff)
    c_ml = cuotas.get("moneyline", {})

    mercados = [
        {
            "nombre": "Ganador del partido",
            "estado": "OK",
            "nota": f"Diferencial esperado: {mu_diff:+.1f} pts (σ={sigma_diff:.1f}).",
            "opciones": [
                evaluar_opcion(raw["local"], p_home_ml, c_ml.get("local"), {"tipo": "1x2", "pick": "local"}),
                evaluar_opcion(raw["visitante"], 1.0 - p_home_ml, c_ml.get("visitante"), {"tipo": "1x2", "pick": "visitante"}),
            ],
        }
    ]

    spread_h = raw.get("linea_handicap_local")
    if spread_h is not None:
        spread_h = float(spread_h)
        p_h_cov, p_a_cov, p_push = _evaluar_linea_normal(mu_diff, sigma_diff, -spread_h)
        c_sp = cuotas.get("handicap", {})
        mercados.append({
            "nombre": "Hándicap",
            "estado": "OK",
            "nota": "Incluye probabilidad de devolución (push) en líneas enteras.",
            "opciones": [
                evaluar_opcion(f"{raw['local']} {spread_h:+g}", p_h_cov, c_sp.get("local"), {"tipo": "handicap", "lado": "local", "linea": spread_h}, p_push),
                evaluar_opcion(f"{raw['visitante']} {-spread_h:+g}", p_a_cov, c_sp.get("visitante"), {"tipo": "handicap", "lado": "visitante", "linea": -spread_h}, p_push),
            ],
        })
    else:
        mercados.append({"nombre": "Hándicap", "estado": "Sin datos", "nota": "Sin línea de hándicap.", "opciones": []})

    linea_tot = raw.get("linea_total_puntos")
    if linea_tot is not None:
        linea_tot = float(linea_tot)
        p_over, p_under, p_push = _evaluar_linea_normal(mu_tot, sigma_tot, linea_tot)
        c_tot = cuotas.get("total_puntos", {})
        mercados.append({
            "nombre": "Over/Under total de puntos",
            "estado": "OK",
            "nota": f"Total esperado: {mu_tot:.1f} pts.",
            "opciones": [
                evaluar_opcion(f"Más de {linea_tot:g}", p_over, c_tot.get("over"), {"tipo": "total", "metrica": "puntos", "lado": "over", "linea": linea_tot}, p_push),
                evaluar_opcion(f"Menos de {linea_tot:g}", p_under, c_tot.get("under"), {"tipo": "total", "metrica": "puntos", "lado": "under", "linea": linea_tot}, p_push),
            ],
        })
    else:
        mercados.append({"nombre": "Over/Under total de puntos", "estado": "Sin datos", "nota": "Sin línea total.", "opciones": []})

    jugadores_ui: list[dict[str, Any]] = []
    props = raw.get("props", {})

    td_list = props.get("touchdown", [])
    if td_list:
        ops = []
        for p in td_list:
            p_td = 1.0 - math.exp(-float(p["media"]))
            ops.append(evaluar_opcion(f"{p['nombre']} ({p['equipo']})", p_td, p.get("cuota"), {"tipo": "jugador"}))
            jugadores_ui.append({"nombre": p["nombre"], "equipo": p["equipo"], "metrica": "TD/partido", "valor": f"{p['media']:.2f}", "linea": "Anytime"})
        mercados.append({"nombre": "Anotador de touchdown", "estado": "OK", "nota": "Poisson sobre media del jugador.", "opciones": ops})
    else:
        mercados.append({"nombre": "Anotador de touchdown", "estado": "Sin datos", "nota": "Sin props de TD.", "opciones": []})

    for key_prop, nombre_mercado in [
        ("yardas_pase", "Yardas de pase"),
        ("yardas_recepcion", "Yardas de recepción"),
        ("yardas_rushing", "Yardas de rushing"),
    ]:
        lista = props.get(key_prop, [])
        if lista:
            ops = []
            for p in lista:
                mu_y, sigma_y, linea_y = float(p["media"]), float(p["sigma"]), float(p["linea"])
                p_over = 1.0 - normal_cdf(linea_y, mu_y, sigma_y)
                ops.append(evaluar_opcion(f"{p['nombre']} más de {linea_y:g} yds", p_over, p.get("cuota_over"), {"tipo": "jugador"}))
                ops.append(evaluar_opcion(f"{p['nombre']} menos de {linea_y:g} yds", 1.0 - p_over, p.get("cuota_under"), {"tipo": "jugador"}))
                jugadores_ui.append({"nombre": p["nombre"], "equipo": p["equipo"], "metrica": nombre_mercado, "valor": f"{mu_y:.1f} yds", "linea": f"{linea_y:g}"})
            mercados.append({"nombre": nombre_mercado, "estado": "OK", "nota": "Modelo Normal sobre media y desviación del jugador.", "opciones": ops})
        else:
            mercados.append({"nombre": nombre_mercado, "estado": "Sin datos", "nota": f"Sin datos de {nombre_mercado.lower()}.", "opciones": []})

    return {
        "id": raw["id"],
        "liga": raw["liga"],
        "destacada": raw.get("destacada", False),
        "local": raw["local"],
        "visitante": raw["visitante"],
        "fecha_utc": raw["fecha_utc"],
        "estadisticas_resumen": [
            {"label": "Puntos esperados", "local": f"{pts_h:.1f}", "visitante": f"{pts_a:.1f}"},
            {"label": "Línea hándicap", "local": f"{spread_h:+g}" if spread_h is not None else "—", "visitante": f"{-spread_h:+g}" if spread_h is not None else "—"},
            {"label": "Total esperado", "local": f"{mu_tot:.1f} pts", "visitante": "—"},
        ],
        "jugadores": jugadores_ui,
        "mejor_apuesta": seleccionar_mejor_del_partido(mercados),
        "mercados": mercados,
        "fuente_url": raw.get("fuente_url", ""),
    }


def _prob_max_goleador_poisson(candidatos: list[dict[str, Any]]) -> list[float]:
    max_g = 25
    pmfs = [[poisson_pmf(g, float(c["media"])) for g in range(max_g + 1)] for c in candidatos]
    cdfs_lt = []
    for pmf in pmfs:
        cdf, acc = [], 0.0
        for p in pmf:
            cdf.append(acc)
            acc += p
        cdfs_lt.append(cdf)

    probs = []
    for i in range(len(candidatos)):
        total = 0.0
        for g in range(1, max_g + 1):
            p_win = pmfs[i][g]
            for j in range(len(candidatos)):
                if j != i:
                    p_win *= cdfs_lt[j][g]
            total += p_win
        probs.append(total)
    return probs


def construir_partido_balonmano(raw: dict[str, Any]) -> dict[str, Any]:
    g_h, g_a = float(raw["goles_local"]), float(raw["goles_visitante"])
    sigma_diff = float(raw.get("sigma_diff", 5.5))
    sigma_tot = float(raw.get("sigma_total", 7.0))
    cuotas = raw.get("cuotas", {})
    mu_diff, mu_tot = g_h - g_a, g_h + g_a

    p_home = 1.0 - normal_cdf(0.5, mu_diff, sigma_diff)
    p_away = normal_cdf(-0.5, mu_diff, sigma_diff)
    p_draw = max(0.0, 1.0 - p_home - p_away)
    c_1x2 = cuotas.get("1x2", {})

    mercados = [
        {
            "nombre": "Ganador del partido",
            "estado": "OK",
            "nota": f"Diferencial esperado: {mu_diff:+.1f} goles.",
            "opciones": [
                evaluar_opcion(raw["local"], p_home, c_1x2.get("local"), {"tipo": "1x2", "pick": "local"}),
                evaluar_opcion("Empate", p_draw, c_1x2.get("empate"), {"tipo": "1x2", "pick": "empate"}),
                evaluar_opcion(raw["visitante"], p_away, c_1x2.get("visitante"), {"tipo": "1x2", "pick": "visitante"}),
            ],
        }
    ]

    linea_tot = raw.get("linea_total_goles")
    if linea_tot is not None:
        linea_tot = float(linea_tot)
        p_over, p_under, p_push = _evaluar_linea_normal(mu_tot, sigma_tot, linea_tot)
        c_ou = cuotas.get("total_goles", {})
        mercados.append({
            "nombre": "Over/Under total de goles",
            "estado": "OK",
            "nota": f"Total esperado: {mu_tot:.1f} goles.",
            "opciones": [
                evaluar_opcion(f"Más de {linea_tot:g}", p_over, c_ou.get("over"), {"tipo": "total", "metrica": "goles", "lado": "over", "linea": linea_tot}, p_push),
                evaluar_opcion(f"Menos de {linea_tot:g}", p_under, c_ou.get("under"), {"tipo": "total", "metrica": "goles", "lado": "under", "linea": linea_tot}, p_push),
            ],
        })
    else:
        mercados.append({"nombre": "Over/Under total de goles", "estado": "Sin datos", "nota": "Sin línea de goles.", "opciones": []})

    spread_h = raw.get("linea_handicap_local")
    if spread_h is not None:
        spread_h = float(spread_h)
        p_h_cov, p_a_cov, p_push = _evaluar_linea_normal(mu_diff, sigma_diff, -spread_h)
        c_sp = cuotas.get("handicap", {})
        mercados.append({
            "nombre": "Hándicap",
            "estado": "OK",
            "nota": "Distribución Normal del margen esperado.",
            "opciones": [
                evaluar_opcion(f"{raw['local']} {spread_h:+g}", p_h_cov, c_sp.get("local"), {"tipo": "handicap", "lado": "local", "linea": spread_h}, p_push),
                evaluar_opcion(f"{raw['visitante']} {-spread_h:+g}", p_a_cov, c_sp.get("visitante"), {"tipo": "handicap", "lado": "visitante", "linea": -spread_h}, p_push),
            ],
        })
    else:
        mercados.append({"nombre": "Hándicap", "estado": "Sin datos", "nota": "Sin línea de hándicap.", "opciones": []})

    c_mv = cuotas.get("margen_victoria", {})
    p_h_1_3 = normal_cdf(3.5, mu_diff, sigma_diff) - normal_cdf(0.5, mu_diff, sigma_diff)
    p_h_4p = 1.0 - normal_cdf(3.5, mu_diff, sigma_diff)
    p_a_1_3 = normal_cdf(-0.5, mu_diff, sigma_diff) - normal_cdf(-3.5, mu_diff, sigma_diff)
    p_a_4p = normal_cdf(-3.5, mu_diff, sigma_diff)
    mercados.append({
        "nombre": "Margen de victoria",
        "estado": "OK",
        "nota": "Diferencia de goles al término de los 60 minutos.",
        "opciones": [
            evaluar_opcion(f"{raw['local']} por 1-3 goles", p_h_1_3, c_mv.get("local_1_3"), {"tipo": "margen", "lado": "local", "min": 1, "max": 3}),
            evaluar_opcion(f"{raw['local']} por 4+ goles", p_h_4p, c_mv.get("local_4p"), {"tipo": "margen", "lado": "local", "min": 4, "max": None}),
            evaluar_opcion(f"{raw['visitante']} por 1-3 goles", p_a_1_3, c_mv.get("visitante_1_3"), {"tipo": "margen", "lado": "visitante", "min": 1, "max": 3}),
            evaluar_opcion(f"{raw['visitante']} por 4+ goles", p_a_4p, c_mv.get("visitante_4p"), {"tipo": "margen", "lado": "visitante", "min": 4, "max": None}),
        ],
    })

    jugadores_ui: list[dict[str, Any]] = []
    goleadores = raw.get("goleadores", [])
    if len(goleadores) >= 2:
        probs = _prob_max_goleador_poisson(goleadores)
        ops = []
        for g_info, p_top in zip(goleadores, probs):
            ops.append(evaluar_opcion(f"{g_info['nombre']} ({g_info['equipo']})", p_top, g_info.get("cuota"), {"tipo": "jugador"}))
            jugadores_ui.append({"nombre": g_info["nombre"], "equipo": g_info["equipo"], "metrica": "Goles/partido", "valor": f"{g_info['media']:.1f}", "linea": "Máximo"})
        mercados.append({
            "nombre": "Goleador del partido",
            "estado": "OK",
            "nota": f"Estimación entre {len(goleadores)} candidatos cargados (no incluye toda la plantilla).",
            "opciones": ops,
        })
    else:
        mercados.append({"nombre": "Goleador del partido", "estado": "Sin datos", "nota": "Faltan medias reales de goleadores.", "opciones": []})

    return {
        "id": raw["id"],
        "liga": raw["liga"],
        "destacada": raw.get("destacada", False),
        "local": raw["local"],
        "visitante": raw["visitante"],
        "fecha_utc": raw["fecha_utc"],
        "estadisticas_resumen": [
            {"label": "Goles esperados", "local": f"{g_h:.1f}", "visitante": f"{g_a:.1f}"},
            {"label": "Total esperado", "local": f"{mu_tot:.1f} goles", "visitante": "—"},
            {"label": "Margen esperado", "local": f"{mu_diff:+.1f} goles", "visitante": "—"},
        ],
        "jugadores": jugadores_ui,
        "mejor_apuesta": seleccionar_mejor_del_partido(mercados),
        "mercados": mercados,
        "fuente_url": raw.get("fuente_url", ""),
    }


def extraer_top_recomendadas(partidos: list[dict[str, Any]]) -> list[dict[str, Any]]:
    recs = []
    for p in partidos:
        m = p["mejor_apuesta"]
        if m["estado"] == "Recomendada":
            recs.append({
                "partido_id": p["id"],
                "liga": p["liga"],
                "destacada": p["destacada"],
                "local": p["local"],
                "visitante": p["visitante"],
                "fecha_utc": p["fecha_utc"],
                "mercado": m["mercado"],
                "seleccion": m["seleccion"],
                "cuota": m["cuota"],
                "prob_estimada": m["prob_estimada"],
                "prob_implicita": m["prob_implicita"],
                "ev": m["ev"],
                "cuota_minima": m["cuota_minima"],
                "motivo": m["motivo"],
                "fuente_url": p.get("fuente_url", ""),
                "meta_verificacion": m.get("meta_verificacion", {}),
            })
    recs.sort(key=lambda r: (r["ev"], r["prob_estimada"]), reverse=True)
    return recs[:MAX_RECOMENDADAS]


# =========================
# Fuentes y datos demo
# =========================
def obtener_fuentes_estado() -> list[dict[str, Any]]:
    return [
        {
            "nombre": "The Odds API",
            "tipo": "Cuotas",
            "cobertura": "Fútbol, NFL, NCAAF y Bundesliga balonmano",
            "estado": "Conectada" if ODDS_API_KEY else "Por conectar",
            "variable_entorno": "ODDS_API_KEY",
            "nota": "Consulta su documentación oficial para ligas y mercados activos.",
        },
        {
            "nombre": "API-Sports",
            "tipo": "Estadísticas",
            "cobertura": "Fútbol y Fútbol americano",
            "estado": "Conectada" if API_SPORTS_KEY else "Por conectar",
            "variable_entorno": "API_SPORTS_KEY",
            "nota": "Verifica si tu plan cubre córners, tarjetas y stats individuales.",
        },
        {
            "nombre": "CollegeFootballData",
            "tipo": "Estadísticas",
            "cobertura": "NCAA (NCAAF)",
            "estado": "Conectada" if CFBD_API_KEY else "Por conectar",
            "variable_entorno": "CFBD_API_KEY",
            "nota": "Estadísticas avanzadas del fútbol americano universitario.",
        },
        {
            "nombre": "Highlightly",
            "tipo": "Estadísticas",
            "cobertura": "EHF Champions League, Bundesliga y Liga Asobal",
            "estado": "Conectada" if HIGHLIGHTLY_API_KEY else "Por conectar",
            "variable_entorno": "HIGHLIGHTLY_API_KEY",
            "nota": "Cobertura prevista para las tres competiciones de balonmano.",
        },
    ]


def obtener_datos_demo() -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """Datos de demostración con las 9 ligas y los 17 mercados (sin inventar historial previo)."""
    futbol = [
        {
            "id": "demo-fut-1",
            "liga": "LaLiga",
            "destacada": True,
            "local": "Real Madrid",
            "visitante": "FC Barcelona",
            "fecha_utc": "2026-12-27T20:00:00Z",
            "xg_local": 1.85,
            "xg_visitante": 1.45,
            "corners_esperados": 10.5,
            "linea_corners": 9.5,
            "tarjetas_esperadas": 5.4,
            "linea_tarjetas": 4.5,
            "cuotas": {
                "1x2": {"local": 2.22, "empate": 3.55, "visitante": 3.30},
                "btts": {"si": 1.68, "no": 2.20},
                "ou_25": {"over": 1.65, "under": 2.25},
                "corners": {"over": 1.75, "under": 2.00},
                "tarjetas": {"over": 1.72, "under": 2.05},
            },
        },
        {
            "id": "demo-fut-2",
            "liga": "Champions League",
            "destacada": True,
            "local": "Bayern Munich",
            "visitante": "Arsenal",
            "fecha_utc": "2026-12-29T20:00:00Z",
            "xg_local": 2.00,
            "xg_visitante": 1.25,
            "corners_esperados": None,
            "linea_corners": None,
            "tarjetas_esperadas": None,
            "linea_tarjetas": None,
            "cuotas": {
                "1x2": {"local": 1.92, "empate": 3.60, "visitante": 3.90},
                "btts": {"si": 1.72, "no": 2.15},
                "ou_25": {"over": 1.70, "under": 2.15},
            },
        },
        {
            "id": "demo-fut-3",
            "liga": "Premier League",
            "destacada": False,
            "local": "Newcastle",
            "visitante": "Man City",
            "fecha_utc": "2026-12-28T16:30:00Z",
            "xg_local": 1.25,
            "xg_visitante": 1.65,
            "corners_esperados": None,
            "linea_corners": None,
            "tarjetas_esperadas": None,
            "linea_tarjetas": None,
            "cuotas": {
                "1x2": {"local": 3.45, "empate": 3.45, "visitante": 2.28},
                "btts": {"si": 1.68, "no": 2.18},
                "ou_25": {"over": 1.76, "under": 2.05},
            },
        },
        {
            "id": "demo-fut-4",
            "liga": "Europa League",
            "destacada": False,
            "local": "Sevilla",
            "visitante": "Roma",
            "fecha_utc": "2026-12-30T19:00:00Z",
            "xg_local": 1.35,
            "xg_visitante": 1.25,
            "corners_esperados": None,
            "linea_corners": None,
            "tarjetas_esperadas": None,
            "linea_tarjetas": None,
            "cuotas": {
                "1x2": {"local": 2.55, "empate": 3.15, "visitante": 2.95},
                "btts": {"si": 1.85, "no": 1.92},
                "ou_25": {"over": 1.98, "under": 2.08},
            },
        },
    ]

    americano = [
        {
            "id": "demo-nfl-1",
            "liga": "NFL",
            "destacada": True,
            "local": "Colts",
            "visitante": "Bengals",
            "fecha_utc": "2026-12-27T18:00:00Z",
            "pts_local": 21.0,
            "pts_visitante": 28.5,
            "linea_handicap_local": 7.5,
            "linea_total_puntos": 47.5,
            "cuotas": {
                "moneyline": {"local": 3.40, "visitante": 1.36},
                "handicap": {"local": 1.91, "visitante": 2.06},
                "total_puntos": {"over": 1.91, "under": 1.91},
            },
            "props": {
                "touchdown": [
                    {"nombre": "Ja'Marr Chase", "equipo": "Bengals", "media": 0.80, "cuota": 1.98}
                ],
                "yardas_pase": [
                    {"nombre": "Joe Burrow", "equipo": "Bengals", "media": 278.0, "sigma": 48.0, "linea": 265.5, "cuota_over": 1.85, "cuota_under": 1.95}
                ],
                "yardas_recepcion": [],
                "yardas_rushing": [],
            },
        },
        {
            "id": "demo-ncaa-1",
            "liga": "NCAA",
            "destacada": False,
            "local": "Georgia Bulldogs",
            "visitante": "Texas Longhorns",
            "fecha_utc": "2026-12-28T22:00:00Z",
            "pts_local": 28.0,
            "pts_visitante": 21.5,
            "linea_handicap_local": -6.0,
            "linea_total_puntos": 48.5,
            "cuotas": {
                "moneyline": {"local": 1.44, "visitante": 2.85},
                "handicap": {"local": 2.05, "visitante": 1.85},
                "total_puntos": {"over": 1.91, "under": 1.91},
            },
            "props": {},
        },
    ]

    balonmano = [
        {
            "id": "demo-hand-1",
            "liga": "EHF Champions League",
            "destacada": True,
            "local": "THW Kiel",
            "visitante": "FC Barcelona",
            "fecha_utc": "2026-12-29T19:45:00Z",
            "goles_local": 30.0,
            "goles_visitante": 32.5,
            "linea_total_goles": 60.5,
            "linea_handicap_local": 2.5,
            "cuotas": {
                "1x2": {"local": 2.75, "empate": 8.50, "visitante": 1.62},
                "total_goles": {"over": 1.80, "under": 2.00},
                "handicap": {"local": 1.90, "visitante": 1.92},
                "margen_victoria": {
                    "local_1_3": 3.70,
                    "local_4p": 5.80,
                    "visitante_1_3": 3.15,
                    "visitante_4p": 2.60,
                },
            },
            "goleadores": [
                {"nombre": "Candidato A", "equipo": "THW Kiel", "media": 6.2, "cuota": 2.40},
                {"nombre": "Candidato B", "equipo": "FC Barcelona", "media": 6.8, "cuota": 2.25},
            ],
        },
        {
            "id": "demo-hand-2",
            "liga": "Bundesliga",
            "destacada": False,
            "local": "Füchse Berlin",
            "visitante": "SC Magdeburg",
            "fecha_utc": "2026-12-30T17:30:00Z",
            "goles_local": 33.0,
            "goles_visitante": 30.5,
            "linea_total_goles": 62.5,
            "linea_handicap_local": -2.5,
            "cuotas": {
                "1x2": {"local": 1.68, "empate": 8.50, "visitante": 2.60},
                "total_goles": {"over": 1.88, "under": 1.92},
                "handicap": {"local": 1.91, "visitante": 1.91},
            },
            "goleadores": [],
        },
        {
            "id": "demo-hand-3",
            "liga": "Liga Asobal",
            "destacada": False,
            "local": "BM Granollers",
            "visitante": "Bidasoa Irun",
            "fecha_utc": "2026-12-30T19:30:00Z",
            "goles_local": 29.5,
            "goles_visitante": 28.0,
            "linea_total_goles": 56.5,
            "linea_handicap_local": -1.5,
            "cuotas": {},
            "goleadores": [],
        },
    ]

    return futbol, americano, balonmano, {}


def obtener_datos_reales() -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """
    Conecta aquí tus llamadas reales con requests.get(..., timeout=20)
    devolviendo la misma estructura que obtener_datos_demo().
    """
    return [], [], [], {}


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

    if tipo == "btts":
        return "Acertada" if (h > 0 and a > 0) == (meta.get("pick") == "si") else "Fallada"

    if tipo == "total":
        metrica, linea, lado = meta.get("metrica"), float(meta["linea"]), meta["lado"]
        total = (h + a) if metrica in ("goles", "puntos") else resultado.get(metrica)
        if total is None:
            return "Sin verificar"
        if total == linea:
            return "Nula"
        return "Acertada" if (total > linea if lado == "over" else total < linea) else "Fallada"

    if tipo == "handicap":
        linea, lado = float(meta["linea"]), meta["lado"]
        ajustado = (h + linea) - a if lado == "local" else (a + linea) - h
        if ajustado == 0:
            return "Nula"
        return "Acertada" if ajustado > 0 else "Fallada"

    if tipo == "margen":
        diff = h - a if meta["lado"] == "local" else a - h
        low, high = meta["min"], meta["max"]
        return "Acertada" if (diff >= low and (high is None or diff <= high)) else "Fallada"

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
    modo_demo: bool,
    ahora_iso: str,
) -> dict[str, Any]:
    historial = cargar_json(HISTORIAL_PATH, {"registros": []})
    registros: list[dict[str, Any]] = historial.get("registros", [])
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
                "es_demo": modo_demo,
            })
            existentes.add(rec["partido_id"])

    for reg in registros:
        if reg["estado"] != "Pendiente":
            continue
        res = resultados_finales.get(reg["partido_id"])
        if not res:
            continue
        reg["marcador"] = f"{res['local']} - {res['visitante']}"
        reg["fuente_url"] = res.get("fuente_url", reg.get("fuente_url", ""))
        estado = verificar_apuesta(reg.get("meta_verificacion", {}), res)
        reg["estado"] = estado
        if estado == "Acertada" and reg.get("cuota_prepartido"):
            reg["unidades"] = round(float(reg["cuota_prepartido"]) - 1.0, 2)
        elif estado == "Fallada":
            reg["unidades"] = -1.0
        elif estado == "Nula":
            reg["unidades"] = 0.0
        else:
            reg["unidades"] = None

    return {
        "ultima_actualizacion": ahora_iso,
        "modo_demo": modo_demo,
        "resumen": recalcular_resumen(registros),
        "registros": sorted(registros, key=lambda r: r.get("fecha_utc", ""), reverse=True),
    }


def main() -> None:
    ahora_iso = datetime.now(timezone.utc).isoformat()
    tiene_claves = any([ODDS_API_KEY, API_SPORTS_KEY, CFBD_API_KEY, HIGHLIGHTLY_API_KEY])

    if tiene_claves:
        f_raw, a_raw, b_raw, res_finales = obtener_datos_reales()
        modo_demo = False
        if not (f_raw or a_raw or b_raw):
            f_raw, a_raw, b_raw, res_finales = obtener_datos_demo()
            modo_demo = True
    else:
        f_raw, a_raw, b_raw, res_finales = obtener_datos_demo()
        modo_demo = True

    p_futbol = [construir_partido_futbol(x) for x in f_raw]
    p_americano = [construir_partido_americano(x) for x in a_raw]
    p_balonmano = [construir_partido_balonmano(x) for x in b_raw]

    recs_futbol = extraer_top_recomendadas(p_futbol)
    recs_americano = extraer_top_recomendadas(p_americano)
    recs_balonmano = extraer_top_recomendadas(p_balonmano)

    historial_nuevo = actualizar_historial(
        {"Fútbol": recs_futbol, "Fútbol americano": recs_americano, "Balonmano": recs_balonmano},
        res_finales,
        modo_demo,
        ahora_iso,
    )

    for lista_recs in (recs_futbol, recs_americano, recs_balonmano):
        for r in lista_recs:
            r.pop("meta_verificacion", None)
    for lista_p in (p_futbol, p_americano, p_balonmano):
        for p in lista_p:
            limpiar_meta(p)
            p["mejor_apuesta"].pop("meta_verificacion", None)

    datos_nuevo = {
        "ultima_actualizacion": ahora_iso,
        "modo_demo": modo_demo,
        "config": {
            "min_ev_pct": MIN_EV * 100,
            "max_ev_pct": MAX_EV * 100,
            "max_recomendadas": MAX_RECOMENDADAS,
        },
        "fuentes": obtener_fuentes_estado(),
        "deportes": {
            "futbol": {"nombre": "Fútbol", "imagen": "img/futbol.jpg", "recomendadas": recs_futbol, "partidos": p_futbol},
            "americano": {"nombre": "Fútbol americano", "imagen": "img/nfl.jpg", "recomendadas": recs_americano, "partidos": p_americano},
            "balonmano": {"nombre": "Balonmano", "imagen": "img/balonmano.jpg", "recomendadas": recs_balonmano, "partidos": p_balonmano},
        },
    }

    DATOS_PATH.write_text(json.dumps(datos_nuevo, ensure_ascii=False, indent=2), encoding="utf-8")
    HISTORIAL_PATH.write_text(json.dumps(historial_nuevo, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"SportsBetting actualizado ({'DEMO' if modo_demo else 'REAL'}): {ahora_iso}")


if __name__ == "__main__":
    main()
