# Veille IA — newsletter quotidienne

Chaque matin, GitHub lit des flux d'actualité sur l'IA, fait rédiger un résumé en français
par Gemini et vous l'envoie par e-mail. Tout est gratuit et ne dépend d'aucun abonnement.

Elle utilise le moteur commun `newsletter/newsletter.py` (voir `newsletter/README.md`)
et réutilise les secrets de la veille juridique (`EMAIL_SENDER`, `EMAIL_PASSWORD`,
`GEMINI_API_KEY`) : rien à configurer.

- **Destinataire** : par défaut, l'adresse `EMAIL_SENDER`. Pour en mettre d'autres, créez le secret
  `VEILLE_IA_TO` (adresses séparées par des virgules) dans *Settings → Secrets and variables → Actions*.
- **Lancer à la main** : onglet *Actions* → *Newsletters de veille* → *Run workflow*
  (cochez « test » pour un envoi d'essai qui ne touche ni aux archives ni à l'historique).
- **Horaire** : vers 7h23 à Paris, hiver comme été (`heure_envoi` dans `config.json`).
- **Week-end** : édition courte (`week_end` : `courte`, `normale` ou `aucune`).
- **Lundi** : articles des 72 dernières heures + rubrique « La semaine en bref » (`recap_lundi`).
- **Sources** : `sources.txt` — une ligne `catégorie | flux RSS` (`actu`, `outils`, `voix`).
- **Lecteur, rubriques, règles** (`consignes`) : `config.json`.
- **« Ils ont dit »** : les 20 personnes suivies sont dans `config.json` (`personnalites`) et leurs
  recherches dans `sources.txt` (catégorie `voix`). Pour changer un nom, modifier les deux.
- **Archives** : `docs/veille-ia/` — consultables sur
  https://unitdevfr.github.io/veille-juridique/veille-ia/ (lien en bas de chaque e-mail).

Si un flux est en panne il est ignoré ; si Gemini ne répond pas, la newsletter part en liste de liens.
Les liens sont toujours ceux des flux (Gemini ne les recopie pas) ; seuls les articles cités
sont marqués « déjà envoyés », les autres peuvent revenir le lendemain.
