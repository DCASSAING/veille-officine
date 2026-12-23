import os
import json
import html
import time
import re
from urllib.parse import urljoin
from datetime import datetime, timezone

import feedparser
import requests
from bs4 import BeautifulSoup

# API Légifrance - environnement Production
URL_TOKEN = "https://oauth.piste.gouv.fr/api/oauth/token"
URL_API = "https://api.piste.gouv.fr/dila/legifrance/lf-engine-app"
NB_DERNIERS_JO = 5
TAILLE_PAGE_JO = 100

# Flux RSS officiels corrigés
SOURCES = {
    "HAS - Recommandations et guides": "https://www.has-sante.fr/feed/Rss2.jsp?id=p_3081452",
    "HAS - Actualités": "https://www.has-sante.fr/feed/Rss2.jsp?id=p_3081656",
    "Santé publique France - Actualités": "https://www.santepubliquefrance.fr/rss/news/1008",
    "Santé publique France - Communiqués de presse": "https://www.santepubliquefrance.fr/rss/press-releases",
    "ANSES": "https://www.anses.fr/fr/flux-actualites.rss",
}

PAGES_OFFICIELLES = {
    "ANSM - Informations de sécurité": "https://ansm.sante.fr/informations-de-securite/",
    "ANSM - Actualités": "https://ansm.sante.fr/actualites/a-la-une",
    "Assurance Maladie - Actualités pharmaciens": "https://www.ameli.fr/pharmacien/actualites",
    "FSPF - Actualités": "https://www.fspf.fr/actualites/",
}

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
    reponse = session.post(
        URL_API + chemin,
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
    textes, deja_vus = [], set()

    def parcourir(noeud):
        if isinstance(noeud, dict):
            identifiant = noeud.get("id")
            if isinstance(identifiant, str) and identifiant.startswith("JORFTEXT") and identifiant not in deja_vus:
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
    uniques, vus = [], set()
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
    resultat = appel_legifrance(session, jeton, "/consult/lastNJo", {"nbElement": NB_DERNIERS_JO})
    conteneurs = resultat.get("containers", [])
    print(f"Légifrance : {len(conteneurs)} Journal(aux) officiel(s) reçu(s).")
    nombre_textes_lus = nombre_textes_retenus = 0

    for jo in conteneurs:
        id_jo = jo.get("id")
        if not id_jo:
            continue
        date_publication = date_jo(jo)
        titre_jo = jo.get("titre") or "Journal officiel"
        textes, deja_vus, page = [], set(), 1
        while True:
            sommaire = appel_legifrance(
                session, jeton, "/consult/jorfCont",
                {
                    "highlightActivated": False,
                    "id": id_jo,
                    "pageNumber": page,
                    "pageSize": TAILLE_PAGE_JO,
                },
            )
            textes_page = lister_textes_sommaire(sommaire)
            nouveaux = [(i, t) for i, t in textes_page if i not in deja_vus]
            textes.extend(nouveaux)
            deja_vus.update(i for i, _ in nouveaux)
            total = sommaire.get("totalNbResult")
            if not nouveaux or len(textes_page) < TAILLE_PAGE_JO:
                break
            if isinstance(total, int) and len(textes) >= total:
                break
            page += 1

        print(f"{titre_jo} ({date_publication}) : {len(textes)} texte(s) repéré(s).")
        for id_texte, titre in textes:
            nombre_textes_lus += 1
            contenu = appel_legifrance(session, jeton, "/consult/jorf", {"textCid": id_texte})
            texte_complet = extraire_champs_texte(contenu)
            if contient_un_mot_cle(titre + " " + texte_complet):
                publications.append({
                    "title": titre,
                    "summary": texte_complet[:1800] if texte_complet else titre,
                    "date": date_publication,
                    "link": "https://www.legifrance.gouv.fr/jorf/id/" + id_texte,
                    "source": "Journal officiel - Légifrance",
                })
                nombre_textes_retenus += 1
            time.sleep(0.15)

    print(
        f"Légifrance : {nombre_textes_lus} texte(s) consulté(s), "
        f"{nombre_textes_retenus} publication(s) correspondant aux mots-clés."
    )
    return publications


def collecter_rss():
    publications = []
    session = requests.Session()
    session.headers.update({
        "User-Agent": "Mozilla/5.0 (compatible; VeilleOfficine/1.1)",
        "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*",
    })
    for nom_source, adresse in SOURCES.items():
        print(f"Lecture de la source : {nom_source}")
        try:
            reponse = session.get(adresse, timeout=30)
            reponse.raise_for_status()
            flux = feedparser.parse(reponse.content)
            if getattr(flux, "bozo", False):
                print(f"Attention : le flux {nom_source} a signalé un problème de lecture.")
            compte = 0
            for article in flux.entries:
                titre = article.get("title", "Sans titre")
                resume = nettoyer_texte(article.get("summary", ""))
                lien = article.get("link", "")
                date = article.get("published", article.get("updated", ""))
                if contient_un_mot_cle(titre + " " + resume):
                    publications.append({
                        "title": titre,
                        "summary": resume,
                        "date": date,
                        "link": lien,
                        "source": nom_source,
                    })
                    compte += 1
            print(f"{nom_source} : {compte} publication(s) retenue(s).")
        except Exception as erreur:
            print(f"Erreur sur le flux {nom_source} : {erreur}")
    return publications


def extraire_date_texte(texte):
    motif = (
        r"\b(?:0?[1-9]|[12][0-9]|3[01])\s+"
        r"(?:janvier|février|fevrier|mars|avril|mai|juin|juillet|août|aout|"
        r"septembre|octobre|novembre|décembre|decembre)\s+20\d{2}\b"
    )
    resultat = re.search(motif, texte or "", flags=re.IGNORECASE)
    return resultat.group(0) if resultat else ""


def collecter_pages_officielles():
    publications = []
    session = requests.Session()
    session.headers.update({
        "User-Agent": (
            "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        ),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.8",
        "Referer": "https://www.google.com/",
    })
    domaines = ("https://ansm.sante.fr/", "https://www.ameli.fr/", "https://www.fspf.fr/")
    for nom_source, adresse in PAGES_OFFICIELLES.items():
        print(f"Lecture de la page officielle : {nom_source}")
        try:
            reponse = session.get(adresse, timeout=30)
            reponse.raise_for_status()
            soup = BeautifulSoup(reponse.text, "html.parser")
            liens_vus = set()
            for lien in soup.find_all("a", href=True):
                titre = nettoyer_texte(lien.get_text(" ", strip=True))
                url = urljoin(adresse, lien["href"]).split("#")[0].rstrip("/")
                if not titre or len(titre) < 18 or url in liens_vus:
                    continue
                if not url.startswith(domaines) or url == adresse.rstrip("/"):
                    continue
                if any(x in url.lower() for x in (
                    "/mentions-legales", "/contact", "/accessibilite",
                    "/politique-de-confidentialite", "/category/"
                )):
                    continue
                parent = lien.parent
                contexte = nettoyer_texte(parent.get_text(" ", strip=True)) if parent else ""
                resume = contexte if len(contexte) > len(titre) + 25 else titre
                if contient_un_mot_cle(titre + " " + resume):
                    publications.append({
                        "title": titre,
                        "summary": resume[:1800],
                        "date": extraire_date_texte(contexte),
                        "link": url,
                        "source": nom_source,
                    })
                    liens_vus.add(url)
            total = sum(1 for p in publications if p["source"] == nom_source)
            print(f"{nom_source} : {total} publication(s) retenue(s).")
        except requests.HTTPError as erreur:
            code = erreur.response.status_code if erreur.response is not None else "inconnu"
            if nom_source.startswith("Assurance Maladie") and code == 403:
                print(
                    "Accès refusé par le site Ameli (HTTP 403). "
                    "La source est ignorée pour cette collecte ; les autres sources continuent."
                )
            else:
                print(f"Erreur HTTP sur la page {nom_source} : {erreur}")
        except Exception as erreur:
            print(f"Erreur sur la page {nom_source} : {erreur}")
    return publications


def sauvegarder(publications_nouvelles):
    os.makedirs("archives", exist_ok=True)
    chemin = "archives/publications.json"
    anciennes = []
    if os.path.exists(chemin):
        try:
            with open(chemin, "r", encoding="utf-8") as fichier:
                donnees = json.load(fichier)
                if isinstance(donnees, list):
                    anciennes = donnees
        except (json.JSONDecodeError, OSError):
            print("Attention : anciennes archives illisibles ; création d'une nouvelle liste.")
    uniques = {}
    for publication in anciennes + publications_nouvelles:
        cle = publication.get("link") or publication.get("title")
        if cle:
            uniques[cle] = publication
    resultat = list(uniques.values())
    resultat.sort(key=lambda article: str(article.get("date", "")), reverse=True)
    with open(chemin, "w", encoding="utf-8") as fichier:
        json.dump(resultat, fichier, ensure_ascii=False, indent=2)
    print(
        f"Archives enregistrées : {len(publications_nouvelles)} nouvelle(s) publication(s), "
        f"{len(resultat)} au total."
    )


def collecter():
    publications = []
    publications.extend(collecter_rss())
    publications.extend(collecter_pages_officielles())
    try:
        publications.extend(collecter_legifrance())
        print("Collecte du Journal officiel terminée.")
    except Exception as erreur:
        print("ERREUR pendant la collecte Légifrance :", erreur)
        print("Les publications des autres sources seront tout de même sauvegardées.")
    sauvegarder(publications)


if __name__ == "__main__":
    collecter()
