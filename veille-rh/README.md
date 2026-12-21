# Veille RH — newsletter hebdomadaire (le lundi)

Chaque lundi vers 7h23, GitHub lit une semaine d'actualité sur quatre domaines,
fait rédiger une synthèse en français par Gemini, classée par ordre de priorité, et l'envoie par e-mail.

**Domaines** (catégories de `sources.txt`) : `rh` (droit du travail, paie, convention collective),
`esat` (RH ESAT), `mutuelle` (complémentaire santé et prévoyance), `aci` (ateliers et chantiers d'insertion, IAE).

**Rubriques, par priorité** : L'essentiel de la semaine → 🔴 Obligatoire, à faire → 🟠 À anticiper →
🟢 Bon à savoir → Calendrier des échéances → À vérifier chez nous. Chaque item porte son domaine
entre crochets ([RH], [RH ESAT], [RH Mutuelle], [RH ACI]).

Née d'un oubli : la complémentaire santé obligatoire des travailleurs d'ESAT (loi plein emploi,
décrets du 25 août 2025).

Même moteur et mêmes secrets que la Veille IA (`EMAIL_SENDER`, `EMAIL_PASSWORD`, `GEMINI_API_KEY`).

- **Destinataires visibles** : par défaut l'adresse `EMAIL_SENDER` ; sinon le secret `VEILLE_RH_TO`.
- **Copie cachée** : secret `VEILLE_RH_BCC` (par exemple l'adresse du travail). Elle n'apparaît ni
  dans l'e-mail reçu, ni dans le dépôt, ni dans le journal des lancements.
- **Fréquence** : `frequence` = `hebdomadaire`, `jour_envoi` = `lundi` dans `config.json`.
- **Vérifier les sources** : *Actions* → *Audit des sources* → *Run workflow*, thème `veille-rh`.
- **Archives** : https://unitdevfr.github.io/veille-juridique/veille-rh/ (pages publiques).
