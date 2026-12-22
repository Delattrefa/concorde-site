"""
Tests du bandeau d'ouverture de la page d'accueil : bandeau classique ou
animation, au choix sur la page d'accueil dans Wagtail (voir home/bandeaux.py).

Lancement : python manage.py test home
"""
from html.parser import HTMLParser

from django.test import TestCase
from wagtail.models import Page, Site

from . import bandeaux
from .models import HomePage


class _LecteurIframe(HTMLParser):
    """Récupère le titre et le contenu (srcdoc) de l'iframe du bandeau."""

    def __init__(self):
        super().__init__()
        self.iframes = []

    def handle_starttag(self, tag, attrs):
        if tag == "iframe":
            self.iframes.append(dict(attrs))


class BandeauAccueilTests(TestCase):

    def setUp(self):
        racine = Page.objects.get(depth=1)
        self.accueil = racine.add_child(instance=HomePage(
            title="Accueil", slug="accueil-bandeau", hero_title="Bienvenue à La Concorde",
            hero_cta_text="Découvrir nos activités",
        ))
        Site.objects.all().delete()
        Site.objects.create(hostname="testserver", root_page=self.accueil, is_default_site=True)

    def _accueil(self, type_bandeau=None):
        if type_bandeau:
            self.accueil.type_bandeau = type_bandeau
            self.accueil.save()
        reponse = self.client.get(self.accueil.url)
        self.assertEqual(reponse.status_code, 200)
        return reponse.content.decode()

    def _iframes(self, html):
        lecteur = _LecteurIframe()
        lecteur.feed(html)
        return lecteur.iframes

    def test_bandeau_classique_par_defaut(self):
        self.assertEqual(self.accueil.type_bandeau, bandeaux.CLASSIQUE)
        html = self._accueil()
        self.assertIn('<section class="hero fade-target" id="hero">', html)
        self.assertIn('<h1 class="fade-up">Bienvenue à La Concorde</h1>', html)
        self.assertIn("Découvrir nos activités", html)
        self.assertNotIn("bandeau-animation", html)
        self.assertNotIn("bandeau_animation.css", html)
        self.assertEqual(self._iframes(html), [])

    def test_animation_voeux_2027_remplace_le_bandeau(self):
        html = self._accueil(bandeaux.VOEUX_2027)
        self.assertNotIn('class="hero fade-target"', html)
        self.assertNotIn("Découvrir nos activités", html)
        self.assertIn("home/css/bandeau_animation.css", html)
        # Le titre de la page reste présent pour les lecteurs d'écran
        self.assertIn('<h1 class="bandeau-animation__titre">Bienvenue à La Concorde</h1>', html)

        iframes = self._iframes(html)
        self.assertEqual(len(iframes), 1)
        self.assertIn("10 janvier 2027", iframes[0]["title"])
        animation = iframes[0]["srcdoc"]
        self.assertTrue(animation.lstrip().startswith("<!DOCTYPE html>"))
        self.assertIn("10 JANVIER 2027", animation)
        # L'ASBL souhaite les fêtes (diapos 1 à 3 et 5) ; le lieu du
        # rendez-vous (diapos 4 et 5) reste le Café Concordia.
        self.assertIn("L'ASBL La Concorde vous souhaite de merveilleuses fêtes", animation)
        self.assertIn('filter="url(#fGlow)">La Concorde</text>', animation)
        self.assertIn("Animation : l'ASBL La Concorde et le BQL", iframes[0]["title"])
        self.assertIn("Rendez-vous dès 11h00 au Café Concordia", animation)
        self.assertIn("Le BQL &amp; l'ASBL La Concorde vous souhaitent", animation)
        self.assertIn('<span class="cafe">ASBL<br>La Concorde</span>', animation)
        self.assertIn("au Café Concordia</p>", animation)
        debut = animation.index('<section class="scene s1"')
        fin = animation.index('<section class="scene s4"')
        self.assertNotIn("Café Concordia", animation[debut:fin])
        # Images et police servies par le site, aucune ressource externe
        self.assertIn("home/animations/voeux-2027/affiche-voeux", animation)
        self.assertIn("home/animations/voeux-2027/dancing-script", animation)
        self.assertNotIn("googleapis", animation)
        self.assertNotIn("gstatic", animation)
        self.assertNotIn("{%", animation)

    def test_code_inconnu_revient_au_bandeau_classique(self):
        # Animation retirée du code mais encore enregistrée dans la base
        HomePage.objects.filter(pk=self.accueil.pk).update(type_bandeau="ancienne_animation")
        html = self.client.get(self.accueil.url).content.decode()
        self.assertIn('<section class="hero fade-target" id="hero">', html)
        self.assertEqual(self._iframes(html), [])

    def test_choix_proposes_dans_wagtail(self):
        codes = [code for code, _ in HomePage._meta.get_field("type_bandeau").choices]
        self.assertEqual(codes, list(bandeaux.BANDEAUX))

    def test_libelles_generiques_sans_nom_d_animation(self):
        # La liste de Wagtail propose « Bandeau classique » ou « Animation » :
        # le nom de l'animation, qui change selon la période, n'y figure pas.
        libelles = [libelle for _, libelle in HomePage._meta.get_field("type_bandeau").choices]
        self.assertEqual(libelles, ["Bandeau classique (titre, image et bouton)", "Animation"])
