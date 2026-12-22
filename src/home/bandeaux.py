"""
Bandeau d'ouverture de la page d'accueil, choisi dans Wagtail sur la page
d'accueil elle-même (champ « Bandeau d'ouverture », voir models.HomePage).

« Bandeau classique » garde le bandeau habituel : titre, sous-titre, image
de fond et bouton. Une animation le remplace par une page animée affichée
dans une iframe « srcdoc » : son code est inclus dans la page d'accueil (pas
de requête en plus), et ses styles ne se mélangent pas à ceux du site.

Ajouter une animation :
1. la décrire dans BANDEAUX ci-dessous, en général à la place de la
   précédente, avec le libellé « Animation » (s'il faut en proposer deux à
   la fois, leur donner des libellés distincts) ;
2. créer son gabarit dans home/templates/home/animations/ et ses fichiers
   dans home/static/home/animations/<dossier>/ (images et polices locales,
   aucune ressource externe) ;
3. lancer « python manage.py makemigrations home » : la liste des choix du
   champ change, la migration ne modifie pas la base.
"""
from dataclasses import dataclass

CLASSIQUE = "classique"
VOEUX_2027 = "voeux_2027"


@dataclass(frozen=True)
class Bandeau:
    code: str
    libelle: str
    # Gabarit de l'animation (vide pour le bandeau classique)
    gabarit: str = ""
    # Titre de l'iframe, lu par les lecteurs d'écran
    titre: str = ""


BANDEAUX = {
    CLASSIQUE: Bandeau(CLASSIQUE, "Bandeau classique (titre, image et bouton)"),
    VOEUX_2027: Bandeau(
        VOEUX_2027,
        # Libellé générique : l'animation proposée change selon la période de
        # l'année, la liste de Wagtail reste « Bandeau classique / Animation ».
        "Animation",
        gabarit="home/animations/voeux_2027.html",
        titre="Animation : l'ASBL La Concorde et le BQL vous souhaitent de joyeuses fêtes "
              "et vous donnent rendez-vous le dimanche 10 janvier 2027",
    ),
}

CHOIX_BANDEAUX = [(bandeau.code, bandeau.libelle) for bandeau in BANDEAUX.values()]


def bandeau(code):
    """Bandeau correspondant au code ; le bandeau classique pour un code
    inconnu (par exemple une animation retirée du code mais encore
    enregistrée dans la base)."""
    return BANDEAUX.get(code, BANDEAUX[CLASSIQUE])
