# Veille RH — newsletter quotidienne

Chaque matin de semaine, GitHub lit des flux d'actualité RH, droit du travail, paie et ESAT,
fait rédiger un résumé en français par Gemini et vous l'envoie par e-mail.

Née d'un oubli : la complémentaire santé obligatoire des travailleurs d'ESAT (loi plein emploi,
décrets du 25 août 2025). La rubrique « Obligations et échéances » et les sources ESAT sont là
pour que ce genre de texte ne passe plus inaperçu.

Même moteur et mêmes secrets que la Veille IA (`EMAIL_SENDER`, `EMAIL_PASSWORD`, `GEMINI_API_KEY`).

- **Destinataire** : par défaut l'adresse `EMAIL_SENDER` ; sinon créez le secret `VEILLE_RH_TO`
  (adresses séparées par des virgules).
- **Horaire** : vers 7h23 à Paris, du lundi au vendredi (`week_end` : `aucune`).
- **Lundi** : articles des 72 dernières heures + « La semaine en bref ».
- **Sources** : `sources.txt` — catégories `esat`, `droit`, `paie`, `branche`.
- **Vérifier les sources** : *Actions* → *Audit des sources* → *Run workflow*, thème `veille-rh`.
- **Archives** : https://unitdevfr.github.io/veille-juridique/veille-rh/
