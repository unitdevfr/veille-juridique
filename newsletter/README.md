# Moteur des newsletters de veille

`newsletter.py` fabrique et envoie une newsletter pour un **dossier de thème**
(par exemple `veille-ia/`). Le workflow `.github/workflows/newsletters.yml` le lance
chaque matin pour chaque thème.

## Ajouter une nouvelle newsletter (ex. : RH)

1. **Copier le dossier** `veille-ia/` en `veille-rh/` (garder `config.json` et `sources.txt`,
   supprimer `deja_envoyes.json`).
2. **Adapter `config.json`** :
   - `titre` : nom de la newsletter (objet de l'e-mail et expéditeur)
   - `sujet` : de quoi elle parle (ex. « les ressources humaines et le droit du travail »)
   - `lecteur` : pour qui elle est écrite
   - `categories` : les familles de sources (`code` → titre de rubrique)
   - `rubriques` : la liste des rubriques et leur consigne, dans l'ordre
   - facultatif : `consignes` (règles de rédaction), `personnalites` (déclarations suivies),
     `rubriques_week_end` (rubriques de l'édition courte)
   - facultatif : `mise_en_page` (`mobile` = une carte par info, `magazine` = rubriques en cartes),
     `format_item` (longueur et forme de chaque info), `objet` (`{une}` = titre de la première info)
   - `heure_envoi` (heure de Paris), `week_end` (`courte`, `normale`, `aucune`), `recap_lundi`
3. **Remplir `sources.txt`** : une ligne `catégorie | adresse du flux RSS`.
   Toute recherche Google Actualités devient un flux :
   `https://news.google.com/rss/search?q=MOTS+CLES+when:2d&hl=fr&gl=FR&ceid=FR:fr`
4. **Déclarer le thème** dans `.github/workflows/newsletters.yml`, sous `matrix: include:` :

   ```yaml
             - theme: veille-rh
               destinataires: VEILLE_RH_TO
   ```

5. *(Facultatif)* créer le secret `VEILLE_RH_TO` avec les adresses des destinataires,
   et `VEILLE_RH_BCC` pour des adresses en copie cachée (invisibles dans l'e-mail et le journal ;
   ajouter `copie_cachee: VEILLE_RH_BCC` sur la ligne du thème dans le workflow).
   Sans lui, l'e-mail part vers l'adresse `EMAIL_SENDER`.
6. Tester : *Actions* → *Newsletters de veille* → *Run workflow*, thème `veille-rh`, case « test » cochée.

Les éditions sont archivées dans `docs/<thème>/`, avec une page `index.html` qui les liste.

## Essai en local

```bash
DRY_RUN=1 GEMINI_API_KEY=... python newsletter/newsletter.py veille-ia
# → aperçu dans veille-ia/apercu.html, aucun e-mail envoyé
```
