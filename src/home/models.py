from django.db import models

from modelcluster.fields import ParentalKey

from wagtail.admin.panels import FieldPanel, InlinePanel, MultiFieldPanel
from wagtail.blocks import CharBlock, StructBlock, URLBlock
from wagtail.contrib.settings.models import BaseSiteSetting, register_setting
from wagtail.fields import RichTextField, StreamField
from wagtail.models import Orderable, Page
from wagtail.search import index
from wagtailseo.models import SeoMixin

from . import bandeaux, themes


class LienBlock(StructBlock):
    """Un lien (texte + adresse), utilisé pour la liste de liens d'une
    section en défilement (page d'accueil ou page libre). Une section peut
    en contenir autant que voulu (au moins deux, mais aucune limite haute)."""

    texte = CharBlock(label="Texte du lien", max_length=50)
    url = URLBlock(label="Adresse du lien")

    class Meta:
        icon = "link"
        label = "Lien"


def extrait_actualite(actualite, nb_mots=45):
    """Début d'une actualité, en texte simple, pour la page d'accueil :
    les premiers paragraphes, coupés à nb_mots mots (avec « … » si le texte
    est plus long). Le résumé court (intro) n'en fait pas partie : il est
    réservé à la liste des actualités."""
    import html
    import re

    from django.utils.html import strip_tags
    from django.utils.text import Truncator

    morceaux = []
    for bloc in actualite.body:
        if bloc.block_type == "paragraph":
            # Espace à la place des fins de paragraphe et sauts de ligne, pour
            # ne pas coller les mots de deux paragraphes.
            morceaux.append(strip_tags(re.sub(r"</p>|<br\s*/?>", " ", bloc.value.source)))
        if len(" ".join(morceaux).split()) > nb_mots:
            break
    texte = " ".join(html.unescape(" ".join(morceaux)).split())
    return Truncator(texte).words(nb_mots, truncate=" …")


class SectionDefilementAbstraite(Orderable):
    """Classe abstraite : un bloc de contenu affiché en défilement continu
    avec effet de fondu/ouverture (voir static/js/scroll-effects.js).
    Réutilisée à la fois par la page d'accueil (HomePageSection) et par les
    pages libres (page_libre.PageLibreSection).

    Chaque section a un TYPE au choix :
    - 'normal'   : image + texte, image à gauche/droite/pleine largeur ;
    - 'colonnes' : 1 à 3 colonnes, chacune avec son propre titre/texte/image,
      et une image de fond facultative pour toute la section.

    Les deux jeux de champs coexistent sur le même modèle (comme
    'image_position' existait déjà pour le type normal) : seuls les champs
    correspondant au type choisi sont réellement utilisés au rendu. Ce choix
    évite d'imbriquer un InlinePanel dans un InlinePanel, mal supporté par
    Wagtail, tout en gardant un seul et même InlinePanel dans l'admin, avec
    un ordre unique et mélangeable entre sections normales et en colonnes.

    Classe abstraite : chaque sous-classe concrète doit définir son propre
    champ ParentalKey 'page' vers le modèle de page parent."""

    TYPE_NORMAL = "normal"
    TYPE_COLONNES = "colonnes"
    TYPE_CHOICES = [
        (TYPE_NORMAL, "Défilement normal (image + texte)"),
        (TYPE_COLONNES, "Colonnes (1 à 3)"),
    ]

    IMAGE_POSITION_CHOICES = [
        ("left", "Image à gauche"),
        ("right", "Image à droite"),
        ("full", "Image en pleine largeur (fond)"),
    ]

    NOMBRE_COLONNES_CHOICES = [(1, "1 colonne"), (2, "2 colonnes"), (3, "3 colonnes")]

    TAILLE_PETITE = "petit"
    TAILLE_MOYENNE = "moyen"
    TAILLE_GRANDE = "grand"
    TAILLE_IMAGE_CHOICES = [
        (TAILLE_PETITE, "Petite"),
        (TAILLE_MOYENNE, "Moyenne"),
        (TAILLE_GRANDE, "Grande"),
    ]

    type_section = models.CharField(
        "Type de section",
        max_length=10,
        choices=TYPE_CHOICES,
        default=TYPE_NORMAL,
        help_text="Détermine quels champs ci-dessous sont utilisés à l'affichage.",
    )

    taille_image = models.CharField(
        "Taille des images",
        max_length=6,
        choices=TAILLE_IMAGE_CHOICES,
        default=TAILLE_MOYENNE,
        help_text=(
            "S'applique à l'image (à gauche ou à droite) ou aux images des colonnes. "
            "Sans effet pour une image en pleine largeur (fond). Une image n'est "
            "jamais agrandie au-delà de sa taille d'origine."
        ),
    )

    # --- Champs utilisés si type_section == 'normal' ----------------------
    title = models.CharField("Titre", max_length=255, blank=True)
    text = RichTextField("Texte", blank=True)
    image = models.ForeignKey(
        "wagtailimages.Image",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name="Image",
    )
    image_position = models.CharField(
        "Position de l'image", max_length=10, choices=IMAGE_POSITION_CHOICES, default="left"
    )

    # --- Champs utilisés si type_section == 'colonnes' ---------------------
    titre_colonnes = models.CharField(
        "Titre de la section", max_length=255, blank=True,
        help_text="Facultatif : affiché au-dessus des colonnes.",
    )
    nombre_colonnes = models.PositiveSmallIntegerField(
        "Nombre de colonnes", choices=NOMBRE_COLONNES_CHOICES, default=2,
    )
    image_fond_colonnes = models.ForeignKey(
        "wagtailimages.Image", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="+", verbose_name="Image de fond (facultatif)",
        help_text=(
            "Photo affichée derrière toute la section, assombrie pour la lisibilité ; "
            "les colonnes apparaissent alors sur des cartes claires. Indépendante des "
            "images de chaque colonne."
        ),
    )

    colonne_1_titre = models.CharField("Titre", max_length=200, blank=True)
    colonne_1_texte = RichTextField("Texte", blank=True)
    colonne_1_image = models.ForeignKey(
        "wagtailimages.Image", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="+", verbose_name="Image",
    )

    colonne_2_titre = models.CharField("Titre", max_length=200, blank=True)
    colonne_2_texte = RichTextField("Texte", blank=True)
    colonne_2_image = models.ForeignKey(
        "wagtailimages.Image", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="+", verbose_name="Image",
    )

    colonne_3_titre = models.CharField("Titre", max_length=200, blank=True)
    colonne_3_texte = RichTextField("Texte", blank=True)
    colonne_3_image = models.ForeignKey(
        "wagtailimages.Image", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="+", verbose_name="Image",
    )

    # --- Champ commun aux deux types : liste de liens (au moins deux) -----
    # Un StreamField accepte nativement un nombre illimité de blocs "lien"
    # (contrairement à un InlinePanel, qui ne peut pas être imbriqué dans
    # l'InlinePanel "sections" déjà utilisé par la page parente).
    liens = StreamField(
        [("lien", LienBlock())],
        blank=True,
        verbose_name="Liens",
        help_text="Ajoutez autant de liens que voulu (au moins deux si besoin), pour les deux types de section.",
    )

    panels = [
        FieldPanel("type_section"),
        FieldPanel("taille_image"),
        MultiFieldPanel(
            [
                FieldPanel("title"),
                FieldPanel("text"),
                FieldPanel("image"),
                FieldPanel("image_position"),
            ],
            heading="Champs utilisés si le type 'Défilement normal' est sélectionné ci-dessus",
        ),
        MultiFieldPanel(
            [
                FieldPanel("titre_colonnes"),
                FieldPanel("nombre_colonnes"),
                FieldPanel("image_fond_colonnes"),
                MultiFieldPanel(
                    [FieldPanel("colonne_1_titre"), FieldPanel("colonne_1_texte"), FieldPanel("colonne_1_image")],
                    heading="Colonne 1",
                ),
                MultiFieldPanel(
                    [FieldPanel("colonne_2_titre"), FieldPanel("colonne_2_texte"), FieldPanel("colonne_2_image")],
                    heading="Colonne 2 (si 2 ou 3 colonnes sélectionnées)",
                ),
                MultiFieldPanel(
                    [FieldPanel("colonne_3_titre"), FieldPanel("colonne_3_texte"), FieldPanel("colonne_3_image")],
                    heading="Colonne 3 (si 3 colonnes sélectionnées)",
                ),
            ],
            heading="Champs utilisés si le type 'Colonnes' est sélectionné ci-dessus",
        ),
        FieldPanel("liens", heading="Liens (communs aux deux types de section)"),
    ]

    class Meta(Orderable.Meta):
        abstract = True

    def colonnes(self):
        """Renvoie uniquement les colonnes à afficher réellement (type
        'colonnes'), selon la valeur choisie pour 'nombre_colonnes'."""
        toutes_les_colonnes = [
            {"titre": self.colonne_1_titre, "texte": self.colonne_1_texte, "image": self.colonne_1_image},
            {"titre": self.colonne_2_titre, "texte": self.colonne_2_texte, "image": self.colonne_2_image},
            {"titre": self.colonne_3_titre, "texte": self.colonne_3_texte, "image": self.colonne_3_image},
        ]
        return toutes_les_colonnes[: self.nombre_colonnes]


# Champs des sections (accueil et pages libres) pris en compte par la
# recherche du site.
CHAMPS_RECHERCHE_SECTIONS = [
    index.SearchField("title"),
    index.SearchField("text"),
    index.SearchField("titre_colonnes"),
    index.SearchField("colonne_1_titre"),
    index.SearchField("colonne_1_texte"),
    index.SearchField("colonne_2_titre"),
    index.SearchField("colonne_2_texte"),
    index.SearchField("colonne_3_titre"),
    index.SearchField("colonne_3_texte"),
]


class HomePage(SeoMixin, Page):
    """Page d'accueil : bandeau d'ouverture + suite de sections qui
    apparaissent en fondu au fil du défilement (voir static/js/scroll-effects.js)."""

    max_count = 1  # une seule page d'accueil

    type_bandeau = models.CharField(
        "Bandeau d'ouverture",
        max_length=30,
        choices=bandeaux.CHOIX_BANDEAUX,
        default=bandeaux.CLASSIQUE,
        help_text=(
            "Bandeau classique : titre, sous-titre, image et bouton ci-dessous. "
            "Une animation prend sa place en haut de la page ; les champs du "
            "bandeau classique sont gardés pour y revenir."
        ),
    )
    hero_title = models.CharField(
        max_length=255,
        blank=True,
        default="Bienvenue à La Concorde",
        help_text="Grand titre affiché sur le bandeau d'ouverture.",
    )
    hero_subtitle = models.CharField(max_length=255, blank=True)
    hero_image = models.ForeignKey(
        "wagtailimages.Image",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        help_text="Image ou photo de fond du bandeau d'ouverture (effet de fondu à l'arrivée sur le site).",
    )
    hero_cta_text = models.CharField(
        max_length=50, blank=True, default="Découvrir nos activités"
    )
    hero_cta_link = models.URLField(blank=True)

    intro = RichTextField(blank=True, help_text="Court texte de présentation de l'ASBL.")

    # --- Sections dynamiques (affichées juste après l'introduction) -------
    # Chaque section n'apparaît que si l'interrupteur est activé ET qu'il y
    # a effectivement quelque chose à afficher (voir get_context ci-dessous).
    afficher_section_actualite = models.BooleanField(
        "Afficher la section 'Dernière actualité'",
        default=True,
        help_text=(
            "Affiche l'actualité cochée « À la une » ; à défaut, la plus "
            "récente des 30 derniers jours (rien s'il n'y en a pas)."
        ),
    )
    afficher_section_calendrier = models.BooleanField(
        "Afficher la section 'Prochaines activités'",
        default=True,
        help_text=(
            "N'apparaît sur la page d'accueil que s'il existe au moins une "
            "activité à venir dans le calendrier."
        ),
    )
    image_fond_calendrier = models.ForeignKey(
        "wagtailimages.Image",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name="Image de fond de la section 'Prochaines activités'",
        help_text="Idéalement une image évoquant un calendrier/agenda.",
    )

    search_fields = Page.search_fields + [
        index.SearchField("hero_title"),
        index.SearchField("hero_subtitle"),
        index.SearchField("intro"),
        index.RelatedFields("sections", CHAMPS_RECHERCHE_SECTIONS),
    ]

    content_panels = Page.content_panels + [
        MultiFieldPanel(
            [
                FieldPanel("type_bandeau"),
                FieldPanel("hero_title"),
                FieldPanel("hero_subtitle"),
                FieldPanel("hero_image"),
                FieldPanel("hero_cta_text"),
                FieldPanel("hero_cta_link"),
            ],
            heading="Bandeau d'ouverture",
        ),
        FieldPanel("intro"),
        MultiFieldPanel(
            [
                FieldPanel("afficher_section_actualite"),
                FieldPanel("afficher_section_calendrier"),
                FieldPanel("image_fond_calendrier"),
            ],
            heading="Sections dynamiques (actualité récente & prochaines activités)",
        ),
        InlinePanel("sections", label="Sections en défilement"),
    ]

    # Remplace les onglets "Promotion" par défaut de Wagtail par ceux, plus
    # complets, fournis par wagtail-seo (titre/description SEO, image de
    # partage, Open Graph, Twitter Card, données structurées...).
    promote_panels = SeoMixin.seo_panels

    class Meta:
        verbose_name = "Page d'accueil"

    def get_context(self, request, *args, **kwargs):
        context = super().get_context(request, *args, **kwargs)

        # --- Thème saisonnier (réglage du site, une seule requête) ---------
        reglage_theme = ThemeAccueil.for_request(request)
        context["theme"] = themes.theme(reglage_theme.theme)
        context["titre_accueil"] = self.hero_title
        if context["theme"].remplace_titre and reglage_theme.message_accueil:
            context["titre_accueil"] = reglage_theme.message_accueil

        # --- Bandeau d'ouverture : classique ou animation ------------------
        context["bandeau"] = bandeaux.bandeau(self.type_bandeau)

        # Import local pour éviter toute dépendance circulaire au chargement
        # des applications (home <-> news / calendrier).
        from datetime import date, timedelta

        from calendrier.models import Activite
        from news.models import NewsPage

        # --- Section "Dernière actualité" ou "À la une" -------------------
        context["derniere_actualite"] = None
        context["actualite_a_la_une"] = False
        if self.afficher_section_actualite:
            actualites = NewsPage.objects.live().public().order_by(
                "-date", "-first_published_at", "-pk"
            )
            # Une actualité cochée « À la une » passe avant toutes les autres,
            # quelle que soit sa date (la plus récente s'il y en a plusieurs).
            context["derniere_actualite"] = actualites.filter(a_la_une=True).first()
            context["actualite_a_la_une"] = context["derniere_actualite"] is not None
            if not context["actualite_a_la_une"]:
                # Sinon, actualité la plus proche de la date du jour (30 jours
                # au plus), sans la dépasser : une actualité datée dans le
                # futur n'apparaît qu'à sa date. À date égale, la dernière
                # publiée passe en premier.
                aujourd_hui = date.today()
                il_y_a_30_jours = aujourd_hui - timedelta(days=30)
                context["derniere_actualite"] = actualites.filter(
                    date__gte=il_y_a_30_jours, date__lte=aujourd_hui
                ).first()
            if context["derniere_actualite"]:
                context["extrait_actualite"] = extrait_actualite(context["derniere_actualite"])

        # --- Section "Prochaines activités" (5 premières à partir d'aujourd'hui) ---
        context["prochaines_activites"] = []
        if self.afficher_section_calendrier:
            # date_fin__gte : inclut aussi une activité en cours (déjà
            # commencée mais pas encore terminée), pas seulement celles qui
            # débutent aujourd'hui ou après.
            activites = Activite.objects.filter(date_fin__gte=date.today())
            # Une activité privée ne doit être visible que par les
            # personnes connectées, même dans cet aperçu de la page d'accueil.
            if not request.user.is_authenticated:
                activites = activites.filter(visibilite=Activite.VISIBILITE_PUBLIQUE)
            context["prochaines_activites"] = activites.order_by("date_debut")[:5]

        return context


class HomePageSection(SectionDefilementAbstraite):
    """Section de la page d'accueil (voir SectionDefilementAbstraite pour le
    détail des champs communs)."""

    page = ParentalKey(
        HomePage, on_delete=models.CASCADE, related_name="sections"
    )


MESSAGE_FETES = (
    "L'ASBL La Concorde vous souhaite de très bonnes fêtes de fin d'année"
)


@register_setting(icon="calendar-alt")
class ThemeAccueil(BaseSiteSetting):
    """Habillage saisonnier de la page d'accueil (voir themes.py). Le thème
    « Normal » rend exactement l'apparence habituelle."""

    theme = models.CharField(
        "Thème",
        max_length=30,
        choices=themes.CHOIX_THEMES,
        default=themes.NORMAL,
        help_text=(
            "« Noël et nouvel an » remplace le grand titre de la page d'accueil "
            "par le message ci-dessous, ajoute un père Noël dans la barre de "
            "titre et fait tomber des flocons. Revenir à « Normal » rend "
            "l'apparence habituelle."
        ),
    )
    message_accueil = models.CharField(
        "Message affiché à la place du grand titre",
        max_length=255,
        blank=True,
        default=MESSAGE_FETES,
        help_text=(
            "Utilisé seulement avec un thème saisonnier. Laissé vide, le "
            "grand titre habituel de la page d'accueil est gardé."
        ),
    )

    panels = [
        FieldPanel("theme"),
        FieldPanel("message_accueil"),
    ]

    class Meta:
        verbose_name = "Thème de la page d'accueil"
