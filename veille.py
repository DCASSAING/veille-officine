import os
import json
import feedparser
import requests

# Connexion à Légifrance en environnement Production
URL_TOKEN = "https://oauth.piste.gouv.fr/api/oauth/token"
URL_API = "https://api.piste.gouv.fr/dila/legifrance/lf-engine-app"

SOURCES = {
    "HAS - Recommandations et guides": "https://www.has-sante.fr/feed/Rss2.jsp?id=p_3081452",
    "HAS - Actualités": "https://www.has-sante.fr/feed/Rss2.jsp?id=p_3081656",
    "Santé publique France": "https://www.santepubliquefrance.fr/rss",
    "ANSES": "https://www.anses.fr/fr/rss.xml",
}

MOTS_CLES = [
    "pharmacie", "pharmacien", "officine", "vaccin", "vaccination",
    "médicament", "medicament", "santé", "sante", "grippe",
    "covid", "pneumocoque", "zona", "méningocoque", "meningocoque",
    "hpv", "coqueluche", "rougeole", "bronchiolite", "vrs",
    "grossesse", "immunodépression", "immunodepression",
    "personnes âgées", "personnes agees"
]


def obtenir_jeton():
    client_id = os.getenv("PISTE_CLIENT_ID")
    client_secret = os.getenv("PISTE_CLIENT_SECRET")

    if not client_id or not client_secret:
        raise RuntimeError("Identifiants PISTE absents dans GitHub.")

    reponse = requests.post(
        URL_TOKEN,
        data={
            "grant_type": "client_credentials",
            "client_id": client_id,
            "client_secret": client_secret,
            "scope": "openid"
        },
        timeout=30
    )
    reponse.raise_for_status()

    return reponse.json()["access_token"]


def tester_connexion_legifrance():
    jeton = obtenir_jeton()

    reponse = requests.get(
        URL_API + "/list/ping",
        headers={"Authorization": "Bearer " + jeton},
        timeout=30
    )
    reponse.raise_for_status()

    print("Connexion à l'API Légifrance réussie.")


def contient_un_mot_cle(texte):
    texte = texte.lower()
    return any(mot in texte for mot in MOTS_CLES)


def collecter():
    publications = []

    try:
        tester_connexion_legifrance()
    except Exception as erreur:
        print("Connexion Légifrance non validée :", erreur)

    for nom_source, adresse in SOURCES.items():
        print(f"Lecture de la source : {nom_source}")

        try:
            flux = feedparser.parse(adresse)

            for article in flux.entries:
                titre = article.get("title", "Sans titre")
                resume = article.get("summary", "")
                lien = article.get("link", "")
                date = article.get("published", article.get("updated", ""))

                if contient_un_mot_cle(f"{titre} {resume}"):
                    publications.append({
                        "title": titre,
                        "summary": resume,
                        "date": date,
                        "link": lien,
                        "source": nom_source
                    })

        except Exception as erreur:
            print(f"Erreur sur {nom_source} :", erreur)

    uniques = {}
    for publication in publications:
        cle = publication["link"] or publication["title"]
        uniques[cle] = publication

    resultat = list(uniques.values())
    resultat.sort(
        key=lambda article: article["date"],
        reverse=True
    )

    os.makedirs("archives", exist_ok=True)

    with open(
        "archives/publications.json",
        "w",
        encoding="utf-8"
    ) as fichier:
        json.dump(resultat, fichier, ensure_ascii=False, indent=2)

    print(f"Collecte terminée : {len(resultat)} publication(s).")


if __name__ == "__main__":
    collecter()
