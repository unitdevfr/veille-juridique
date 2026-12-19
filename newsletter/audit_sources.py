#!/usr/bin/env python3
"""Audit des sources d'une newsletter.

Usage :  python newsletter/audit_sources.py <dossier-du-thème> [fichier de sources]

Pour chaque flux : est-il joignable ? combien d'articles sur 48 h et 7 jours ? date du dernier ?
part d'articles en anglais ? et, pour les recherches Google Actualités, quels médias remontent.
Le résultat s'affiche dans le journal et dans le résumé du lancement GitHub.
Le second argument permet de tester une liste de sources candidates (même format).
"""

import collections
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import newsletter as nl  # noqa: E402

nl.MAX_PER_FEED = 100  # on veut tout voir

EN_WORDS = set("the and of to for with on in is are new how why what its from by at this that "
               "launches model models your you it".split())
FR_WORDS = set("le la les des du de et pour avec sur dans est sont nouveau nouvelle comment "
               "pourquoi un une au aux ce cette qui que".split())


def lang(title):
    words = re.findall(r"[a-zàâçéèêëîïôûùüÿœ']+", title.lower())
    en = sum(w in EN_WORDS for w in words)
    fr = sum(w in FR_WORDS for w in words)
    return "en" if en > fr else "fr"


def audit(sources_path, categories):
    rows = []
    now = datetime.now(timezone.utc)
    for n, line in enumerate(Path(sources_path).read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#") or "|" not in line:
            continue
        cat, url = [p.strip() for p in line.split("|")][:2]
        row = {"cat": cat, "url": url, "etat": "ok", "n": 0, "h48": 0, "j7": 0,
               "dernier": "", "en": 0, "medias": "", "exemples": []}
        try:
            items = nl.parse_feed(nl.fetch(url), cat, url)
        except Exception as exc:
            row["etat"] = f"ERREUR {exc.__class__.__name__}: {str(exc)[:60]}"
            rows.append(row)
            continue
        dates = [i["date"] for i in items if i["date"]]
        row["n"] = len(items)
        row["h48"] = sum(d > now - timedelta(hours=48) for d in dates)
        row["j7"] = sum(d > now - timedelta(days=7) for d in dates)
        row["dernier"] = max(dates).strftime("%d/%m") if dates else "?"
        recent = [i for i in items if i["date"] and i["date"] > now - timedelta(days=7)] or items
        row["en"] = round(100 * sum(lang(i["titre"]) == "en" for i in recent) / max(len(recent), 1))
        if "news.google.com" in url:
            # Google Actualités : le média est après le dernier « - » du titre
            c = collections.Counter(i["titre"].rsplit(" - ", 1)[-1] if " - " in i["titre"]
                                    else i["source"] for i in recent)
            row["medias"] = ", ".join(f"{m} ({k})" for m, k in c.most_common(8))
        row["exemples"] = [i["titre"][:90] for i in recent[:3]]
        if row["j7"] == 0:
            row["etat"] = "VIDE (rien sur 7 j)"
        rows.append(row)
    return rows


def main():
    theme = nl.Theme(sys.argv[1])
    path = sys.argv[2] if len(sys.argv) > 2 else theme.sources_file
    rows = audit(path, theme.categories)
    out = [f"## Audit des sources — {Path(path).name}", "",
           "| cat. | état | 48 h | 7 j | dernier | % anglais | flux |",
           "|---|---|---|---|---|---|---|"]
    for r in rows:
        out.append(f"| {r['cat']} | {r['etat']} | {r['h48']} | {r['j7']} | {r['dernier']} | "
                   f"{r['en']} | {r['url']} |")
    out.append("")
    for r in rows:
        if r["medias"] or r["exemples"]:
            out.append(f"**{r['url']}**")
            if r["medias"]:
                out.append(f"- médias : {r['medias']}")
            for e in r["exemples"]:
                out.append(f"- « {e} »")
            out.append("")
    text = "\n".join(out)
    print(text)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write(text + "\n")


if __name__ == "__main__":
    main()
