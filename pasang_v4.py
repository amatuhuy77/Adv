"""
pasang_v4.py - menambal xauusd_advanced_app.py agar memakai engine_plus.py.

Cara pakai (satu folder berisi xauusd_advanced_app.py, engine.py, engine_plus.py, pasang_v4.py):
    python pasang_v4.py
Lalu jalankan seperti biasa:
    streamlit run xauusd_advanced_app.py
File lama disimpan sebagai xauusd_advanced_app.py.bak. Untuk membatalkan, salin balik file .bak.
"""
import ast
import pathlib
import shutil
import sys
import textwrap

APP = pathlib.Path("xauusd_advanced_app.py")
if not APP.exists():
    sys.exit("GAGAL: xauusd_advanced_app.py tidak ada di folder ini.")
if not pathlib.Path("engine_plus.py").exists():
    sys.exit("GAGAL: engine_plus.py tidak ada di folder ini.")

src = APP.read_text(encoding="utf-8")
if "engine_plus" in src:
    sys.exit("Sudah terpasang sebelumnya. Tidak ada yang diubah.")

lines = src.split("\n")
tree = ast.parse(src)


def fail(msg):
    sys.exit(f"GAGAL: {msg}\nTidak ada file yang diubah. Kirim pesan ini ke Claude.")


def ind(s):
    return s[: len(s) - len(s.lstrip())]


def func(name):
    for n in tree.body:
        if isinstance(n, ast.FunctionDef) and n.name == name:
            return n
    fail(f"fungsi {name} tidak ditemukan")


def find(sub, a=0, b=None):
    for i in range(a, b if b is not None else len(lines)):
        if sub in lines[i]:
            return i
    return None


def block(text, prefix=""):
    return [(prefix + l if l.strip() else l) for l in textwrap.dedent(text).strip("\n").split("\n")]


# ---------------------------------------------------------------- teks pengganti
CHAIN_NEW = '''
def chain_html(s):
    if "b1h" not in s:
        return chain_html_old(s)
    order, br, side = ["h1", "m15", "m5", "m1"], s["broken"], s["side"]

    def state(k):
        if br is None:
            return "pass"
        if br in ("sesi", "guard"):
            return "idle" if k == "m1" else "pass"
        b, i = order.index(br), order.index(k)
        return "pass" if i < b else ("fail" if i == b else "idle")

    rows = []
    t, c = dir_txt(s["b4h"])
    rows.append(f'<div class="node pass"><div class="tf">H4<span class="role">Konteks</span></div>'
                f'<div class="dir {c}">{t}</div><span class="chip idle">konteks</span></div>')
    for k, tf, role, v in (("h1", "H1", "Filter", s["b1h"]), ("m15", "M15", "Arah", s["b15"]),
                           ("m5", "M5", "Setup", s["b5"]), ("m1", "M1", "Pemicu", s["m1"])):
        t, c = dir_txt(v)
        stt, extra = state(k), ""
        if k == "h1" and side and v == -side:
            extra = " · skor dipotong"
        if k == "m5" and side:
            extra = f" · skor {s['score']}%"
        lbl = {"pass": "✓ lolos", "fail": "✕ berhenti di sini", "idle": "belum dicek"}[stt]
        if k == "m1" and stt == "fail" and s["status"].startswith("SIAP"):
            lbl = "⏳ menunggu pemicu"
        rows.append(f'<div class="node {stt}"><div class="tf">{tf}<span class="role">{role}</span></div>'
                    f'<div class="dir {c}">{t}{extra}</div><span class="chip {stt}">{lbl}</span></div>')
    return h('<div class="chain"><div class="ttl">Rantai keputusan H4 → H1 → M15 → M5 → M1</div>'
             + "".join(rows) + "</div>")

'''

GRID_NEW = '''
def grid_html(s):
    out = grid_html_old(s)
    if "b1h" not in s:
        return out
    extra = [("Bias H1 / H4", f"{dir_txt(s['b1h'])[0]} / {dir_txt(s['b4h'])[0]}", "konteks timeframe tinggi"),
             ("Volatilitas (persentil)", f"{s['atrp'] * 100:.0f}%", "ideal 15-90%")]
    cells = "".join(f'<div class="cell"><div class="k">{k}</div><div class="v">{v}</div>'
                    f'<div class="s">{sub}</div></div>' for k, v, sub in extra)
    return out[: out.rfind("</div>")] + cells + "</div>"

'''

LIVE_HELPER = '''
def _guard_frame(f1):
    """news_guard milik engine.py butuh kolom indikator buatan engine.py; hitung terpisah dan di-cache."""
    ss = st.session_state
    key = (len(f1), f1.index[-1], float(f1["Close"].iloc[-1]))
    if ss.get("_gf_key") != key:
        ss["_gf"] = E.add_indicators(f1[["Open", "High", "Low", "Close"]])
        ss["_gf_key"] = key
    return ss["_gf"]

'''

EXPANDER = '''
if smart and s.get("factors"):
    with st.expander("Rincian skor setup"):
        st.dataframe(pd.DataFrame([{"Faktor": n, "Poin": round(p, 1), "Maks": m}
                                   for n, p, m in s["factors"]]), hide_index=True)
'''

TAIL = '''
st.session_state["chart_frames"] = frames
st.session_state["chart_src"] = src
st.session_state["chart_plan"] = s["plan"] if s["status"].startswith("ENTRY") else None
st.session_state["chart_time"] = local_t
'''

CHART_AND_WITH = '''
def _chart():
    ss = st.session_state
    fr = ss.get("chart_frames")
    if not fr:
        return
    tf_lbl = st.radio("Grafik", ["M1", "M5", "M15"], index=1, horizontal=True, key="chart_tf",
                      label_visibility="collapsed")
    st.plotly_chart(make_chart(fr, {"M1": "1m", "M5": "5m", "M15": "15m"}[tf_lbl], ss.get("chart_plan")),
                    config={"displayModeBar": False})
    st.caption(f"Grafik hanya tampilan. Candle terakhir {ss.get('chart_time', '-')} {tz_name.split()[0]} · "
               f"sumber {ss.get('chart_src')} · {'refresh otomatis' if auto else 'refresh manual'}")
    if ss.get("chart_src") == "GC=F":
        st.caption("GC=F adalah futures emas; harganya bisa beda beberapa dolar dari spot broker.")


with tab_live:
    (st.fragment(run_every=5)(_live) if auto else st.fragment(_live))()
    (st.fragment(run_every=20)(_chart) if auto else st.fragment(_chart))()
'''

# ---------------------------------------------------------------- hitung posisi (sebelum mengubah apa pun)
live = func("_live")
chain = func("chain_html")
grid = func("grid_html")
tab_with = None
for n in tree.body:
    if isinstance(n, ast.With) and ast.unparse(n.items[0].context_expr) == "tab_live":
        tab_with = n
if tab_with is None:
    fail("blok 'with tab_live:' tidak ditemukan")

# ---------------------------------------------------------------- 1. blok tab_live (paling bawah)
a, b = tab_with.lineno - 1, tab_with.end_lineno
lines[a:b] = block(CHART_AND_WITH)

# ---------------------------------------------------------------- 2. isi _live
la, lb = live.lineno - 1, live.end_lineno
r = find("tf_lbl = st.radio(", la, lb)
if r is None:
    fail("baris 'tf_lbl = st.radio(' di dalam _live tidak ditemukan")
body_ind = ind(lines[r])
lines[r:lb] = block(TAIL, body_ind)
# sisipkan expander skor sebelum "if s["plan"]:" terakhir sebelum grafik
p = None
for i in range(r - 1, la, -1):
    if lines[i].strip() == 'if s["plan"]:':
        p = i
        break
if p is None:
    fail('baris \'if s["plan"]:\' di dalam _live tidak ditemukan')
lines[p:p] = block(EXPANDER, ind(lines[p]))

for old, new in (
    ("load_set(LIVE_PERIODS)", None),
    ("E.live_snapshot(frames, P, now, MAX_RISK)", None),
    ('E.news_guard(now, all_events(), frames["1m"], P)', None),
):
    i = find(old, la, p + 20)
    if i is None:
        fail(f"'{old}' tidak ditemukan di dalam _live")
    if old.startswith("load_set"):
        lines[i] = lines[i].replace(old, "EP.get_live_frames() if smart else load_set(LIVE_PERIODS)")
    elif old.startswith("E.live_snapshot"):
        lines[i] = lines[i].replace(
            old, 'EP.smart_snapshot(frames, P, now, MAX_RISK, fast=fast, '
                 'state=st.session_state.setdefault("trig_state", {})) '
                 'if smart else E.live_snapshot(frames, P, now, MAX_RISK)')
    else:
        lines[i] = lines[i].replace(
            old, 'E.news_guard(now, all_events(), _guard_frame(frames["1m"]) if smart else frames["1m"], P)')

lines[la:la] = block(LIVE_HELPER)

# ---------------------------------------------------------------- 3. grid_html lalu chain_html (urutan bawah ke atas)
for node, name, new in ((grid, "grid_html", GRID_NEW), (chain, "chain_html", CHAIN_NEW)):
    i = node.lineno - 1
    if node.decorator_list:
        i = node.decorator_list[0].lineno - 1
    lines[i] = lines[i].replace(f"def {name}(", f"def {name}_old(")
    lines[i:i] = block(new)

# ---------------------------------------------------------------- 4. pengaturan
i = find('auto = c9.toggle(')
if i is None:
    fail("baris 'auto = c9.toggle(' tidak ditemukan")
pre = ind(lines[i])
lines[i] = pre + 'auto = c9.toggle("Auto-refresh 5 detik", value=True)'
lines[i + 1:i + 1] = [
    pre + "c12, c13 = st.columns(2)",
    pre + 'smart = c12.toggle("Mesin cerdas (H1/H4 + struktur)", value=True)',
    pre + 'fast = c13.toggle("Mode cepat M1 (candle berjalan)", value=True)',
]

# ---------------------------------------------------------------- 5. import
i = find("import engine as E")
if i is None:
    fail("baris 'import engine as E' tidak ditemukan")
lines.insert(i + 1, "import engine_plus as EP")

new_src = "\n".join(lines)
try:
    ast.parse(new_src)
except SyntaxError as e:
    fail(f"hasil tambalan tidak valid (baris {e.lineno}): {e.msg}")

shutil.copy(APP, str(APP) + ".bak")
APP.write_text(new_src, encoding="utf-8")
print("BERHASIL. Cadangan: xauusd_advanced_app.py.bak")
print("Jalankan: streamlit run xauusd_advanced_app.py")
