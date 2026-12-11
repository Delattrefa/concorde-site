"""
Tâches régulières du planning, à planifier toutes les 5 minutes (cPanel >
Tâches Cron), comme l'envoi des newsletters :

    */5 * * * * cd ~/concorde/src && DJANGO_SETTINGS_MODULE=concorde_site.settings.production \\
        ~/virtualenv/concorde/src/3.11/bin/python manage.py planning_taches >> ~/concorde/src/planning-cron.log 2>&1

1. Alerte « bénévoles manquants » : la veille, à partir de
   PLANNING_ALERTE_HEURE (9 h), pour chaque événement dont un créneau
   incomplet commence le lendemain. Une seule fois par événement ; tous
   les membres sont prévenus. Les événements du lendemain sont signalés
   ensemble, donc dans un seul e-mail par membre.
2. E-mails : les notifications en attente partent groupées, un seul
   e-mail par membre et par passage.

Un verrou fichier empêche deux passages de tourner en même temps (envoi
lent) : le second s'arrête aussitôt, sans rien faire. Il ne chargerait
pas inutilement le serveur et n'enverrait pas deux fois les mêmes e-mails.
"""
import fcntl
import logging
import os
from collections import defaultdict
from datetime import timedelta

from django.conf import settings
from django.core.mail import EmailMessage, get_connection
from django.core.management.base import BaseCommand
from django.template.loader import render_to_string
from django.utils import timezone

from planning import services
from planning.models import Creneau, Notification

logger = logging.getLogger("planning")


def alerter_creneaux_urgents():
    """Alerte de la veille. Une seule par événement, même s'il a plusieurs
    créneaux incomplets ou si des créneaux sont ajoutés après l'alerte :
    ses créneaux sont tous marqués « alerte envoyée »."""
    maintenant = timezone.localtime()
    if maintenant.hour < settings.PLANNING_ALERTE_HEURE:
        return 0
    deja_alertes = Creneau.objects.filter(alerte_envoyee=True).values("evenement")
    urgents = (
        Creneau.objects.a_combler()
        .filter(debut__date=maintenant.date() + timedelta(days=1))
        .exclude(evenement__in=deja_alertes)
        .select_related("evenement")
    )
    par_evenement = defaultdict(list)
    for creneau in urgents:
        par_evenement[creneau.evenement].append(creneau)
    for evenement, creneaux in par_evenement.items():
        manque = sum(c.besoin - c.nb_inscrits for c in creneaux)
        if evenement.reserve_aux_invites:
            destinataires = evenement.participants()
        else:
            destinataires = services.membres_actifs().values_list("pk", flat=True)
        debut = timezone.localtime(min(c.debut for c in creneaux))
        services.notifier(
            destinataires, Notification.URGENCE,
            f"Il manque {manque} bénévole{'s' if manque > 1 else ''} pour {evenement.titre} ({debut:%d/%m à %H:%M})",
            evenement.get_absolute_url() + "#creneaux",
        )
    Creneau.objects.filter(evenement__in=list(par_evenement)).update(alerte_envoyee=True)
    return len(par_evenement)


def envoyer_emails():
    a_envoyer = list(
        Notification.objects.filter(a_envoyer=True, envoyee_le=None)
        .select_related("destinataire").order_by("cree_le")[:2000]
    )
    par_membre = defaultdict(list)
    for n in a_envoyer:
        par_membre[n.destinataire].append(n)
    base = (getattr(settings, "WAGTAILADMIN_BASE_URL", "") or "").rstrip("/")
    envoyes, connexion = 0, get_connection()
    for membre, liste in par_membre.items():
        if membre.email and membre.is_active:
            contexte = {"membre": membre, "notifications": liste, "base": base}
            sujet = (f"La Concorde — Planning : {liste[0].texte}" if len(liste) == 1
                     else f"La Concorde — Planning : {len(liste)} nouveautés")
            message = EmailMessage(
                sujet[:150], render_to_string("planning/emails/notifications.txt", contexte),
                to=[membre.email], connection=connexion,
            )
            try:
                message.send()
                envoyes += 1
            except Exception:
                logger.exception("Planning : e-mail non envoyé à %s", membre.email)
                continue
        Notification.objects.filter(pk__in=[n.pk for n in liste]).update(envoyee_le=timezone.now())
    return envoyes


def chemin_verrou():
    dossier = os.path.join(settings.BASE_DIR, "tmp")
    os.makedirs(dossier, exist_ok=True)
    return os.path.join(dossier, "planning-taches.lock")


class Command(BaseCommand):
    help = "Alertes des créneaux urgents et envoi groupé des notifications du planning par e-mail."

    def handle(self, *args, **options):
        # Libéré par le système si le processus s'arrête brutalement
        with open(chemin_verrou(), "w") as verrou:
            try:
                fcntl.flock(verrou, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                logger.info("Planning : passage précédent encore en cours, rien n'est fait.")
                return
            try:
                self.traiter()
            finally:
                fcntl.flock(verrou, fcntl.LOCK_UN)

    def traiter(self):
        urgents = alerter_creneaux_urgents()
        envoyes = envoyer_emails()
        if urgents or envoyes:
            self.stdout.write(f"{timezone.localtime():%d/%m/%Y %H:%M} : {urgents} créneau(x) urgent(s) signalé(s), "
                              f"{envoyes} e-mail(s) envoyé(s).")
