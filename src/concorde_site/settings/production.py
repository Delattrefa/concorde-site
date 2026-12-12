"""
Réglages de production (hébergement o2switch via cPanel « Setup Python App »).

Toutes les valeurs sensibles ou propres au serveur sont lues dans le
fichier src/.env (jamais versionné sur GitHub) ou dans les variables
d'environnement définies dans cPanel. Voir .env.example pour la liste.
"""
import os
from pathlib import Path

from dotenv import load_dotenv

from .base import *  # noqa

# Charge src/.env : indispensable pour que les commandes lancées en SSH
# (migrate, collectstatic, createsuperuser...) voient les mêmes réglages
# que le site servi par Passenger.
load_dotenv(BASE_DIR / ".env")

DEBUG = False

SECRET_KEY = os.environ["SECRET_KEY"]

ALLOWED_HOSTS = [h.strip() for h in os.environ.get("ALLOWED_HOSTS", "").split(",") if h.strip()]
CSRF_TRUSTED_ORIGINS = [f"https://{h}" for h in ALLOWED_HOSTS]

# -----------------------------------------------------------------------
# Base de données : PostgreSQL (recommandé, disponible sur o2switch),
# MySQL/MariaDB, ou SQLite (le plus simple pour un petit site).
# -----------------------------------------------------------------------
DB_ENGINE = os.environ.get("DB_ENGINE", "postgresql").lower()

if DB_ENGINE == "sqlite":
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": os.environ.get("DB_NAME", str(BASE_DIR / "db.sqlite3")),
        }
    }
elif DB_ENGINE == "mysql":
    import pymysql

    pymysql.install_as_MySQLdb()
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.mysql",
            "NAME": os.environ["DB_NAME"],
            "USER": os.environ["DB_USER"],
            "PASSWORD": os.environ.get("DB_PASSWORD", ""),
            "HOST": os.environ.get("DB_HOST", "localhost"),
            "PORT": os.environ.get("DB_PORT", "3306"),
            "OPTIONS": {
                "charset": "utf8mb4",
                # Délais maximaux (secondes). Sans eux, une requête attend sans
                # fin une base bloquée (sauvegarde ou maintenance de nuit, table
                # verrouillée) : les requêtes suivantes s'empilent et occupent
                # les 80 « processus d'entrée » d'o2switch (erreur 508, décembre
                # 2026). Avec eux, la requête échoue, le visiteur voit une erreur
                # passagère et le site repart seul.
                "connect_timeout": int(os.environ.get("DB_CONNECT_TIMEOUT", "10")),
                "read_timeout": int(os.environ.get("DB_READ_TIMEOUT", "60")),
                "write_timeout": int(os.environ.get("DB_WRITE_TIMEOUT", "60")),
                # Mode strict : une valeur trop longue ou invalide provoque une
                # erreur au lieu d'être tronquée en silence (avertissement mysql.W002).
                # Attente d'un verrou : sur une ligne (innodb_lock_wait_timeout,
                # 50 s par défaut) et sur une table, par exemple pendant une
                # sauvegarde (lock_wait_timeout, un an par défaut).
                "init_command": (
                    "SET sql_mode='STRICT_TRANS_TABLES', "
                    f"innodb_lock_wait_timeout={int(os.environ.get('DB_LOCK_TIMEOUT', '20'))}, "
                    f"lock_wait_timeout={int(os.environ.get('DB_LOCK_TIMEOUT', '20'))}"
                ),
            },
        }
    }
    # Wagtail déclare une contrainte d'unicité conditionnelle (un seul
    # circuit de validation en cours par page) que MariaDB ne sait pas créer.
    # Wagtail contrôle déjà cette règle lui-même : avertissement sans
    # conséquence, masqué pour garder des déploiements lisibles.
    SILENCED_SYSTEM_CHECKS = ["models.W036"]
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": os.environ["DB_NAME"],
            "USER": os.environ["DB_USER"],
            "PASSWORD": os.environ.get("DB_PASSWORD", ""),
            "HOST": os.environ.get("DB_HOST", "localhost"),
            "PORT": os.environ.get("DB_PORT", "5432"),
        }
    }

# -----------------------------------------------------------------------
# Fichiers statiques (servis par WhiteNoise, déjà configuré dans base.py)
# et médias (photos de la galerie, images Wagtail, documents).
#
# Sur o2switch, on place les médias dans le dossier public du domaine
# (ex : /home/<compte>/public_html/media) pour qu'Apache les serve
# directement, sans passer par Django.
# -----------------------------------------------------------------------
STATIC_ROOT = Path(os.environ.get("STATIC_ROOT", BASE_DIR / "staticfiles"))
MEDIA_ROOT = Path(os.environ.get("MEDIA_ROOT", BASE_DIR / "media"))
MEDIA_URL = "/media/"

# Solution de secours si Apache ne sert pas /media/ : SERVE_MEDIA=1 dans
# .env fait servir les médias par Django (voir concorde_site/urls.py).
SERVE_MEDIA = os.environ.get("SERVE_MEDIA", "0") == "1"

# Ajout groupé de photos dans un album (media_gallery) : Django refuse par
# défaut plus de 100 fichiers par envoi.
DATA_UPLOAD_MAX_NUMBER_FILES = 200
WAGTAILIMAGES_MAX_UPLOAD_SIZE = 20 * 1024 * 1024  # 20 Mo par photo

# -----------------------------------------------------------------------
# Sécurité HTTPS
# Activer le certificat Let's Encrypt AVANT la mise en ligne, sinon la
# redirection HTTPS rend le site inaccessible.
# -----------------------------------------------------------------------
SECURE_SSL_REDIRECT = os.environ.get("SECURE_SSL_REDIRECT", "1") == "1"
SESSION_COOKIE_SECURE = SECURE_SSL_REDIRECT
CSRF_COOKIE_SECURE = SECURE_SSL_REDIRECT
# HSTS : les navigateurs refusent toute connexion non chiffrée au site
# pendant un an. Mettre SECURE_HSTS_SECONDS=3600 dans .env seulement le
# temps d'une mise en ligne sur un nouveau domaine.
SECURE_HSTS_SECONDS = int(os.environ.get("SECURE_HSTS_SECONDS", "31536000"))
SECURE_HSTS_INCLUDE_SUBDOMAINS = False

WAGTAILADMIN_BASE_URL = os.environ.get("BASE_URL", "https://www.la-concorde.be")

# Journalisation des erreurs dans un fichier lisible via SSH / cPanel.
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {
        "fichier": {
            "class": "logging.FileHandler",
            "filename": os.environ.get("LOG_FILE", str(BASE_DIR / "django-erreurs.log")),
            "level": "ERROR",
        },
    },
    "loggers": {
        "django": {"handlers": ["fichier"], "level": "ERROR", "propagate": True},
        # Erreurs d'envoi de la newsletter (serveur SMTP, e-mails de confirmation)
        "newsletter": {"handlers": ["fichier"], "level": "ERROR", "propagate": False},
        # Page Contact sans destinataire (message envoyé à l'adresse de secours)
        "contact": {"handlers": ["fichier"], "level": "ERROR", "propagate": False},
        # Échecs de la recopie vers l'agenda Google
        "calendrier": {"handlers": ["fichier"], "level": "ERROR", "propagate": False},
        # E-mails du planning non envoyés
        "planning": {"handlers": ["fichier"], "level": "ERROR", "propagate": False},
        # E-mails des comptes non envoyés (invitations, liens de mot de passe)
        "comptes": {"handlers": ["fichier"], "level": "ERROR", "propagate": False},
    },
}
