"""Envoi des invitations, création du compte d'un nouveau membre et lien
pour choisir un nouveau mot de passe."""
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.tokens import default_token_generator
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode
from django.utils.text import slugify

from .models import InvitationMembre


def nom_complet(user):
    if user is None:
        return "L'équipe de La Concorde"
    return user.get_full_name() or user.get_username()


def envoyer_invitation(invitation, jeton):
    """Envoie l'e-mail d'invitation. Laisse passer l'erreur SMTP éventuelle."""
    contexte = {
        "invitation": invitation,
        "lien": InvitationMembre.lien(jeton),
        "inviteur": nom_complet(invitation.invite_par),
        "expire_le": timezone.localtime(invitation.expire_le),
    }
    message = EmailMultiAlternatives(
        "Invitation : rejoignez l'espace des membres de La Concorde",
        render_to_string("comptes/emails/invitation.txt", contexte),
        to=[invitation.email],
        reply_to=[invitation.invite_par.email] if invitation.invite_par and invitation.invite_par.email else None,
    )
    message.attach_alternative(render_to_string("comptes/emails/invitation.html", contexte), "text/html")
    message.send()
    invitation.envoyee_le = timezone.now()
    invitation.save(update_fields=["envoyee_le"])


def identifiant_libre(prenom, nom):
    """Identifiant de connexion « prenom.nom » (sans accents), rendu unique."""
    Membre = get_user_model()
    base = ".".join(p for p in (slugify(prenom), slugify(nom)) if p)[:140] or "membre"
    identifiant, numero = base, 1
    while Membre.objects.filter(username__iexact=identifiant).exists():
        numero += 1
        identifiant = f"{base}{numero}"
    return identifiant


def creer_membre(invitation, prenom, nom, email, mot_de_passe):
    """Compte de simple membre : ni statut équipe, ni groupe, ni permission."""
    membre = get_user_model().objects.create_user(
        identifiant_libre(prenom, nom), email=email, password=mot_de_passe,
        first_name=prenom, last_name=nom, is_staff=False, is_superuser=False,
    )
    invitation.acceptee_le = timezone.now()
    invitation.membre = membre
    invitation.save(update_fields=["acceptee_le", "membre"])
    return membre


# --- Mot de passe oublié ------------------------------------------------------

def jours_validite_lien_mot_de_passe():
    return max(1, settings.PASSWORD_RESET_TIMEOUT // 86400)


def lien_mot_de_passe(membre):
    """Lien personnel pour choisir un nouveau mot de passe. Rien n'est
    enregistré : il ne fonctionne plus une fois le mot de passe changé, après
    une connexion du membre, ou passé PASSWORD_RESET_TIMEOUT."""
    uid = urlsafe_base64_encode(force_bytes(membre.pk))
    jeton = default_token_generator.make_token(membre)
    return settings.WAGTAILADMIN_BASE_URL.rstrip("/") + reverse("mot_de_passe_choisir", args=[uid, jeton])


def envoyer_lien_mot_de_passe(membre, lien, envoye_par):
    """Envoie le lien au membre. Laisse passer l'erreur SMTP éventuelle.
    « Répondre » écrit à la personne qui a envoyé le lien."""
    contexte = {
        "membre": membre,
        "lien": lien,
        "envoye_par": nom_complet(envoye_par),
        "jours": jours_validite_lien_mot_de_passe(),
    }
    message = EmailMultiAlternatives(
        "Choisissez un nouveau mot de passe — La Concorde",
        render_to_string("comptes/emails/mot_de_passe.txt", contexte),
        to=[membre.email],
        reply_to=[envoye_par.email] if envoye_par and envoye_par.email else None,
    )
    message.attach_alternative(render_to_string("comptes/emails/mot_de_passe.html", contexte), "text/html")
    message.send()
