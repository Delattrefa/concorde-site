"""
Thèmes saisonniers de la page d'accueil, choisis dans Wagtail
(Paramètres > Thème de la page d'accueil, voir models.ThemeAccueil).

Le thème « Normal » n'ajoute rien : la page garde exactement la charte
graphique d'origine. Chaque autre thème peut ajouter une feuille de style,
un décor dans la barre de titre et un décor sur la page (gabarits inclus
par templates/home/home_page.html).

Ajouter un thème :
1. le décrire dans THEMES ci-dessous ;
2. créer ses fichiers dans home/static/home/themes/<code>/ et
   home/templates/home/themes/<code>/ ;
3. lancer « python manage.py makemigrations home » : la liste des choix du
   champ change, la migration ne modifie pas la base.
"""
from dataclasses import dataclass

NORMAL = "normal"
NOEL = "noel"


@dataclass(frozen=True)
class Theme:
    code: str
    libelle: str
    # Fichiers facultatifs (chemins relatifs aux dossiers static/ et templates/)
    feuille_de_style: str = ""
    decor_entete: str = ""
    decor_page: str = ""
    # Remplace le grand titre de l'accueil par le message du réglage
    remplace_titre: bool = False


THEMES = {
    NORMAL: Theme(NORMAL, "Normal (charte graphique habituelle)"),
    NOEL: Theme(
        NOEL,
        "Noël et nouvel an",
        feuille_de_style="home/themes/noel/noel.css",
        decor_entete="home/themes/noel/entete.html",
        decor_page="home/themes/noel/flocons.html",
        remplace_titre=True,
    ),
}

CHOIX_THEMES = [(theme.code, theme.libelle) for theme in THEMES.values()]


def theme(code):
    """Thème correspondant au code ; « Normal » pour un code inconnu (par
    exemple un thème retiré du code mais encore enregistré dans la base)."""
    return THEMES.get(code, THEMES[NORMAL])
