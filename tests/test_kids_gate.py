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
        # CHANTIER 2 : un chiffre etranger (même FR) n'est plus une preuve
        # adulte — parite BUG 3 avec le client age-rating.ts. FR:-18 reste
        # un age de 18 : si FR est le marche primaire, il bloque tout seul.
        assert kids_gate._rating_to_age("FR:-18") == (18, False)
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
        # US:R = 17 : l'âge du marché primaire bloque ; le flag « adulte » est
        # réservé aux codes UNIVOQUES (CHANTIER 2), R n'y figure pas — l'âge
        # 17 suffit à bloquer 12 comme 16.
        assert kids_gate._rating_to_age("US:R") == (17, False)
        assert kids_gate._rating_to_age("AU:MA15+") == (18, True)


class TestAgeFromCertifications:
    def test_vide_vaut_18(self):
        """Un titre sans classification est traite comme 18+ (mode strict)."""
        assert kids_gate.age_from_certifications(None) == 18
        assert kids_gate.age_from_certifications([]) == 18

    def test_mode_strict_marche_primaire_decide(self):
        """CHANTIER 2 (parite BUG 3) : US décide ; FR:-16 ne releve PLUS un
        titre US:G (le chiffre d'un pays non primaire n'est plus une preuve
        adulte). Si FR était le seul marché classé, il donnerait 16."""
        certs = ["US:G", "FR:-16"]
        assert kids_gate.age_from_certifications(certs) == 0
        assert kids_gate.age_from_certifications(["FR:-16"]) == 16

    def test_age_le_plus_eleve_impose(self):
        certs = ["US:PG", "FR:-12", "DE:FSK 16"]
        assert kids_gate.age_from_certifications(certs) == 13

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
        """Preuve adulte = codes UNIVOQUES seulement (CHANTIER 2). TV-MA,
        NC-17, R18, MA15+ relevent le titre même si le marché primaire est
        laxiste ; un chiffre etranger (KR:18, RU:18+...) ne releve plus."""
        certs = ["FR:Tous publics", "US:G", "KR:18"]
        assert kids_gate.age_from_certifications(certs) == 0  # parité client
        certs_tvma = ["FR:Tous publics", "US:G", "GB:R18"]
        assert kids_gate.age_from_certifications(certs_tvma) == 18
        certs_tvma2 = ["FR:Tous publics", "US:TV-MA"]
        assert kids_gate.age_from_certifications(certs_tvma2) == 17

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


class TestChantier2AdultProof:
    """CHANTIER 2 : codes adultes UNIVOQUES — les codes « N+ » génériques
    portés par des pays exotiques ne niquent plus des titres G mondiaux."""

    # Fiches réelles relevées le 2026-12-17 (IMDb GraphQL, certificates 250)
    # — échantillons figés pour la CI, aucune requete réseau.
    DEATH_NOTE_CERTS = [
        "AR:16", "AU:PG", "AU:M", "BR:18", "BR:16", "CA:14A", "CA:G",
        "CA:13+", "FR:12", "FR:10", "DE:12", "DE:16", "JP:R15+", "KR:15",
        "GB:12", "GB:15", "US:TV-14", "US:TV-MA",
    ]
    MLP_CERTS = [
        "AU:G", "BR:Livre", "CA:G", "FR:Tous publics", "DE:0", "RU:0+",
        "RU:18+", "GB:U", "GB:PG", "US:TV-Y", "US:TV-G",
    ]
    LIGHTYEAR_CERTS = ["AU:PG", "BR:10", "FR:Tous publics", "DE:6", "TR:18+", "US:PG"]
    STAR_WARS_CERTS = [
        "AR:Atp", "AU:PG", "BR:10", "CA:PG", "FR:Tous publics", "DE:6",
        "IT:T", "JP:G", "NL:6", "GB:U", "US:TV-PG", "US:PG",
    ]

    def test_death_note_bloque_a_12_et_16(self):
        """Death Note : US:TV-MA univoque -> preuve adulte 17 — bloqué à 12
        comme à 16 (mission QA 2026-12-17), quelle que soit la tranche."""
        age = kids_gate.age_from_certifications(self.DEATH_NOTE_CERTS)
        assert age >= 17
        assert kids_gate.title_allowed({"certifications": self.DEATH_NOTE_CERTS}, 12) is False
        assert kids_gate.title_allowed({"certifications": self.DEATH_NOTE_CERTS}, 16) is False
        card = {"certifications": self.DEATH_NOTE_CERTS,
                "genres": ["Animation", "Thriller"], "imdb_id": "tt0877057"}
        assert kids_gate.kid_pool_verdict(card, 12) is False

    def test_my_little_p_pas_bloquee_par_ru_18plus(self):
        """My Little Pony porte « RU:0+ » ET « RU:18+ » (bruit IMDb). Le
        suffixe générique 18+ n'est plus une preuve adulte : US:TV-Y décide."""
        age = kids_gate.age_from_certifications(self.MLP_CERTS)
        assert age == 0
        assert kids_gate.title_allowed({"certifications": self.MLP_CERTS}, 12) is True

    def test_lightyear_bru_tr18plus_ne_bloque_pas_us_pg(self):
        """Lightyear : TR:18+ (Turquie) est du bruit face à l'US:PG.
        Le marché primaire US donne 13 : bloqué à 12, visible à 16."""
        age = kids_gate.age_from_certifications(self.LIGHTYEAR_CERTS)
        assert age == 13
        assert kids_gate.title_allowed({"certifications": self.LIGHTYEAR_CERTS}, 12) is False
        assert kids_gate.title_allowed({"certifications": self.LIGHTYEAR_CERTS}, 16) is True

    def test_star_wars_13_bloque_12_visible_16(self):
        """Star Wars IV : US:PG -> 13. Mission : absent à 12 ans, visible à 16."""
        age = kids_gate.age_from_certifications(self.STAR_WARS_CERTS)
        assert age == 13
        assert kids_gate.title_allowed({"certifications": self.STAR_WARS_CERTS}, 12) is False
        assert kids_gate.title_allowed({"certifications": self.STAR_WARS_CERTS}, 16) is True


class TestChantier2Csm:
    """Common Sense Media : le plus strict gagne."""

    def test_csm_au_dela_du_profil_bloque(self):
        card = {"title": "Death Note", "csm_age": 16}
        assert kids_gate.csm_verdict(card, 12) is True
        assert kids_gate.csm_verdict(card, 16) is False

    def test_csm_inconnu_ne_bloque_jamais(self):
        assert kids_gate.csm_verdict({"title": "X"}, 12) is False
        assert kids_gate.csm_verdict({"title": "X", "csm_age": None}, 12) is False

    def test_csm_conforme_passe(self):
        assert kids_gate.csm_verdict({"csm_age": 4}, 12) is False
        assert kids_gate.csm_verdict({"csm_age": 0}, 0) is False

    def test_csm_desactive_sans_profil(self):
        assert kids_gate.csm_verdict({"csm_age": 18}, None) is False


class TestChantier2SectionsOfficielles:
    """kids_sources : listes officielles VÉRIFIÉES (build_kids_lists)."""

    def test_sections_presentes_et_profondes(self):
        from modules import kids_sources
        for name, lst in kids_sources.SECTIONS.items():
            assert len(lst) >= 15, f"{name} : {len(lst)} titres (< 15)"

    def test_identifiants_uniques(self):
        from modules import kids_sources
        for name, lst in kids_sources.SECTIONS.items():
            ids = [iid for iid, _ in lst]
            assert len(ids) == len(set(ids)), f"{name} : doublons"
            for iid in ids:
                assert iid.startswith("tt") and iid[2:].isdigit()

    def test_official_card_rejete_fragment_etranger(self):
        """Une fiche qui ne recoupe pas le fragment attendu est AUTO-REJETEE."""
        raw = {
            "id": "tt0000001",
            "titleText": {"text": "Un film sans rapport"},
            "originalTitleText": {"text": "Unrelated Movie"},
            "titleType": {"id": "movie"},
            "primaryImage": {"url": "https://image"},
        }
        assert imdb_extra._official_card(raw, "toy story") is None

    def test_official_card_accepte_titre_fr_ou_original(self):
        raw = {
            "id": "tt0114709",
            "titleText": {"text": "Toy Story"},
            "originalTitleText": {"text": "Toy Story"},
            "titleType": {"id": "movie"},
            "primaryImage": {"url": "https://img/x.jpg"},
        }
        card = imdb_extra._official_card(raw, "toy story")
        assert card is not None and card["imdb_id"] == "tt0114709"


# ---------------------------------------------------------------------------
# MISSION P1 (QA 2026-12-18) — « le filtre Enfant bloque des dessins animes
# legitimes ». kid_title_age : Toy Story 5 (US:PG + Animation), Phineas and
# Ferb (TV-G/TV-Y7/TV-PG melanges), Hexed... doivent passer a 12 ans ; Death
# Note (TV-14), Black Clover (TV-14 + TV-PG), Pride and Prejudice (PG non
# anime) restent bloques. Donnees reelles relevees en prod le 2026-12-18.
# ---------------------------------------------------------------------------
class TestMissionP1KidTitleAge:
    TS5_CERTS = ["US:PG", "FR:Tous publics"]
    TS5_GENRES = ["Animation", "Aventure", "Comedie", "Famille", "Fantastique"]

    def test_toy_story_5_pg_animation_visible_a_12(self):
        assert kids_gate.kid_title_age(self.TS5_CERTS, self.TS5_GENRES) == 7

    def test_hexed_pg_sans_fr_visible_a_12(self):
        assert kids_gate.kid_title_age(["US:PG"], ["Animation", "Famille"]) == 7

    def test_phineas_codes_melanges_note_de_base(self):
        # TV-G + TV-G + TV-Y7 + TV-PG : la note de base (7) gagne, le TV-PG
        # d'un special ne releve pas la serie entiere.
        age = kids_gate.kid_title_age(
            ["US:TV-G", "US:TV-G", "US:TV-Y7", "US:TV-PG"],
            ["Animation", "Comedie", "Famille"],
        )
        assert age == 7

    def test_looney_tunes_tv_pg_avec_tv_y7(self):
        assert kids_gate.kid_title_age(
            ["US:TV-PG", "US:TV-PG", "US:TV-PG", "US:TV-Y7"],
            ["Animation", "Comedie"],
        ) == 7

    def test_death_note_tv14_bloque(self):
        assert kids_gate.kid_title_age(["US:TV-14"], ["Animation", "Mystery"]) == 18

    def test_black_clover_tv14_tv_pg_bloque(self):
        assert kids_gate.kid_title_age(["US:TV-14", "US:TV-PG"], ["Animation", "Action"]) == 18

    def test_pride_and_prejudice_pg_non_anime_bloque_a_12(self):
        assert kids_gate.kid_title_age(["US:PG"], ["Drama", "Romance"]) == 13

    def test_dexter_tv_ma_aucune_clemence(self):
        assert kids_gate.kid_title_age(["US:TV-MA", "FR:-16"], ["Crime", "Drama"]) == 18

    def test_csm_decide_seul_regle_a(self):
        assert kids_gate.kid_title_age(["US:PG-13"], ["Animation"], csm_age=10) == 10
        assert kids_gate.kid_title_age(["US:TV-Y7"], ["Animation"], csm_age=16) == 16

    def test_code_adulte_gagne_contre_csm_faible(self):
        assert kids_gate.kid_title_age(["US:TV-MA"], ["Drama"], csm_age=10) == 18

    def test_vide_fail_closed(self):
        assert kids_gate.kid_title_age([], []) == 18
        assert kids_gate.kid_title_age(None, None) == 18

    def test_marche_non_us(self):
        assert kids_gate.kid_title_age(["FR:Tous publics"], ["Animation"]) == 0
        assert kids_gate.kid_title_age(["FR:-12"], ["Comedie"]) == 12

    def test_title_allowed_branche_par_age_profil(self):
        details = {"certifications": self.TS5_CERTS, "genres": self.TS5_GENRES}
        assert kids_gate.title_allowed(details, 12) is True
        # 13-16 : barriere stricte du marche primaire conservee (PG = 13).
        assert kids_gate.title_allowed({"certifications": ["US:PG"], "genres": ["Drama"]}, 12) is False
        assert kids_gate.title_allowed({"certifications": ["US:PG"], "genres": ["Drama"]}, 13) is True
        assert kids_gate.title_allowed({"certifications": ["US:TV-MA"], "genres": ["Crime"]}, 16) is False

    def test_we_bare_bears_tv14_dans_le_melange_bloque(self):
        assert kids_gate.kid_title_age(
            ["US:TV-Y7", "US:TV-14", "US:TV-Y", "US:TV-G", "US:TV-PG"],
            ["Animation", "Comedie", "Famille"],
        ) == 18

    def test_card_is_kid_genre_fr_et_en(self):
        assert kids_gate.card_is_kid_genre({"genres": ["Animation", "Family"]}) is True
        assert kids_gate.card_is_kid_genre({"genres": ["Animation", "Famille"]}) is True
        assert kids_gate.card_is_kid_genre({"genres": ["Drama"]}) is False
