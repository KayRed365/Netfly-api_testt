"""Tests de la barriere Enfant cote serveur.

Pur, pas de reseau. Doit rester vert en CI.
"""
import pytest

from modules import kids_gate
from modules import imdb_extra


class TestRatingToAge:
    def test_connu_us(self):
        assert kids_gate._rating_to_age("US:TV-MA") == (17, True)
        assert kids_gate._rating_to_age("US:PG-13") == (13, False)
        assert kids_gate._rating_to_age("US:G") == (0, False)

    def test_connu_fr(self):
        assert kids_gate._rating_to_age("FR:-12") == (12, False)
        assert kids_gate._rating_to_age("FR:-18") == (18, True)
        assert kids_gate._rating_to_age("FR:Tous publics") == (0, False)

    def test_inconnu_tente_chiffre(self):
        # "DE:FSK 12" -> 12
        assert kids_gate._rating_to_age("DE:FSK 12") == (12, False)

    def test_vide(self):
        assert kids_gate._rating_to_age(None) == (None, False)
        assert kids_gate._rating_to_age("") == (None, False)

    def test_chantier7_code_r_exotique_non_american(self):
        """L'« ID:R » indonésien n'est pas le « R » américain (17+) : ignore."""
        assert kids_gate._rating_to_age("ID:R") == (None, False)
        assert kids_gate._rating_to_age("US:R") == (17, True)
        assert kids_gate._rating_to_age("AU:MA15+") == (18, True)


class TestAgeFromCertifications:
    def test_vide_vaut_18(self):
        """Un titre sans classification est traite comme 18+ (mode strict)."""
        assert kids_gate.age_from_certifications(None) == 18
        assert kids_gate.age_from_certifications([]) == 18

    def test_mode_strict_prend_le_plus_eleve(self):
        """Un seul pays laxiste ne doit pas suffire a faire passer un film violent."""
        # US:G laisse tout passer, mais FR:-16 interdit aux moins de 16.
        certs = ["US:G", "FR:-16"]
        assert kids_gate.age_from_certifications(certs) == 16

    def test_age_le_plus_eleve_impose(self):
        certs = ["US:PG", "FR:-12", "DE:FSK 16"]
        assert kids_gate.age_from_certifications(certs) == 16

    def test_chantier7_marche_primaire_ignore_les_codes_exotiques(self):
        """Inside Out : FR:Tous publics, aucun US — l'« ID:R » indonésien ne
        doit plus le bloquer (avant : max tous pays = 17). PHASE 3.2 : le
        marché primaire PAR ORDRE (US absent -> FR décide) donne 0 ; les
        codes PG des marchés de repli (AU/CA/…) et l'« ID:R » exotique non
        univoque ne relèvent plus l'âge — même règle que le client
        (netfly-pwa age-rating.ts)."""
        certs = ["AR:Atp", "AU:PG", "CA:TV-PG", "FR:Tous publics", "HU:12",
                 "ID:R", "MV:PG", "PH:PG-13", "SG:PG", "ZA:PG"]
        assert kids_gate.age_from_certifications(certs) == 0  # FR:Tous publics
        # Sans FR, le premier marché de repli qui classe décide : AU/CA PG.
        certs_no_fr = [c for c in certs if not c.startswith("FR:")]
        assert kids_gate.age_from_certifications(certs_no_fr) == 13

    def test_chantier7_preuve_adulte_globe(self):
        """Marché primaire laxiste mais preuve adulte claire ailleurs : bloqué."""
        certs = ["FR:Tous publics", "US:G", "KR:18"]
        assert kids_gate.age_from_certifications(certs) == 18

    def test_chantier7_pride_and_prejudice_bloque_a_12(self):
        certs = ["AR:10", "AU:PG", "DE:6", "IE:PG", "NO:7", "SG:PG13",
                 "TR:13+", "GB:PG", "US:TV-PG"]
        assert kids_gate.age_from_certifications(certs) == 13
        assert kids_gate.title_allowed({"certifications": certs}, 12) is False
        assert kids_gate.title_allowed({"certifications": certs}, 13) is True


class TestWantsKidsGate:
    def setup_method(self):
        # Flask n'est pas lance : on simule une requete avec test_request_context.
        from flask import Flask
        self.app = Flask(__name__)

    def test_sans_param_renvoie_none(self):
        with self.app.test_request_context("/trending"):
            assert kids_gate.wants_kids_gate() is None

    def test_kids_1_renvoie_max_age(self):
        with self.app.test_request_context("/trending?kids=1&max_age=10"):
            assert kids_gate.wants_kids_gate() == 10

    def test_kids_sans_max_age_prend_12(self):
        with self.app.test_request_context("/trending?kids=1"):
            assert kids_gate.wants_kids_gate() == 12

    def test_max_age_negatif_borne_a_zero(self):
        with self.app.test_request_context("/trending?kids=1&max_age=-5"):
            assert kids_gate.wants_kids_gate() == 0

    def test_max_age_18_borne_a_17(self):
        """Un profil Enfant >= 18 reviendrait a tout montrer : on borne."""
        with self.app.test_request_context("/trending?kids=1&max_age=25"):
            assert kids_gate.wants_kids_gate() == 17

    def test_kids_false(self):
        with self.app.test_request_context("/trending?kids=false&max_age=10"):
            assert kids_gate.wants_kids_gate() is None


class TestTitleAllowed:
    def test_aucun_max_age_tout_passe(self):
        assert kids_gate.title_allowed({"certifications": ["US:TV-MA"]}, None) is True

    def test_fiche_tv_ma_refusee_pour_enfant(self):
        """Breaking Bad (US:TV-MA = 17+) ne doit pas etre accessible a un profil 12."""
        fiche = {"title": "Breaking Bad", "certifications": ["US:TV-MA"]}
        assert kids_gate.title_allowed(fiche, 12) is False

    def test_fiche_tous_publics_passe(self):
        """Toy Story (US:G) passe pour un profil 0+."""
        fiche = {"title": "Toy Story", "certifications": ["US:G", "FR:Tous publics"]}
        assert kids_gate.title_allowed(fiche, 0) is True

    def test_fiche_sans_certifications_refusee(self):
        """En cas de doute, on cache."""
        fiche = {"title": "Sans classification"}
        assert kids_gate.title_allowed(fiche, 12) is False


class TestFilterCardsByGenre:
    def test_sans_max_age_rien_change(self):
        cards = [{"title": "X", "genres": ["Horror"]}]
        assert kids_gate.filter_cards_by_genre(cards, None) == cards

    def test_adulte_retire_pour_jeune_enfant(self):
        cards = [
            {"title": "Spider-Man", "genres": ["Action", "Adventure"]},
            {"title": "Scream", "genres": ["Horror", "Thriller"]},
            {"title": "Platoon", "genres": ["Drama", "War"]},
        ]
        filtered = kids_gate.filter_cards_by_genre(cards, 10)
        titles = [c["title"] for c in filtered]
        assert "Scream" not in titles
        assert "Platoon" not in titles

    def test_ado_plus_tolerant(self):
        """A partir de 15, les genres ne suffisent plus : la certification tranche."""
        cards = [{"title": "Scream", "genres": ["Horror"]}]
        # 15+ : le garde-fou par genre est desactive, la certification tranchera ailleurs.
        assert kids_gate.filter_cards_by_genre(cards, 15) == cards


class TestKidsCharts:
    def test_rangees_enfant_declarees(self):
        assert "kids_animation" in imdb_extra.KIDS_CHARTS
        assert "kids_pixar" in imdb_extra.KIDS_CHARTS
        assert "kids_cartoons" in imdb_extra.KIDS_CHARTS

    def test_all_charts_inclut_les_deux_familles(self):
        assert "popular_movies" in imdb_extra.ALL_CHARTS
        assert "kids_animation" in imdb_extra.ALL_CHARTS

    def test_chart_inconnu_leve_valueerror(self):
        with pytest.raises(ValueError):
            imdb_extra.chart("mystery_chart")


class TestChantier5PG:
    """CHANTIER 5 : PG et TV-PG bloques pour un profil Enfant de 12 ans."""

    def test_pg_vaut_13(self):
        assert kids_gate._rating_to_age("US:PG") == (13, False)
        assert kids_gate._rating_to_age("US:TV-PG") == (13, False)
        assert kids_gate._rating_to_age("GB:PG-UK") == (13, False)

    def test_pg_bloque_a_12_visible_a_13(self):
        # CHANTIER 5 : PG = 13 — bloqué pour un profil 12 ans dès que le
        # marché primaire retenu porte PG (PHASE 3.2 : FR absent sinon
        # « FR:Tous publics » décide avant GB).
        assert kids_gate.title_allowed({"certifications": ["GB:PG"]}, 12) is False
        assert kids_gate.title_allowed({"certifications": ["GB:PG"]}, 13) is True

    def test_phase32_marche_primaire_fr_devant_gb(self):
        # PHASE 3.2 : FR (2e marché) décide avant GB (3e) — un GB:PG ne
        # bloque pas un titre que FR classe « Tous publics ».
        assert kids_gate.title_allowed({"certifications": ["GB:PG", "FR:Tous publics"]}, 12) is True
        assert kids_gate.age_from_certifications(["GB:PG", "FR:Tous publics"]) == 0


class TestChantier5DisneyRow:
    """CHANTIER 5 : rangee Disney (kids_disney) exposee par /v2/charts."""

    def test_kids_disney_declare(self):
        from modules.imdb_extra import KIDS_CHARTS, ALL_CHARTS
        assert "kids_disney" in KIDS_CHARTS
        assert "kids_disney" in ALL_CHARTS
        assert len(KIDS_CHARTS["kids_disney"]) >= 3
