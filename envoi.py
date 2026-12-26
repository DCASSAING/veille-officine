"""Construction et envoi du mail quotidien (SMTP Gmail, gratuit)."""
import os
import smtplib
import html as h
from collections import defaultdict
from datetime import datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

ORDRE_PRIORITES = ["Urgent", "Important", "Information"]
COULEURS = {"Urgent": "#b42318", "Important": "#b54708", "Information": "#175cd3"}


def construire_html(publications, premier_lancement=False, total=None):
    date = datetime.now().strftime("%d/%m/%Y")
    parties = [
        "<html><body style=\"font-family:Arial,sans-serif;max-width:720px;margin:auto;color:#222\">",
        f"<h2>Veille officine – {date}</h2>",
        f"<p>{len(publications)} nouveauté(s) détectée(s)"
        + (f", les {len(publications)} plus importantes sont listées ci-dessous (total : {total})."
           if total and total > len(publications) else ".")
        + "</p>",
    ]
    if premier_lancement:
        parties.append(
            "<p><i>Premier lancement : seules les publications les plus récentes sont listées.</i></p>"
        )

    par_priorite = defaultdict(list)
    for p in publications:
        par_priorite[p["priorite"]].append(p)

    for niveau in ORDRE_PRIORITES:
        elements = par_priorite.get(niveau)
        if not elements:
            continue
        parties.append(
            f"<h3 style=\"color:{COULEURS[niveau]};border-bottom:2px solid {COULEURS[niveau]}\">"
            f"{niveau} ({len(elements)})</h3>"
        )
        for p in elements:
            parties.append("<div style=\"margin:0 0 16px 0\">")
            parties.append(
                f"<a href=\"{h.escape(p['link'], quote=True)}\" style=\"font-weight:bold;"
                f"text-decoration:none\">{h.escape(p['title'])}</a><br>"
                f"<span style=\"color:#666;font-size:12px\">{h.escape(p['source'])} · "
                f"{h.escape(p['categorie'])} · {h.escape(str(p.get('date', '')))}</span>"
            )
            if p.get("resume_court"):
                parties.append(f"<div style=\"margin-top:4px\">{h.escape(p['resume_court'])}</div>")
            parties.append("</div>")

    parties.append("</body></html>")
    return "\n".join(parties)


def envoyer(publications, premier_lancement=False, total=None):
    utilisateur = os.getenv("GMAIL_USER")
    mot_de_passe = os.getenv("GMAIL_APP_PASSWORD")
    destinataire = os.getenv("MAIL_TO") or utilisateur

    if not utilisateur or not mot_de_passe:
        raise RuntimeError("GMAIL_USER et GMAIL_APP_PASSWORD doivent être définis.")

    message = MIMEMultipart("alternative")
    urgentes = sum(1 for p in publications if p["priorite"] == "Urgent")
    sujet = f"Veille officine – {datetime.now().strftime('%d/%m/%Y')} – {len(publications)} nouveauté(s)"
    if urgentes:
        sujet += f" dont {urgentes} urgente(s)"
    message["Subject"] = sujet
    message["From"] = utilisateur
    message["To"] = destinataire
    message.attach(MIMEText(construire_html(publications, premier_lancement, total), "html", "utf-8"))

    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=60) as serveur:
        serveur.login(utilisateur, mot_de_passe)
        serveur.sendmail(utilisateur, [destinataire], message.as_string())
    print(f"Mail envoyé à {destinataire} : {len(publications)} nouveauté(s).")
