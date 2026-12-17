import feedparser
import json
import re
import hashlib
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen

# VEILLE OFFICINE - Version initiale
# Les flux sont des sources officielles.
# Les sources sans flux vérifié seront ajoutées ensuite.

SOURCES = {
    "HAS - Recommandations et guides":
        "https://www.has-sante.fr/feed/Rss2.jsp?id=p_3081452",
    "HAS - Actualités":
        "https://www.has-sante.fr/feed/Rss2.jsp?id=p_3081656",
    "Santé publique France":
        "https://www.santepubliquefrance.fr/rss",
    "ANSES":
        "https://www.anses.fr/fr/rss.xml",
}

SOURCES_A_COMPLETER = {
    "Légifrance / Journal officiel",
    "ANSM",
    "Assurance maladie / Ameli",
    "Ministère de la Santé",
    "EUR-Lex",
    "CEPS",
    "HCSP",
    "Vaccination Info Service",
}

MOTS_CLES = [
    "pharmacie", "pharmacien", "officine", "médicament",
    "dispensation", "prescription", "remboursement",
    "vaccination", "vaccin", "calendrier vaccinal",
    "grippe", "covid", "pneumocoque", "zona",
    "méningocoque", "hpv", "papillomavirus",
    "coqueluche", "rougeole", "vrs", "bronchiolite",
    "grossesse", "immunodépression", "personnes âgées",
    "rupture", "indisponibilité", "pharmacovigilance",
    "dispositif médical", "convention pharmaceutique",
    "rémunération", "honoraires", "santé publique"
]

DOSSIER = Path("archives")
DOSSIER.mkdir(exist_ok=True)
FICHIER = DOSSIER / "publications.json"


def charger_archives():
    if FICHIER.exists():
        return json.loads(FICHIER.read_text(encoding="utf-8"))
    return {}


def est_pertinent(texte):
    texte = texte.lower()
    return any(mot in texte for mot in MOTS_CLES)


def collecter():
    archives = charger_archives()
    nouveaux = []

    for nom, url in SOURCES.items():
        try:
            requete = Request(
                url,
                headers={"User-Agent": "VeilleOfficine/1.0"}
            )
            with urlopen(requete, timeout=25) as reponse:
                contenu = reponse.read()

            flux = feedparser.parse(contenu)

            for entree in flux.entries:
                titre = entree.get("title", "").strip()
                lien = entree.get("link", "").strip()
                resume = re.sub(
                    r"<[^>]+>", " ",
                    entree.get("summary", "")
                ).strip()

                texte = titre + " " + resume

                if not titre or not lien or not est_pertinent(texte):
                    continue

                identifiant = hashlib.sha256(
                    lien.encode("utf-8")
                ).hexdigest()

                if identifiant in archives:
                    continue

                publication = {
                    "source": nom,
                    "titre": titre,
                    "resume": resume,
                    "lien_officiel": lien,
                    "date_publication": entree.get(
                        "published", "Date non précisée"
                    ),
                    "date_collecte": datetime.now(
                        timezone.utc
                    ).isoformat(),
                    "statut_juridique": "À vérifier",
                    "priorite": "À qualifier",
                    "analyse_officine": "Analyse à réaliser",
                }

                archives[identifiant] = publication
                nouveaux.append(publication)

        except Exception as erreur:
            print(f"Erreur sur {nom}: {erreur}")

    FICHIER.write_text(
        json.dumps(archives, ensure_ascii=False, indent=2),
        encoding="utf-8"
    )

    print(f"{len(nouveaux)} nouvelle(s) publication(s).")
    return nouveaux


if __name__ == "__main__":
    collecter()
