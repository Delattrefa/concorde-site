"""
Vérifie que la page Contact publiée a une adresse de destinataire.

L'admin l'exige pour publier, mais un import de base (loaddata) n'est pas
contrôlé et peut la vider. Les messages partent alors à l'adresse de
secours (CONTACT_DESTINATAIRE_SECOURS).

La commande avertit sans rien modifier et sans faire échouer le
déploiement.

Usage : python manage.py verifier_page_contact
"""
from django.conf import settings
from django.core.management.base import BaseCommand

from contact.models import ContactPage


class Command(BaseCommand):
    help = "Avertit si la page Contact publiée n'a pas d'adresse de destinataire."

    def handle(self, *args, **options):
        pages = [page for page in ContactPage.objects.live() if not page.destinataires()]
        if not pages:
            self.stdout.write("Destinataire de la page Contact : rien à signaler.")
            return
        self.stderr.write(self.style.WARNING("⚠ Page Contact sans destinataire :"))
        for page in pages:
            self.stderr.write(f"  - « {page.title} »")
        self.stderr.write(
            "  En attendant, les messages partent à l'adresse de secours "
            f"({settings.CONTACT_DESTINATAIRE_SECOURS}). Admin Wagtail → Pages → Contact → "
            "Modifier → Notification par e-mail : remplir le destinataire, vérifier "
            "l'expéditeur, puis Publier."
        )
