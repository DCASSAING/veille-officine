import os
import json
import html
import time
import hashlib
from datetime import datetime, timezone
from urllib.parse import urljoin

import feedparser
import requests
from bs4 import BeautifulSoup

# API Légifrance - environnement Production
URL_TOKEN = "https://oauth.piste.gouv.fr/api/oauth/token"
URL_API = "https://api.piste.gouv.fr/dila/legifrance/lf-engine-app"

# Nombre de derniers Journaux officiels à examiner à chaque collecte.
NB_DERNIERS_JO = 5
TAILLE_PAGE_JO = 100

ENTETES_WEB = {
    "User-Agent": "Mozilla/5.0 (compatible; VeilleOfficine/1.0)",
    "Accept-Language": "fr-FR,fr;q=0.9",
}

# Flux RSS. "filtrer" = True : on garde seulement les articles contenant un mot-clé.
# Les flux ANSM sont déjà ciblés santé/médicament : pas de filtre.
SOURCES = {
    "HAS - Recommandations et guides": {
        "url": "https://www.has-sante.fr/feed/Rss2.jsp?id=p_3081452", "filtrer": True},
    "HAS - Actualités": {
        "url": "https://www.has-sante.fr/feed/Rss2.jsp?id=p_3081656", "filtrer": True},
    "Santé publique France": {
        "url": "https://www.santepubliquefrance.fr/rss", "filtrer": True},
    "ANSES": {
        "url": "https://www.anses.fr/fr/rss.xml", "filtrer": True},
    "ANSM - Actualités médicaments": {
        "url": "https://ansm.sante.fr/rss/actualites?produitsSante=medicaments", "filtrer": False},
    "ANSM - Actualités dispositifs médicaux": {
        "url": "https://ansm.sante.fr/rss/actualites?produitsSante=dispositifs_medicaux", "filtrer": False},
    "ANSM - Sécurité des médicaments": {
        "url": "https://ansm.sante.fr/rss/informations_securite?produitsSante=medicaments", "filtrer": False},
    "ANSM - Disponibilité des médicaments": {
        "url": "https://ansm.sante.fr/rss/disponibilite_produits_sante?produitsSante=medicaments", "filtrer": False},
    "ANSM - Disponibilité des vaccins": {
        "url": "https://ansm.sante.fr/rss/disponibilite_produits_sante?produitsSante=vaccins", "filtrer": False},
}

# Pages sans flux RSS connu.
#  - "empreinte" : on prévient quand le contenu de la page change.
#  - "liens"     : on repère les nouveaux liens d'actualité de la page
#                  (un flux RSS déclaré dans la page est utilisé en priorité).
PAGES = [
    {"nom": "Calendrier vaccinal", "url": "https://www.sante.fr/le-calendrier-des-vaccinations",
     "mode": "empreinte"},
    {"nom": "Ameli - Actualités pharmaciens", "url": "https://www.ameli.fr/pharmacien/actualites",
     "mode": "liens"},
    {"nom": "FSPF - Actualités", "url": "https://fspf.fr/", "mode": "liens"},
]

MOTS_CLES = [
    "pharmacie", "pharmacien", "officine", "vaccin", "vaccination",
    "médicament", "medicament", "santé", "sante", "grippe",
    "covid", "pneumocoque", "zona", "méningocoque", "meningocoque",
    "hpv", "coqueluche", "rougeole", "bronchiolite", "vrs",
    "grossesse", "immunodépression", "immunodepression",
    "personnes âgées", "personnes agees", "dispositif médical",
    "dispositif medical", "professionnel de santé", "professionnels de santé",
    "assurance maladie", "sécurité sociale", "securite sociale",
    "soins", "prescription", "délivrance", "delivrance",
    "biologie", "antibiotique", "antibiotiques", "ordonnance",
    "vaccinal", "vaccinale", "vaccinaux", "vaccinales",
]

CHAMPS_TEXTE = ["content", "html", "texte", "text", "visa", "notice", "texteSource"]

CHEMIN_ARCHIVES = "archives/publications.json"
CHEMIN_PAGES = "archives/pages.json"


def contient_un_mot_cle(texte):
    texte = (texte or "").lower()
    return any(mot in texte for mot in MOTS_CLES)


def nettoyer_texte(valeur):
    if not isinstance(valeur, str):
        return ""
    valeur = html.unescape(valeur)
    return BeautifulSoup(valeur, "html.parser").get_text(" ", strip=True)


def obtenir_jeton(session):
    client_id = os.getenv("PISTE_CLIENT_ID")
    client_secret = os.getenv("PISTE_CLIENT_SECRET")

    if not client_id or not client_secret:
        raise RuntimeError(
            "Identifiants PISTE absents : vérifier PISTE_CLIENT_ID et PISTE_CLIENT_SECRET dans GitHub."
        )

    reponse = session.post(
        URL_TOKEN,
        data={
            "grant_type": "client_credentials",
            "client_id": client_id,
            "client_secret": client_secret,
            "scope": "openid",
        },
        timeout=30,
    )
    reponse.raise_for_status()
    jeton = reponse.json().get("access_token")
    if not jeton:
        raise RuntimeError("PISTE n'a pas fourni de jeton d'accès.")
    return jeton


def appel_legifrance(session, jeton, chemin, donnees):
    url = URL_API + chemin
    reponse = session.post(
        url,
        headers={
            "Authorization": "Bearer " + jeton,
            "Accept": "application/json",
            "Content-Type": "application/json",
        },
        json=donnees,
        timeout=45,
    )
    reponse.raise_for_status()
    return reponse.json()


def lister_textes_sommaire(arbre):
    """Repère récursivement les identifiants JORFTEXT dans le sommaire."""
    textes = []
    deja_vus = set()

    def parcourir(noeud):
        if isinstance(noeud, dict):
            identifiant = noeud.get("id")
            if (
                isinstance(identifiant, str)
                and identifiant.startswith("JORFTEXT")
                and identifiant not in deja_vus
            ):
                deja_vus.add(identifiant)
                titre = noeud.get("titre") or noeud.get("title") or "Titre non renseigné"
                textes.append((identifiant, str(titre)))
            for valeur in noeud.values():
                parcourir(valeur)
        elif isinstance(noeud, list):
            for element in noeud:
                parcourir(element)

    parcourir(arbre)
    return textes


def extraire_champs_texte(donnees):
    """Rassemble le texte utile renvoyé par l'API, quel que soit son niveau dans le JSON."""
    morceaux = []

    def parcourir(noeud):
        if isinstance(noeud, dict):
            for cle, valeur in noeud.items():
                if cle in CHAMPS_TEXTE and isinstance(valeur, str) and len(valeur) > 20:
                    morceaux.append(nettoyer_texte(valeur))
                else:
                    parcourir(valeur)
        elif isinstance(noeud, list):
            for element in noeud:
                parcourir(element)

    parcourir(donnees)

    uniques = []
    vus = set()
    for morceau in morceaux:
        morceau = morceau.strip()
        if morceau and morceau not in vus:
            vus.add(morceau)
            uniques.append(morceau)
    return "\n\n".join(uniques)


def date_jo(conteneur):
    timestamp = conteneur.get("datePubli")
    if isinstance(timestamp, (int, float)):
        return datetime.fromtimestamp(timestamp / 1000, tz=timezone.utc).strftime("%Y-%m-%d")
    return ""


def collecter_legifrance():
    publications = []
    session = requests.Session()
    jeton = obtenir_jeton(session)

    # La documentation officielle recommande cette séquence :
    # lastNJo -> jorfCont -> jorf.
    resultat = appel_legifrance(
        session, jeton, "/consult/lastNJo", {"nbElement": NB_DERNIERS_JO}
    )
    conteneurs = resultat.get("containers", [])
    print(f"Légifrance : {len(conteneurs)} Journal(aux) officiel(s) reçu(s).")

    nombre_textes_lus = 0
    nombre_textes_retenus = 0

    for jo in conteneurs:
        id_jo = jo.get("id")
        if not id_jo:
            continue

        date_publication = date_jo(jo)
        titre_jo = jo.get("titre") or "Journal officiel"

        textes = []
        deja_vus = set()
        page = 1

        while True:
            sommaire = appel_legifrance(
                session,
                jeton,
                "/consult/jorfCont",
                {
                    "highlightActivated": False,
                    "id": id_jo,
                    "pageNumber": page,
                    "pageSize": TAILLE_PAGE_JO,
                },
            )

            textes_page = lister_textes_sommaire(sommaire)
            nouveaux = [
                (identifiant, titre_texte)
                for identifiant, titre_texte in textes_page
                if identifiant not in deja_vus
            ]
            textes.extend(nouveaux)
            deja_vus.update(identifiant for identifiant, _ in nouveaux)

            total = sommaire.get("totalNbResult")
            if not nouveaux or len(textes_page) < TAILLE_PAGE_JO:
                break
            if isinstance(total, int) and len(textes) >= total:
                break
            page += 1

        print(f"{titre_jo} ({date_publication}) : {len(textes)} texte(s) repéré(s).")

        for id_texte, titre in textes:
            nombre_textes_lus += 1
            contenu = appel_legifrance(
                session,
                jeton,
                "/consult/jorf",
                {"textCid": id_texte},
            )
            texte_complet = extraire_champs_texte(contenu)

            if contient_un_mot_cle(titre + " " + texte_complet):
                extrait = texte_complet[:1800] if texte_complet else titre
                publications.append(
                    {
                        "title": titre,
                        "summary": extrait,
                        "date": date_publication,
                        "link": "https://www.legifrance.gouv.fr/jorf/id/" + id_texte,
                        "source": "Journal officiel - Légifrance",
                    }
                )
                nombre_textes_retenus += 1

            # Petite pause pour éviter d'enchaîner trop rapidement les appels.
            time.sleep(0.15)

    print(
        "Légifrance : "
        f"{nombre_textes_lus} texte(s) consulté(s), "
        f"{nombre_textes_retenus} publication(s) correspondant aux mots-clés."
    )
    return publications


def lire_flux(nom_source, adresse, filtrer):
    """Lit un flux RSS et renvoie les publications retenues."""
    publications = []
    flux = feedparser.parse(adresse, request_headers=ENTETES_WEB)
    if getattr(flux, "bozo", False) and not flux.entries:
        print(f"Attention : le flux {nom_source} est illisible ou vide.")
        return publications

    for article in flux.entries:
        titre = article.get("title", "Sans titre")
        resume = nettoyer_texte(article.get("summary", ""))
        lien = article.get("link", "")
        date = article.get("published", article.get("updated", ""))

        if not filtrer or contient_un_mot_cle(titre + " " + resume):
            publications.append(
                {
                    "title": titre,
                    "summary": resume,
                    "date": date,
                    "link": lien,
                    "source": nom_source,
                }
            )
    print(f"{nom_source} : {len(flux.entries)} article(s) lu(s), {len(publications)} retenu(s).")
    return publications


def collecter_rss():
    publications = []
    for nom_source, config in SOURCES.items():
        try:
            publications.extend(lire_flux(nom_source, config["url"], config["filtrer"]))
        except Exception as erreur:
            print(f"Erreur sur la source {nom_source} : {erreur}")
    return publications


def charger_json(chemin, defaut):
    if os.path.exists(chemin):
        try:
            with open(chemin, "r", encoding="utf-8") as fichier:
                return json.load(fichier)
        except (json.JSONDecodeError, OSError):
            print(f"Attention : {chemin} illisible ; il sera recréé.")
    return defaut


def collecter_pages():
    """Surveille les pages sans flux RSS (calendrier vaccinal, Ameli, FSPF)."""
    publications = []
    os.makedirs("archives", exist_ok=True)
    empreintes = charger_json(CHEMIN_PAGES, {})
    aujourdhui = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    for page in PAGES:
        nom, url, mode = page["nom"], page["url"], page["mode"]
        try:
            reponse = requests.get(url, headers=ENTETES_WEB, timeout=45)
            reponse.raise_for_status()
            soupe = BeautifulSoup(reponse.text, "html.parser")

            if mode == "liens":
                # Un flux RSS déclaré dans la page est préférable au repérage de liens.
                balise_rss = soupe.find(
                    "link", attrs={"rel": "alternate", "type": "application/rss+xml"}
                )
                if balise_rss and balise_rss.get("href"):
                    publications.extend(
                        lire_flux(nom, urljoin(url, balise_rss["href"]), False)
                    )
                    continue

            for balise in soupe(["script", "style", "nav", "header", "footer", "noscript"]):
                balise.decompose()
            zone = soupe.find("main") or soupe.body or soupe

            if mode == "empreinte":
                texte = " ".join(zone.get_text(" ", strip=True).split())
                empreinte = hashlib.sha256(texte.encode("utf-8")).hexdigest()
                ancienne = empreintes.get(url)
                empreintes[url] = empreinte
                if ancienne is None:
                    print(f"{nom} : empreinte initiale enregistrée.")
                elif ancienne != empreinte:
                    publications.append(
                        {
                            "title": f"Mise à jour détectée : {nom}",
                            "summary": "Le contenu de cette page a changé depuis la dernière "
                                       "vérification. Consultez la page pour voir les modifications.",
                            "date": aujourdhui,
                            "link": f"{url}#maj-{empreinte[:8]}",
                            "source": nom,
                        }
                    )
                    print(f"{nom} : modification détectée.")
                else:
                    print(f"{nom} : pas de changement.")

            elif mode == "liens":
                vus = set()
                for lien in zone.find_all("a", href=True):
                    titre = " ".join(lien.get_text(" ", strip=True).split())
                    adresse = urljoin(url, lien["href"]).split("#")[0]
                    if len(titre) < 35 or adresse in vus or adresse.rstrip("/") == url.rstrip("/"):
                        continue
                    vus.add(adresse)
                    publications.append(
                        {
                            "title": titre,
                            "summary": titre,
                            "date": aujourdhui,
                            "link": adresse,
                            "source": nom,
                        }
                    )
                print(f"{nom} : {len(vus)} lien(s) d'actualité repéré(s).")
        except Exception as erreur:
            print(f"Erreur sur la page {nom} : {erreur}")

    with open(CHEMIN_PAGES, "w", encoding="utf-8") as fichier:
        json.dump(empreintes, fichier, ensure_ascii=False, indent=2)
    return publications


def sauvegarder(publications_collectees):
    """Fusionne avec l'historique et renvoie (nouvelles publications, premier lancement)."""
    os.makedirs("archives", exist_ok=True)
    premier_lancement = not os.path.exists(CHEMIN_ARCHIVES)

    anciennes = charger_json(CHEMIN_ARCHIVES, [])
    if not isinstance(anciennes, list):
        anciennes = []

    cles_anciennes = {a.get("link") or a.get("title") for a in anciennes}

    nouvelles = []
    cles_nouvelles = set()
    for publication in publications_collectees:
        cle = publication.get("link") or publication.get("title")
        if cle and cle not in cles_anciennes and cle not in cles_nouvelles:
            cles_nouvelles.add(cle)
            nouvelles.append(publication)

    # Conserve l'historique et évite les doublons.
    uniques = {}
    for publication in anciennes + publications_collectees:
        cle = publication.get("link") or publication.get("title")
        if cle:
            uniques[cle] = publication

    resultat = list(uniques.values())
    resultat.sort(key=lambda article: str(article.get("date", "")), reverse=True)

    with open(CHEMIN_ARCHIVES, "w", encoding="utf-8") as fichier:
        json.dump(resultat, fichier, ensure_ascii=False, indent=2)

    print(
        f"Archives enregistrées : {len(nouvelles)} nouvelle(s) publication(s), "
        f"{len(resultat)} au total."
    )
    return nouvelles, premier_lancement


def collecter():
    publications = []

    # Les sources web restent indépendantes de Légifrance.
    publications.extend(collecter_rss())
    publications.extend(collecter_pages())

    try:
        publications.extend(collecter_legifrance())
        print("Collecte du Journal officiel terminée.")
    except Exception as erreur:
        print("ERREUR pendant la collecte Légifrance :", erreur)
        print("Les autres publications seront tout de même sauvegardées.")

    return sauvegarder(publications)


if __name__ == "__main__":
    collecter()
