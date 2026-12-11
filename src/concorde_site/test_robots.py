"""robots.txt : les robots ne parcourent ni les pages infinies du
calendrier ni les espaces réservés, et ralentissent (limite de requêtes
simultanées d'o2switch, erreur 508)."""
from django.test import TestCase


class RobotsTxtTests(TestCase):
    def test_robots_txt(self):
        reponse = self.client.get("/robots.txt")
        self.assertEqual(reponse.status_code, 200)
        self.assertEqual(reponse["Content-Type"], "text/plain; charset=utf-8")
        self.assertIn("max-age=86400", reponse["Cache-Control"])
        texte = reponse.content.decode()
        self.assertTrue(texte.startswith("User-agent: *\n"))
        for chemin in ("/calendrier/2", "/calendrier/reservation", "/planning/", "/admin/", "/recherche/"):
            self.assertIn(f"Disallow: {chemin}\n", texte)
        self.assertIn("Crawl-delay: 10", texte)
        # Le calendrier du mois en cours et les activités restent indexables
        self.assertNotIn("Disallow: /calendrier/\n", texte)
        self.assertNotIn("Disallow: /calendrier/activite/\n", texte)
