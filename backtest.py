#!/usr/bin/env python3
"""BACKTEST TEMPORANEO (da eliminare dopo l'uso: questo file, backtest.yml e docs/backtest.html).
Simula le ultime 2 stagioni concluse: per ogni partita il modello usa solo i dati precedenti,
poi confronta previsioni, bookmaker e profitto delle giocate consigliate."""
import json, os
from datetime import date, timedelta
import update as U

VARIANTS = {   # prima = modello vecchio, dopo = modello con piu' stagioni e tiri
    "Prima (3 stagioni, solo gol)": {"years": 3, "xi": 0.004, "shots": False},
    "Dopo (5 stagioni, gol + tiri)": {"years": 5, "xi": 0.002, "shots": True},
}
BINS = [(0.0, 0.5), (0.5, 0.6), (0.6, 0.7), (0.7, 1.01)]


def load_all(today):
    U.SEASONS_BACK = 7
    data = {}
    for si, s in enumerate(U.seasons(today)):
        for c in U.LEAGUES:
            try:
                text = U.get(f"{U.BASE}/mmz4281/{s}/{c}.csv")
            except Exception as e:
                print("salto", s, c, e)
                continue
            for r in U.rows(text):
                d = U.pdate(r.get("Date"))
                try:
                    hg, ag = int(r["FTHG"]), int(r["FTAG"])
                except (KeyError, ValueError, TypeError):
                    continue
                if d and r.get("HomeTeam") and r.get("AwayTeam"):
                    data.setdefault(c, []).append({"s": si, "d": d, "h": r["HomeTeam"].strip(),
                                                   "a": r["AwayTeam"].strip(), "hg": hg, "ag": ag, "r": r})
    return data


def probs(pr):
    g = {}
    for lab, mk, p, o in pr["pk"]:
        if mk == "Esito finale":
            g["H" if lab.startswith("1 ") else "A" if lab.startswith("2 ") else "D"] = p
    return [g["H"], g["D"], g["A"]]


def run_league(rows, v):
    rows.sort(key=lambda x: x["d"])
    test = [x for x in rows if x["s"] in (1, 2)]
    out, model, last, par = [], None, None, None
    for x in test:
        if last is None or (x["d"] - last).days >= 14:      # il modello si ricalcola ogni 2 settimane
            lo = x["d"] - timedelta(days=365 * v["years"])
            train = [y for y in rows if lo <= y["d"] < x["d"]]
            if len(train) < 100:
                continue
            model, last = U.fit(U.obs(train, v["shots"]), v["xi"]), x["d"]
            par = U.fit_ht(train, model)
        if model is None or x["h"] not in model[0] or x["a"] not in model[0]:
            continue
        pr = U.predict(model, x["h"], x["a"], x["r"])
        a, b2 = U.num(x["r"], "HTHG"), U.num(x["r"], "HTAG")
        if par and a is not None and b2 is not None:
            pr["ht"] = (U.ht_prob(pr["lam"][0], pr["lam"][1], par), par["base"], int(a == b2))
        out.append((x, pr))
    return out


def new():
    return {"n": 0, "nb": 0, "brm": 0.0, "brb": 0.0, "am": 0, "ab": 0, "bets": 0, "w": 0, "profit": 0.0,
            "cal": [[0, 0.0, 0] for _ in BINS]}


def stats(res):
    s = new()
    s["n"] = len(res)
    for x, pr in res:
        hg, ag = x["hg"], x["ag"]
        y = [hg > ag, hg == ag, hg < ag]
        pm = probs(pr)
        od = [U.odd(x["r"], k) for k in ("H", "D", "A")]
        if all(od):
            inv = [1 / o for o in od]
            t = sum(inv)
            pb = [v / t for v in inv]
            s["nb"] += 1
            s["brm"] += sum((p - int(v)) ** 2 for p, v in zip(pm, y))
            s["brb"] += sum((p - int(v)) ** 2 for p, v in zip(pb, y))
            s["am"] += y[pm.index(max(pm))]
            s["ab"] += y[pb.index(max(pb))]
        rc = pr["rec"]
        if rc and rc["odd"] and not rc.get("weak"):
            w = U.won(rc["key"], hg, ag)
            s["bets"] += 1
            s["w"] += bool(w)
            s["profit"] += (rc["odd"] - 1) if w else -1
        t = pr["top"]
        for b, (lo, hi) in enumerate(BINS):
            if lo <= t["p"] < hi:
                s["cal"][b][0] += 1
                s["cal"][b][1] += t["p"]
                s["cal"][b][2] += bool(U.won(t["key"], hg, ag))
    return s


def merge(a, b):
    for k in ("n", "nb", "brm", "brb", "am", "ab", "bets", "w", "profit"):
        a[k] += b[k]
    for i in range(len(BINS)):
        for j in range(3):
            a["cal"][i][j] += b["cal"][i][j]


def collect(res):
    rows = []
    for x, pr in res:
        hg, ag = x["hg"], x["ag"]
        y = 0 if hg > ag else 1 if hg == ag else 2
        od = [U.odd(x["r"], k) for k in ("H", "D", "A")]
        mk3 = None
        if all(od):
            inv = [1 / o for o in od]
            tt = sum(inv)
            mk3 = [v / tt for v in inv]
        ou = [U.odd(x["r"], ">2.5"), U.odd(x["r"], "<2.5")]
        mko = (1 / ou[0]) / (1 / ou[0] + 1 / ou[1]) if all(ou) else None
        rows.append((pr["lam"], y, hg + ag > 2, mk3, mko))
    return rows


def fit_blend(rows):
    """Sceglie correzione dei pareggi (rho) e peso del mercato che minimizzano l'errore (Brier) sulle partite simulate."""
    b3 = lambda p, y: sum((p[i] - (1 if i == y else 0)) ** 2 for i in range(3))
    bo = lambda p, o: (p - (1 if o else 0)) ** 2
    best = None
    for rho in (0.0, -0.05, -0.10, -0.15, -0.20):
        tot = 0.0
        for lam, y, ov, mk3, mko in rows:
            H, D, A, o, b = U.score_probs(lam[0], lam[1], rho)
            tot += b3((H, D, A), y) + bo(o, ov)
        if best is None or tot < best[0]:
            best = (tot, rho)
    rho = best[1]
    pm = [U.score_probs(r[0][0], r[0][1], rho) for r in rows]
    r1 = [(p, r[1], r[3]) for p, r in zip(pm, rows) if r[3]]
    r2 = [(p[3], r[2], r[4]) for p, r in zip(pm, rows) if r[4] is not None]
    grid = lambda cost: min((cost(w / 10), w / 10) for w in range(11))[1]
    c1 = lambda w: sum(b3([w * m + (1 - w) * q for m, q in zip(mk, p[:3])], y) for p, y, mk in r1) / max(len(r1), 1)
    c2 = lambda w: sum(bo(w * mk + (1 - w) * p, o) for p, o, mk in r2) / max(len(r2), 1)
    w1, wo = grid(c1), grid(c2)
    return {"rho": rho, "w_1x2": w1, "w_ou": wo, "n": len(rows), "n_mercato": len(r1),
            "brier_modello": round(c1(0.0), 4), "brier_mercato": round(c1(1.0), 4), "brier_mix": round(c1(w1), 4),
            "aggiornato": date.today().isoformat()}


def line(name, s):
    nb = s["nb"] or 1
    b = s["bets"]
    return [name, s["n"], f"{s['brm'] / nb:.3f}", f"{s['brb'] / nb:.3f}", f"{100 * s['am'] / nb:.0f}%",
            f"{100 * s['ab'] / nb:.0f}%", b, f"{100 * s['w'] / b:.0f}%" if b else "-",
            f"{100 * s['profit'] / b:+.1f}%" if b else "-"]


def table(head, rows):
    h = "".join(f"<th>{x}</th>" for x in head)
    r = "".join("<tr>" + "".join(f"<td>{x}</td>" for x in row) + "</tr>" for row in rows)
    return f"<div style='overflow-x:auto'><table><tr>{h}</tr>{r}</table></div>"


def ht_report(rows):
    """Valutazione del pronostico X al primo tempo: errore rispetto alla media del campionato e affidabilita' per fascia."""
    if len(rows) < 200:
        return ""
    n = len(rows)
    bm = sum((p - y) ** 2 for p, _, y in rows) / n
    bb = sum((b - y) ** 2 for _, b, y in rows) / n
    bands = [(0, .40), (.40, .45), (.45, .50), (.50, .55), (.55, 1.01)]
    t = []
    for lo, hi in bands:
        g = [(p, y) for p, _, y in rows if lo <= p < hi]
        t.append([f"{int(lo * 100)}-{min(int(hi * 100), 100)}%", len(g), f"{100 * sum(p for p, _ in g) / len(g):.0f}%" if g else "-",
                  f"{100 * sum(y for _, y in g) / len(g):.0f}%" if g else "-"])
    hi = [(p, y) for p, _, y in rows if p >= .50]
    txt = (f"<h2>X al primo tempo (X 1T)</h2><p>Su {n} partite: errore del modello <b>{bm:.4f}</b> contro <b>{bb:.4f}</b> di chi indicasse sempre la media del campionato (più basso = meglio). "
           f"X uscita nel <b>{100 * sum(y for _, _, y in rows) / n:.0f}%</b> delle partite; con probabilità stimata dal 50% in su: <b>{len(hi)}</b> partite, X nel "
           f"<b>{(100 * sum(y for _, y in hi) / len(hi)) if hi else 0:.0f}%</b>.</p>")
    return txt + table(["Fascia stimata", "Partite", "Stimata", "Uscita"], t)


def main():
    data = load_all(date.today())
    out, allrows, htrows = {}, [], []
    for name, v in VARIANTS.items():
        tot, rows = new(), []
        last = name == list(VARIANTS)[-1]
        for c, ms in data.items():
            res = run_league(list(ms), v)
            if len(res) < 50:
                continue
            s = stats(res)
            if last:
                allrows += collect(res)
                htrows += [pr["ht"] for _, pr in res if "ht" in pr]
            merge(tot, s)
            co, lg = U.LEAGUES[c]
            rows.append(line(f"{co} - {lg}", s))
        out[name] = (tot, rows)
        print(name, line("TOTALE", tot))
    names = list(VARIANTS)
    bl, calhtml = None, ""
    if len(allrows) >= int(os.environ.get("BT_MIN_ROWS", 1000)):
        bl = fit_blend(allrows)
        json.dump({k: bl[k] for k in ("rho", "w_1x2", "w_ou", "n", "aggiornato")}, open("blend.json", "w", encoding="utf-8"))
        calhtml = (f"<h2>Taratura automatica</h2><p>Il sito ora mescola il modello con il mercato usando questi valori (aggiornati da questo test): "
                   f"peso del mercato per l'esito <b>{bl['w_1x2']:.0%}</b>, per Under/Over e Gol <b>{bl['w_ou']:.0%}</b>, correzione dei pareggi <b>{bl['rho']}</b>.</p>"
                   f"<p>Errore sull'esito 1X2 (Brier, più basso = meglio) su {bl['n_mercato']} partite: modello <b>{bl['brier_modello']}</b>, mercato <b>{bl['brier_mercato']}</b>, mix <b>{bl['brier_mix']}</b>.</p>")
        print("taratura:", bl)
    (t0, _), (t1, r1) = out[names[0]], out[names[1]]
    f = lambda t: t["brm"] / (t["nb"] or 1)
    roi = lambda t: 100 * t["profit"] / t["bets"] if t["bets"] else 0
    if t1["bets"] < 100:
        verdict = "Poche giocate simulate: il risultato non è affidabile."
    else:
        better = "Il modello nuovo prevede meglio del vecchio" if f(t1) < f(t0) else "Il modello nuovo NON prevede meglio del vecchio"
        beat = "e batte i bookmaker" if f(t1) < t1["brb"] / (t1["nb"] or 1) else "ma non batte i bookmaker"
        verdict = f"{better} {beat}. ROI delle giocate consigliate: {roi(t0):+.1f}% prima, {roi(t1):+.1f}% dopo. Un buon risultato passato non garantisce il futuro."
    cal = [[f"{int(lo * 100)}-{min(int(hi * 100), 100)}%", n, f"{100 * sp / n:.0f}%" if n else "-", f"{100 * w / n:.0f}%" if n else "-"]
           for (lo, hi), (n, sp, w) in zip(BINS, t1["cal"])]
    head = ["Campionato", "Partite", "Brier modello", "Brier bookmaker", "Esito modello", "Esito bookm.", "Giocate", "Vinte", "ROI"]
    html = f"""<!DOCTYPE html><html lang="it"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Backtest</title><style>body{{font:15px system-ui,sans-serif;max-width:900px;margin:0 auto;padding:16px;color:#1d1e22}}
table{{border-collapse:collapse;width:100%;font-size:.82rem}}td,th{{padding:5px 7px;border-bottom:1px solid #e8eaee;text-align:right}}td:first-child,th:first-child{{text-align:left}}
.v{{background:#e3f6ec;padding:10px;border-radius:8px}}</style></head><body>
<h1>Backtest (ultime 2 stagioni concluse)</h1><p class="v"><b>{verdict}</b></p>
<p>Brier: più basso = previsioni migliori. Esito: % di 1X2 indovinati. Giocate: quelle che l'app avrebbe consigliato, puntata 1 e quote medie di mercato. ROI: profitto medio per puntata.</p>
{calhtml}{ht_report(htrows)}<h2>Confronto</h2>{table(head, [line(n, out[n][0]) for n in names])}
<h2>Dettaglio per campionato ({names[1]})</h2>{table(head, r1)}
<h2>Affidabilità delle percentuali ({names[1]})</h2><p>Per la scommessa a probabilità più alta di ogni partita: la % stimata dovrebbe somigliare alla % realmente vinta.</p>
{table(["Fascia", "Partite", "Stimata", "Vinta"], cal)}</body></html>"""
    os.makedirs("docs", exist_ok=True)
    open("docs/backtest.html", "w", encoding="utf-8").write(html)
    print(verdict)


if __name__ == "__main__":
    main()
