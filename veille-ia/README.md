# Veille IA — newsletter quotidienne

Chaque matin, GitHub lit des flux d'actualité sur l'IA, fait rédiger un résumé en français
par Gemini et vous l'envoie par e-mail. Tout est gratuit et ne dépend d'aucun abonnement.

Installée dans le dépôt `veille-juridique`, elle réutilise ses secrets
(`EMAIL_SENDER`, `EMAIL_PASSWORD`, `GEMINI_API_KEY`) : rien à configurer.

- **Destinataire** : par défaut, l'adresse `EMAIL_SENDER`. Pour en mettre d'autres, créez le secret
  `VEILLE_IA_TO` (adresses séparées par des virgules) dans *Settings → Secrets and variables → Actions*.
- **Lancer à la main** : onglet *Actions* → *Newsletter Veille IA* → *Run workflow*.
- **Horaire** : `.github/workflows/veille-ia.yml` (6h23 UTC = 7h23 à Paris en hiver).
- **Sources** : `veille-ia/sources.txt` — une ligne `catégorie | flux RSS` (`actu`, `outils`, `travail`).
- **Ton, rubriques** : le texte `PROMPT` dans `veille-ia/newsletter.py`.
- **Archives** : `veille-ia/archives/` (une page HTML par jour).

Si un flux est en panne il est ignoré ; si Gemini ne répond pas, la newsletter part en liste de liens.
