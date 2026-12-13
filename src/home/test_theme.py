"""
Tests du thème saisonnier de la page d'accueil (réglage Wagtail
« Thème de la page d'accueil », voir home/themes.py).

Lancement : python manage.py test home
"""
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.test import TestCase
from django.urls import reverse
from wagtail.models import Page, Site

from . import themes
from .models import MESSAGE_FETES, HomePage, ThemeAccueil


class ThemeAccueilTests(TestCase):

    def setUp(self):
        racine = Page.objects.get(depth=1)
        self.accueil = racine.add_child(instance=HomePage(
            title="Accueil", slug="accueil-theme", hero_title="Bienvenue à La Concorde",
        ))
        Site.objects.all().delete()
        self.site = Site.objects.create(
            hostname="testserver", root_page=self.accueil, is_default_site=True,
        )

    def _accueil(self):
        return self.client.get(self.accueil.url).content.decode()

    def _choisir(self, theme, message=MESSAGE_FETES):
        reglage = ThemeAccueil.for_site(self.site)
        reglage.theme = theme
        reglage.message_accueil = message
        reglage.save()

    def _verifier_apparence_normale(self, html):
        self.assertIn('<h1 class="fade-up">Bienvenue à La Concorde</h1>', html)
        self.assertNotIn(MESSAGE_FETES, html)
        self.assertNotIn("themes/noel", html)
        self.assertNotIn("theme-noel", html)
        self.assertIn('<body class="template-home">', html)

    def test_theme_normal_par_defaut(self):
        self.assertEqual(ThemeAccueil.for_site(self.site).theme, themes.NORMAL)
        self._verifier_apparence_normale(self._accueil())

    def test_theme_noel(self):
        self._choisir(themes.NOEL)
        html = self._accueil()
        self.assertIn(f'<h1 class="fade-up">{MESSAGE_FETES}</h1>'.replace("'", "&#x27;"), html)
        self.assertNotIn("Bienvenue à La Concorde</h1>", html)
        self.assertIn("home/themes/noel/noel.css", html)
        self.assertIn("home/themes/noel/pere-noel.svg", html)
        self.assertIn('class="theme-noel__flocons" aria-hidden="true"', html)
        self.assertIn("theme-noel", html.split("<body", 1)[1].split(">", 1)[0])

    def test_message_modifiable(self):
        self._choisir(themes.NOEL, "Joyeux Noël à tous !")
        self.assertIn('<h1 class="fade-up">Joyeux Noël à tous !</h1>', self._accueil())

    def test_message_vide_garde_le_titre_habituel(self):
        self._choisir(themes.NOEL, "")
        html = self._accueil()
        self.assertIn('<h1 class="fade-up">Bienvenue à La Concorde</h1>', html)
        self.assertIn("pere-noel.svg", html)

    def test_retour_au_theme_normal(self):
        """Le changement est visible tout de suite, sans cache à vider, et
        « Normal » rend exactement la page d'origine."""
        avant = self._accueil()
        self._choisir(themes.NOEL)
        self.assertIn("pere-noel.svg", self._accueil())
        self._choisir(themes.NORMAL)
        apres = self._accueil()
        self._verifier_apparence_normale(apres)
        # Seul le jeton CSRF éventuel peut changer d'une page à l'autre
        self.assertEqual(avant.count("\n"), apres.count("\n"))
        self.assertEqual(len(avant), len(apres))

    def test_code_inconnu_rend_le_theme_normal(self):
        self._choisir("ancien-theme")
        self._verifier_apparence_normale(self._accueil())

    def test_autres_pages_non_concernees(self):
        self._choisir(themes.NOEL)
        html = self.client.get(reverse("search")).content.decode()
        self.assertNotIn("theme-noel", html)


class DroitsReglageThemeTests(TestCase):
    """Seules les personnes ayant le droit de modifier le réglage peuvent
    changer le thème dans Wagtail."""

    def setUp(self):
        self.site = Site.objects.get(is_default_site=True)
        self.url = reverse(
            "wagtailsettings:edit", args=["home", "themeaccueil", self.site.pk],
        )
        Utilisateur = get_user_model()
        self.editeur = Utilisateur.objects.create_user(
            "editeur", "editeur@exemple.be", "mdp", is_staff=True,
        )
        # Accès à l'administration Wagtail, sans le droit sur le réglage
        self.editeur.groups.add(Group.objects.get(name="Editors"))
        self.responsable = Utilisateur.objects.create_user(
            "responsable", "responsable@exemple.be", "mdp", is_staff=True,
        )
        self.responsable.groups.add(Group.objects.get(name="Editors"))
        self.responsable.user_permissions.add(
            Permission.objects.get(codename="change_themeaccueil"),
        )

    def _envoyer(self):
        return self.client.post(self.url, {
            "theme": themes.NOEL, "message_accueil": "Bonnes fêtes !",
        })

    def test_refuse_sans_droit(self):
        self.client.force_login(self.editeur)
        self.assertNotEqual(self.client.get(self.url).status_code, 200)
        self._envoyer()
        self.assertEqual(ThemeAccueil.for_site(self.site).theme, themes.NORMAL)

    def test_refuse_aux_visiteurs(self):
        self._envoyer()
        self.assertEqual(ThemeAccueil.for_site(self.site).theme, themes.NORMAL)

    def test_accepte_avec_droit(self):
        self.client.force_login(self.responsable)
        self.assertEqual(self.client.get(self.url).status_code, 200)
        self.assertEqual(self._envoyer().status_code, 302)
        reglage = ThemeAccueil.for_site(self.site)
        self.assertEqual(reglage.theme, themes.NOEL)
        self.assertEqual(reglage.message_accueil, "Bonnes fêtes !")
