
import os
import json
import logging
from datetime import datetime, timezone

import feedparser

# Sources RSS actuellement configurées.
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

def contient_un_mot_cle(texte):
    texte = texte.lower()
    return any(mot in texte for mot in MOTS_CLES)

def collecter():
    publications = []
    erreurs = []

    for nom_source, adresse in SOURCES.items():
        print(f"Lecture de la source : {nom_source}")

        try:
            flux = feedparser.parse(adresse)

            if getattr(flux, "bozo", False):
                print(f"Attention : flux possiblement incomplet : {nom_source}")

            for article in flux.entries:
                titre = article.get("title", "Sans titre")
                resume = article.get("summary", "")
                lien = article.get("link", "")
                date = article.get("published", article.get("updated", ""))

                texte = f"{titre} {resume}"

                if not contient_un_mot_cle(texte):
                    continue

                publications.append({
                    "title": titre,
                    "summary": resume,
                    "date": date,
                    "link": lien,
                    "source": nom_source
                })

        except Exception as erreur:
            message = f"{nom_source} : {erreur}"
            erreurs.append(message)
            print(f"Erreur : {message}")

    # Éviter les doublons en utilisant le lien.
    uniques = {}
    for publication in publications:
        cle = publication["link"] or publication["title"]
        uniques[cle] = publication

    resultat = list(uniques.values())
    resultat.sort(key=lambda article: article["date"], reverse=True)

    os.makedirs("archives", exist_ok=True)

    donnees = {
        "date_collecte": datetime.now(timezone.utc).isoformat(),
        "nombre_publications": len(resultat),
        "erreurs": erreurs,
        "publications": resultat
    }

    with open("archives/publications.json", "w", encoding="utf-8") as fichier:
        json.dump(donnees, fichier, ensure_ascii=False, indent=2)

    print(f"Collecte terminée : {len(resultat)} publication(s).")
    print("Fichier créé : archives/publications.json")

if __name__ == "__main__":
    collecter()
