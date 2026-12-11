"""
Vues de l'application 'calendrier'.

Organisation (méthode CRUD) :

- Calendrier mensuel  : lecture seule (affichage), pas de modèle direct.
- Activite             : Create, Read (Detail), Update, Delete
                        (+ Read/List via le calendrier lui-même).
- Reservation          : Create (public), Read (Detail/List, admin),
                        Update (traitement : validation/refus, admin),
                        Delete (admin).
"""
from datetime import date, datetime
from urllib.parse import urlencode

import logging

from django.contrib import messages
from django.core.mail import EmailMessage
from django.contrib.auth.decorators import login_required, user_passes_test
from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.core.exceptions import PermissionDenied
from django.core.files.base import ContentFile
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.db import transaction
from django.db.models import Q, Sum
from django.urls import reverse, reverse_lazy
from django.views import View
from django.views.decorators.http import require_POST
from django.views.generic import CreateView, DeleteView, DetailView, ListView, UpdateView

from django.utils.dates import MONTHS, WEEKDAYS
from django.utils import timezone

from concorde_site.antispam import compter_envoi, est_un_robot, limite_atteinte

from .contrats import VARIABLES_DISPONIBLES, AIDE_MISE_EN_FORME, generer_pdf_contrat, nom_fichier_contrat
from .forms import ReponseReservationForm
from .notifications import signaler_nouvelle_demande
from .forms import ActiviteForm, AnnexeContratForm, MiseEnPageContratForm, ReservationAdminForm, SuiviPaiementFormSet, images_de_signature, ArticleContratForm, ContratLocationForm, ReservationForm
from .models import (
    Activite,
    AnnexeContrat,
    ArticleContrat,
    ContratLocation,
    MessageReservation,
    MiseEnPageContrat,
    Reservation,
    demandes_en_attente_sur,
    occupations_sur,
)
from .utils import construire_semaines_du_mois, mois_adjacent


# Demandes de réservation publiques acceptées par heure et par adresse IP.
LIMITE_DEMANDES_PAR_IP = 5


logger = logging.getLogger(__name__)


# Mois ouverts aux visiteurs non connectés : ceux de la liste des années
# (2 ans avant, 3 ans après l'année en cours). Au-delà, erreur 404 : sans
# limite, les robots suivent « Mois suivant » à l'infini et épuisent la
# limite de requêtes simultanées d'o2switch (erreur 508).
ANNEES_AVANT, ANNEES_APRES = 2, 3


def annees_consultables():
    annee = date.today().year
    return range(annee - ANNEES_AVANT, annee + ANNEES_APRES + 1)


def mois_consultable(user, annee):
    return user.is_authenticated or annee in annees_consultables()


def _est_administrateur(user):
    """Fonction de test utilisée par user_passes_test / UserPassesTestMixin :
    seul le personnel (is_staff) peut administrer les réservations."""
    return user.is_authenticated and user.is_staff


# ---------------------------------------------------------------------------
# CALENDRIER MENSUEL (vue principale de l'application)
# ---------------------------------------------------------------------------
class CalendrierMoisView(View):
    """Affiche le calendrier d'un mois donné, avec navigation par mois/année
    (boutons précédent/suivant + listes déroulantes).

    URL sans paramètre  -> mois en cours.
    URL avec annee/mois -> mois demandé.
    """

    template_name = "calendrier/calendrier_mois.html"

    def get(self, request, annee=None, mois=None):
        aujourdhui = date.today()
        annee = annee or aujourdhui.year
        mois = mois or aujourdhui.month

        # Garde-fou : normalise un mois hors bornes (ex: navigation en JS
        # désactivé, ou saisie manuelle d'URL) plutôt que de planter.
        if not 1 <= mois <= 12:
            annee, mois = mois_adjacent(annee, 1, (mois - 1))
        if not mois_consultable(request.user, annee):
            raise Http404("Mois hors du calendrier public.")

        semaines = construire_semaines_du_mois(annee, mois, request.user)

        annee_precedente, mois_precedent = mois_adjacent(annee, mois, -1)
        annee_suivante, mois_suivant = mois_adjacent(annee, mois, +1)

        contexte = {
            "semaines": semaines,
            "annee": annee,
            "mois": mois,
            "nom_mois": MONTHS[mois],
            # Django fournit WEEKDAYS avec 0=lundi ... 6=dimanche
            "jours_semaine": [WEEKDAYS[i] for i in range(7)],
            "annee_precedente": annee_precedente,
            "mois_precedent": mois_precedent,
            "annee_suivante": annee_suivante,
            "mois_suivant": mois_suivant,
            "precedent_consultable": mois_consultable(request.user, annee_precedente),
            "suivant_consultable": mois_consultable(request.user, annee_suivante),
            # Pour les listes déroulantes de navigation rapide
            "liste_mois": MONTHS,  # dict {1: "janvier", 2: "février", ...}
            "liste_annees": annees_consultables(),
            "est_administrateur": _est_administrateur(request.user),
            "nb_demandes_en_attente": (
                Reservation.objects.filter(statut=Reservation.STATUT_ATTENTE).count()
                if _est_administrateur(request.user)
                else 0
            ),
        }
        return render(request, self.template_name, contexte)


@require_POST
def aller_a_mois(request):
    """Traite la soumission des listes déroulantes mois/année de navigation
    rapide et redirige vers le mois choisi."""
    try:
        annee = int(request.POST.get("annee"))
        mois = int(request.POST.get("mois"))
    except (TypeError, ValueError):
        messages.error(request, "Mois ou année invalide.")
        return redirect("calendrier:mois_courant")
    return redirect("calendrier:mois", annee=annee, mois=mois)


def jour_action(request, annee, mois, jour):
    """Point d'entrée appelé lors du clic sur une case du calendrier.

    - Administrateur        -> choix : ajouter une activité ou une
                                réservation de salle (date pré-remplie).
    - Utilisateur connecté  -> formulaire d'ajout d'activité (date pré-remplie).
    - Visiteur non connecté -> formulaire de demande de réservation de salle
                                (date pré-remplie).
    """
    try:
        date_cible = date(annee, mois, jour)
    except ValueError:
        raise PermissionDenied("Date invalide.")
    if not mois_consultable(request.user, annee):
        raise Http404("Jour hors du calendrier public.")

    date_str = date_cible.isoformat()

    # Administrateur : choix entre une activité et une réservation de salle.
    if _est_administrateur(request.user):
        return render(request, "calendrier/jour_choix.html", {
            "date_cible": date_cible,
            "url_activite": f"{reverse('calendrier:activite_ajouter')}?date={date_str}",
            "url_reservation": f"{reverse('calendrier:reservation_ajouter')}?date={date_str}",
        })

    if request.user.is_authenticated:
        url = reverse("calendrier:activite_ajouter")
    else:
        url = reverse("calendrier:reservation_demander")
    return redirect(f"{url}?date={date_str}")


# ---------------------------------------------------------------------------
# CRUD — ACTIVITÉS (réservé aux utilisateurs connectés)
# ---------------------------------------------------------------------------
class ActiviteCreateView(LoginRequiredMixin, CreateView):
    """CREATE — Ajout d'une activité. Réservé aux utilisateurs connectés."""

    model = Activite
    form_class = ActiviteForm
    template_name = "calendrier/activite_form.html"
    login_url = "login"

    def get_initial(self):
        """Pré-remplit les dates de début et de fin si une date a été
        transmise depuis le calendrier (clic sur une case du jour) : les
        deux champs sont pré-remplis avec cette même date, l'utilisateur
        peut ensuite étendre la date de fin pour une activité de plusieurs
        jours."""
        initial = super().get_initial()
        date_str = self.request.GET.get("date")
        if date_str:
            try:
                date_cible = datetime.strptime(date_str, "%Y-%m-%d").date()
                initial["date_debut"] = date_cible
                initial["date_fin"] = date_cible
            except ValueError:
                pass
        return initial

    def form_valid(self, form):
        # L'auteur n'est jamais un champ du formulaire : il est déduit de
        # l'utilisateur connecté, pour des raisons de sécurité.
        form.instance.auteur = self.request.user
        messages.success(self.request, "L'activité a bien été ajoutée au calendrier.")
        return super().form_valid(form)

    def get_success_url(self):
        return reverse(
            "calendrier:mois",
            kwargs={"annee": self.object.date_debut.year, "mois": self.object.date_debut.month},
        )


class ActiviteDetailView(DetailView):
    """READ — Détail d'une activité, avec vérification de la visibilité
    (publique / privée) selon l'utilisateur consultant la page."""

    model = Activite
    template_name = "calendrier/activite_detail.html"
    context_object_name = "activite"

    def get_object(self, queryset=None):
        activite = super().get_object(queryset)
        if not activite.est_visible_par(self.request.user):
            # Une activité privée ne doit jamais fuiter vers un visiteur
            # non connecté, même en devinant l'URL.
            raise PermissionDenied("Cette activité n'est pas accessible.")
        return activite

    def get_context_data(self, **kwargs):
        contexte = super().get_context_data(**kwargs)
        contexte["peut_modifier"] = self.object.peut_etre_modifiee_par(self.request.user)
        return contexte


class ActivitePermissionMixin(UserPassesTestMixin):
    """Mixin commun à la modification et à la suppression : seuls l'auteur
    de l'activité et les administrateurs y sont autorisés."""

    raise_exception = True

    def test_func(self):
        activite = self.get_object()
        return activite.peut_etre_modifiee_par(self.request.user)


class ActiviteUpdateView(LoginRequiredMixin, ActivitePermissionMixin, UpdateView):
    """UPDATE — Modification d'une activité existante."""

    model = Activite
    form_class = ActiviteForm
    template_name = "calendrier/activite_form.html"
    login_url = "login"

    def form_valid(self, form):
        messages.success(self.request, "L'activité a bien été modifiée.")
        return super().form_valid(form)

    def get_success_url(self):
        return reverse(
            "calendrier:mois",
            kwargs={"annee": self.object.date_debut.year, "mois": self.object.date_debut.month},
        )


class ActiviteDeleteView(LoginRequiredMixin, ActivitePermissionMixin, DeleteView):
    """DELETE — Suppression d'une activité."""

    model = Activite
    template_name = "calendrier/activite_confirm_delete.html"
    login_url = "login"
    context_object_name = "activite"

    def form_valid(self, form):
        debut, fin = self.object.date_debut, self.object.date_fin
        reponse = super().form_valid(form)
        if _est_administrateur(self.request.user):
            _signaler_liste_attente(self.request, debut, fin)
        return reponse

    def get_success_url(self):
        messages.success(self.request, "L'activité a bien été supprimée.")
        return reverse(
            "calendrier:mois",
            kwargs={"annee": self.object.date_debut.year, "mois": self.object.date_debut.month},
        )


def _signaler_liste_attente(request, debut, fin, exclure=None):
    """Après une libération de dates (annulation, suppression), signale à
    l'administrateur les demandes en attente qui peuvent être validées."""
    en_attente = list(demandes_en_attente_sur(debut, fin, exclure))
    if en_attente:
        noms = ", ".join(r.nom_court for r in en_attente[:5])
        messages.info(
            request,
            f"{len(en_attente)} demande(s) en attente sur ces dates : {noms}. "
            "Vous pouvez maintenant la ou les valider dans « Gérer les demandes de réservation ».",
        )


# ---------------------------------------------------------------------------
# CRUD — RÉSERVATIONS DE SALLE
# ---------------------------------------------------------------------------
class ReservationCreateView(CreateView):
    """CREATE — Formulaire public de demande de réservation de salle.
    Volontairement accessible sans connexion (voir consignes)."""

    model = Reservation
    form_class = ReservationForm
    template_name = "calendrier/reservation_form.html"

    def get_initial(self):
        """Pré-remplit les dates de début et de fin si une date a été
        transmise depuis le calendrier (clic sur une case du jour)."""
        initial = super().get_initial()
        date_str = self.request.GET.get("date")
        if date_str:
            try:
                date_cible = datetime.strptime(date_str, "%Y-%m-%d").date()
                initial["date_debut"] = date_cible
                initial["date_fin"] = date_cible
            except ValueError:
                pass
        return initial

    def form_valid(self, form):
        message_succes = (
            "Votre demande de réservation a bien été envoyée. "
            "Un administrateur l'examinera dans les meilleurs délais."
        )
        if est_un_robot(self.request):
            # Robot : rien n'est enregistré, mais on fait comme si.
            messages.success(self.request, message_succes)
            debut = form.cleaned_data["date_debut"]
            return redirect("calendrier:mois", annee=debut.year, mois=debut.month)
        if limite_atteinte(self.request, "calendrier-reservation", LIMITE_DEMANDES_PAR_IP):
            form.add_error(None, "Trop de demandes envoyées depuis votre connexion. Réessayez dans une heure.")
            return self.form_invalid(form)

        compter_envoi(self.request, "calendrier-reservation")
        messages.success(self.request, message_succes)
        reponse = super().form_valid(form)
        demande = self.object
        transaction.on_commit(lambda: signaler_nouvelle_demande(demande))
        return reponse

    def get_success_url(self):
        return reverse(
            "calendrier:mois",
            kwargs={"annee": self.object.date_debut.year, "mois": self.object.date_debut.month},
        )


class ReservationAdminCreateView(UserPassesTestMixin, CreateView):
    """CREATE — Réservation de salle encodée directement par un
    administrateur. Validée par défaut : elle apparaît aussitôt comme
    « salle réservée » dans le calendrier, et le contrat peut être rédigé."""

    model = Reservation
    form_class = ReservationAdminForm
    template_name = "calendrier/reservation_form.html"
    raise_exception = True

    def test_func(self):
        return _est_administrateur(self.request.user)

    def get_initial(self):
        initial = super().get_initial()
        initial["statut"] = Reservation.STATUT_VALIDEE
        date_str = self.request.GET.get("date")
        if date_str:
            try:
                date_cible = datetime.strptime(date_str, "%Y-%m-%d").date()
                initial["date_debut"] = date_cible
                initial["date_fin"] = date_cible
            except ValueError:
                pass
        return initial

    def get_context_data(self, **kwargs):
        contexte = super().get_context_data(**kwargs)
        contexte["ajout_admin"] = True
        return contexte

    def form_valid(self, form):
        if form.instance.statut != Reservation.STATUT_ATTENTE:
            form.instance.traite_par = self.request.user
            form.instance.date_traitement = timezone.now()
        reponse = super().form_valid(form)
        if form.mise_en_attente:
            messages.warning(
                self.request,
                f"La salle est déjà occupée à ces dates ({' ; '.join(form.mise_en_attente)}). "
                f"La réservation de {self.object.nom_court} a été enregistrée "
                "EN ATTENTE : elle pourra être validée si la date se libère.",
            )
        else:
            messages.success(
                self.request,
                f"La réservation de {self.object.nom_court} a été enregistrée "
                f"({self.object.get_statut_display().lower()}).",
            )
        return reponse

    def get_success_url(self):
        # Page de la réservation : accès direct à la rédaction du contrat.
        return reverse("calendrier:reservation_detail", kwargs={"pk": self.object.pk})


class ReservationUpdateView(UserPassesTestMixin, UpdateView):
    """UPDATE — Modification d'une réservation existante (coordonnées,
    dates, message...), comme pour une activité. Réservé aux
    administrateurs : une réservation est soumise anonymement, il n'y a
    pas d'auteur connecté à qui en confier la modification côté site."""

    model = Reservation
    form_class = ReservationForm
    template_name = "calendrier/reservation_form.html"
    context_object_name = "reservation"
    raise_exception = True

    def test_func(self):
        return _est_administrateur(self.request.user)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["mode"] = "admin"
        return kwargs

    def form_valid(self, form):
        if form.mise_en_attente:
            messages.warning(
                self.request,
                f"La salle est déjà occupée à ces dates ({' ; '.join(form.mise_en_attente)}) : "
                "la réservation a été modifiée et remise EN ATTENTE.",
            )
        else:
            messages.success(self.request, "La réservation a bien été modifiée.")
        return super().form_valid(form)

    def get_success_url(self):
        return reverse("calendrier:reservation_detail", kwargs={"pk": self.object.pk})


class ReservationListView(UserPassesTestMixin, ListView):
    """READ (liste) — Tableau de bord des demandes de réservation.
    Réservé aux administrateurs (is_staff)."""

    model = Reservation
    template_name = "calendrier/reservation_liste.html"
    context_object_name = "reservations"
    paginate_by = 20
    raise_exception = True

    def test_func(self):
        return _est_administrateur(self.request.user)

    def get_queryset(self):
        queryset = super().get_queryset()
        statut = self.request.GET.get("statut")
        if statut in dict(Reservation.STATUT_CHOICES):
            queryset = queryset.filter(statut=statut)
        return queryset

    def get_context_data(self, **kwargs):
        contexte = super().get_context_data(**kwargs)
        contexte["statut_filtre"] = self.request.GET.get("statut", "")
        contexte["statut_choices"] = Reservation.STATUT_CHOICES
        return contexte


class ReservationDetailView(UserPassesTestMixin, DetailView):
    """READ (détail) — Coordonnées complètes d'une demande.
    Réservé aux administrateurs : ces données ne doivent jamais être
    visibles par un visiteur ou un membre non-staff."""

    model = Reservation
    template_name = "calendrier/reservation_detail.html"
    context_object_name = "reservation"
    raise_exception = True

    def test_func(self):
        return _est_administrateur(self.request.user)

    def get_context_data(self, **kwargs):
        contexte = super().get_context_data(**kwargs)
        contexte["lien_reponse"] = self.object.lien_reponse_email(self.request.user.get_full_name())
        contexte["messages_envoyes"] = self.object.messages.select_related("envoye_par")
        return contexte


@user_passes_test(_est_administrateur, login_url="login")
def reservation_repondre(request, pk):
    """Répondre au demandeur depuis le site, avec des pièces jointes. L'envoi
    est gardé dans l'historique de la demande (sans les fichiers)."""
    reservation = get_object_or_404(Reservation, pk=pk)
    contrat = getattr(reservation, "contrat", None)
    options = {"contrat": contrat, "copie_possible": bool(request.user.email)}
    if request.method == "POST":
        form = ReponseReservationForm(request.POST, request.FILES, **options)
        if form.is_valid():
            donnees = form.cleaned_data
            email = EmailMessage(
                donnees["objet"], donnees["message"], to=[reservation.email],
                bcc=[request.user.email] if donnees.get("copie") else None,
            )
            noms = []
            for fichier in donnees["pieces_jointes"]:
                email.attach(fichier.name, fichier.read(), fichier.content_type or None)
                noms.append(fichier.name)
            if donnees.get("joindre_contrat"):
                nom = contrat.fichier_pdf.name.rsplit("/", 1)[-1]
                with contrat.fichier_pdf.open("rb") as pdf:
                    email.attach(nom, pdf.read(), "application/pdf")
                noms.append(nom)
            try:
                email.send()
            except Exception:
                logger.exception("Réponse à la demande %s non envoyée", reservation.pk)
                messages.error(request, "L'e-mail n'a pas pu partir. Réessayez dans quelques minutes "
                                        "(les pièces jointes sont à choisir à nouveau).")
            else:
                MessageReservation.objects.create(
                    reservation=reservation, destinataire=reservation.email, objet=donnees["objet"],
                    message=donnees["message"], pieces_jointes="\n".join(noms), envoye_par=request.user,
                )
                messages.success(request, f"E-mail envoyé à {reservation.email}.")
                return redirect(reverse("calendrier:reservation_detail", args=[reservation.pk]) + "#messages")
    else:
        objet, corps = reservation.brouillon_reponse(request.user.get_full_name())
        form = ReponseReservationForm(initial={"objet": objet, "message": corps, "copie": True}, **options)
    return render(request, "calendrier/reservation_repondre.html", {"reservation": reservation, "form": form})


@user_passes_test(_est_administrateur, login_url="login")
@require_POST
def reservation_traiter(request, pk):
    """UPDATE — Validation ou refus d'une demande de réservation par un
    administrateur. Si validée, la case du calendrier passera au statut
    'salle réservée' pour tous les visiteurs."""
    reservation = get_object_or_404(Reservation, pk=pk)
    action = request.POST.get("action")

    if action == "valider":
        occupations = occupations_sur(
            reservation.date_debut, reservation.date_fin, exclure_reservation=reservation.pk
        )
        if occupations:
            messages.error(
                request,
                "Impossible de valider : la salle est déjà occupée à ces dates ("
                + " ; ".join(occupations) + "). La demande reste en attente.",
            )
            return redirect(_url_retour_reservation(request))
        reservation.statut = Reservation.STATUT_VALIDEE
        messages.success(
            request,
            f"La réservation de {reservation.nom_court} "
            f"pour le {reservation.date_debut:%d/%m/%Y} a été validée.",
        )
    elif action == "refuser":
        reservation.statut = Reservation.STATUT_REFUSEE
        # Un contrat déjà rédigé sort des paiements attendus
        contrat = getattr(reservation, "contrat", None)
        if contrat is not None and not contrat.annule:
            contrat.annule = True
            contrat.date_annulation = contrat.date_annulation or timezone.localdate()
            contrat.save(update_fields=["annule", "date_annulation"])
        messages.info(
            request,
            f"La réservation de {reservation.nom_court} a été refusée.",
        )
    elif action == "annuler" and reservation.statut == Reservation.STATUT_VALIDEE:
        # La salle redevient libre ; s'il existe un contrat, il est marqué
        # annulé dans le suivi des paiements (remboursements à y compléter).
        reservation.statut = Reservation.STATUT_ANNULEE
        contrat = getattr(reservation, "contrat", None)
        if contrat is not None and not contrat.annule:
            contrat.annule = True
            contrat.date_annulation = contrat.date_annulation or timezone.localdate()
            contrat.save(update_fields=["annule", "date_annulation"])
            messages.warning(
                request,
                f"La réservation de {reservation.nom_court} a été annulée. "
                "Si des montants ont été payés, complétez les remboursements dans le suivi des paiements.",
            )
        else:
            messages.info(
                request,
                f"La réservation de {reservation.nom_court} a été annulée : "
                "la salle est de nouveau libre dans le calendrier.",
            )
    elif action == "retablir" and reservation.statut == Reservation.STATUT_ANNULEE:
        occupations = occupations_sur(
            reservation.date_debut, reservation.date_fin, exclure_reservation=reservation.pk
        )
        contrat = getattr(reservation, "contrat", None)
        if occupations:
            messages.error(
                request,
                "Impossible de rétablir : la salle est occupée entre-temps (" + " ; ".join(occupations) + ").",
            )
            return redirect(_url_retour_reservation(request))
        if contrat is not None and (contrat.loyer_rembourse or contrat.caution_rendue_annulation):
            messages.error(
                request,
                "Impossible de rétablir : des remboursements d'annulation ont déjà été enregistrés "
                "dans le suivi des paiements.",
            )
            return redirect(_url_retour_reservation(request))
        # Un contrat dont la location n'est pas encore payée attend toujours son paiement
        payee = contrat is None or contrat.location_payee
        reservation.statut = Reservation.STATUT_VALIDEE if payee else Reservation.STATUT_ATTENTE
        if contrat is not None and contrat.annule:
            contrat.annule = False
            contrat.date_annulation = None
            contrat.extrait_annulation = ""
            contrat.save(update_fields=["annule", "date_annulation", "extrait_annulation"])
        messages.success(request, f"La réservation de {reservation.nom_court} a été rétablie.")
    else:
        messages.error(request, "Action impossible pour cette réservation.")
        return redirect(_url_retour_reservation(request))

    reservation.traite_par = request.user
    reservation.date_traitement = timezone.now()
    reservation.save()

    if action == "annuler":
        _signaler_liste_attente(request, reservation.date_debut, reservation.date_fin, exclure=reservation.pk)

    return redirect(_url_retour_reservation(request))


def _url_retour_reservation(request):
    """Revient à la page d'où vient l'action (liste ou fiche), par défaut la liste."""
    suivant = request.POST.get("suivant", "")
    if suivant.startswith("/") and not suivant.startswith("//"):
        return suivant
    return reverse("calendrier:reservation_liste")


class ReservationDeleteView(UserPassesTestMixin, DeleteView):
    """DELETE — Suppression définitive d'une demande de réservation
    (archivage manuel). Réservé aux administrateurs."""

    model = Reservation
    template_name = "calendrier/reservation_confirm_delete.html"
    context_object_name = "reservation"
    success_url = reverse_lazy("calendrier:reservation_liste")
    raise_exception = True

    def test_func(self):
        return _est_administrateur(self.request.user)

    def form_valid(self, form):
        etait_validee = self.object.statut == Reservation.STATUT_VALIDEE
        debut, fin, pk = self.object.date_debut, self.object.date_fin, self.object.pk
        messages.success(self.request, "La demande de réservation a été supprimée.")
        reponse = super().form_valid(form)
        if etait_validee:
            _signaler_liste_attente(self.request, debut, fin, exclure=pk)
        return reponse


@user_passes_test(_est_administrateur, login_url="login")
def rediger_contrat(request, reservation_pk):
    """Affiche et traite le formulaire de rédaction du contrat de location
    pour une demande EN ATTENTE ou une réservation VALIDÉE, puis génère le PDF final (téléchargement
    immédiat + copie conservée sur la fiche de la réservation).

    Réservé aux administrateurs, comme le reste de la gestion des
    réservations. Un contrat déjà généré pour cette réservation est repris
    et modifiable (le nouveau PDF remplace l'ancien à l'enregistrement)."""

    reservation = get_object_or_404(Reservation, pk=reservation_pk)

    # Le contrat se rédige dès la demande : c'est le paiement de la location,
    # enregistré dans le suivi des paiements, qui valide ensuite la réservation.
    if reservation.statut not in (Reservation.STATUT_ATTENTE, Reservation.STATUT_VALIDEE):
        messages.error(
            request,
            "Le contrat ne peut être rédigé que pour une demande en attente ou une réservation validée.",
        )
        return redirect("calendrier:reservation_detail", pk=reservation.pk)

    contrat = getattr(reservation, "contrat", None)

    if request.method == "POST":
        form = ContratLocationForm(request.POST, instance=contrat)
        if form.is_valid():
            contrat = form.save(commit=False)
            contrat.reservation = reservation
            contrat.genere_par = request.user

            contenu_pdf = generer_pdf_contrat(reservation, contrat)
            nom_fichier = nom_fichier_contrat(reservation)
            contrat.fichier_pdf.save(nom_fichier, ContentFile(contenu_pdf), save=False)

            contrat.save()

            messages.success(request, "Le contrat de location a bien été généré.")

            # Téléchargement immédiat du PDF généré.
            reponse = HttpResponse(contenu_pdf, content_type="application/pdf")
            reponse["Content-Disposition"] = f'attachment; filename="{nom_fichier}"'
            return reponse
    else:
        initial = {}
        if contrat is None:
            # Nouveau contrat : on propose la dernière signature utilisée.
            precedent = (
                ContratLocation.objects.filter(signature__isnull=False)
                .order_by("-date_creation").first()
            )
            if precedent:
                initial["signature"] = precedent.signature_id
        form = ContratLocationForm(instance=contrat, initial=initial)

    return render(
        request,
        "calendrier/contrat_form.html",
        {
            "form": form,
            "reservation": reservation,
            "contrat": contrat,
            "signatures": form.fields["signature"].queryset,
        },
    )


@user_passes_test(_est_administrateur, login_url="login")
def telecharger_contrat(request, reservation_pk):
    """Télécharge le PDF du contrat de location d'une réservation.

    Les contrats contiennent des données personnelles : ils ne doivent pas
    être accessibles par une simple URL /media/... L'accès direct au dossier
    media/contrats_location/ est bloqué côté serveur (.htaccess), et seuls
    les administrateurs peuvent les télécharger par cette vue."""

    reservation = get_object_or_404(Reservation, pk=reservation_pk)
    contrat = getattr(reservation, "contrat", None)
    if contrat is None or not contrat.fichier_pdf:
        raise Http404("Aucun contrat pour cette réservation.")

    try:
        fichier = contrat.fichier_pdf.open("rb")
    except FileNotFoundError:
        raise Http404("Le fichier du contrat est introuvable.")

    nom = contrat.fichier_pdf.name.rsplit("/", 1)[-1]
    return FileResponse(fichier, as_attachment=True, filename=nom, content_type="application/pdf")


# ---------------------------------------------------------------------------
# CONTRAT-TYPE : modification des articles et des annexes (administrateurs)
# ---------------------------------------------------------------------------
# Le paramètre ?reservation=<pk> permet de revenir au contrat en cours de
# rédaction après les modifications.

def _reservation_de_retour(request):
    pk = request.GET.get("reservation") or request.POST.get("reservation")
    if pk and str(pk).isdigit():
        return Reservation.objects.filter(pk=pk).first()
    return None


def _url_modele_contrat(request):
    url = reverse("calendrier:modele_contrat")
    reservation = _reservation_de_retour(request)
    return f"{url}?reservation={reservation.pk}" if reservation else url


@user_passes_test(_est_administrateur, login_url="login")
def modele_contrat(request):
    """Vue d'ensemble du contrat-type : articles et annexes."""
    return render(request, "calendrier/modele_contrat.html", {
        "articles": ArticleContrat.objects.all(),
        "annexes": AnnexeContrat.objects.all(),
        "reservation_retour": _reservation_de_retour(request),
    })


@user_passes_test(_est_administrateur, login_url="login")
def apercu_modele_contrat(request):
    """PDF d'exemple du contrat-type avec des données fictives, pour
    vérifier les modifications avant de générer un vrai contrat."""
    from types import SimpleNamespace

    aujourd_hui = timezone.localdate()
    reservation = SimpleNamespace(
        prenom="Prénom", nom="NOM DU LOCATAIRE", adresse="Adresse du locataire",
        telephone="0000 00 00 00", email="locataire@exemple.be",
        date_debut=aujourd_hui, date_fin=aujourd_hui,
    )
    contrat = SimpleNamespace(
        delegue_prenom="Prénom", delegue_nom="NOM DU DÉLÉGUÉ",
        montant_location=0, montant_caution=150,
        locaux_selectionnes=lambda: ["Une salle des fêtes et une scène", "Cuisine équipée"],
        signature=images_de_signature().first(),
    )
    contenu_pdf = generer_pdf_contrat(reservation, contrat)
    reponse = HttpResponse(contenu_pdf, content_type="application/pdf")
    reponse["Content-Disposition"] = 'inline; filename="Apercu contrat-type.pdf"'
    return reponse


class _ContratTypeMixin(UserPassesTestMixin):
    """Accès administrateurs, retour vers la page du contrat-type."""

    raise_exception = True

    def test_func(self):
        return _est_administrateur(self.request.user)

    def get_success_url(self):
        return _url_modele_contrat(self.request)

    def get_context_data(self, **kwargs):
        contexte = super().get_context_data(**kwargs)
        contexte["reservation_retour"] = _reservation_de_retour(self.request)
        contexte["url_retour"] = _url_modele_contrat(self.request)
        return contexte


class _ArticleMixin(_ContratTypeMixin):
    model = ArticleContrat
    form_class = ArticleContratForm
    template_name = "calendrier/article_contrat_form.html"

    def get_context_data(self, **kwargs):
        contexte = super().get_context_data(**kwargs)
        contexte["variables"] = VARIABLES_DISPONIBLES
        contexte["aide_mise_en_forme"] = AIDE_MISE_EN_FORME
        return contexte

    def form_valid(self, form):
        messages.success(self.request, f"L'article « {form.instance.titre} » a été enregistré.")
        return super().form_valid(form)


class ArticleContratCreateView(_ArticleMixin, CreateView):
    def get_initial(self):
        dernier = ArticleContrat.objects.order_by("-ordre").first()
        return {"ordre": (dernier.ordre + 10) if dernier else 10}


class ArticleContratUpdateView(_ArticleMixin, UpdateView):
    pass


class ArticleContratDeleteView(_ContratTypeMixin, DeleteView):
    model = ArticleContrat
    template_name = "calendrier/modele_contrat_confirm_delete.html"

    def form_valid(self, form):
        messages.success(self.request, f"L'article « {self.object.titre} » a été supprimé.")
        return super().form_valid(form)


class _AnnexeMixin(_ContratTypeMixin):
    model = AnnexeContrat
    form_class = AnnexeContratForm
    template_name = "calendrier/annexe_contrat_form.html"

    def form_valid(self, form):
        # En cas de remplacement du PDF, supprimer l'ancien fichier.
        ancien_nom = None
        if form.instance.pk and "fichier" in form.changed_data:
            ancien_nom = AnnexeContrat.objects.get(pk=form.instance.pk).fichier.name
        reponse = super().form_valid(form)
        if ancien_nom and ancien_nom != self.object.fichier.name:
            self.object.fichier.storage.delete(ancien_nom)
        messages.success(self.request, f"L'annexe « {self.object.titre} » a été enregistrée.")
        return reponse


class AnnexeContratCreateView(_AnnexeMixin, CreateView):
    def get_initial(self):
        derniere = AnnexeContrat.objects.order_by("-ordre").first()
        return {"ordre": (derniere.ordre + 10) if derniere else 10}


class AnnexeContratUpdateView(_AnnexeMixin, UpdateView):
    pass


class AnnexeContratDeleteView(_ContratTypeMixin, DeleteView):
    model = AnnexeContrat
    template_name = "calendrier/modele_contrat_confirm_delete.html"

    def form_valid(self, form):
        nom_fichier = self.object.fichier.name
        stockage = self.object.fichier.storage
        titre = self.object.titre
        reponse = super().form_valid(form)
        if nom_fichier:
            stockage.delete(nom_fichier)
        messages.success(self.request, f"L'annexe « {titre} » a été supprimée.")
        return reponse


# ---------------------------------------------------------------------------
# SUIVI DES PAIEMENTS : location, caution et remboursement (administrateurs)
# ---------------------------------------------------------------------------
FILTRES_PAIEMENTS = [
    ("", "Toutes les locations"),
    ("a_payer", "Paiement attendu"),
    ("non_validees", "Non validées (attente du paiement)"),
    ("a_rembourser", "Caution à rembourser"),
    ("soldees", "Dossiers clôturés"),
    ("annulees", "Locations annulées"),
]


def _lire_date(valeur):
    """Date AAAA-MM-JJ (champ <input type="date">) ou None si vide/invalide."""
    try:
        return datetime.strptime(valeur, "%Y-%m-%d").date() if valeur else None
    except ValueError:
        return None


def _contrats_recherches(nom, date_du, date_au):
    """Contrats correspondant à la recherche : nom ou prénom du locataire
    (partiel, sans tenir compte des majuscules) et/ou locations qui
    chevauchent la période [date_du, date_au] (bornes facultatives)."""
    contrats = ContratLocation.objects.select_related("reservation")
    for mot in nom.split():
        contrats = contrats.filter(
            Q(reservation__nom__icontains=mot)
            | Q(reservation__prenom__icontains=mot)
            | Q(reservation__nom_societe__icontains=mot)
        )
    if date_du:
        contrats = contrats.filter(reservation__date_fin__gte=date_du)
    if date_au:
        contrats = contrats.filter(reservation__date_debut__lte=date_au)
    return contrats


def _filtrer_statut(contrats, filtre):
    if filtre == "a_payer":
        contrats = contrats.filter(annule=False).filter(Q(location_payee=False) | Q(caution_payee=False))
    elif filtre == "a_rembourser":
        contrats = contrats.filter(caution_payee=True, caution_remboursee=False)
    elif filtre == "soldees":
        contrats = contrats.filter(
            Q(annule=False, location_payee=True, caution_payee=True, caution_remboursee=True)
            | Q(annule=True, caution_payee=False)
            | Q(annule=True, caution_remboursee=True)
        )
    elif filtre == "annulees":
        contrats = contrats.filter(annule=True)
    elif filtre == "non_validees":
        contrats = contrats.filter(annule=False, reservation__statut=Reservation.STATUT_ATTENTE)
    return contrats.order_by("-reservation__date_debut", "-pk")


@user_passes_test(_est_administrateur, login_url="login")
def suivi_paiements(request):
    """Tableau de suivi des paiements des locations de salle : une ligne
    par contrat généré, avec le montant de la location et de la caution
    (repris du contrat) et les informations de paiement à compléter.
    Un seul bouton enregistre toutes les lignes modifiées."""

    filtre = request.GET.get("filtre", "")
    if filtre not in dict(FILTRES_PAIEMENTS):
        filtre = ""

    # --- Recherche : nom et/ou fourchette de dates ------------------------
    nom = request.GET.get("nom", "").strip()
    date_du = _lire_date(request.GET.get("du", ""))
    date_au = _lire_date(request.GET.get("au", ""))
    if date_du and date_au and date_au < date_du:
        date_du, date_au = date_au, date_du
    recherche_active = bool(nom or date_du or date_au)

    selection = _contrats_recherches(nom, date_du, date_au)
    contrats = _filtrer_statut(selection, filtre)

    # Paramètres de recherche conservés dans les liens de filtre
    params_recherche = urlencode({
        cle: valeur for cle, valeur in (
            ("nom", nom),
            ("du", date_du.isoformat() if date_du else ""),
            ("au", date_au.isoformat() if date_au else ""),
        ) if valeur
    })

    if request.method == "POST":
        formset = SuiviPaiementFormSet(request.POST, queryset=contrats, form_kwargs={"utilisateur": request.user})
        if formset.is_valid():
            nouvelles_annulations = [
                f.instance for f in formset.forms
                if f.has_changed() and "annule" in f.changed_data and f.cleaned_data.get("annule")
            ]
            modifies = formset.save()
            for form in formset.forms:
                if getattr(form, "valide_par_paiement", False):
                    r = form.instance.reservation
                    messages.success(
                        request,
                        f"Paiement reçu : la réservation de {r.nom_court} du {r.date_debut:%d/%m/%Y} est validée, "
                        "la salle apparaît comme réservée dans le calendrier.",
                    )
            for contrat in nouvelles_annulations:
                r = contrat.reservation
                _signaler_liste_attente(request, r.date_debut, r.date_fin, exclure=r.pk)
            if modifies:
                messages.success(
                    request,
                    f"{len(modifies)} ligne(s) enregistrée(s)."
                    if len(modifies) > 1 else "1 ligne enregistrée.",
                )
            else:
                messages.info(request, "Aucune modification à enregistrer.")
            # On revient sur la même page, avec la même recherche et le même filtre.
            return redirect(request.get_full_path())
        messages.error(request, "Certaines lignes contiennent des erreurs : rien n'a été enregistré.")
    else:
        formset = SuiviPaiementFormSet(queryset=contrats, form_kwargs={"utilisateur": request.user})

    # Totaux : sur la recherche en cours (nom / période), sinon sur tout.
    loyers_payes = selection.filter(location_payee=True).aggregate(t=Sum("montant_location"))["t"] or 0
    loyers_rembourses = selection.filter(annule=True).aggregate(t=Sum("loyer_rembourse"))["t"] or 0
    totaux = {
        # Net des loyers remboursés suite à une annulation
        "locations_encaissees": loyers_payes - loyers_rembourses,
        "locations_attendues": selection.filter(location_payee=False, annule=False).aggregate(t=Sum("montant_location"))["t"] or 0,
        "cautions_detenues": selection.filter(caution_payee=True, caution_remboursee=False).aggregate(t=Sum("montant_caution"))["t"] or 0,
        "loyers_rembourses": loyers_rembourses,
    }

    return render(request, "calendrier/suivi_paiements.html", {
        "formset": formset,
        "filtre": filtre,
        "filtres": FILTRES_PAIEMENTS,
        "totaux": totaux,
        "nom": nom,
        "date_du": date_du,
        "date_au": date_au,
        "recherche_active": recherche_active,
        "params_recherche": params_recherche,
        "nb_resultats": contrats.count(),
    })


@user_passes_test(_est_administrateur, login_url="login")
def mise_en_page_contrat(request):
    """Image de fond de l'en-tête du contrat de location."""
    mise_en_page = MiseEnPageContrat.charger()
    if request.method == "POST":
        form = MiseEnPageContratForm(request.POST, request.FILES, instance=mise_en_page)
        if form.is_valid():
            form.save()
            messages.success(request, "La mise en page du contrat a été enregistrée.")
            return redirect(_url_modele_contrat(request))
    else:
        form = MiseEnPageContratForm(instance=mise_en_page)
    return render(request, "calendrier/mise_en_page_contrat.html", {
        "form": form,
        "mise_en_page": mise_en_page,
        "url_retour": _url_modele_contrat(request),
        "reservation_retour": _reservation_de_retour(request),
    })
