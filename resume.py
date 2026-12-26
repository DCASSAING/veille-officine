"""Résumé, classement et niveau d'urgence : 100 % local, sans IA payante."""
import re
from datetime import datetime
from email.utils import parsedate_to_datetime

MOIS = {"janvier": 1, "février": 2, "fevrier": 2, "mars": 3, "avril": 4, "mai": 5, "juin": 6,
        "juillet": 7, "août": 8, "aout": 8, "septembre": 9, "octobre": 10, "novembre": 11,
        "décembre": 12, "decembre": 12}


def normaliser_date(texte):
    """Renvoie AAAA-MM-JJ à partir des formats rencontrés (RSS, ISO, '5 mars 2026'), sinon ''."""
    texte = (texte or "").strip()
    if not texte:
        return ""
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", texte)
    if m:
        return m.group(0)
    m = re.search(r"\b(\d{1,2})(?:er)?\s+([a-zéûè]+)\s+(20\d{2})\b", texte.lower())
    if m and m.group(2) in MOIS:
        try:
            return datetime(int(m.group(3)), MOIS[m.group(2)], int(m.group(1))).strftime("%Y-%m-%d")
        except ValueError:
            pass
    try:
        return parsedate_to_datetime(texte).strftime("%Y-%m-%d")
    except (TypeError, ValueError):
        return ""

CATEGORIES = [
    ("Ruptures et disponibilité", [
        "rupture", "tension d'approvisionnement", "disponibilité", "pénurie",
        "approvisionnement", "remise à disposition"]),
    ("Sécurité et rappels", [
        "rappel de lot", "rappel", "retrait", "pharmacovigilance", "matériovigilance",
        "effet indésirable", "alerte", "suspension", "contre-indication", "sécurité"]),
    ("Vaccination", [
        "vaccin", "vaccination", "vaccinal", "grippe", "covid", "pneumocoque", "zona",
        "méningocoque", "hpv", "coqueluche", "rougeole", "vrs"]),
    ("Rémunération et facturation", [
        "tarif", "remboursement", "honoraires", "rémunération", "convention",
        "facturation", "avenant", "prise en charge", "assurance maladie"]),
    ("Exercice et réglementation", [
        "décret", "arrêté", "code de la santé publique", "délivrance", "substitution",
        "dispensation", "officine", "pharmacien", "ordonnance", "prescription"]),
    ("Dispositifs médicaux", ["dispositif médical", "dispositifs médicaux", "matériovigilance"]),
]

MOTS_URGENTS = [
    "rappel de lot", "rappel de lots", "retrait", "suspension", "alerte",
    "rupture de stock", "interdiction", "contre-indication",
]
MOTS_IMPORTANTS = [
    "décret", "arrêté", "entre en vigueur", "à compter du", "convention", "avenant",
    "tarif", "calendrier vaccinal", "mise à jour détectée", "obligatoire", "recommandation",
]
MOTS_PHRASES = [
    "à compter du", "entre en vigueur", "obligatoire", "désormais", "pharmacien",
    "officine", "délivrance", "remboursement", "tarif", "rupture", "retrait", "rappel",
    "recommande", "autorise", "interdit", "vaccin",
]


def classer(titre, texte, source):
    base = (titre + " " + texte).lower()
    meilleur, meilleur_score = "Autres", 0
    for nom, mots in CATEGORIES:
        score = sum(base.count(mot) for mot in mots)
        if score > meilleur_score:
            meilleur, meilleur_score = nom, score
    return meilleur


CONTEXTE_PHARMA = [
    "pharmacie", "pharmacien", "officine", "médicament", "medicament", "vaccin",
    "dispositif médical", "dispositifs médicaux", "lot ", "lots ", "délivrance", "ordonnance",
]


def priorite(titre, texte, source):
    titre_min = titre.lower()
    base = (titre + " " + texte[:600]).lower()
    pharma = any(mot in base for mot in CONTEXTE_PHARMA)
    if any(mot in titre_min for mot in MOTS_URGENTS) and ("ANSM" in source or pharma):
        return "Urgent"
    if "Journal officiel" in source:
        return "Important" if pharma else "Information"
    if any(mot in base for mot in MOTS_IMPORTANTS):
        return "Important"
    return "Information"


def resumer(titre, texte, longueur_max=380):
    texte = " ".join((texte or "").split())
    # Journal officiel : on saute les visas ("Vu ...") pour résumer le dispositif lui-même.
    morceaux = re.split(r"\b(?:Arrête(?:nt)?|Décrète(?:nt)?|Décide(?:nt)?|Ordonne)\s*:", texte, maxsplit=1)
    if len(morceaux) == 2 and len(morceaux[1].strip()) > 30:
        texte = morceaux[1].strip()
    if not texte or texte.lower() == titre.lower():
        return ""
    if len(texte) <= longueur_max:
        return texte

    phrases = [p.strip() for p in re.split(r"(?<=[.!?])\s+", texte) if len(p.strip()) > 30]
    if not phrases:
        return texte[:longueur_max].rsplit(" ", 1)[0] + "…"

    mots_titre = {m for m in re.findall(r"\w{5,}", titre.lower())}
    notes = []
    for i, phrase in enumerate(phrases[:25]):
        bas = phrase.lower()
        note = sum(2 for mot in MOTS_PHRASES if mot in bas)
        note += sum(1 for mot in mots_titre if mot in bas)
        note += max(0, 3 - i)  # les premières phrases comptent davantage
        notes.append((note, i, phrase))

    choisies = sorted(sorted(notes, reverse=True)[:2], key=lambda x: x[1])
    resume = " ".join(p for _, _, p in choisies)
    if len(resume) > longueur_max:
        resume = resume[:longueur_max].rsplit(" ", 1)[0] + "…"
    return resume


def enrichir(publication):
    titre = publication.get("title", "")
    texte = publication.get("summary", "")
    source = publication.get("source", "")
    return {
        **publication,
        "resume_court": resumer(titre, texte),
        "categorie": classer(titre, texte, source),
        "priorite": priorite(titre, texte, source),
        "date_iso": normaliser_date(publication.get("date", "")),
    }
