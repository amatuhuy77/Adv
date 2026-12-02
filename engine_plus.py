"""
engine_plus.py - mesin sinyal "cerdas" untuk XAUUSD Scalper Pro.

Rantai keputusan:  H4 (konteks) -> H1 (filter) -> M15 (arah) -> M5 (setup) -> M1 (pemicu)

Fitur:
  * Fetch semua timeframe PARALEL dengan cache per-TF (M1 ~4 dtk, M5 ~10 dtk, M15 ~30 dtk, H1 ~90 dtk)
  * Mode cepat: M1 dievaluasi dari candle yang sedang berjalan + konfirmasi 2x refresh
  * H1 sebagai filter (melawan kuat = blokir), H4 sebagai konteks (bobot kecil)
  * Skor 0-100 dengan rincian per faktor
  * Cek ruang ke level terdekat (swing M15/H1 + high/low kemarin) sebelum TP
  * SL berbasis struktur (swing M5) dibatasi ATR
Tidak bergantung pada engine.py.
"""
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pandas as pd

TF_SEC = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600, "4h": 14400}
# key: (interval, period, ttl_detik, min_bar)
SPEC = {"1m": ("1m", "3d", 4, 60),
        "5m": ("5m", "5d", 10, 210),
        "15m": ("15m", "15d", 30, 210),
        "1h": ("1h", "60d", 90, 210)}
SESSION_UTC = (7, 20)  # London open - NY akhir (jam UTC)

_CACHE, _IND = {}, {}
_LOCK = threading.Lock()


# ----------------------------------------------------------------------------
# DATA
# ----------------------------------------------------------------------------
def _download(ticker, interval, period):
    import yfinance as yf
    df = yf.Ticker(ticker).history(period=period, interval=interval, auto_adjust=False)
    if df is None or df.empty:
        return None
    df = df[["Open", "High", "Low", "Close"]].dropna()
    df = df[~df.index.duplicated()].sort_index()
    df.index = df.index.tz_localize("UTC") if df.index.tz is None else df.index.tz_convert("UTC")
    return df


def _get(ticker, key):
    interval, period, ttl, _ = SPEC[key]
    ck, now = (ticker, key), time.time()
    with _LOCK:
        hit = _CACHE.get(ck)
    if hit and now - hit[0] < ttl:
        return hit[1]
    try:
        df = _download(ticker, interval, period)
    except Exception:
        df = None
    if df is None:  # gagal: pakai data lama maksimal 15 menit
        return hit[1] if hit and now - hit[0] < 900 else None
    with _LOCK:
        _CACHE[ck] = (now, df)
    return df


def _rma(s, n):
    return s.ewm(alpha=1 / n, adjust=False).mean()


def add_ind(df):
    d = df.copy()
    c, h, l = d["Close"], d["High"], d["Low"]
    for n in (9, 20, 50, 200):
        d[f"EMA{n}"] = c.ewm(span=n, adjust=False).mean()
    delta = c.diff()
    up, dn = _rma(delta.clip(lower=0), 14), _rma((-delta).clip(lower=0), 14)
    rs = up / dn.replace(0, np.nan)
    d["RSI"] = np.where(dn == 0, np.where(up > 0, 100.0, 50.0), 100 - 100 / (1 + rs))
    pc = c.shift()
    tr = pd.concat([h - l, (h - pc).abs(), (l - pc).abs()], axis=1).max(axis=1)
    d["ATR"] = _rma(tr, 14)
    um, dm = h.diff(), -l.diff()
    pdm = np.where((um > dm) & (um > 0), um, 0.0)
    mdm = np.where((dm > um) & (dm > 0), dm, 0.0)
    atr = d["ATR"].replace(0, np.nan)
    d["PDI"] = 100 * _rma(pd.Series(pdm, index=d.index), 14) / atr
    d["MDI"] = 100 * _rma(pd.Series(mdm, index=d.index), 14) / atr
    dx = 100 * (d["PDI"] - d["MDI"]).abs() / (d["PDI"] + d["MDI"]).replace(0, np.nan)
    d["ADX"] = _rma(dx.fillna(0), 14)
    macd = c.ewm(span=12, adjust=False).mean() - c.ewm(span=26, adjust=False).mean()
    d["MACDH"] = macd - macd.ewm(span=9, adjust=False).mean()
    d["ATRP"] = d["ATR"].rolling(288, min_periods=50).apply(lambda x: (x <= x[-1]).mean(), raw=True)
    return d.bfill()


def _ind_cached(ck, df):
    with _LOCK:
        hit = _IND.get(ck)
    if hit and hit[0] is df:
        return hit[1]
    out = add_ind(df)
    with _LOCK:
        _IND[ck] = (df, out)
    return out


def closed(df, key, now):
    """Hanya candle yang sudah tutup."""
    return df[(df.index + pd.Timedelta(seconds=TF_SEC[key])) <= now]


def _h4_from_h1(h1_raw, now):
    h1c = closed(h1_raw, "1h", now)
    r = h1c.resample("4h", origin="start_day").agg(
        {"Open": "first", "High": "max", "Low": "min", "Close": "last"}).dropna()
    cnt = h1c["Close"].resample("4h", origin="start_day").count().reindex(r.index)
    r = r[cnt >= 2]
    if len(r) and r.index[-1] + pd.Timedelta(hours=4) > now:  # bin belum selesai
        r = r.iloc[:-1]
    return r


def get_live_frames():
    """Semua TF dari ticker yang sama, diunduh paralel. -> (frames, ticker) atau (None, None)."""
    now = pd.Timestamp.now(tz="UTC")
    for tk in ("GC=F", "XAUUSD=X"):
        with ThreadPoolExecutor(max_workers=4) as ex:
            futs = {k: ex.submit(_get, tk, k) for k in SPEC}
            raw = {k: f.result() for k, f in futs.items()}
        if all(raw[k] is not None and len(raw[k]) >= SPEC[k][3] for k in SPEC):
            frames = {k: _ind_cached((tk, k), raw[k]) for k in SPEC}
            h4 = _h4_from_h1(raw["1h"], now)
            if len(h4) >= 60:
                frames["4h"] = _ind_cached((tk, "4h", len(h4), h4.index[-1]), h4)
            return frames, tk
    return None, None


# ----------------------------------------------------------------------------
# ANALISIS
# ----------------------------------------------------------------------------
def _dir(d):
    r = d.iloc[-1]
    slope = d["EMA50"].iloc[-1] - d["EMA50"].iloc[-6]
    if r.Close > r.EMA50 and r.EMA20 > r.EMA50 and slope > 0:
        return 1
    if r.Close < r.EMA50 and r.EMA20 < r.EMA50 and slope < 0:
        return -1
    return 0


def _dir_strict(d):
    """M5: butuh harga > EMA50 > EMA200 (atau kebalikannya)."""
    b, r = _dir(d), d.iloc[-1]
    if b == 1 and r.EMA50 > r.EMA200:
        return 1
    if b == -1 and r.EMA50 < r.EMA200:
        return -1
    return 0


def _pivots(d, n, look):
    x = d.tail(look)
    hi, lo = x["High"].values, x["Low"].values
    highs, lows = [], []
    for i in range(n, len(x) - n):
        if hi[i] == hi[i - n:i + n + 1].max():
            highs.append(float(hi[i]))
        if lo[i] == lo[i - n:i + n + 1].min():
            lows.append(float(lo[i]))
    return highs, lows


def _levels(f15, fh1):
    h15, l15 = _pivots(f15, 3, 96)
    h1h, h1l = _pivots(fh1, 2, 72)
    highs, lows = h15 + h1h, l15 + h1l
    day = fh1.index.normalize()
    prev = fh1[day < day[-1]]
    if len(prev):
        pd_ = prev[prev.index.normalize() == prev.index.normalize()[-1]]
        highs.append(float(pd_["High"].max()))
        lows.append(float(pd_["Low"].min()))
    return highs, lows


def _m1_state(d):
    r = d.iloc[-1]
    if r.Close > r.EMA9 > r.EMA20:
        return 1
    if r.Close < r.EMA9 < r.EMA20:
        return -1
    return 0


def _trigger(d, side):
    if len(d) < 30 or side == 0:
        return False
    r, p, p2 = d.iloc[-1], d.iloc[-2], d.iloc[-3]
    rng = max(r.High - r.Low, 1e-9)
    body = (r.Close - r.Open) * side
    brk = r.Close > max(p.High, p2.High) if side == 1 else r.Close < min(p.Low, p2.Low)
    strong = body > 0 and body / rng >= 0.5
    return bool(_m1_state(d) == side and (brk or strong) and (r.RSI - 50) * side > 0)


def _plan(side, entry, f5, atr, P, max_risk):
    sw = float(f5["Low"].tail(6).min()) if side == 1 else float(f5["High"].tail(6).max())
    d_sw = (entry - sw if side == 1 else sw - entry) + 0.2 * atr
    sl_dist = float(min(max(P.sl_atr * atr, d_sw), 2.5 * atr))
    tp_dist = sl_dist * P.rr
    risk_per_lot = (sl_dist + P.spread) * P.contract
    raw = max_risk / risk_per_lot
    step = P.lot_step
    lot = np.floor(raw / step + 1e-9) * step
    too_small = lot < P.min_lot
    lot = max(lot, P.min_lot)
    return {"side": "BUY" if side == 1 else "SELL", "entry": entry,
            "sl": entry - side * sl_dist, "tp": entry + side * tp_dist,
            "sl_dist": sl_dist, "tp_dist": tp_dist, "lot": round(float(lot), 3), "raw": float(raw),
            "too_small": bool(too_small), "real_risk": float(lot * risk_per_lot)}


def _band(v, lo, hi):
    return lo <= v <= hi


def smart_snapshot(frames, P, now, max_risk, fast=True, state=None):
    state = state if state is not None else {}
    f1raw = frames["1m"]
    f1c = closed(f1raw, "1m", now)
    f5, f15 = closed(frames["5m"], "5m", now), closed(frames["15m"], "15m", now)
    fh1 = closed(frames["1h"], "1h", now)
    fh4 = frames.get("4h")
    if min(len(f1c), len(f5), len(f15), len(fh1)) < 60:
        return {"error": "Data belum cukup untuk dianalisis."}
    f1 = f1raw if fast else f1c

    r5, r1 = f5.iloc[-1], f1.iloc[-1]
    price = float(r1.Close)
    atr5, adx5, rsi5 = float(r5.ATR), float(r5.ADX), float(r5.RSI)
    dist50 = abs(float(r5.Close) - float(r5.EMA50))
    lim = P.pullback_atr * atr5
    b4 = _dir(fh4) if fh4 is not None and len(fh4) > 10 else 0
    b1h, b15, b5 = _dir(fh1), _dir(f15), _dir_strict(f5)
    m1 = _m1_state(f1)
    atrp = float(r5.ATRP) if pd.notna(r5.ATRP) else 0.5

    s = {"last_close": price, "dist50": dist50, "atr5": atr5, "adx5": adx5, "rsi5": rsi5,
         "b4h": b4, "b1h": b1h, "b15": b15, "b5": b5, "m1": m1, "atrp": atrp,
         "side": 0, "score": 0, "plan": None, "factors": [], "trigger": False,
         "last_bar_end": min(f1raw.index[-1] + pd.Timedelta(minutes=1), now)}

    def out(status, tone, why, broken):
        s.update(status=status, tone=tone, why=why, broken=broken)
        return s

    # ---- sesi
    if P.use_session and not (SESSION_UTC[0] <= now.hour < SESSION_UTC[1]):
        return out("DI LUAR SESI", "wait", f"Sesi London-NY aktif {SESSION_UTC[0]:02d}:00-{SESSION_UTC[1]:02d}:00 UTC. "
                   "Di luar jam itu spread melebar dan gerak tidak rapi.", "sesi")

    # ---- M15 menentukan arah
    side = b15
    if side == 0:
        return out("TUNGGU ARAH", "wait", "M15 belum punya arah jelas (harga di sekitar EMA 50 atau EMA 20 belum searah).", "m15")
    s["side"] = side
    nm = "BUY" if side == 1 else "SELL"

    # ---- H1 filter
    h1r = fh1.iloc[-1]
    h1_strong_opp = (b1h == -side and h1r.ADX >= 25 and
                     ((side == 1 and h1r.EMA50 < h1r.EMA200) or (side == -1 and h1r.EMA50 > h1r.EMA200)))
    if h1_strong_opp:
        return out("TAHAN: H1 MELAWAN", "wait",
                   f"M15 mengarah {nm}, tetapi H1 turun/naik berlawanan dengan tren kuat (ADX H1 {h1r.ADX:.0f}). "
                   "Counter-trend terhadap H1 sering hanya pantulan.", "h1")

    # ---- skor M5
    F = []
    trend_ok = b5 == side
    F.append(("Tren M5 (harga>EMA50>EMA200)", 20 if trend_ok else 0, 20))

    touch = (float(f5["Low"].tail(4).min()) <= r5.EMA20 + 0.15 * atr5) if side == 1 else \
            (float(f5["High"].tail(4).max()) >= r5.EMA20 - 0.15 * atr5)
    pb = 15 if (touch and dist50 <= lim) else (9 if (touch and dist50 <= 1.6 * lim) else 0)
    F.append(("Pullback ke zona EMA", pb, 15))

    hist, hist_p = float(r5.MACDH), float(f5["MACDH"].iloc[-2])
    mc = 10 if (hist * side > 0 and (hist - hist_p) * side > 0) else (5 if hist * side > 0 else 0)
    F.append(("MACD M5", mc, 10))

    di_ok = (r5.PDI > r5.MDI) if side == 1 else (r5.MDI > r5.PDI)
    ad = (10 if di_ok else 5) if adx5 >= P.adx_min else 0
    F.append(("ADX / arah DI", ad, 10))

    full, half = ((45, 68), (40, 72)) if side == 1 else ((32, 55), (28, 60))
    rs = 10 if _band(rsi5, *full) else (5 if _band(rsi5, *half) else 0)
    F.append(("RSI M5", rs, 10))

    F.append(("Selaras H1", 15 if b1h == side else (7 if b1h == 0 else 0), 15))
    F.append(("Selaras H4", 5 if b4 == side else (2 if b4 == 0 else 0), 5))

    highs, lows = _levels(f15, fh1)
    plan = _plan(side, price, f5, atr5, P, max_risk)
    if side == 1:
        above = [x for x in highs if x > price + 0.05 * atr5]
        room = (min(above) - price) if above else 1e9
        s["level"] = min(above) if above else None
    else:
        below = [x for x in lows if x < price - 0.05 * atr5]
        room = (price - max(below)) if below else 1e9
        s["level"] = max(below) if below else None
    ratio = room / plan["tp_dist"]
    rm = 10 * float(np.clip((ratio - 0.7) / 0.5, 0, 1))
    F.append(("Ruang ke level terdekat", round(rm, 1), 10))
    F.append(("Volatilitas normal", 5 if 0.15 <= atrp <= 0.9 else 2, 5))

    score = int(round(sum(p for _, p, _ in F)))
    s["factors"], s["score"] = F, score

    if atrp > 0.97:
        return out("VOLATILITAS EKSTREM", "wait", "ATR M5 berada di persentil tertinggi; SL dan spread jadi tidak terukur.", "m5")
    if not trend_ok:
        return out("TUNGGU M5", "wait", f"M15 {nm}, tetapi struktur M5 belum searah (butuh harga > EMA50 > EMA200).", "m5")
    if pb == 0:
        return out("TUNGGU PULLBACK", "wait", f"Arah {nm} valid, tetapi harga belum kembali ke zona EMA 20-50 M5 "
                   f"(jarak ke EMA50 {dist50:.2f}, batas {lim:.2f}). Jangan kejar harga.", "m5")
    if adx5 < P.adx_min:
        return out("TUNGGU: PASAR SIDEWAYS", "wait", f"ADX M5 {adx5:.1f} di bawah minimum {P.adx_min:.0f}.", "m5")
    if ratio < 0.7:
        return out("TUNGGU: RUANG KURANG", "wait", f"Level {'resisten' if side == 1 else 'support'} "
                   f"{s['level']:.2f} hanya {room:.2f} dari harga, kurang dari TP {plan['tp_dist']:.2f}. "
                   "Risiko menabrak tembok sebelum TP.", "m5")
    if score < P.min_score:
        weak = min(F, key=lambda x: x[1] / x[2] if x[2] else 1)
        return out("TUNGGU SKOR", "wait", f"Skor {score}% di bawah minimum {P.min_score}%. "
                   f"Faktor terlemah: {weak[0]}.", "m5")

    # ---- M1 pemicu (+ konfirmasi 2x refresh di mode cepat)
    trig_closed = _trigger(f1c, side)
    trig_live = _trigger(f1, side)
    key = (side, f1raw.index[-1] if not fast else None)
    if trig_live:
        state["n"] = state.get("n", 0) + 1 if state.get("side") == side else 1
        state["side"] = side
    else:
        state["n"], state["side"] = 0, 0
    confirmed = trig_closed or (fast and trig_live and state["n"] >= 2) or (not fast and trig_live)
    s["trigger"] = bool(confirmed)
    s["plan"] = plan
    extra = ""
    if s["level"] is not None and ratio < 1.2:
        extra = f" Level terdekat {s['level']:.2f} cukup dekat, pertimbangkan ambil TP lebih awal."
    if b1h == 0:
        extra += " H1 netral."
    if confirmed:
        return out(f"ENTRY {nm}", "buy" if side == 1 else "sell",
                   f"M15 {nm}, H1 {'searah' if b1h == side else 'netral'}, setup M5 skor {score}%, "
                   f"pemicu M1 terkonfirmasi.{extra}", None)
    return out(f"SIAP {nm}", "ready",
               f"Setup lengkap (skor {score}%). Menunggu pemicu M1: candle {'naik' if side == 1 else 'turun'} "
               f"yang menembus 2 candle terakhir.{extra}", "m1")
