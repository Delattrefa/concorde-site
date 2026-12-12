"""Réglages de production avec MySQL : délais maximaux, pour qu'une base
bloquée ne fasse pas attendre les requêtes sans fin (erreur 508 chez
o2switch, décembre 2026)."""
import importlib
import os
import sys
from unittest import mock

from django.test import SimpleTestCase

ENV = {"SECRET_KEY": "test", "DB_ENGINE": "mysql", "DB_NAME": "base", "DB_USER": "compte",
       "ALLOWED_HOSTS": "www.exemple.be"}


def reglages(**variables):
    nom = "concorde_site.settings.production"
    with mock.patch.dict(os.environ, {**ENV, **variables}), mock.patch("dotenv.load_dotenv"):
        sys.modules.pop(nom, None)
        try:
            return importlib.import_module(nom)
        finally:
            sys.modules.pop(nom, None)


class DelaisMySQLTests(SimpleTestCase):
    def test_delais_par_defaut(self):
        options = reglages().DATABASES["default"]["OPTIONS"]
        self.assertEqual((options["connect_timeout"], options["read_timeout"], options["write_timeout"]),
                         (10, 60, 60))
        self.assertEqual(
            options["init_command"],
            "SET sql_mode='STRICT_TRANS_TABLES', innodb_lock_wait_timeout=20, lock_wait_timeout=20",
        )

    def test_delais_reglables_dans_le_env(self):
        options = reglages(DB_READ_TIMEOUT="120", DB_LOCK_TIMEOUT="5").DATABASES["default"]["OPTIONS"]
        self.assertEqual(options["read_timeout"], 120)
        self.assertIn("innodb_lock_wait_timeout=5, lock_wait_timeout=5", options["init_command"])

    def test_valeur_invalide_refusee(self):
        """Une valeur non numérique arrête le démarrage au lieu d'être
        glissée telle quelle dans la commande SQL."""
        with self.assertRaises(ValueError):
            reglages(DB_LOCK_TIMEOUT="20; DROP TABLE x")
