"""Point d'entrée : collecte -> résumé -> mail."""
import os

from collecte import collecter
from resume import enrichir
from envoi import envoyer

# Au tout premier lancement, l'historique est vide : on évite d'envoyer des centaines d'articles.
MAX_PREMIER_LANCEMENT = 20
MAX_PAR_MAIL = 40  # au-delà, on garde les plus urgents ; tout reste dans les archives
ORDRE = {"Urgent": 0, "Important": 1, "Information": 2}


def main():
    nouvelles, premier_lancement = collecter()
    total = len(nouvelles)

    enrichies = [enrichir(p) for p in nouvelles]
    enrichies.sort(key=lambda p: str(p.get("date", "")), reverse=True)

    if premier_lancement:
        enrichies = sorted(enrichies, key=lambda p: str(p.get("date", "")), reverse=True)
        enrichies = enrichies[:MAX_PREMIER_LANCEMENT]
        enrichies.sort(key=lambda p: ORDRE[p["priorite"]])

    enrichies.sort(key=lambda p: ORDRE[p["priorite"]])
    enrichies = enrichies[:MAX_PAR_MAIL]

    if not enrichies:
        print("Aucune nouveauté aujourd'hui.")
        if os.getenv("ENVOYER_SI_VIDE", "false").lower() != "true":
            return
    envoyer(enrichies, premier_lancement, total)


if __name__ == "__main__":
    main()
