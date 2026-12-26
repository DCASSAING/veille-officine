import os
import json
import hashlib
import html
import time
import re
from urllib.parse import urljoin, urlparse
from datetime import datetime, timezone

import feedparser
import requests
from bs4 import BeautifulSoup

from resume import enrichir
from pertinence import est_pertinent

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
    "ANSM - Actualités médicaments": "https://ansm.sante.fr/rss/actualites?produitsSante=medicaments",
    "ANSM - Actualités dispositifs médicaux": "https://ansm.sante.fr/rss/actualites?produitsSante=dispositifs_medicaux",
    "ANSM - Sécurité des médicaments": "https://ansm.sante.fr/rss/informations_securite?produitsSante=medicaments",
    "ANSM - Disponibilité des médicaments": "https://ansm.sante.fr/rss/disponibilite_produits_sante?produitsSante=medicaments",
    "ANSM - Disponibilité des vaccins": "https://ansm.sante.fr/rss/disponibilite_produits_sante?produitsSante=vaccins",
}

# Flux déjà ciblés santé/médicament : on garde tout, sans filtre par mots-clés.
SOURCES_SANS_FILTRE = {nom for nom in SOURCES if nom.startswith("ANSM")}

# Pages sans flux RSS : on prévient quand leur contenu change.
PAGES_SURVEILLEES = {
    "Calendrier vaccinal": "https://www.sante.fr/le-calendrier-des-vaccinations",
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
    echecs = echecs_de_suite = 0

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
            try:
                contenu = appel_legifrance(session, jeton, "/consult/jorf", {"textCid": id_texte})
                echecs_de_suite = 0
            except requests.HTTPError as erreur:
                code = erreur.response.status_code if erreur.response is not None else "?"
                echecs += 1
                echecs_de_suite += 1
                print(f"Légifrance : texte {id_texte} ignoré (HTTP {code}).")
                if code == 401:  # jeton expiré : on en demande un nouveau
                    jeton = obtenir_jeton(session)
                if echecs_de_suite >= 15:
                    raise RuntimeError("Légifrance : 15 erreurs consécutives, collecte interrompue.")
                continue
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
        f"{nombre_textes_retenus} publication(s) correspondant aux mots-clés"
        + (f", {echecs} texte(s) ignoré(s) sur erreur." if echecs else ".")
    )
    return publications


HOTES_INJOIGNABLES = set()


def telecharger(session, adresse, tentatives=3):
    """GET avec nouvelles tentatives en cas de coupure réseau.

    Si un site ne répond pas du tout (connexion qui expire), les adresses suivantes du même site
    sont sautées pour cette collecte, afin de ne pas perdre plusieurs minutes. Un refus (403, 404...)
    n'est pas réessayé.
    """
    hote = urlparse(adresse).netloc
    if hote in HOTES_INJOIGNABLES:
        raise RuntimeError(f"{hote} injoignable depuis le début de cette collecte : adresse ignorée.")
    derniere = None
    for essai in range(1, tentatives + 1):
        try:
            reponse = session.get(adresse, timeout=(10, 30))
            if reponse.status_code in (429, 502, 503, 504) and essai < tentatives:
                time.sleep(5 * essai)
                continue
            return reponse
        except (requests.ConnectTimeout, requests.ConnectionError, requests.ReadTimeout) as erreur:
            derniere = erreur
            print(f"  {hote} : tentative {essai}/{tentatives} échouée ({type(erreur).__name__}).")
            if essai < tentatives:
                time.sleep(5 * essai)
    HOTES_INJOIGNABLES.add(hote)
    raise RuntimeError(f"{hote} injoignable après {tentatives} tentatives : {type(derniere).__name__}")


def collecter_rss():
    publications = []
    session = requests.Session()
    session.headers.update({
        "User-Agent": (
            "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        ),
        "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*;q=0.8",
        "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.8",
    })
    for nom_source, adresse in SOURCES.items():
        print(f"Lecture de la source : {nom_source}")
        try:
            reponse = telecharger(session, adresse)
            reponse.raise_for_status()
            flux = feedparser.parse(reponse.content)
            if not flux.entries:
                # Diagnostic : permet de voir si le site renvoie autre chose qu'un flux (blocage, page HTML...).
                debut = " ".join(reponse.text[:200].split())
                print(
                    f"DIAGNOSTIC {nom_source} : HTTP {reponse.status_code}, "
                    f"type {reponse.headers.get('Content-Type')}, {len(reponse.content)} octets, "
                    f"début : {debut!r}"
                )
            if getattr(flux, "bozo", False):
                print(f"Attention : le flux {nom_source} a signalé un problème de lecture.")
            compte = 0
            for article in flux.entries:
                titre = article.get("title", "Sans titre")
                resume = nettoyer_texte(article.get("summary", ""))
                lien = article.get("link", "")
                date = article.get("published", article.get("updated", ""))
                if nom_source in SOURCES_SANS_FILTRE or contient_un_mot_cle(titre + " " + resume):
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
            reponse = telecharger(session, adresse)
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


def collecter_pages_surveillees():
    """Détecte les changements de contenu des pages sans flux RSS (calendrier vaccinal)."""
    publications = []
    os.makedirs("archives", exist_ok=True)
    chemin = "archives/pages.json"
    empreintes = {}
    if os.path.exists(chemin):
        try:
            with open(chemin, "r", encoding="utf-8") as fichier:
                empreintes = json.load(fichier)
        except (json.JSONDecodeError, OSError):
            print("Attention : empreintes illisibles ; elles seront recréées.")

    aujourdhui = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    for nom, url in PAGES_SURVEILLEES.items():
        try:
            reponse = requests.get(
                url,
                headers={"User-Agent": "Mozilla/5.0 (compatible; VeilleOfficine/1.1)"},
                timeout=30,
            )
            reponse.raise_for_status()
            soup = BeautifulSoup(reponse.text, "html.parser")
            for balise in soup(["script", "style", "nav", "header", "footer", "noscript"]):
                balise.decompose()
            zone = soup.find("main") or soup.body or soup
            texte = " ".join(zone.get_text(" ", strip=True).split())
            empreinte = hashlib.sha256(texte.encode("utf-8")).hexdigest()
            ancienne = empreintes.get(url)
            empreintes[url] = empreinte
            if ancienne is None:
                print(f"{nom} : empreinte initiale enregistrée.")
            elif ancienne != empreinte:
                publications.append({
                    "title": f"Mise à jour détectée : {nom}",
                    "summary": "Le contenu de cette page a changé depuis la dernière vérification. "
                               "Consultez la page pour voir les modifications.",
                    "date": aujourdhui,
                    "link": f"{url}#maj-{empreinte[:8]}",
                    "source": nom,
                })
                print(f"{nom} : modification détectée.")
            else:
                print(f"{nom} : pas de changement.")
        except Exception as erreur:
            print(f"Erreur sur la page {nom} : {erreur}")

    with open(chemin, "w", encoding="utf-8") as fichier:
        json.dump(empreintes, fichier, ensure_ascii=False, indent=2)
    return publications


def cle_de(publication):
    return (publication.get("link") or publication.get("title") or "").rstrip("/")


def sauvegarder(publications_collectees):
    """Fusionne avec l'historique ; renvoie (nouvelles publications, premier lancement)."""
    os.makedirs("archives", exist_ok=True)
    chemin = "archives/publications.json"
    premier_lancement = not os.path.exists(chemin)
    anciennes = []
    if not premier_lancement:
        try:
            with open(chemin, "r", encoding="utf-8") as fichier:
                donnees = json.load(fichier)
                if isinstance(donnees, list):
                    anciennes = donnees
        except (json.JSONDecodeError, OSError):
            print("Attention : anciennes archives illisibles ; création d'une nouvelle liste.")

    # Ne garder que ce qui concerne la pharmacie d'officine (nouvelles publications ET historique).
    avant = len(anciennes)
    publications_collectees = [p for p in publications_collectees if est_pertinent(p)]
    anciennes = [a for a in anciennes if est_pertinent(a)]
    if avant != len(anciennes):
        print(f"Filtre officine : {avant - len(anciennes)} ancienne(s) publication(s) hors sujet retirée(s) des archives.")

    cles_anciennes = {cle_de(a) for a in anciennes}
    nouvelles, cles_nouvelles = [], set()
    for publication in publications_collectees:
        cle = cle_de(publication)
        if cle and cle not in cles_anciennes and cle not in cles_nouvelles:
            cles_nouvelles.add(cle)
            nouvelles.append(publication)

    uniques = {}
    for publication in anciennes + publications_collectees:
        cle = cle_de(publication)
        if cle:
            uniques.setdefault(cle, publication)
    # Ajoute résumé court, catégorie, priorité et date normalisée (utilisés par le tableau de bord).
    aujourdhui = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    for p in uniques.values():
        p.setdefault("date_ajout", aujourdhui)  # date de première détection
    resultat = [enrichir(p) for p in uniques.values()]
    for p in resultat:
        # Date d'affichage : date de publication si fiable, sinon date de détection.
        d = p.get("date_iso") or ""
        p["date_tri"] = d if d and d <= aujourdhui else p["date_ajout"]
    resultat.sort(key=lambda a: a["date_tri"], reverse=True)
    with open(chemin, "w", encoding="utf-8") as fichier:
        json.dump(resultat, fichier, ensure_ascii=False, indent=2)
    print(
        f"Archives enregistrées : {len(nouvelles)} nouvelle(s) publication(s), "
        f"{len(resultat)} au total."
    )
    return nouvelles, premier_lancement


def collecter():
    publications = []
    publications.extend(collecter_rss())
    publications.extend(collecter_pages_officielles())
    publications.extend(collecter_pages_surveillees())
    try:
        publications.extend(collecter_legifrance())
        print("Collecte du Journal officiel terminée.")
    except Exception as erreur:
        print("ERREUR pendant la collecte Légifrance :", erreur)
        print("Les publications des autres sources seront tout de même sauvegardées.")
    return sauvegarder(publications)


if __name__ == "__main__":
    collecter()
