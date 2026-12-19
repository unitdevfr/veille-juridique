#!/usr/bin/env python3
"""Newsletter quotidienne « Veille IA ».

1. Lit les flux RSS/Atom listés dans sources.txt
2. Garde les articles récents (par défaut : dernières 48 h) et pas déjà envoyés
3. Fait rédiger la newsletter en français par Gemini (si GEMINI_API_KEY est défini),
   sinon envoie une simple liste de titres et de liens
4. Envoie l'e-mail (Gmail) et archive l'édition dans archives/

Uniquement la bibliothèque standard de Python : rien à installer.

Variables d'environnement (à mettre dans les « Secrets » du dépôt GitHub) :
  GMAIL_USER          adresse Gmail qui envoie
  GMAIL_APP_PASSWORD  mot de passe d'application Gmail (16 caractères)
  MAIL_TO             destinataire(s), séparés par des virgules (défaut : GMAIL_USER)
  GEMINI_API_KEY      clé API Gemini (facultatif mais recommandé)
Options facultatives :
  GEMINI_MODEL        modèle Gemini (défaut : gemini-3.5-flash, puis d'autres en secours)
  HOURS_BACK          fenêtre de recherche en heures (défaut : 48)
  NEWSLETTER_TITLE    titre (défaut : Veille IA)
  DRY_RUN=1           n'envoie pas l'e-mail (aperçu dans apercu.html)
"""

import email.utils
import html
import json
import os
import re
import smtplib
import ssl
import sys
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
SOURCES_FILE = ROOT / "sources.txt"
STATE_FILE = ROOT / "deja_envoyes.json"
ARCHIVE_DIR = ROOT / "archives"
PARIS = ZoneInfo("Europe/Paris")

CATEGORIES = {
    "actu": "Actualités",
    "outils": "Nouveaux modèles et outils",
    "travail": "IA au travail",
}
MAX_PER_FEED = 8
MAX_ITEMS_TOTAL = 70
USER_AGENT = "Mozilla/5.0 (compatible; VeilleIA/1.0; +https://github.com)"

MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet",
        "août", "septembre", "octobre", "novembre", "décembre"]
JOURS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]


def log(msg):
    print(msg, flush=True)


def date_fr(d):
    return f"{JOURS[d.weekday()]} {d.day} {MOIS[d.month - 1]} {d.year}"


# ---------------------------------------------------------------- sources

def load_sources(path=SOURCES_FILE):
    sources = []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "|" not in line:
            log(f"  ! ligne {n} ignorée (format attendu : categorie | url)")
            continue
        cat, url = (p.strip() for p in line.split("|", 1))
        if cat not in CATEGORIES:
            log(f"  ! ligne {n} : catégorie « {cat} » inconnue (actu, outils, travail)")
            continue
        sources.append((cat, url))
    return sources


def _local(tag):
    return tag.rsplit("}", 1)[-1].lower()


def _child_text(el, *names):
    for child in el:
        if _local(child.tag) in names and (child.text or "").strip():
            return child.text.strip()
    return ""


def _parse_date(text):
    if not text:
        return None
    text = text.strip()
    try:
        d = email.utils.parsedate_to_datetime(text)  # RSS : RFC 822
    except (TypeError, ValueError, IndexError):
        d = None
    if d is None:
        try:  # Atom : ISO 8601
            d = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d


def _clean(text, limit=400):
    text = re.sub(r"<[^>]+>", " ", text or "")
    text = html.unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit] + ("…" if len(text) > limit else "")


def parse_feed(data, category, feed_url):
    root = ET.fromstring(data)
    items = []
    feed_title = ""
    if _local(root.tag) == "feed":  # Atom
        feed_title = _child_text(root, "title")
        entries = [e for e in root if _local(e.tag) == "entry"]
    else:  # RSS 2.0 / RDF
        channel = next((c for c in root if _local(c.tag) == "channel"), root)
        feed_title = _child_text(channel, "title")
        entries = [e for e in root.iter() if _local(e.tag) == "item"]
    for e in entries[:MAX_PER_FEED * 3]:
        title = _clean(_child_text(e, "title"), 200)
        link = ""
        for child in e:
            if _local(child.tag) == "link":
                href = child.get("href")
                rel = child.get("rel", "alternate")
                if href and rel == "alternate":
                    link = href.strip()
                    break
                if (child.text or "").strip():
                    link = child.text.strip()
                    break
        date = _parse_date(_child_text(e, "pubdate", "published", "updated", "date"))
        summary = _clean(_child_text(e, "description", "summary", "content", "encoded"))
        source = _child_text(e, "source") or feed_title
        if title and link:
            items.append({"categorie": category, "titre": title, "lien": link,
                          "date": date, "resume": summary,
                          "source": _clean(source, 80)})
    return items


def fetch(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def title_key(title):
    return "t:" + re.sub(r"\W+", "", title.lower().split(" - ")[0])[:80]


def collect(sources, hours_back, already_sent):
    since = datetime.now(timezone.utc) - timedelta(hours=hours_back)
    seen_links, seen_titles, out = set(already_sent), set(already_sent), []
    for cat, url in sources:
        try:
            items = parse_feed(fetch(url), cat, url)
        except Exception as exc:  # un flux en panne ne bloque pas les autres
            log(f"  ! flux ignoré ({exc.__class__.__name__}) : {url}")
            continue
        kept = 0
        for it in items:
            if it["date"] and it["date"] < since:
                continue
            key = title_key(it["titre"])
            if it["lien"] in seen_links or key in seen_titles:
                continue
            seen_links.add(it["lien"])
            seen_titles.add(key)
            out.append(it)
            kept += 1
            if kept >= MAX_PER_FEED:
                break
        log(f"  {kept:2d} article(s) : {url}")
    out.sort(key=lambda i: i["date"] or since, reverse=True)
    return out[:MAX_ITEMS_TOTAL]


# ---------------------------------------------------------------- rédaction

PROMPT = """Tu es le rédacteur de la newsletter quotidienne « {titre} » pour un lecteur francophone
qui travaille dans une structure médico-sociale (ESAT, comptabilité analytique, RH, suivi du temps de travail).

Voici les articles publiés récemment (JSON). Chaque article a une catégorie : actu, outils ou travail.
{articles}

Rédige la newsletter du {date}, en français, lisible en 3 à 5 minutes, avec ces rubriques :
1. « L'essentiel » : 3 phrases maximum sur ce qui compte aujourd'hui.
2. « Actualités » : 3 à 5 items.
3. « Nouveaux modèles et outils » : 2 à 4 items.
4. « IA au travail » : 1 à 3 items, chacun avec une idée concrète applicable en compta, RH ou ESAT.
5. « À tester aujourd'hui » : une suggestion pratique et simple.

Règles strictes :
- Utilise UNIQUEMENT les articles fournis. N'invente aucun fait, chiffre, date ni lien.
- Chaque item : un titre court en gras, 2 phrases en français (traduis si besoin), puis un lien
  « Lire l'article » et le nom de la source.
- Les liens : chaque article a un identifiant court (champ "id", par exemple A7). Dans href, mets
  UNIQUEMENT cet identifiant, exactement : <a href="A7">Lire l'article</a>. Jamais d'adresse web.
- Choisis les articles les plus importants ; regroupe les doublons ; ignore ceux hors sujet (pas d'IA).
- Si une rubrique n'a aucun article pertinent, écris simplement « Rien de marquant aujourd'hui. »
- Paraphrase, pas de longues citations.

Format de sortie : uniquement un fragment HTML (pas de <html>, <head> ni <body>, pas de ``` ),
avec <h2> pour les rubriques, <p>, <ul>/<li>, <strong> et <a href="...">. Pas de CSS, pas de titre principal.
"""


def articles_for_prompt(items):
    # Gemini reçoit un identifiant court (A1, A2…) au lieu de l'adresse : recopier une
    # adresse de 400 caractères produit des liens cassés. Les vraies adresses sont remises
    # ensuite par resolve_links().
    return json.dumps([
        {"id": f"A{n}", "categorie": i["categorie"], "titre": i["titre"], "source": i["source"],
         "date": i["date"].astimezone(PARIS).strftime("%d/%m %H:%M") if i["date"] else "",
         "resume": i["resume"]}
        for n, i in enumerate(items, 1)], ensure_ascii=False, indent=1)


_A_TAG = re.compile(r'<a\b[^>]*?href\s*=\s*["\']([^"\']*)["\'][^>]*>(.*?)</a>', re.S | re.I)
_ID = re.compile(r'^\W*(A\d+)\W*$', re.I)


def resolve_links(fragment, items):
    """Remplace les identifiants (A7) par les vraies adresses.

    Un lien qui ne correspond à aucun article fourni (adresse inventée ou recopiée)
    est retiré : on garde le texte, sans lien. Renvoie (fragment, articles cités).
    """
    by_id = {f"A{n}": it for n, it in enumerate(items, 1)}
    by_url = {it["lien"]: it for it in items}
    used, dropped = [], []

    def sub(m):
        href, label = m.group(1).strip(), m.group(2)
        ident = _ID.match(href)
        it = by_id.get(ident.group(1).upper()) if ident else by_url.get(html.unescape(href))
        if it is None:
            dropped.append(href)
            return label
        if it not in used:
            used.append(it)
        return f'<a href="{html.escape(it["lien"], quote=True)}">{label}</a>'

    fragment = _A_TAG.sub(sub, fragment)
    if dropped:
        log(f"  ! {len(dropped)} lien(s) inconnu(s) retiré(s) : {dropped[:5]}")
    log(f"  {len(used)} article(s) cité(s) dans la newsletter")
    return fragment, used


GEMINI_URL = os.environ.get(
    "GEMINI_ENDPOINT", "https://generativelanguage.googleapis.com/v1beta/models")


def call_gemini(prompt, api_key):
    models = [m for m in [os.environ.get("GEMINI_MODEL", "").strip(),
                          "gemini-3.5-flash", "gemini-3.1-flash-lite",
                          "gemini-flash-latest", "gemini-2.5-flash"] if m]
    body = json.dumps({"contents": [{"parts": [{"text": prompt}]}],
                       "generationConfig": {"temperature": 0.4}}).encode()
    last_error = None
    for model in dict.fromkeys(models):
        req = urllib.request.Request(
            f"{GEMINI_URL}/{model}:generateContent", data=body, method="POST",
            headers={"Content-Type": "application/json", "x-goog-api-key": api_key})
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                data = json.loads(r.read())
            text = "".join(p.get("text", "") for p in
                           data["candidates"][0]["content"]["parts"])
            text = re.sub(r"^\s*```(?:html)?\s*|\s*```\s*$", "", text.strip())
            if text:
                log(f"  rédigé par {model}")
                return text
        except urllib.error.HTTPError as exc:
            last_error = f"{model} : HTTP {exc.code} {exc.read()[:300]!r}"
        except Exception as exc:
            last_error = f"{model} : {exc!r}"
        log(f"  ! Gemini a échoué ({last_error})")
    raise RuntimeError(last_error or "Gemini indisponible")


def simple_digest(items):
    """Liste de secours. Renvoie (fragment, articles listés)."""
    listed = []
    parts = ['<p><em>Résumé automatique indisponible aujourd\'hui : voici la liste des articles.</em></p>']
    for cat, label in CATEGORIES.items():
        sel = [i for i in items if i["categorie"] == cat][:10]
        parts.append(f"<h2>{label}</h2>")
        if not sel:
            parts.append("<p>Rien de marquant aujourd'hui.</p>")
            continue
        parts.append("<ul>")
        listed += sel
        for i in sel:
            parts.append(f'<li><a href="{html.escape(i["lien"], quote=True)}">'
                         f'{html.escape(i["titre"])}</a> — {html.escape(i["source"])}</li>')
        parts.append("</ul>")
    return "\n".join(parts), listed


def wrap_html(title, date_txt, body):
    return f"""<!DOCTYPE html>
<html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)} — {html.escape(date_txt)}</title></head>
<body style="margin:0;padding:0;background:#f4f4f6;">
<div style="max-width:640px;margin:0 auto;padding:24px 20px;background:#ffffff;
font-family:Georgia,'Times New Roman',serif;color:#1d1d1f;line-height:1.55;font-size:16px;">
<div style="font-family:Arial,sans-serif;font-size:12px;letter-spacing:1px;text-transform:uppercase;color:#6b6b74;">{html.escape(date_txt)}</div>
<h1 style="font-family:Arial,sans-serif;font-size:26px;margin:4px 0 20px;">{html.escape(title)}</h1>
<style>h2{{font-family:Arial,sans-serif;font-size:18px;border-top:1px solid #e3e3e8;padding-top:16px;margin-top:24px}} a{{color:#1a5fb4}}</style>
{body}
<p style="font-family:Arial,sans-serif;font-size:12px;color:#8a8a92;margin-top:32px;">
Généré automatiquement à partir de flux RSS. Vérifiez les informations importantes à la source.</p>
</div></body></html>"""


def html_to_text(fragment):
    t = re.sub(r'<a [^>]*href="([^"]+)"[^>]*>(.*?)</a>', r"\2 (\1)", fragment, flags=re.S)
    t = re.sub(r"<h2[^>]*>(.*?)</h2>", r"\n\n== \1 ==\n", t, flags=re.S)
    t = re.sub(r"<li[^>]*>", "\n- ", t)
    t = re.sub(r"</p>|<br\s*/?>", "\n", t)
    t = html.unescape(re.sub(r"<[^>]+>", "", t))
    return re.sub(r"\n{3,}", "\n\n", t).strip()


# ---------------------------------------------------------------- envoi

def send_mail(subject, html_body, text_body):
    user = os.environ["GMAIL_USER"].strip()
    password = os.environ["GMAIL_APP_PASSWORD"].replace(" ", "").strip()
    to = [a.strip() for a in os.environ.get("MAIL_TO", "").split(",") if a.strip()] or [user]
    host = os.environ.get("SMTP_HOST", "smtp.gmail.com")
    port = int(os.environ.get("SMTP_PORT", "465"))

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = email.utils.formataddr(("Veille IA", user))
    msg["To"] = ", ".join(to)
    msg["Date"] = email.utils.formatdate(localtime=True)
    msg.attach(MIMEText(text_body, "plain", "utf-8"))
    msg.attach(MIMEText(html_body, "html", "utf-8"))

    if port == 465:
        with smtplib.SMTP_SSL(host, port, context=ssl.create_default_context(), timeout=60) as s:
            s.login(user, password)
            s.sendmail(user, to, msg.as_string())
    else:
        with smtplib.SMTP(host, port, timeout=60) as s:
            if s.has_extn("starttls"):
                s.starttls(context=ssl.create_default_context())
            if password:
                s.login(user, password)
            s.sendmail(user, to, msg.as_string())
    log(f"  e-mail envoyé à {', '.join(to)}")


# ---------------------------------------------------------------- état

def load_state():
    try:
        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save_state(state, new_links, today):
    limit = (today - timedelta(days=10)).isoformat()
    state = {k: v for k, v in state.items() if v >= limit}
    for link in new_links:
        state[link] = today.isoformat()
    STATE_FILE.write_text(json.dumps(state, indent=1, sort_keys=True), encoding="utf-8")


# ---------------------------------------------------------------- main

def main():
    now = datetime.now(PARIS)
    title = os.environ.get("NEWSLETTER_TITLE", "Veille IA")
    hours = int(os.environ.get("HOURS_BACK", "48"))
    dry_run = os.environ.get("DRY_RUN", "") == "1"
    test = os.environ.get("TEST_MODE", "").lower() in ("1", "true")
    date_txt = date_fr(now)

    log(f"== {title} — {date_txt} ==")
    sources = load_sources()
    log(f"{len(sources)} flux à lire")
    state = load_state()
    items = collect(sources, hours, [] if test else state.keys())
    log(f"{len(items)} article(s) retenu(s)")

    sent = []  # articles réellement présents dans l'édition
    if not items:
        body = "<p>Aucun nouvel article dans les sources aujourd'hui.</p>"
    else:
        api_key = os.environ.get("GEMINI_API_KEY", "").strip()
        body = None
        if api_key:
            try:
                prompt = PROMPT.format(titre=title, date=date_txt,
                                       articles=articles_for_prompt(items))
                body, sent = resolve_links(call_gemini(prompt, api_key), items)
                if not sent:
                    raise RuntimeError("aucun lien valide dans la réponse de Gemini")
            except Exception as exc:
                log(f"  ! pas de résumé IA, liste simple envoyée ({exc})")
                body = None
        if not body:
            body, sent = simple_digest(items)

    page = wrap_html(title, date_txt, body)
    ARCHIVE_DIR.mkdir(exist_ok=True)
    if not test:
        (ARCHIVE_DIR / f"{now:%Y-%m-%d}.html").write_text(page, encoding="utf-8")

    if dry_run:
        (ROOT / "apercu.html").write_text(page, encoding="utf-8")
        log("DRY_RUN : pas d'envoi, aperçu dans apercu.html")
    else:
        send_mail(f"{'[TEST] ' if test else ''}{title} — {date_txt}", page, html_to_text(body))
    if test:
        log("Mode test : historique non modifié")
        return 0
    # Seuls les articles cités sont marqués « déjà envoyés » : ceux que Gemini a écartés
    # restent candidats le lendemain (tant qu'ils ont moins de HOURS_BACK heures).
    save_state(state, [i["lien"] for i in sent] + [title_key(i["titre"]) for i in sent],
               now.date())
    return 0


if __name__ == "__main__":
    sys.exit(main())
