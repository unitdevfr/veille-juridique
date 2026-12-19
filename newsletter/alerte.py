#!/usr/bin/env python3
"""Envoie un court e-mail quand une newsletter n'a pas pu partir.

Lancé par le workflow uniquement en cas d'échec. Utilise les mêmes variables que
newsletter.py (GMAIL_USER, GMAIL_APP_PASSWORD, MAIL_TO) et :
  THEME    dossier de la newsletter
  RUN_URL  lien vers le lancement GitHub en erreur
Si c'est l'envoi d'e-mails lui-même qui est en panne (mot de passe Gmail révoqué…),
cette alerte ne peut pas partir non plus : GitHub affiche alors l'échec dans l'onglet Actions.
"""

import os
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
from newsletter import Theme, date_fr, send_mail  # noqa: E402


def main():
    name = os.environ.get("THEME", "").strip() or "newsletter"
    try:
        title = Theme(name).config["titre"]
    except SystemExit:
        title = name
    run_url = os.environ.get("RUN_URL", "").strip()
    now = datetime.now(ZoneInfo("Europe/Paris"))
    text = (f"La newsletter « {title} » du {date_fr(now)} a rencontré une erreur : elle n'est peut-être pas partie.\n\n"
            f"Détail de l'erreur : {run_url or 'onglet Actions du dépôt GitHub'}\n\n"
            "Pour la relancer : onglet Actions → Newsletters de veille → Run workflow.")
    link = f'<a href="{run_url}">{run_url}</a>' if run_url else "onglet <em>Actions</em> du dépôt GitHub"
    html_body = (f"<p>La newsletter « <strong>{title}</strong> » du {date_fr(now)} "
                 f"a rencontré une erreur : elle n'est peut-être pas partie.</p><p>Détail de l'erreur : {link}</p>"
                 "<p>Pour la relancer : onglet <em>Actions</em> → <em>Newsletters de veille</em> "
                 "→ <em>Run workflow</em>.</p>")
    send_mail(f"{title} — alerte", f"⚠️ Échec de la newsletter « {title} »", html_body, text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
