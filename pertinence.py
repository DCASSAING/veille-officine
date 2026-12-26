"""Filtre de pertinence : ne garder que ce qui concerne la pharmacie d'officine.

Chaque publication reçoit un score :
  - termes propres à l'officine (poids élevé), cherchés dans le titre (x2) et dans le texte ;
  - termes de sujets voisins (poids moyen) ;
  - un bonus pour les sources spécialisées (ANSM : disponibilité, sécurité des médicaments) ;
  - des termes d'exclusion (vétérinaire, fonctionnaires, nominations...) qui écartent le texte
    sauf s'il parle explicitement de pharmaciens ou d'officine.
Les listes ci-dessous se modifient facilement : un terme par ligne, sans accent ni majuscule.
"""
import re
import unicodedata

SEUIL = 4

# (terme, poids)
TERMES = [
    # Cœur du métier
    ("pharmacien", 4), ("officine", 4), ("pharmacie d'officine", 4), ("fspf", 4), ("uspo", 4),
    ("ordre des pharmaciens", 4), ("convention nationale", 2),
    # Mots ambigus (brevet « délivré », ordonnance juridique, rupture de contrat...) : poids faible
    # seul, poids fort dans une expression propre à la pharmacie.
    ("delivrance", 1), ("delivrance de medicament", 4), ("delivrance des medicaments", 4),
    ("delivrance de produits", 3), ("dispensation", 3),
    ("ordonnance", 1), ("prescription medicale", 3), ("renouvellement d'ordonnance", 4),
    ("substitution", 1), ("droit de substitution", 4), ("substitution generique", 4),
    ("generique", 3), ("biosimilaire", 3), ("honoraires", 2), ("honoraires de dispensation", 4),
    ("remuneration", 1), ("remuneration des pharmaciens", 4),
    ("stupefiant", 3), ("trod", 3), ("test rapide d'orientation", 3),
    ("liste des specialites", 3), ("specialites pharmaceutiques", 3), ("prix des medicaments", 3),
    ("transparence", 1), ("smr", 1), ("asmr", 1),
    # Approvisionnement et sécurité
    ("rupture", 1), ("rupture de stock", 4), ("rupture d'approvisionnement", 4),
    ("tension d'approvisionnement", 3), ("approvisionnement en medicament", 3),
    ("rappel de lot", 4), ("rappel de produit", 3), ("retrait de lot", 4), ("retrait du marche", 3),
    ("pharmacovigilance", 3), ("effet indesirable", 2), ("contre-indication", 2),
    ("autorisation de mise sur le marche", 2), ("amm", 1), ("mesusage", 2),
    # Produits
    ("medicament", 3), ("antibiotique", 3), ("antibioresistance", 3), ("anticoagulant", 2),
    ("vaccin", 3), ("vaccination", 3), ("calendrier vaccinal", 4),
    ("dispositif medical", 1), ("orthese", 2), ("maintien a domicile", 2), ("glycemie", 3),
    ("autotest", 3), ("tensiometre", 3), ("pansement", 2), ("contention", 2),
    ("oxygene medicinal", 3), ("oxygenotherapie", 3),
    ("contraception", 3), ("contraceptif", 3), ("pilule", 2), ("cannabis medical", 2),
    ("nutrition enterale", 2), ("complement alimentaire", 2), ("phytotherapie", 2),
    # Sujets de santé publique traités au comptoir
    ("grippe", 2), ("covid", 2), ("bronchiolite", 2), ("coqueluche", 2), ("rougeole", 2),
    ("pneumocoque", 2), ("meningocoque", 2), ("hpv", 2), ("zona", 2), ("vrs", 1),
    ("bon usage", 2), ("assurance maladie", 1), ("tiers payant", 3), ("carte vitale", 2),
    ("ordonnance numerique", 4), ("dossier medical partage", 2), ("mon espace sante", 2),
    ("pharmacie", 2), ("pharmaceutique", 2), ("pharmacologique", 1),
]

# Sources dont le contenu est, par nature, proche du métier : bonus au score.
BONUS_SOURCES = [
    ("ANSM - Disponibilit", 3), ("ANSM - S", 1), ("ANSM - Informations de s", 1),
    ("ANSM", 1), ("FSPF", 4), ("Calendrier vaccinal", 4),
]

# Exclusions : écartent le texte sauf présence d'un terme de PROTECTION (officine, pharmacien...).
EXCLUSIONS = [
    "veterinaire", "denree", "phytopharmaceutique", "pesticide", "biocide", "engrais",
    "bonification indiciaire", "emplois eligibles", "admission a la retraite", "portant nomination",
    "portant nominations", "est nomme", "est nommee", "tableau d'avancement", "concours",
    "fonctionnaires", "corps des", "centre hospitalier", "praticien hospitalier",
    "pharmacie a usage interieur", "armees", "douane", "agricole", "peche", "sylvicole",
    "alimentation animale", "sante animale", "tabac", "alcool", "stationnement",
    "indemnite", "creation d'une commune", "conseil d'administration",
]
PROTECTION = ["pharmacien", "officine", "pharmacie d'officine"]

# Textes administratifs récurrents sans incidence pour une officine : écartés quoi qu'il arrive.
EXCLUSIONS_ABSOLUES = [
    "personnes autorisees a exercer en france la profession", "titre professionnel",
    "brevet d'aptitude", "licence d'entreprise", "avis d'insertion", "delegation de signature",
    "conseil d'etat statuant", "redevances de navigation", "elections des representants",
    "documents publies",
]


def normaliser(texte):
    texte = unicodedata.normalize("NFD", (texte or "").lower().replace("’", "'"))
    return "".join(c for c in texte if unicodedata.category(c) != "Mn")


def _cherche(terme, texte):
    # frontière de mot au début, pour que « vrs » ne trouve pas « servir »
    return re.search(r"(?<![a-z])" + re.escape(terme), texte) is not None


def evaluer(titre, texte, source=""):
    """Renvoie (score, motifs). Un score >= SEUIL signifie « pertinent pour l'officine »."""
    t = normaliser(titre)
    x = normaliser((texte or "")[:2500])
    score, motifs = 0, []
    for terme, poids in TERMES:
        if _cherche(terme, t):
            score += poids * 2
            motifs.append(terme)
        elif _cherche(terme, x):
            score += poids
            motifs.append(terme)
    for prefixe, bonus in BONUS_SOURCES:
        if (source or "").startswith(prefixe):
            score += bonus
            break
    if any(_cherche(e, t) for e in EXCLUSIONS_ABSOLUES):
        return 0, ["exclusion"]
    base = t + " " + x[:600]
    if any(_cherche(e, base) for e in EXCLUSIONS) and not any(_cherche(p, t + " " + x[:300]) for p in PROTECTION):
        score = min(score, SEUIL - 1)
        motifs.append("exclusion")
    return score, motifs


def est_pertinent(publication):
    score, _ = evaluer(publication.get("title", ""), publication.get("summary", ""),
                       publication.get("source", ""))
    return score >= SEUIL
