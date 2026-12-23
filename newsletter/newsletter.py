#!/usr/bin/env python3
"""Moteur commun des newsletters de veille (IA, puis d'autres sujets).

Usage :  python newsletter/newsletter.py <dossier-du-thème>      ex. : veille-ia

Chaque thème est un dossier à la racine du dépôt qui contient :
  config.json        titre, lecteur, sujet, catégories, rubriques, options (voir veille-ia/)
  sources.txt        une ligne « catégorie | adresse du flux RSS »
  deja_envoyes.json  historique (créé automatiquement)
Les éditions sont archivées dans docs/<thème>/ (une page par jour + index.html),
donc visibles sur le site GitHub Pages du dépôt.

Étapes :
1. Lit les flux RSS/Atom de sources.txt
2. Garde les articles récents et pas déjà envoyés
3. Fait rédiger la newsletter en français par Gemini (si GEMINI_API_KEY est défini),
   sinon envoie une simple liste de titres et de liens
4. Envoie l'e-mail (Gmail) et archive l'édition

Uniquement la bibliothèque standard de Python : rien à installer.

Variables d'environnement :
  GMAIL_USER          adresse Gmail qui envoie
  GMAIL_APP_PASSWORD  mot de passe d'application Gmail (16 caractères)
  MAIL_TO             destinataire(s), séparés par des virgules (défaut : GMAIL_USER)
  MAIL_BCC            destinataire(s) en copie cachée (invisibles dans l'e-mail et le journal)
  GEMINI_API_KEY      clé API Gemini (facultatif mais recommandé)
Options facultatives :
  GEMINI_MODEL        modèle Gemini (défaut : gemini-helium, puis d'autres en secours)
  HOURS_BACK          fenêtre de recherche en heures (défaut : 48, 72 le lundi, 192 en hebdo)
  SCHEDULED=1         lancement automatique : n'envoie qu'à partir de heure_envoi (heure de
                      Paris) et une seule fois par jour (voir le workflow)
  TEST_MODE=1         envoi de test : édition complète, sans archive ni historique
  DRY_RUN=1           n'envoie pas l'e-mail (aperçu dans <thème>/apercu.html)
  PAGES_URL           adresse du site GitHub Pages (défaut : déduite de GITHUB_REPOSITORY)
"""

import email.utils
import html
import json
import os
import re
import smtplib
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path
from zoneinfo import ZoneInfo

REPO_ROOT = Path(__file__).resolve().parent.parent
PARIS = ZoneInfo("Europe/Paris")

DEFAULT_CONFIG = {
    "titre": "Veille",
    "lecteur": "un lecteur francophone",
    "sujet": "l'actualité",
    "categories": {"actu": "Actualités"},
    "rubriques": ["« L'essentiel » : 3 phrases maximum sur ce qui compte aujourd'hui.",
                  "« Actualités » : 3 à 6 items."],
    "rubriques_week_end": [],  # rubriques de l'édition courte (vide = rubriques par défaut)
    "consignes": [],           # règles de rédaction propres à la newsletter
    "personnalites": [],       # personnes dont on suit les déclarations : « Nom (rôle) »
    "heure_envoi": 7,          # heure de Paris (lancement automatique uniquement)
    "week_end": "courte",      # "normale", "courte" ou "aucune"
    "recap_lundi": True,       # le lundi : 72 h d'articles + « La semaine en bref »
    "exclure": {"medias": [], "mots": []},  # médias et mots à écarter avant Gemini
    "frequence": "quotidienne",  # ou "hebdomadaire" (une édition par semaine)
    "jour_envoi": "lundi",       # jour de l'édition hebdomadaire
    "duree": "",                 # durée de lecture visée (défaut : selon la fréquence)
    "max_par_flux": 8,           # articles gardés par flux
    "max_articles": 70,          # articles transmis à Gemini au total
    "objet": "",                 # objet de l'e-mail ({titre}, {date}, {date_courte}, {une})
    "format_item": "un titre court en gras, 2 phrases en français (traduis si besoin)",
    "mise_en_page": "",          # "" (sobre), "magazine" (rubriques en cartes colorées)
                                 # ou "mobile" (une carte par info, pour le téléphone)
    "pastilles": False,          # magazine : catégories affichées en pastilles sous le titre
}
MAX_PER_FEED = 8
MAX_ITEMS_TOTAL = 70
RECAP_MAX_CHARS = 9000
FEED_PAUSE = float(os.environ.get("FEED_PAUSE", "3"))  # secondes entre deux appels au même site
RETRY_DELAYS = (15, 45, 90)
USER_AGENT = "Mozilla/5.0 (compatible; VeilleNewsletter/2.0; +https://github.com)"

MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet",
        "août", "septembre", "octobre", "novembre", "décembre"]
JOURS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]


def log(msg):
    print(msg, flush=True)


def date_fr(d):
    return f"{JOURS[d.weekday()]} {d.day} {MOIS[d.month - 1]} {d.year}"


class Theme:
    """Un dossier de thème : configuration, sources, historique, archives."""

    def __init__(self, name):
        path = Path(name)
        self.dir = path if path.is_absolute() else REPO_ROOT / path
        if not self.dir.is_dir():
            raise SystemExit(f"Dossier de thème introuvable : {self.dir}")
        self.name = self.dir.name
        self.config = dict(DEFAULT_CONFIG)
        cfg_file = self.dir / "config.json"
        if cfg_file.exists():
            self.config.update(json.loads(cfg_file.read_text(encoding="utf-8")))
        self.categories = self.config["categories"]
        self.sources_file = self.dir / "sources.txt"
        self.state_file = self.dir / "deja_envoyes.json"
        self.archive_dir = REPO_ROOT / "docs" / self.name

    @property
    def pages_url(self):
        url = os.environ.get("PAGES_URL", "").strip()
        if not url:
            repo = os.environ.get("GITHUB_REPOSITORY", "")
            if "/" in repo:
                owner, name = repo.split("/", 1)
                url = f"https://{owner.lower()}.github.io/{name}/"
        return f"{url.rstrip('/')}/{self.name}/" if url else ""

    def archive_path(self, day):
        return self.archive_dir / f"{day:%Y-%m-%d}.html"


# ---------------------------------------------------------------- sources

def load_sources(theme):
    sources = []
    for n, line in enumerate(theme.sources_file.read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "|" not in line:
            log(f"  ! ligne {n} ignorée (format attendu : categorie | url)")
            continue
        parts = [p.strip() for p in line.split("|")]
        cat, url = parts[0], parts[1]
        prio = len(parts) > 2 and parts[2].lower() in ("prioritaire", "fiable")
        if cat not in theme.categories:
            log(f"  ! ligne {n} : catégorie « {cat} » inconnue ({', '.join(theme.categories)})")
            continue
        sources.append((cat, url, prio))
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
        date_ = _parse_date(_child_text(e, "pubdate", "published", "updated", "date"))
        summary = _clean(_child_text(e, "description", "summary", "content", "encoded"))
        source = _child_text(e, "source") or feed_title
        if title and link:
            items.append({"categorie": category, "titre": title, "lien": link,
                          "date": date_, "resume": summary,
                          "source": _clean(source, 80)})
    return items


_last_call = {}
_refused = set()  # sites qui ont tout refusé : un seul nouvel essai ensuite


def fetch(url, timeout=20, retries=3):
    """Télécharge un flux. Google Actualités limite les appels en rafale depuis les serveurs
    GitHub : on espace les appels vers un même site et on réessaie après un refus (429, 5xx)."""
    host = urllib.parse.urlsplit(url).netloc
    if host in _refused:
        retries = min(retries, 1)
    for attempt in range(retries + 1):
        wait = FEED_PAUSE - (time.monotonic() - _last_call.get(host, -1e9))
        if wait > 0:
            time.sleep(wait)
        _last_call[host] = time.monotonic()
        req = urllib.request.Request(url, headers={
            "User-Agent": USER_AGENT, "Accept-Language": "fr-FR,fr;q=0.9"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as exc:
            if attempt < retries and (exc.code == 429 or exc.code >= 500):
                delay = RETRY_DELAYS[min(attempt, len(RETRY_DELAYS) - 1)]
                log(f"  … refus HTTP {exc.code}, nouvel essai dans {delay} s")
                time.sleep(delay)
                continue
            if exc.code == 429 or exc.code >= 500:
                _refused.add(host)
            raise


def title_key(title):
    return "t:" + re.sub(r"\W+", "", title.lower().split(" - ")[0])[:80]


def media_name(item):
    """Nom du média : après le dernier « - » du titre (Google Actualités), sinon le flux."""
    t = item["titre"]
    return t.rsplit(" - ", 1)[-1].strip() if " - " in t else item["source"]


def is_excluded(item, exclusions):
    medias = [m.lower() for m in exclusions.get("medias", [])]
    mots = [m.lower() for m in exclusions.get("mots", [])]
    media = media_name(item).lower()
    if any(m == media or m in item["lien"].lower() for m in medias):
        return True
    text = f"{item['titre']} {item['resume']}".lower()
    return any(re.search(rf"\b{re.escape(m)}\b", text) for m in mots)


def collect(sources, hours_back, already_sent, exclusions=None):
    since = datetime.now(timezone.utc) - timedelta(hours=hours_back)
    seen_links, seen_titles, out = set(already_sent), set(already_sent), []
    excluded = failed = 0
    for cat, url, prio in sources:
        try:
            items = parse_feed(fetch(url), cat, url)
        except Exception as exc:  # un flux en panne ne bloque pas les autres
            code = getattr(exc, "code", "")
            log(f"  ! flux ignoré ({exc.__class__.__name__}{' ' + str(code) if code else ''}) : {url}")
            failed += 1
            continue
        kept = 0
        for it in items:
            if it["date"] and it["date"] < since:
                continue
            if exclusions and is_excluded(it, exclusions):
                excluded += 1
                continue
            it["prioritaire"] = prio
            key = title_key(it["titre"])
            if it["lien"] in seen_links or key in seen_titles:
                continue
            seen_links.add(it["lien"])
            seen_titles.add(key)
            out.append(it)
            kept += 1
            if kept >= MAX_PER_FEED:
                break
        log(f"  {kept:2d} article(s){' [prioritaire]' if prio else ''} : {url}")
    if excluded:
        log(f"  {excluded} article(s) écarté(s) par les exclusions de config.json")
    if sources and failed == len(sources):
        # Aucun flux lisible : on n'envoie pas une édition vide. L'échec déclenche l'alerte
        # par e-mail et, en lancement automatique, le lancement suivant réessaie.
        raise SystemExit("Aucun flux n'a pu être lu : pas d'envoi (nouvel essai au prochain lancement)")
    if failed > len(sources) // 2:
        log(f"  ! attention : {failed} flux sur {len(sources)} n'ont pas pu être lus")
    out.sort(key=lambda i: i["date"] or since, reverse=True)
    return out[:MAX_ITEMS_TOTAL]


# ---------------------------------------------------------------- édition du jour

def is_weekly(theme):
    return str(theme.config.get("frequence", "")).lower().startswith("hebdo")


def edition_kind(theme, day):
    """'normale', 'courte' (week-end), 'lundi' (récap de la semaine) ou 'hebdo'."""
    if is_weekly(theme):
        return "hebdo"
    if day.weekday() >= 5 and theme.config["week_end"] == "courte":
        return "courte"
    if day.weekday() == 0 and theme.config["recap_lundi"]:
        return "lundi"
    return "normale"


def week_recap(theme, day):
    """Texte des éditions des 7 derniers jours (pour « La semaine en bref »)."""
    parts = []
    for n in range(7, 0, -1):
        d = day - timedelta(days=n)
        f = theme.archive_path(d)
        if f.exists():
            body = f.read_text(encoding="utf-8")
            body = re.sub(r"(?s).*?<h1[^>]*>.*?</h1>", "", body, count=1)
            body = re.sub(r"(?s)<style.*?</style>", "", body)
            text = re.sub(r"\s*\(https?://[^)]+\)", "", html_to_text(body))
            text = re.sub(r"(?s)Généré automatiquement.*", "", text).strip()
            parts.append(f"--- {date_fr(d)} ---\n{text}")
    return "\n\n".join(parts)[-RECAP_MAX_CHARS:]


def recent_topics(theme, day, days=3, limit=40):
    """Titres (en gras) des éditions des derniers jours, pour éviter les redites."""
    topics = []
    for n in range(1, days + 1):
        f = theme.archive_path(day - timedelta(days=n))
        if not f.exists():
            continue
        for t in re.findall(r"<strong[^>]*>(.*?)</strong>", f.read_text(encoding="utf-8"), re.S):
            t = _clean(t, 150).strip(" :.")
            if len(t) > 3 and t not in topics:
                topics.append(t)
    return topics[:limit]


# ---------------------------------------------------------------- rédaction

PROMPT = """Tu es le rédacteur de la newsletter {periodicite} « {titre} » sur {sujet},
pour {lecteur}.

Voici les articles publiés récemment (JSON). Chaque article a une catégorie : {cats}.
{articles}
{recap_block}{deja_block}
Rédige la newsletter {du_quand}, en français, lisible en {duree}, avec ces rubriques :
{rubriques}

Règles strictes :
- Utilise UNIQUEMENT les articles fournis. N'invente aucun fait, chiffre, date ni lien.
- Chaque item : {format_item}, puis un lien
  « Lire l'article » et le nom de la source.
- Les liens : chaque article a un identifiant court (champ "id", par exemple A7). Dans href, mets
  UNIQUEMENT cet identifiant, exactement : <a href="A7">Lire l'article</a>. Jamais d'adresse web.
- Ne reprends pas un sujet déjà traité dans les éditions précédentes (liste ci-dessus), sauf s'il y a
  un fait vraiment nouveau : dans ce cas, dis en une phrase ce qui a changé.
- Les articles marqués "source_reconnue" viennent de sources sûres : à importance égale, préfère-les.
  Méfie-toi d'une source inconnue qui annonce un fait spectaculaire que rien d'autre ne confirme.
- Choisis les articles les plus importants ; regroupe les doublons ; ignore ceux sans rapport
  avec {sujet}.
- Si une rubrique n'a aucun article pertinent, écris simplement « Rien de marquant {periode}. »
- Paraphrase, pas de longues citations.
{consignes}
Format de sortie : uniquement un fragment HTML (pas de <html>, <head> ni <body>, pas de ``` ),
avec <h2> pour les rubriques, <p>, <ul>/<li>, <strong> et <a href="...">. Pas de CSS, pas de titre principal.
"""


def build_prompt(theme, items, date_txt, kind, recap, deja=()):
    if kind == "courte":
        rubriques = list(theme.config["rubriques_week_end"]) or [
                     "« L'essentiel » : 2 phrases maximum.",
                     "« À retenir ce week-end » : 3 à 4 items au total, les plus importants, "
                     "toutes catégories confondues."]
        duree = "1 à 2 minutes (édition du week-end)"
    else:
        rubriques = list(theme.config["rubriques"])
        duree = theme.config.get("duree") or ("5 à 8 minutes" if kind == "hebdo" else "3 à 5 minutes")
    recap_block = ""
    if kind == "lundi" and recap:
        rubriques.append("« La semaine en bref » : 3 à 5 puces qui résument la semaine écoulée, "
                         "d'après les éditions précédentes fournies. Pas de lien dans cette rubrique.")
        recap_block = ("\nVoici le texte des éditions de la semaine écoulée (pour la rubrique "
                       "« La semaine en bref » uniquement) :\n" + recap + "\n")
    deja_block = ""
    if deja:
        deja_block = ("\nSujets déjà traités dans les éditions des jours précédents (à ne pas répéter) :\n"
                      + "\n".join(f"- {t}" for t in deja) + "\n")
    consignes = list(theme.config["consignes"])
    if theme.config["personnalites"]:
        consignes.append("Personnalités suivies (liste fermée, avec leur fonction actuelle) : "
                         + " ; ".join(theme.config["personnalites"]) + ".")
    return PROMPT.format(
        consignes="".join(f"- {c}\n" for c in consignes),
        format_item=theme.config["format_item"],
        titre=theme.config["titre"], sujet=theme.config["sujet"],
        lecteur=theme.config["lecteur"], cats=", ".join(theme.categories),
        articles=articles_for_prompt(items), recap_block=recap_block, deja_block=deja_block,
        du_quand=(f"de la semaine (édition du {date_txt})" if kind == "hebdo" else f"du {date_txt}"),
        periodicite="hebdomadaire" if kind == "hebdo" else "quotidienne",
        periode="cette semaine" if kind == "hebdo" else "aujourd'hui", duree=duree,
        rubriques="\n".join(f"{n}. {r}" for n, r in enumerate(rubriques, 1)))


def articles_for_prompt(items):
    # Gemini reçoit un identifiant court (A1, A2…) au lieu de l'adresse : recopier une
    # adresse de 400 caractères produit des liens cassés. Les vraies adresses sont remises
    # ensuite par resolve_links().
    out = []
    for n, i in enumerate(items, 1):
        d = {"id": f"A{n}", "categorie": i["categorie"], "titre": i["titre"], "source": i["source"],
             "date": i["date"].astimezone(PARIS).strftime("%d/%m %H:%M") if i["date"] else "",
             "resume": i["resume"]}
        if i.get("prioritaire"):
            d["source_reconnue"] = True
        out.append(d)
    return json.dumps(out, ensure_ascii=False, indent=1)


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


LAST_RETRY_HOUR = 13  # à partir de cette heure (Paris), la liste de secours part quand même
GEMINI_TIMEOUT = int(os.environ.get("GEMINI_TIMEOUT", "180"))  # secondes par essai
GEMINI_ROUNDS = (0, 90, 240)  # attente avant chaque tour de tous les modèles (Gemini saturé)


BUSY_RETRY_WAIT = 30  # secondes avant le 2e essai du modèle préféré quand il est saturé
MODELE_UTILISE = ""   # modèle qui a rédigé l'édition (affiché en bas de l'e-mail)


def model_note():
    return f" Rédigé par {html.escape(MODELE_UTILISE)}." if MODELE_UTILISE else ""


def call_gemini(prompt, api_key):
    global MODELE_UTILISE
    models = [m for m in [os.environ.get("GEMINI_MODEL", "").strip(),
                          "gemini-helium", "gemini-3.5-flash", "gemini-3.1-flash-lite",
                          "gemini-flash-latest"] if m]
    body = json.dumps({"contents": [{"parts": [{"text": prompt}]}],
                       "generationConfig": {"temperature": 0.4}}).encode()
    last_error = None
    for n, pause in enumerate(GEMINI_ROUNDS, 1):
        if pause:
            log(f"  … Gemini indisponible, nouveau tour dans {pause} s ({n}/{len(GEMINI_ROUNDS)})")
            time.sleep(pause)
        order = list(dict.fromkeys(models))
        busy = False
        for k, model in enumerate(order[:1] + order):
            if k == 1:  # 2e essai du modèle préféré, seulement s'il a répondu « saturé »
                if not busy:
                    continue
                time.sleep(BUSY_RETRY_WAIT)
            req = urllib.request.Request(
                f"{GEMINI_URL}/{model}:generateContent", data=body, method="POST",
                headers={"Content-Type": "application/json", "x-goog-api-key": api_key})
            try:
                with urllib.request.urlopen(req, timeout=GEMINI_TIMEOUT) as r:
                    data = json.loads(r.read())
                text = "".join(p.get("text", "") for p in
                               data["candidates"][0]["content"]["parts"])
                text = re.sub(r"^\s*```(?:html)?\s*|\s*```\s*$", "", text.strip())
                if text:
                    log(f"  rédigé par {model}")
                    MODELE_UTILISE = model
                    return text
                last_error = f"{model} : réponse vide"
            except urllib.error.HTTPError as exc:
                last_error = f"{model} : HTTP {exc.code} {exc.read()[:200]!r}"
                busy = exc.code in (429, 503)
                if exc.code == 404:  # modèle retiré : inutile de le réessayer
                    models = [m for m in models if m != model]
            except Exception as exc:
                last_error = f"{model} : {exc!r}"
            log(f"  ! Gemini a échoué ({last_error})")
    raise RuntimeError(last_error or "Gemini indisponible")


def simple_digest(theme, items):
    """Liste de secours. Renvoie (fragment, articles listés)."""
    listed = []
    parts = ['<p><em>Résumé automatique indisponible aujourd\'hui : voici la liste des articles.</em></p>']
    for cat, label in theme.categories.items():
        sel = [i for i in items if i["categorie"] == cat][:10]
        parts.append(f"<h2>{html.escape(label)}</h2>")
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


def wrap_html(title, date_txt, body, archives_url="", layout="", subtitle="", tags=()):
    if layout == "magazine":
        return wrap_magazine(title, date_txt, body, archives_url, subtitle, tags)
    if layout == "mobile":
        return wrap_mobile(title, date_txt, body, archives_url, subtitle)
    archives = (f' Toutes les éditions : <a href="{html.escape(archives_url, quote=True)}">'
                f'{html.escape(archives_url)}</a>' if archives_url else "")
    return f"""<!DOCTYPE html>
<html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow, noarchive">
<title>{html.escape(title)} — {html.escape(date_txt)}</title></head>
<body style="margin:0;padding:0;background:#f4f4f6;">
<div style="max-width:640px;margin:0 auto;padding:24px 20px;background:#ffffff;
font-family:Georgia,'Times New Roman',serif;color:#1d1d1f;line-height:1.55;font-size:16px;">
<div style="font-family:Arial,sans-serif;font-size:12px;letter-spacing:1px;text-transform:uppercase;color:#6b6b74;">{html.escape(date_txt)}</div>
<h1 style="font-family:Arial,sans-serif;font-size:26px;margin:4px 0 20px;">{html.escape(title)}</h1>
<style>h2{{font-family:Arial,sans-serif;font-size:18px;border-top:1px solid #e3e3e8;padding-top:16px;margin-top:24px}} a{{color:#1a5fb4}}</style>
{body}
<p style="font-family:Arial,sans-serif;font-size:12px;color:#8a8a92;margin-top:32px;">
Généré automatiquement à partir de flux RSS. Vérifiez les informations importantes à la source.{model_note()}{archives}</p>
</div></body></html>"""



# ---------------------------------------------------------------- mise en page « magazine »
# Styles en ligne et tableaux : c'est ce qu'Outlook et Gmail affichent le plus fidèlement.

SANS = "font-family:'Segoe UI',Helvetica,Arial,sans-serif;"
SECTION_STYLES = [  # (mots repérés dans le titre de rubrique, couleur, fond)
    (("obligatoire", "à faire", "🔴"), "#c62828", "#fdf1f1"),
    (("anticiper", "🟠"), "#e07800", "#fff6ea"),
    (("bon à savoir", "🟢"), "#2e7d32", "#f0f8f0"),
    (("calendrier", "échéance"), "#1565c0", "#eef4fc"),
    (("vérifier",), "#6a1b9a", "#f6effa"),
    (("essentiel",), "#16324f", "#eef2f7"),
]
TAG_COLORS = {"RH": "#16324f", "RH ESAT": "#00796b", "RH MUTUELLE": "#ad1457", "RH ACI": "#ef6c00"}


def _section_style(heading):
    low = heading.lower()
    for keys, color, bg in SECTION_STYLES:
        if any(k in low for k in keys):
            return color, bg
    return "#16324f", "#f5f6f8"


def _tag(m):
    label = m.group(1).strip()
    color = TAG_COLORS.get(label.upper(), "#455a64")
    return (f'<span style="display:inline-block;{SANS}font-size:11px;font-weight:700;letter-spacing:.5px;'
            f'text-transform:uppercase;color:#ffffff;background:{color};border-radius:10px;'
            f'padding:2px 9px;margin-right:6px;vertical-align:1px;">{html.escape(label)}</span>')


def style_magazine(body):
    """Découpe le fragment de Gemini en rubriques et les met en forme (cartes colorées)."""
    body = re.sub(r"\[(RH(?:\s+(?:ESAT|Mutuelle|ACI))?)\]", _tag, body, flags=re.I)
    body = re.sub(r"<ul[^>]*>", '<ul style="margin:0;padding:0 0 0 18px;">', body)
    body = re.sub(r"<li[^>]*>", '<li style="margin:0 0 16px;padding:0 0 0 2px;">', body)
    body = re.sub(r"<p[^>]*>", '<p style="margin:0 0 12px;">', body)
    body = re.sub(r"<strong[^>]*>", '<strong style="color:#16324f;">', body)
    body = re.sub(r'<a href="([^"]+)"[^>]*>(.*?)</a>',
                  r'<a href="\1" style="color:#1565c0;font-weight:600;text-decoration:none;'
                  r'border-bottom:1px solid #b6cdee;">\2&nbsp;→</a>', body, flags=re.S)
    parts = re.split(r"<h2[^>]*>(.*?)</h2>", body, flags=re.S)
    out = [parts[0]] if parts[0].strip() else []
    for heading, content in zip(parts[1::2], parts[2::2]):
        color, bg = _section_style(html.unescape(re.sub(r"<[^>]+>", "", heading)))
        out.append(f"""<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="margin:0 0 22px;">
<tr><td style="background:{bg};border-left:5px solid {color};border-radius:6px;padding:20px 22px;">
<h2 style="{SANS}font-size:19px;line-height:1.3;color:{color};margin:0 0 14px;">{heading}</h2>
<div style="{SANS}font-size:15px;line-height:1.65;color:#2b2b30;">{content.strip()}</div>
</td></tr></table>""")
    return "\n".join(out)


def wrap_magazine(title, date_txt, body, archives_url="", subtitle="", tags=()):
    chips = "".join(
        f'<span style="display:inline-block;{SANS}font-size:11px;font-weight:700;letter-spacing:.5px;'
        f'text-transform:uppercase;color:#16324f;background:#ffffff;border-radius:10px;padding:3px 10px;'
        f'margin:0 6px 6px 0;">{html.escape(t)}</span>' for t in tags)
    archives = (f'<br><a href="{html.escape(archives_url, quote=True)}" style="color:#6b7a8c;">'
                f'Toutes les éditions</a>' if archives_url else "")
    return f"""<!DOCTYPE html>
<html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow, noarchive">
<title>{html.escape(title)} — {html.escape(date_txt)}</title></head>
<body style="margin:0;padding:0;background:#e9edf2;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background:#e9edf2;">
<tr><td align="center" style="padding:24px 12px;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="max-width:660px;">
<tr><td style="background:#16324f;border-radius:10px 10px 0 0;padding:30px 28px 24px;">
<div style="{SANS}font-size:12px;letter-spacing:2px;text-transform:uppercase;color:#9fb6d1;">{html.escape(subtitle or date_txt)}</div>
<h1 style="{SANS}font-size:30px;line-height:1.2;color:#ffffff;margin:6px 0 16px;">{html.escape(title)}</h1>
{chips}
</td></tr>
<tr><td style="background:#ffffff;padding:26px 22px 8px;border-radius:0 0 10px 10px;">
{style_magazine(body)}
</td></tr>
<tr><td style="padding:18px 10px;{SANS}font-size:12px;line-height:1.6;color:#6b7a8c;text-align:center;">
Généré automatiquement à partir de flux d'actualité. Vérifiez les informations importantes à la source.{model_note()}{archives}
</td></tr>
</table></td></tr></table></body></html>"""


# ---------------------------------------------------------------- mise en page « mobile »
# Pensée pour le téléphone : une carte par info, un titre, une phrase, un lien.

INK, GREY, PAPER = "#14213d", "#5d6678", "#f1f3f7"
MOBILE_STYLES = [  # (mots repérés dans le titre de rubrique, genre, couleur, fond clair, pictogramme)
    (("essentiel",), "essentiel", "#ffc93c", "#22335c", ""),
    (("ils ont dit",), "voix", "#0f766e", "#dff3ef", "💬"),
    (("modèle", "outil"), "infos", "#1d5fd1", "#e3edfd", "🧰"),
    (("tester",), "tester", "#14213d", "#ffd45e", "👉"),
    (("semaine en bref",), "liste", "#14213d", "#e6e9f0", ""),
]
_EMOJI = re.compile(r"^\s*([\u2190-\u2bff\U0001F000-\U0001FAFF][\u2190-\u2bff\U0001F000-\U0001FAFF\ufe0f\u200d]*)\s*")


def _plain(fragment):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", fragment or ""))).strip()


def _mobile_style(heading):
    low = heading.lower().replace("’", "'")
    for keys, genre, color, bg, picto in MOBILE_STYLES:
        if any(k in low for k in keys):
            return genre, color, bg, picto
    return "infos", "#d9431f", "#fdeae4", "📰"


def parse_item(fragment):
    """Découpe un item de Gemini : pictogramme, titre, phrase, lien, source.

    Accepte les variantes habituelles (« <strong>Titre</strong>. Texte <a>Lire</a> — Source »,
    « (Source) », lien sans titre en gras…). Tout ce qui n'est pas reconnu reste dans le texte.
    """
    links = list(_A_TAG.finditer(fragment))
    link, source, before = "", "", fragment
    if links:
        last = links[-1]
        link = html.unescape(last.group(1))
        before, source = fragment[:last.start()], _plain(fragment[last.end():])
        source = re.sub(r"^[\s—–\-(:,.]+", "", source).strip()
        if source.endswith(")") and source.count("(") < source.count(")"):
            source = source[:-1]
        source = re.sub(r"\s+[–|]\s+[^,]+", "", source).rstrip(" .")  # « Média – Rubrique » → « Média »
    m = re.search(r"<(strong|b)\b[^>]*>(.*?)</\1>", before, re.S | re.I)
    if m:
        lead, title = _plain(before[:m.start()]), _plain(m.group(2))
        text = _plain(before[m.end():])
        if lead and not _EMOJI.fullmatch(lead):
            text = f"{lead} {text}"
        elif lead:
            title = f"{lead} {title}"
    elif links and not _plain(before):  # liste de secours : le lien est le titre
        title, text = _plain(links[-1].group(2)), ""
    else:
        title, text = "", _plain(before)
    text = re.sub(r"^[\s.:—–-]+", "", text)
    text = re.sub(r"[\s(—–-]+$", "", text)
    emoji = _EMOJI.match(title)
    if emoji:
        title = title[emoji.end():]
    return {"picto": emoji.group(1) if emoji else "", "titre": title.strip().rstrip(":. "),
            "texte": text, "lien": link, "source": source}


def _items(content):
    found = re.findall(r"<li\b[^>]*>(.*?)</li>", content, re.S | re.I)
    if not found:
        found = [p for p in re.findall(r"<p\b[^>]*>(.*?)</p>", content, re.S | re.I) if _plain(p)]
    return [parse_item(f) for f in found]


def _esc(text):
    text = re.sub(r" ([:;?!»])", "\u00a0\\1", text).replace("« ", "«\u00a0")  # pas de « : » seul en début de ligne
    return html.escape(text, quote=True)


def _card(inner, bg="#ffffff", pad="16px"):
    return (f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" '
            f'style="margin:0 0 10px;"><tr><td bgcolor="{bg}" style="background:{bg};border-radius:14px;'
            f'padding:{pad};">{inner}</td></tr></table>')


def _row(left, right, gap=12):
    return (f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"><tr>'
            f'<td width="40" valign="top" style="width:40px;padding-right:{gap}px;">{left}</td>'
            f'<td valign="top">{right}</td></tr></table>')


def _badge(text, color, bg, radius, size):
    return (f'<table role="presentation" cellpadding="0" cellspacing="0" border="0"><tr>'
            f'<td width="40" height="40" align="center" valign="middle" bgcolor="{bg}" style="width:40px;'
            f'height:40px;background:{bg};border-radius:{radius}px;{SANS}font-size:{size}px;font-weight:700;'
            f'color:{color};line-height:1;">{_esc(text)}</td></tr></table>')


def _title(it, size=17, color=INK):
    label = f'<strong style="font-weight:700;color:{color};">{_esc(it["titre"])}</strong>'
    if it["lien"]:
        label = f'<a href="{_esc(it["lien"])}" style="color:{color};text-decoration:none;">{label}</a>'
    return f'<div style="{SANS}font-size:{size}px;line-height:1.3;color:{color};">{label}</div>'


def _text(text, color="#3a4356", size=15):
    return (f'<div style="{SANS}font-size:{size}px;line-height:1.5;color:{color};padding-top:5px;">'
            f'{_esc(text)}</div>' if text else "")


def _foot(it, color):
    if not it["lien"]:
        return ""
    source = f'<span style="color:{GREY};">{_esc(it["source"])} &nbsp;·&nbsp; </span>' if it["source"] else ""
    return (f'<div style="{SANS}font-size:13px;line-height:1.4;padding-top:9px;">{source}'
            f'<a href="{_esc(it["lien"])}" style="color:{color};font-weight:700;text-decoration:none;'
            f'white-space:nowrap;">Lire&nbsp;→</a></div>')


def _initials(name):
    words = [w for w in re.split(r"[\s-]+", name) if w[:1].isalpha()]
    return (words[0][0] + words[-1][0]).upper() if len(words) > 1 else name[:2].upper()


def _mobile_section(heading, content):
    genre, color, bg, picto = _mobile_style(heading)
    items = [i for i in _items(content) if i["titre"] or i["texte"]]
    head = (f'<h2 style="{SANS}font-size:21px;line-height:1.25;font-weight:800;color:{color};'
            f'margin:26px 4px 12px;">{_esc(heading)}</h2>')
    if not items:
        rest = _plain(content)
        return head + _card(_text(rest)) if rest else ""

    if genre == "essentiel":
        rows = "".join(
            f'<tr><td width="26" valign="top" style="width:26px;{SANS}font-size:19px;line-height:1.4;'
            f'font-weight:800;color:{color};padding:0 0 12px;">{n}</td><td valign="top" style="{SANS}'
            f'font-size:17px;line-height:1.45;color:#ffffff;padding:0 0 12px;">'
            f'{_esc(" : ".join(x for x in (i["titre"], i["texte"]) if x))}</td></tr>'
            for n, i in enumerate(items, 1))
        if len(items) == 1:  # paragraphe unique : pas de numéro
            rows = (f'<tr><td style="{SANS}font-size:16px;line-height:1.5;color:#ffffff;padding:0 0 12px;">'
                    f'{_esc(items[0]["texte"] or items[0]["titre"])}</td></tr>')
        return _card(f'<h2 style="{SANS}font-size:15px;font-weight:700;color:{color};margin:0 0 12px;">'
                     f'{_esc(heading)}</h2><table role="presentation" width="100%" cellpadding="0" '
                     f'cellspacing="0" border="0">{rows}</table>', INK, "20px 18px 8px")

    if genre == "tester":
        inner = f'<h2 style="{SANS}font-size:15px;font-weight:700;color:{INK};margin:0 0 6px;">{_esc(heading)}</h2>'
        for it in items:
            inner += (_title(it, 20) if it["titre"] else "") + _text(it["texte"], INK, 16)
            if it["lien"]:
                src = (f'<div style="{SANS}font-size:13px;color:{INK};padding-top:10px;">{_esc(it["source"])}</div>'
                       if it["source"] else "")
                inner += (f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" '
                          f'style="margin-top:14px;"><tr><td bgcolor="{INK}" style="background:{INK};'
                          f'border-radius:22px;"><a href="{_esc(it["lien"])}" style="display:inline-block;'
                          f'{SANS}font-size:15px;font-weight:700;color:#ffffff;text-decoration:none;'
                          f'padding:12px 22px;">Voir&nbsp;comment&nbsp;→</a></td></tr></table>{src}')
        return '<div style="height:16px;line-height:16px;">&nbsp;</div>' + _card(inner, bg, "20px 18px")

    if genre == "liste" or not any(i["lien"] or i["titre"] for i in items):
        lines = "".join(f'<div style="{SANS}font-size:15px;line-height:1.5;color:#3a4356;padding:'
                        f'{"0" if n == 0 else "10px"} 0 0;">{_esc(" : ".join(x for x in (i["titre"], i["texte"]) if x))}'
                        f'</div>' for n, i in enumerate(items))
        return head + _card(lines)

    if genre == "voix":
        cells = []
        for n, it in enumerate(items):
            m = re.match(r"(.+?)\s*\((.+)\)$", it["titre"])
            name, role = (m.group(1), m.group(2)) if m else (it["titre"], "")
            who = _title({**it, "titre": name}, 16)
            if role:
                who += f'<div style="{SANS}font-size:13px;line-height:1.35;color:{GREY};">{_esc(role)}</div>'
            line = "" if n == 0 else "border-top:1px solid #e6e9f0;"
            cells.append(f'<tr><td style="{line}padding:{"0" if n == 0 else "14px"} 0 14px;">'
                         + _row(_badge(_initials(name), color, bg, 20, 14),
                                who + _text(it["texte"], INK, 16) + _foot(it, color)) + "</td></tr>")
        return head + _card('<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
                            f'border="0">{"".join(cells)}</table>', "#ffffff", "16px 16px 2px")

    cards = []
    for it in items:
        body = (_title(it) if it["titre"] else "") + _text(it["texte"]) + _foot(it, color)
        cards.append(_card(_row(_badge(it["picto"] or picto, color, bg, 11, 20), body)))
    return head + "".join(cards)


def _sections(body):
    parts = re.split(r"<h2[^>]*>(.*?)</h2>", body, flags=re.S)
    return parts[0], [(_plain(h), c) for h, c in zip(parts[1::2], parts[2::2])]


def headline(body):
    """Titre de la première info de l'édition (pour l'objet de l'e-mail)."""
    for heading, content in _sections(body)[1]:
        if _mobile_style(heading)[0] == "infos":
            for it in _items(content):
                if it["titre"] and it["lien"]:
                    return it["titre"]
    return ""


def wrap_mobile(title, date_txt, body, archives_url="", subtitle=""):
    intro, sections = _sections(body)
    html_sections = (_card(_text(_plain(intro))) if _plain(intro) else "") + "\n".join(
        _mobile_section(h, c) for h, c in sections)
    n = sum(1 for h, c in sections if _mobile_style(h)[0] in ("infos", "voix")
            for i in _items(c) if i["lien"])
    minutes = max(1, round(len(_plain(re.sub(r"</?(?:li|p|h2)\b[^>]*>", " ", body)).split()) / 220))
    facts = (f"{n} info{'s' if n > 1 else ''}, " if n else "") + f"{minutes} min de lecture"
    # Aperçu affiché par le téléphone sous l'objet : le début de « L'essentiel »
    first = next((c for h, c in sections if _mobile_style(h)[0] == "essentiel"), intro)
    preview = " · ".join(" : ".join(x for x in (i["titre"], i["texte"]) if x) for i in _items(first))[:180]
    archives = (f'<br><a href="{_esc(archives_url)}" style="color:{GREY};">Toutes les éditions</a>'
                if archives_url else "")
    return f"""<!DOCTYPE html>
<html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow, noarchive">
<title>{_esc(title)} — {_esc(date_txt)}</title></head>
<body style="margin:0;padding:0;background:{PAPER};">
<div style="display:none;max-height:0;overflow:hidden;opacity:0;color:{PAPER};font-size:1px;line-height:1px;">{_esc(preview)}{"&nbsp;&zwnj;" * 60}</div>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" bgcolor="{PAPER}" style="background:{PAPER};">
<tr><td align="center" style="padding:20px 10px 28px;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="max-width:560px;text-align:left;">
<tr><td>
<div style="padding:0 4px 16px;">
<h1 style="{SANS}font-size:34px;line-height:1.1;font-weight:800;letter-spacing:-.5px;color:{INK};margin:0;">{_esc(title)}</h1>
<div style="{SANS}font-size:14px;line-height:1.5;color:{GREY};padding-top:4px;">{_esc((subtitle or date_txt)[:1].upper() + (subtitle or date_txt)[1:])}. {facts}</div>
</div>
{html_sections}
<div style="{SANS}font-size:12px;line-height:1.6;color:{GREY};text-align:center;padding:18px 10px 0;">
Généré automatiquement à partir de flux d'actualité. Vérifiez les informations importantes à la source.{model_note()}{archives}</div>
</td></tr></table></td></tr></table></body></html>"""


def write_index(theme):
    """docs/<thème>/index.html : la liste de toutes les éditions."""
    files = sorted((f for f in theme.archive_dir.glob("????-??-??.html")), reverse=True)
    rows = []
    for f in files:
        try:
            d = date.fromisoformat(f.stem)
        except ValueError:
            continue
        rows.append(f'<li><a href="{f.name}">{date_fr(d).capitalize()}</a></li>')
    title = html.escape(theme.config["titre"])
    (theme.archive_dir / "index.html").write_text(f"""<!DOCTYPE html>
<html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow, noarchive">
<title>{title} — toutes les éditions</title>
<style>body{{margin:0;background:#f4f4f6;font-family:Arial,sans-serif;color:#1d1d1f}}
main{{max-width:640px;margin:0 auto;padding:24px 20px;background:#fff;min-height:100vh}}
h1{{font-size:26px;margin:0 0 4px}} p{{color:#6b6b74;margin:0 0 20px}}
ul{{list-style:none;padding:0;margin:0}} li{{border-top:1px solid #e3e3e8}}
a{{display:block;padding:14px 4px;color:#1a5fb4;text-decoration:none;font-size:17px}}</style>
</head><body><main><h1>{title}</h1><p>{len(rows)} édition(s)</p>
<ul>
{chr(10).join(rows)}
</ul></main></body></html>""", encoding="utf-8")


def html_to_text(fragment):
    t = re.sub(r'<a [^>]*href="([^"]+)"[^>]*>(.*?)</a>', r"\2 (\1)", fragment, flags=re.S)
    t = re.sub(r"<h2[^>]*>(.*?)</h2>", r"\n\n== \1 ==\n", t, flags=re.S)
    t = re.sub(r"<li[^>]*>", "\n- ", t)
    t = re.sub(r"</(?:p|div|td)>|<br\s*/?>", "\n", t)
    t = html.unescape(re.sub(r"<[^>]+>", "", t))
    return re.sub(r"\n{3,}", "\n\n", t).strip()


# ---------------------------------------------------------------- envoi

def split_addresses(text):
    """Adresses séparées par des virgules, points-virgules, espaces ou retours à la ligne."""
    return [a.strip("<>") for a in re.split(r"[,;\s]+", text or "") if "@" in a]


def send_mail(sender_name, subject, html_body, text_body):
    user = os.environ["GMAIL_USER"].strip()
    password = os.environ["GMAIL_APP_PASSWORD"].replace(" ", "").strip()
    to = split_addresses(os.environ.get("MAIL_TO", "")) or [user]
    # Copie cachée : absente des en-têtes (personne ne la voit) et jamais écrite dans le journal
    bcc = split_addresses(os.environ.get("MAIL_BCC", ""))
    host = os.environ.get("SMTP_HOST", "smtp.gmail.com")
    port = int(os.environ.get("SMTP_PORT", "465"))

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = email.utils.formataddr((sender_name, user))
    msg["To"] = ", ".join(to)
    msg["Date"] = email.utils.formatdate(localtime=True)
    msg.attach(MIMEText(text_body, "plain", "utf-8"))
    msg.attach(MIMEText(html_body, "html", "utf-8"))

    if port == 465:
        with smtplib.SMTP_SSL(host, port, context=ssl.create_default_context(), timeout=60) as s:
            s.login(user, password)
            refused = s.sendmail(user, to + bcc, msg.as_string())
    else:
        with smtplib.SMTP(host, port, timeout=60) as s:
            if s.has_extn("starttls"):
                s.starttls(context=ssl.create_default_context())
            if password:
                s.login(user, password)
            refused = s.sendmail(user, to + bcc, msg.as_string())
    log(f"  e-mail envoyé à {', '.join(to)}" + (f" + {len(bcc)} en copie cachée" if bcc else ""))
    if refused:
        # Adresses refusées par le serveur : on le signale sans écrire les adresses cachées
        details = [f"{a if a in to else 'copie cachée'} ({code})" for a, (code, _) in refused.items()]
        raise RuntimeError("Adresse(s) refusée(s) par le serveur d'envoi : " + ", ".join(details))


# ---------------------------------------------------------------- état

def load_state(theme):
    try:
        data = json.loads(theme.state_file.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save_state(theme, state, new_keys, today):
    limit = (today - timedelta(days=10)).isoformat()
    state = {k: v for k, v in state.items() if v >= limit}
    for key in new_keys:
        state[key] = today.isoformat()
    theme.state_file.write_text(json.dumps(state, indent=1, sort_keys=True), encoding="utf-8")


# ---------------------------------------------------------------- main

def _flag(name):
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "oui")


def main(argv):
    global MAX_PER_FEED, MAX_ITEMS_TOTAL
    if len(argv) < 2:
        raise SystemExit("Usage : python newsletter/newsletter.py <dossier-du-thème>")
    theme = Theme(argv[1])
    now = datetime.now(PARIS)
    today = now.date()
    title = theme.config["titre"]
    dry_run = _flag("DRY_RUN")
    test = _flag("TEST_MODE")
    scheduled = _flag("SCHEDULED") and not test
    date_txt = date_fr(now)
    kind = edition_kind(theme, today)
    MAX_PER_FEED = int(theme.config.get("max_par_flux") or MAX_PER_FEED)
    MAX_ITEMS_TOTAL = int(theme.config.get("max_articles") or MAX_ITEMS_TOTAL)

    log(f"== {title} — {date_txt} (édition {kind}) ==")

    if scheduled:
        if kind == "hebdo":
            jour = str(theme.config.get("jour_envoi", "lundi")).lower()
            if JOURS[today.weekday()] != jour:
                log(f"Édition hebdomadaire : envoi le {jour} seulement")
                return 0
        elif theme.config["week_end"] == "aucune" and today.weekday() >= 5:
            log("Pas d'édition le week-end (config.json : week_end = aucune)")
            return 0
        if now.hour < int(theme.config["heure_envoi"]):
            log(f"Trop tôt ({now:%H:%M} à Paris) : envoi à partir de "
                f"{theme.config['heure_envoi']} h, au lancement suivant")
            return 0
        if theme.archive_path(today).exists():
            log("Édition du jour déjà envoyée : rien à faire")
            return 0

    default_hours = {"lundi": 72, "hebdo": 192}.get(kind, 48)
    hours = int(os.environ.get("HOURS_BACK") or default_hours)
    sources = load_sources(theme)
    log(f"{len(sources)} flux à lire (articles des {hours} dernières heures)")
    state = load_state(theme)
    items = collect(sources, hours, [] if test else state.keys(),
                    theme.config.get("exclure"))
    log(f"{len(items)} article(s) retenu(s)")

    sent = []  # articles réellement présents dans l'édition
    if not items:
        body = "<p>Aucun nouvel article dans les sources aujourd'hui.</p>"
    else:
        api_key = os.environ.get("GEMINI_API_KEY", "").strip()
        body = None
        if api_key:
            try:
                recap = week_recap(theme, today) if kind == "lundi" else ""
                deja = recent_topics(theme, today, days=10 if kind == "hebdo" else 3)
                if deja:
                    log(f"  {len(deja)} sujet(s) déjà traité(s) ces derniers jours transmis à Gemini")
                prompt = build_prompt(theme, items, date_txt, kind, recap, deja)
                body, sent = resolve_links(call_gemini(prompt, api_key), items)
                if not sent:
                    raise RuntimeError("aucun lien valide dans la réponse de Gemini")
            except Exception as exc:
                # En lancement automatique, tant qu'il reste des lancements dans la journée,
                # on n'envoie pas la liste de secours : le lancement suivant réessaie Gemini.
                if os.environ.get("SCHEDULED") and not test and now.hour < LAST_RETRY_HOUR:
                    raise SystemExit(f"Gemini indisponible ({exc}) : pas d'envoi, "
                                     "nouvel essai au prochain lancement")
                log(f"  ! pas de résumé IA, liste simple envoyée ({exc})")
                body = None
        if not body:
            body, sent = simple_digest(theme, items)

    subtitle = (f"Semaine du {today.day} {MOIS[today.month - 1]} {today.year}"
                if kind == "hebdo" else date_txt)
    page = wrap_html(title, date_txt, body, theme.pages_url,
                     layout=theme.config.get("mise_en_page", ""), subtitle=subtitle,
                     tags=list(theme.categories.values()) if theme.config.get("pastilles") else ())
    if not test:
        theme.archive_dir.mkdir(parents=True, exist_ok=True)
        theme.archive_path(today).write_text(page, encoding="utf-8")
        write_index(theme)

    if dry_run:
        (theme.dir / "apercu.html").write_text(page, encoding="utf-8")
        log(f"DRY_RUN : pas d'envoi, aperçu dans {theme.name}/apercu.html")
    else:
        objet = theme.config.get("objet") or "{titre} — {date}"
        subject = ("[TEST] " if test else "") + objet.format(
            titre=title, date=date_txt, date_courte=f"{today.day} {MOIS[today.month - 1]} {today.year}",
            une=headline(body) or date_txt)
        send_mail(title, subject, page, html_to_text(body))
    if test:
        log("Mode test : archives et historique non modifiés")
        return 0
    # Seuls les articles cités sont marqués « déjà envoyés » : ceux que Gemini a écartés
    # restent candidats le lendemain (tant qu'ils sont dans la fenêtre HOURS_BACK).
    save_state(theme, state, [i["lien"] for i in sent] + [title_key(i["titre"]) for i in sent],
               today)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
