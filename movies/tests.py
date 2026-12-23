import json
from django.conf import settings
from django.test import TestCase, Client
from django.urls import reverse
from movies import services, recommender, taste, nl_query, profiles, i18n, tmdb

class MoviesViewTestCase(TestCase):
    def setUp(self):
        self.client = Client()

    def test_services_dataset_loading(self):
        all_movies = services.get_all_movies()
        self.assertGreater(len(all_movies), 0)

    def test_index_view(self):
        response = self.client.get(reverse('index'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Watch Wise")

    def test_discover_view(self):
        response = self.client.get(reverse('discover'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Wyszukiwarka Pro")

    def test_taste_dna_view(self):
        response = self.client.get(reverse('taste_dna'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Taste DNA")

    def test_compare_view(self):
        response = self.client.get(reverse('compare'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Wspólny seans")

    def test_assistant_view(self):
        response = self.client.get(reverse('assistant'))
        self.assertEqual(response.status_code, 200)

    def test_roulette_view(self):
        response = self.client.get(reverse('roulette'))
        self.assertEqual(response.status_code, 200)

    def test_watchlist_view(self):
        response = self.client.get(reverse('watchlist'))
        self.assertEqual(response.status_code, 200)

    def test_nl_query_parsing(self):
        result = nl_query.parse_natural_query("mroczny thriller z lat 90")
        self.assertEqual(result["genre"], "Thriller")
        self.assertEqual(result["year_min"], 1990)
        self.assertEqual(result["year_max"], 1999)

    def test_nl_query_multilingual(self):
        parse = nl_query.parse_natural_query_regex
        cases = [
            # (query, genre, year_min, year_max, language)
            ("mroczny thriller z lat 90", "Thriller", 1990, 1999, None),
            ("smieszna komedia francuska", "Comedy", None, None, "fr"),  # no diacritics
            ("polskie dramaty od 1990 do 2000", "Drama", 1990, 2000, "pl"),
            ("dark 90s psychological thriller", "Thriller", 1990, 1999, None),
            ("romantic comedy from the 80s", "Romance", 1980, 1989, None),
            ("düsterer Thriller aus den 90er", "Thriller", 1990, 1999, None),
            ("beste deutsche Komödien", "Comedy", None, None, "de"),
            ("película de terror de los años 80", "Horror", 1980, 1989, None),
            ("thriller oscuro anni '90 italiano", "Thriller", 1990, 1999, "it"),
            ("comédie française des années 80", "Comedy", 1980, 1989, "fr"),
            ("horror z 1995", "Horror", 1995, 1995, None),
            ("Horrorfilm seit 2015", "Horror", 2015, None, None),
        ]
        for query, genre, y_min, y_max, language in cases:
            with self.subTest(query=query):
                r = parse(query)
                self.assertEqual(r["genre"], genre)
                self.assertEqual(r["year_min"], y_min)
                self.assertEqual(r["year_max"], y_max)
                self.assertEqual(r["language"], language)

        # "10" in "top 10" must not be read as the 2010s
        r = parse("top 10 filmow")
        self.assertIsNone(r["year_min"])
        self.assertEqual(r["vote_min"], 8.0)
        # Runtime is not a rating
        self.assertIsNone(parse("film ponad 2 godziny")["vote_min"])
        self.assertEqual(parse("movies rated above 8")["vote_min"], 8.0)
        # Recent / classic / unknown input
        self.assertEqual(parse("newest action movies")["sort_by"], "year_desc")
        self.assertEqual(parse("klasyka sci-fi")["year_max"], 1999)
        self.assertFalse(parse("hello world")["understood"])

    def test_profiles_management(self):
        session = {}
        active = profiles.get_active_profile_name(session)
        self.assertEqual(active, "Główny")

        added = profiles.add_profile(session, "Anna")
        self.assertTrue(added)
        self.assertEqual(profiles.get_active_profile_name(session), "Anna")

    def test_taste_profile_calculation(self):
        ratings = {11: 5, 278: 5}
        watchlist_ids = [680]
        taste_data = taste.compute_taste_profile(ratings, watchlist_ids)
        self.assertIn("persona_title", taste_data)
        self.assertGreaterEqual(taste_data["total_rated"], 2)

    def test_i18n_translations(self):
        self.assertEqual(i18n.t("nav_home", "PL"), "Odkrywaj")
        self.assertEqual(i18n.t("nav_home", "EN"), "Home")

    def test_language_switch_view_and_rendering(self):
        # Switch language to EN
        response = self.client.post(reverse('switch_language'), {'lang': 'EN'})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.client.session.get('lang'), 'EN')

        # Discover view should now render in English
        response = self.client.get(reverse('discover'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Precise Movie Filtering")

    def test_trending_services_and_partial_view(self):
        # Service function test
        items = services.get_trending_content(category="movies", lang="PL")
        self.assertIsInstance(items, list)

        # Partial view test
        response = self.client.get(reverse('trending_partial'), {'category': 'tv'})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Popularne Seriale")

    def test_movie_detail_view_and_htmx_partial(self):
        # Direct browser request (Deep linking)
        response_full = self.client.get(reverse('movie_modal_partial', args=[19995]))
        self.assertEqual(response_full.status_code, 200)
        self.assertContains(response_full, "Watch Wise")
        self.assertContains(response_full, "Avatar")

        # HTMX partial modal request
        response_htmx = self.client.get(reverse('movie_modal_partial', args=[19995]), HTTP_HX_REQUEST='true')
        self.assertEqual(response_htmx.status_code, 200)
        self.assertContains(response_htmx, 'id="movie-modal"')

    def test_discover_infinite_scroll_partial(self):
        response = self.client.get(reverse('discover') + '?page=2', HTTP_HX_REQUEST='true')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "glass-card")

    def test_toggle_watched_endpoint_and_recommendation_exclusion(self):
        # 1. Add movie to watchlist
        self.client.post(reverse('toggle_watchlist', args=[19995]))
        self.assertEqual(len(self.client.session.get('profiles', {}).get('Główny', {}).get('watchlist', [])), 1)

        # 2. Toggle watched: marks as watched and removes from to-watch watchlist
        res = self.client.post(reverse('toggle_watched', args=[19995]))
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertTrue(data['marked'])
        self.assertEqual(data['watched_count'], 1)
        self.assertEqual(data['watchlist_count'], 0)

        # Session verification
        p_data = self.client.session.get('profiles', {}).get('Główny', {})
        self.assertIn(19995, p_data.get('watched', []))
        self.assertNotIn(19995, p_data.get('watchlist', []))

        # Recommender test: Watched movie 19995 must be excluded from recommendations
        recs = recommender.recommend_for_user(
            user_ratings={11: 5},
            watchlist_ids=[],
            top_n=10,
            watched_ids=[19995]
        )
        rec_ids = [r['movie_id'] for r in recs]
        self.assertNotIn(19995, rec_ids)

    def test_vod_subscriptions_and_modal_partial(self):
        # Test VOD modal partial
        modal_res = self.client.get(reverse('vod_subscription_modal'))
        self.assertEqual(modal_res.status_code, 200)
        self.assertContains(modal_res, 'Netflix')
        self.assertContains(modal_res, 'Disney+')

        # Test setting subscriptions
        set_res = self.client.post(reverse('set_vod_subscriptions'), {'services': ['8', '337']})
        self.assertEqual(set_res.status_code, 302)
        active_subs = profiles.get_active_vod_subscriptions(self.client.session)
        self.assertEqual(active_subs, [8, 337])

    def test_watchlist_grid_partial_and_filtering(self):
        # Add a movie to watchlist and test grid partial
        self.client.post(reverse('toggle_watchlist', args=[19995]))
        grid_res = self.client.get(reverse('watchlist_grid_partial') + '?tab=watchlist&vod=all')
        self.assertEqual(grid_res.status_code, 200)
        self.assertContains(grid_res, 'Avatar')
        self.assertContains(grid_res, 'id="watchlist-grid-container"')

        # Test watched tab empty state
        watched_res = self.client.get(reverse('watchlist_grid_partial') + '?tab=watched&vod=all')
        self.assertEqual(watched_res.status_code, 200)
        self.assertContains(watched_res, 'Brak obejrzanych filmów')

    def test_roulette_spin_partial_and_filters(self):
        # 1. Base spin with default params
        res = self.client.get(reverse('roulette_spin_partial'))
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'id="roulette-result-container"')

        # 2. Spin with mood and runtime
        res_filtered = self.client.get(reverse('roulette_spin_partial') + '?mood=fun&runtime=120')
        self.assertEqual(res_filtered.status_code, 200)

        # 3. Spin with watchlist source
        self.client.post(reverse('toggle_watchlist', args=[19995]))
        res_wl = self.client.get(reverse('roulette_spin_partial') + '?source=watchlist')
        self.assertEqual(res_wl.status_code, 200)
        self.assertContains(res_wl, 'Avatar')

        # 4. Spin with excluded watched
        self.client.post(reverse('toggle_watched', args=[19995]))
        res_ex = self.client.get(reverse('roulette_spin_partial') + '?source=watchlist&exclude_watched=1')
        self.assertEqual(res_ex.status_code, 200)

    def test_multilingual_overview_and_title_fallback(self):
        # 1. Services level test
        m_en = services.get_movie_by_id(278, lang="EN")
        m_pl = services.get_movie_by_id(278, lang="PL")
        self.assertIsNotNone(m_en)
        self.assertIsNotNone(m_pl)
        self.assertEqual(m_en["title"], "The Shawshank Redemption")
        self.assertTrue(m_en["overview"].startswith("Imprisoned in the 1940s"))
        self.assertTrue(m_pl["overview"].startswith("Adaptacja powieści"))

        # 2. Filter level test
        filtered_en = services.filter_movies(genre="All", sort_by="vote_desc", per_page=5, lang="EN")
        for item in filtered_en["items"]:
            if item.get("overview_en"):
                self.assertEqual(item["overview"], item["overview_en"])

        # 3. View level test with session lang
        self.client.post(reverse('switch_language'), {'lang': 'EN'})
        res_detail_en = self.client.get(reverse('movie_modal_partial', args=[278]))
        self.assertEqual(res_detail_en.status_code, 200)
        self.assertContains(res_detail_en, "The Shawshank Redemption")
        self.assertContains(res_detail_en, "Imprisoned in the 1940s")

    def test_vod_categorization_and_region_mapping(self):
        # 1. VOD details for EN (US region) of a film that currently streams there
        found = self._find_subscription_film("EN")
        if not found:
            self.skipTest("no sample film currently streams by subscription in the US")
        mid, _, pname = found
        vod_en = tmdb.fetch_movie_details(mid, lang="EN")
        self.assertIsNotNone(vod_en)
        self.assertTrue("themoviedb.org" in vod_en["justwatch_url"] or "us/search" in vod_en["justwatch_url"])
        self.assertTrue(all(p.get("name") for p in vod_en["vod_flatrate"]))  # providers change over time

        # 2. VOD details for PL (PL region)
        vod_pl = tmdb.fetch_movie_details(mid, lang="PL")
        self.assertIsNotNone(vod_pl)
        self.assertTrue("themoviedb.org" in vod_pl["justwatch_url"] or "pl/search" in vod_pl["justwatch_url"])

        # 3. Modal rendering contains VOD stream badge
        self.client.post(reverse('switch_language'), {'lang': 'EN'})
        res_modal = self.client.get(reverse('movie_modal_partial', args=[mid]), HTTP_HX_REQUEST='true')
        self.assertEqual(res_modal.status_code, 200)
        self.assertContains(res_modal, "Stream / Subscription:")
        self.assertContains(res_modal, pname)  # a currently streaming provider is shown

    def test_localization_zero_polish_leaks(self):
        # Test English modal
        self.client.post(reverse('switch_language'), {'lang': 'EN'})
        res_en = self.client.get(reverse('movie_modal_partial', args=[278]), HTTP_HX_REQUEST='true')
        self.assertEqual(res_en.status_code, 200)
        self.assertNotContains(res_en, "Szukaj zwiastuna")
        self.assertNotContains(res_en, "Udostępnij")
        self.assertNotContains(res_en, "Zamknij (Esc)")
        self.assertNotContains(res_en, "Adaptacja powieści")
        self.assertContains(res_en, "Share")
        self.assertContains(res_en, "Close (Esc)")

        # Test German modal & trending
        self.client.post(reverse('switch_language'), {'lang': 'DE'})
        res_de = self.client.get(reverse('movie_modal_partial', args=[278]), HTTP_HX_REQUEST='true')
        self.assertEqual(res_de.status_code, 200)
        self.assertNotContains(res_de, "Szukaj zwiastuna")
        self.assertNotContains(res_de, "Udostępnij")
        self.assertNotContains(res_de, "Zamknij (Esc)")
        self.assertNotContains(res_de, "Adaptacja powieści")
        self.assertContains(res_de, "Teilen")
        self.assertContains(res_de, "Schließen (Esc)")

        res_trending_de = self.client.get(reverse('trending_partial'))
        self.assertEqual(res_trending_de.status_code, 200)
        self.assertNotContains(res_trending_de, "Filmowe Hity")
        self.assertNotContains(res_trending_de, "Popularne Seriale")
        self.assertContains(res_trending_de, "Film-Highlights")
        self.assertContains(res_trending_de, "Beliebte Serien")

        # Test Spanish modal
        self.client.post(reverse('switch_language'), {'lang': 'ES'})
        res_es = self.client.get(reverse('movie_modal_partial', args=[278]), HTTP_HX_REQUEST='true')
        self.assertEqual(res_es.status_code, 200)
        self.assertNotContains(res_es, "Szukaj zwiastuna")
        self.assertNotContains(res_es, "Udostępnij")
        self.assertNotContains(res_es, "Zamknij (Esc)")
        self.assertContains(res_es, "Compartir")
        self.assertContains(res_es, "Cerrar (Esc)")

    def test_i18n_fallback_to_en_for_non_pl(self):
        from movies.i18n import t
        # Existing key in DE
        self.assertEqual(t("share", "DE"), "Teilen")
        # Non-existing key in DE should fall back to EN, NOT to PL
        self.assertEqual(t("non_existent_key_xyz", "DE"), "non_existent_key_xyz")
        # PL key should return PL
        self.assertEqual(t("share", "PL"), "Udostępnij")

    def test_localized_toasts(self):
        self.client.post(reverse('switch_language'), {'lang': 'EN'})
        res = self.client.post(reverse('toggle_watchlist', args=[278]))
        self.assertEqual(res.status_code, 200)
        self.assertIn("Added to your library", res["HX-Trigger"])

        res_rate = self.client.post(reverse('rate_movie', args=[278]), data=json.dumps({'stars': 5}), content_type='application/json')
        self.assertEqual(res_rate.status_code, 200)
        self.assertIn("Rating saved", res_rate["HX-Trigger"])

    def test_foreign_language_overview_translation(self):
        # Switch to ES and verify modal for Attack on Titan (1333100)
        self.client.post(reverse('switch_language'), {'lang': 'ES'})
        res = self.client.get(reverse('movie_modal_partial', args=[1333100]), HTTP_HX_REQUEST='true')
        self.assertEqual(res.status_code, 200)
        content = res.content.decode("utf-8")
        self.assertIn("Compartir", content)
        self.assertIn("Cerrar (Esc)", content)
        # Should have translated or localized Spanish overview instead of English raw overview
        self.assertTrue("película" in content.lower() or "titanes" in content.lower())

    @staticmethod
    def _find_subscription_film(lang="PL"):
        """Return (movie_id, provider_id, provider_name) for a well-known film that currently streams by
        subscription in the region of `lang`. Availability changes over time, so tests discover it at runtime."""
        for mid in (278, 238, 680, 550, 155, 13, 497, 424, 129, 389):
            details = tmdb.fetch_movie_details(mid, lang=lang)
            if details and details.get("vod_flatrate"):
                prov = details["vod_flatrate"][0]
                return mid, prov["id"], prov["name"]
        return None

    def test_watchlist_smart_vod_filtering_and_groups(self):
        found = self._find_subscription_film()
        if not found:
            self.skipTest("no sample film currently streams by subscription in PL")
        mid, pid, pname = found
        self.client.post(reverse('switch_language'), {'lang': 'PL'})
        self.client.post(reverse('toggle_watchlist', args=[mid]))
        self.client.post(reverse('set_vod_subscriptions'), {'services': [str(pid)]})

        res = self.client.get(reverse('watchlist_grid_partial') + '?tab=watchlist&vod=my_vod&only_subs=1')
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, f"/movie/{mid}/")
        self.assertContains(res, pname)

        res_by_plat = self.client.get(reverse('watchlist_grid_partial') + '?tab=watchlist&view_mode=by_platform')
        self.assertEqual(res_by_plat.status_code, 200)
        self.assertContains(res_by_plat, pname)
        self.assertContains(res_by_plat, f"/movie/{mid}/")

    def test_watchlist_empty_subscriptions_prompt(self):
        # Ensure session is in Polish
        self.client.post(reverse('switch_language'), {'lang': 'PL'})
        # Clear VOD subscriptions
        self.client.post(reverse('set_vod_subscriptions'), {'services': []})
        res = self.client.get(reverse('watchlist_grid_partial') + '?tab=watchlist&vod=my_vod')
        self.assertEqual(res.status_code, 200)
        # Should prompt to select streaming services
        self.assertContains(res, "Nie zaznaczyłeś jeszcze subskrybowanych platform VOD.")

    def test_roulette_smart_vod_and_watchlist(self):
        found = self._find_subscription_film()
        if not found:
            self.skipTest("no sample film currently streams by subscription in PL")
        mid, pid, pname = found
        self.client.post(reverse('switch_language'), {'lang': 'PL'})
        self.client.post(reverse('toggle_watchlist', args=[mid]))
        self.client.post(reverse('set_vod_subscriptions'), {'services': [str(pid)]})

        res = self.client.get(reverse('roulette_spin_partial') + '?source=watchlist_vod&only_subs=1')
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, f"/movie/{mid}/")
        self.assertContains(res, pname)
        self.assertContains(res, "Z Twojej Watchlisty")

    def test_roulette_my_vod_subscription_filter(self):
        self.client.post(reverse('switch_language'), {'lang': 'PL'})
        # Subscribe to Player (id: 505)
        self.client.post(reverse('set_vod_subscriptions'), {'services': ['505']})

        # Spin with the exact parameters from user's case
        res = self.client.get(
            reverse('roulette_spin_partial') +
            '?source=my_vod&target_vod=any&only_subs=1&mood=all&runtime=any&genre=all&exclude_watched=1'
        )
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'id="roulette-result-container"')

    def test_roulette_empty_vod_prompt(self):
        self.client.post(reverse('switch_language'), {'lang': 'PL'})
        # Clear subscriptions
        self.client.post(reverse('set_vod_subscriptions'), {'services': []})

        # Spin roulette for watchlist_vod without any configured subscriptions
        res = self.client.get(reverse('roulette_spin_partial') + '?source=watchlist_vod')
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, "Nie masz jeszcze skonfigurowanych subskrypcji VOD")
        self.assertContains(res, "Wybierz swoje platformy")

    def test_home_vod_badges_and_filters(self):
        self.client.post(reverse('switch_language'), {'lang': 'PL'})
        # Subscribe to Player (505) and Netflix (8)
        self.client.post(reverse('set_vod_subscriptions'), {'services': ['505', '8']})
        
        # Test Home Page
        res = self.client.get(reverse('index'))
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, "VOD:")
        self.assertContains(res, "Wszystkie platformy")
        self.assertContains(res, "Tylko moje VOD")
        self.assertContains(res, "Player")
        self.assertContains(res, "Netflix")
        self.assertContains(res, "Wybierz swoje platformy")

    def test_trending_my_vod_category(self):
        self.client.post(reverse('switch_language'), {'lang': 'PL'})
        # 1. When no VOD is configured
        self.client.post(reverse('set_vod_subscriptions'), {'services': []})
        empty_res = self.client.get(reverse('trending_partial') + '?category=my_vod')
        self.assertEqual(empty_res.status_code, 200)
        self.assertContains(empty_res, "Nie zaznaczyłeś jeszcze subskrybowanych platform VOD.")
        self.assertContains(empty_res, "Wybierz swoje platformy")
        self.assertContains(empty_res, reverse('vod_subscription_modal'))

        # 2. When VOD is configured (e.g. Player 505)
        self.client.post(reverse('set_vod_subscriptions'), {'services': ['505', '8', '1899']})
        active_res = self.client.get(reverse('trending_partial') + '?category=my_vod')
        self.assertEqual(active_res.status_code, 200)
        self.assertNotContains(active_res, "Nie zaznaczyłeś jeszcze subskrybowanych platform VOD.")

    def test_movie_grid_vod_filter(self):
        self.client.post(reverse('switch_language'), {'lang': 'PL'})
        self.client.post(reverse('set_vod_subscriptions'), {'services': ['505']})

        # Test filter by my_vod
        res_my_vod = self.client.get(reverse('movie_grid_partial') + '?vod=my_vod')
        self.assertEqual(res_my_vod.status_code, 200)

        # Test filter by specific provider id
        res_provider = self.client.get(reverse('movie_grid_partial') + '?vod=505')
        self.assertEqual(res_provider.status_code, 200)

    def test_set_vod_subscriptions_hx_refresh(self):
        # When called via HTMX on home page, should return HX-Refresh
        res_home = self.client.post(
            reverse('set_vod_subscriptions'),
            {'services': ['8', '505']},
            HTTP_HX_REQUEST='true',
            HTTP_HX_CURRENT_URL='http://testserver/'
        )
        self.assertEqual(res_home.status_code, 200)
        self.assertEqual(res_home.headers.get('HX-Refresh'), 'true')

        # When called via HTMX on watchlist page, should return watchlist grid partial and closeVodModal trigger
        res_wl = self.client.post(
            reverse('set_vod_subscriptions'),
            {'services': ['8', '505']},
            HTTP_HX_REQUEST='true',
            HTTP_HX_CURRENT_URL='http://testserver/watchlist/'
        )
        self.assertEqual(res_wl.status_code, 200)
        self.assertIn('closeVodModal', res_wl.headers.get('HX-Trigger', ''))

    def test_pwa_manifest(self):
        res = self.client.get(reverse('pwa_manifest'))
        self.assertEqual(res.status_code, 200)
        self.assertIn('application/manifest+json', res.headers.get('Content-Type', ''))
        data = json.loads(res.content.decode('utf-8'))
        self.assertEqual(data.get('short_name'), 'Watch Wise')
        self.assertEqual(data.get('display'), 'standalone')
        self.assertTrue(len(data.get('icons', [])) >= 3)
        self.assertTrue(len(data.get('shortcuts', [])) >= 2)

    def test_pwa_service_worker(self):
        res = self.client.get(reverse('service_worker'))
        self.assertEqual(res.status_code, 200)
        self.assertIn('application/javascript', res.headers.get('Content-Type', ''))
        self.assertEqual(res.headers.get('Service-Worker-Allowed'), '/')
        content = res.content.decode('utf-8')
        self.assertIn('CACHE_NAME', content)
        self.assertIn('/offline/', content)

    def test_pwa_offline_page(self):
        res = self.client.get(reverse('offline'))
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, "Brak połączenia z siecią")
        self.assertContains(res, "Spróbuj ponownie")

    def test_base_pwa_meta_tags(self):
        res = self.client.get(reverse('index'))
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'rel="manifest"')
        self.assertContains(res, 'name="theme-color"')
        self.assertContains(res, 'apple-mobile-web-app-capable')
        self.assertContains(res, 'icons/favicon')
        self.assertContains(res, 'pwa-install-btn-mobile')

    def test_toggle_watched_from_watchlist_card_returns_html(self):
        self.client.post(reverse('toggle_watchlist', args=[278]))
        res = self.client.post(
            reverse('toggle_watched', args=[278]) + '?tab=watchlist&vod=all',
            HTTP_HX_REQUEST='true',
            HTTP_HX_TARGET='watchlist-grid-container',
        )
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'id="watchlist-grid-container"')
        self.assertIn('watchedChanged', res.headers.get('HX-Trigger', ''))

    def test_search_movies_by_actor_tags(self):
        results = services.search_movies("Kento Yamazaki", limit=5)
        self.assertGreater(len(results), 0)

    def test_taste_profile_low_ratings_and_watched_ids(self):
        low_only = taste.compute_taste_profile({278: 1}, [])
        self.assertEqual(low_only["genre_values"], [])
        with_watched = taste.compute_taste_profile({}, [], watched_ids=[278])
        self.assertGreater(len(with_watched["genre_labels"]), 0)

    def test_compare_vibe_matchmaker_with_populated_watchlist(self):
        self.client.post(reverse('toggle_watchlist', args=[278]))
        res = self.client.get(reverse('compare') + '?preset=couple')
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.context['vibe1'], 'Action')
        self.assertEqual(res.context['vibe2'], 'Romance')
        self.assertGreater(len(res.context['recommendations']), 0)
        self.assertIn('Action & Romance', res.context['recommendations'][0].get('match_reason', ''))

    def test_profile_export_and_import(self):
        self.client.post(reverse('toggle_watchlist', args=[278]))
        export_res = self.client.get(reverse('export_profile'))
        self.assertEqual(export_res.status_code, 200)
        payload = json.loads(export_res.content.decode('utf-8'))
        self.assertIn('profiles', payload)
        self.assertIn(278, payload['profiles']['Główny']['watchlist'])

    def test_sparse_vectors_loaded_and_recommend_for_user_returns_results(self):
        movies_df, vectors, is_dense = services.load_dataset_with_vectors()
        self.assertIsNotNone(vectors)
        self.assertFalse(is_dense)
        recs = recommender.recommend_for_user({278: 5}, [], top_n=5)
        self.assertEqual(len(recs), 5)
        self.assertNotIn(278, [r['movie_id'] for r in recs])

    def test_database_url_parsing(self):
        from config.settings import _parse_database_url

        pg_cfg = _parse_database_url('postgresql://dbuser:dbpass@db.neon.tech:5432/cinescope?sslmode=require')
        self.assertEqual(pg_cfg['ENGINE'], 'django.db.backends.postgresql')
        self.assertEqual(pg_cfg['NAME'], 'cinescope')
        self.assertEqual(pg_cfg['USER'], 'dbuser')
        self.assertEqual(pg_cfg['HOST'], 'db.neon.tech')
        self.assertEqual(pg_cfg['OPTIONS']['sslmode'], 'require')

    def test_compare_two_profiles_mode(self):
        # Populate Główny and create second profile Anna
        self.client.post(reverse('toggle_watchlist', args=[278]))
        self.client.post(reverse('create_profile'), {'new_profile_name': 'Anna'})
        self.client.post(reverse('toggle_watchlist', args=[19995]))

        res = self.client.get(reverse('compare') + '?mode=profiles&p1=Główny&p2=Anna')
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.context['compare_mode'], 'profiles')
        self.assertGreater(len(res.context['recommendations']), 0)
        self.assertContains(res, 'Anna')

    def test_discover_pro_vod_and_runtime_filters(self):
        res = self.client.get(reverse('discover') + '?genre=Drama&max_runtime=120&year_min=1990&sort_by=year_desc')
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.context['selected_runtime'], '120')
        for m in res.context['movies']:
            self.assertLessEqual(m['runtime'], 120)
            self.assertGreaterEqual(m['year'], 1990)

    def test_taste_dna_critic_style_and_hall_of_fame(self):
        self.client.post(
            reverse('rate_movie', args=[278]),
            data=json.dumps({'stars': 5}),
            content_type='application/json',
        )
        self.client.post(reverse('toggle_watched', args=[19995]))
        res = self.client.get(reverse('taste_dna'))
        self.assertEqual(res.status_code, 200)
        td = res.context['taste_data']
        self.assertGreaterEqual(td['total_watched'], 2)
        self.assertGreater(td['avg_runtime'], 0)
        self.assertEqual(len(td['top_rated_movies']), 1)
        self.assertEqual(td['top_rated_movies'][0]['movie_id'], 278)









class HardeningTests(TestCase):
    def setUp(self):
        from django.core.cache import cache
        cache.clear()

    def test_assistant_rate_limit(self):
        from .views.assistant import ASSISTANT_RATE_LIMIT
        for _ in range(ASSISTANT_RATE_LIMIT):
            res = self.client.post("/assistant/chat/", {"message": "   "})
            self.assertEqual(res.status_code, 400)  # empty message, not counted
        # exhaust the counter directly, then the next real request is refused
        from django.core.cache import cache
        cache.set("rl:assistant:127.0.0.1", ASSISTANT_RATE_LIMIT, 3600)
        res = self.client.post("/assistant/chat/", {"message": "komedia"})
        self.assertEqual(res.status_code, 429)

    def test_import_rejects_oversized_file(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from .views.preferences import IMPORT_MAX_BYTES
        big = SimpleUploadedFile("p.json", b"x" * (IMPORT_MAX_BYTES + 1))
        res = self.client.post("/profile/import/", {"profile_file": big})
        self.assertEqual(res.status_code, 413)

    def test_bad_page_param_does_not_500(self):
        self.assertEqual(self.client.get("/discover/?page=abc").status_code, 200)


class AssistantSubjectTests(TestCase):
    def test_subject_extraction_strips_filler_words(self):
        from .views.assistant import _assistant_subject
        self.assertEqual(_assistant_subject("szukam filmu z nicolas cage"), "nicolas cage")
        self.assertEqual(_assistant_subject("movie with Leonardo DiCaprio"), "Leonardo DiCaprio")
        self.assertEqual(_assistant_subject("film z brucem willisem"), "brucem willisem")


class AssistantParsingTests(TestCase):
    def test_extract_similar_title(self):
        from . import nl_query
        self.assertEqual(nl_query.extract_similar_title("filmy podobne do Incepcji"), "Incepcji")
        self.assertEqual(nl_query.extract_similar_title("movies like The Matrix"), "The Matrix")
        self.assertIsNone(nl_query.extract_similar_title("komedia z lat 90"))

    def test_strip_filter_terms_keeps_only_name(self):
        from . import nl_query
        self.assertEqual(nl_query.strip_filter_terms("thriller z bruce willis po 2000"), "z bruce willis")
        self.assertEqual(nl_query.strip_filter_terms("komedia z lat 90"), "z")

    def test_trending_is_cached_decorated(self):
        from . import tmdb
        self.assertTrue(hasattr(tmdb.fetch_trending, "__wrapped__"))


class HarmonyScoreTests(TestCase):
    def test_identical_genres_give_full_harmony(self):
        from . import recommender
        self.assertEqual(recommender.get_harmony_score("Horror", "Horror"), 100)
        self.assertLess(recommender.get_harmony_score("Horror", "Romance"), 100)


class WeightedRatingTests(TestCase):
    def test_dataset_has_vote_counts_and_weighted_rating(self):
        from . import services
        df, _ = services.load_dataset()
        self.assertIn("vote_count", df.columns)
        self.assertIn("weighted_rating", df.columns)
        self.assertGreater(int(df["vote_count"].max()), 1000)

    def test_top_rated_prefers_well_voted_films(self):
        from . import services
        top = services.filter_movies(sort_by="vote_desc", per_page=10)["items"]
        self.assertGreaterEqual(len(top), 10)
        # a 9.4 from a handful of votes must not outrank films with thousands of votes
        self.assertTrue(all(m["vote_count"] >= 1000 for m in top))

    def test_lru_cache_on_load_dataset(self):
        from . import services
        self.assertTrue(hasattr(services.load_dataset, "cache_info"))


class UkrainianLanguageTests(TestCase):
    PAGES = ["index", "discover", "roulette", "compare", "taste_dna", "watchlist", "assistant", "offline"]

    def test_all_keys_translated(self):
        from . import i18n
        missing = set(i18n.TRANSLATIONS["EN"]) - set(i18n.TRANSLATIONS["UK"])
        self.assertFalse(missing, f"UK is missing keys: {sorted(missing)}")

    def test_switch_to_uk_sets_session_cookie_and_renders_ukrainian(self):
        resp = self.client.post(reverse("switch_language"), {"lang": "UK"})
        self.assertEqual(self.client.session["lang"], "UK")
        self.assertEqual(resp.cookies["ww_lang"].value, "UK")
        page = self.client.get(reverse("index"))
        self.assertContains(page, '<html lang="uk"')
        self.assertContains(page, "Відкрити")
        self.assertNotContains(page, "Odkrywaj")

    def test_no_stale_language_after_switching_back_and_forth(self):
        for code, marker, foreign in [("UK", "Рулетка", "Ruletka"), ("PL", "Ruletka", "Рулетка"),
                                      ("DE", "Roulette", "Рулетка"), ("UK", "Рулетка", "Roulette")]:
            self.client.post(reverse("switch_language"), {"lang": code})
            for name in self.PAGES:
                page = self.client.get(reverse(name))
                self.assertEqual(page.status_code, 200, name)
                self.assertEqual(page["X-App-Lang"], code)
                self.assertIn("no-cache", page["Cache-Control"])
                self.assertIn("Cookie", page["Vary"])
                self.assertContains(page, f'<html lang="{code.lower()}"')
            home = self.client.get(reverse("index"))
            self.assertContains(home, marker)
            self.assertNotContains(home, foreign)

    def test_uk_never_falls_back_to_polish_strings(self):
        from . import taste, recommender
        self.assertEqual(taste.assign_persona({}, lang="UK")[1], "Знавець кіно")
        recs = recommender.recommend_for_vibes("Comedy", "Drama", top_n=3, lang="UK")
        self.assertTrue(recs)
        for r in recs:
            self.assertRegex(r["match_reason"], r"[А-Яа-яІіЇїЄє]")

    def test_tmdb_locale_and_translation_target(self):
        from . import i18n, tmdb
        self.assertEqual(i18n.lang_cfg("UK", "tmdb"), "uk-UA")
        self.assertIn("/ua/", tmdb.get_justwatch_url("Test", lang="UK"))
        self.assertIn("UK", i18n.MACHINE_TRANSLATED_LANGS)

    def test_switch_language_ignores_foreign_redirect(self):
        resp = self.client.post(reverse("switch_language"), {"lang": "UK"}, HTTP_REFERER="https://evil.example/x")
        self.assertEqual(resp["Location"], "/")


class TitleFallbackTests(TestCase):
    def test_untranslated_title_detection(self):
        from . import tmdb
        zh = {"title": "斗破苍穹", "original_title": "斗破苍穹", "original_language": "zh"}
        self.assertTrue(tmdb._needs_title_fallback(zh, "UK"))
        self.assertFalse(tmdb._needs_title_fallback(zh, "EN"))
        translated = {"title": "Месники", "original_title": "Avengers", "original_language": "en"}
        self.assertFalse(tmdb._needs_title_fallback(translated, "UK"))
        native = {"title": "Зведенята", "original_title": "Зведенята", "original_language": "uk"}
        self.assertFalse(tmdb._needs_title_fallback(native, "UK"))

    def test_apply_fallback_uses_english_basics(self):
        from unittest import mock
        from . import tmdb
        items = [{"movie_id": 1, "title": "斗破苍穹", "overview": "", "_fb": True},
                 {"movie_id": 2, "title": "Ok", "overview": "x"}]
        with mock.patch.object(tmdb.details, "fetch_localized_basics", return_value={"title": "Battle", "overview": "Eng"}):
            out = tmdb.apply_title_fallback(items, "UK")
        self.assertEqual(out[0]["title"], "Battle")
        self.assertEqual(out[0]["overview"], "Eng")
        self.assertEqual(out[1]["title"], "Ok")
        self.assertNotIn("_fb", out[0])


class NoRawKeysTests(TestCase):
    def test_no_untranslated_keys_or_hardcoded_english_in_uk(self):
        import re
        for code in ("PL", "EN", "DE", "ES", "FR", "IT", "UK"):
            self.client.post(reverse("switch_language"), {"lang": code})
            for name in ("index", "discover", "roulette", "compare", "taste_dna", "watchlist", "assistant", "offline"):
                html = self.client.get(reverse(name)).content.decode()
                raw = re.findall(r">\s*([a-z]+(?:_[a-z0-9]+)+)\s*<", html)
                self.assertFalse(raw, f"{code}/{name}: raw translation keys {raw}")
        self.client.post(reverse("switch_language"), {"lang": "UK"})
        html = self.client.get(reverse("assistant")).content.decode()
        for english in ("Quick Suggestions", "NLP v2.0 Active", "Data & trailers via", ">Taste DNA<", ">Matchmaker<", ">Discover Pro<"):
            self.assertNotIn(english, html)


    def test_feature_names_are_localized_in_every_non_english_language(self):
        from . import i18n
        for code in ("PL", "DE", "ES", "FR", "IT", "UK"):
            for key in ("nav_discover_pro", "nav_taste_dna", "nav_matchmaker"):
                self.assertNotEqual(i18n.t(key, code), i18n.t(key, "EN"), f"{code}/{key} still English")


class VodAlertDiffTests(TestCase):
    """Pure snapshot comparison: no TMDB, no session."""

    def diff(self, seen, current, subs=(8,), watchlist=(1, 2)):
        from .vod_alerts import diff_availability
        return diff_availability(seen, current, set(subs), list(watchlist))

    def test_first_sighting_is_recorded_without_alert(self):
        alerts, snap = self.diff({}, {1: {8, 119}})
        self.assertEqual(alerts, {})
        self.assertEqual(snap, {"1": [8, 119]})

    def test_new_subscribed_provider_alerts_and_others_are_absorbed(self):
        alerts, snap = self.diff({"1": [119]}, {1: {8, 119, 350}})
        self.assertEqual(alerts, {1: [8]})
        self.assertEqual(snap, {"1": [119, 350]})  # 8 stays unseen until dismissed

    def test_provider_that_left_does_not_alert_again_when_it_returns(self):
        _, snap = self.diff({"1": [8]}, {1: set()})
        self.assertEqual(snap, {"1": [8]})
        alerts, _ = self.diff(snap, {1: {8}})
        self.assertEqual(alerts, {})

    def test_titles_off_the_watchlist_are_pruned_and_missing_data_keeps_snapshot(self):
        _, snap = self.diff({"1": [8], "2": [119], "3": [8]}, {1: {8}})
        self.assertEqual(snap, {"1": [8], "2": [119]})


class VodAlertFlowTests(TestCase):
    """Watchlist page, nav badge and dismiss with TMDB availability mocked per test step."""

    NETFLIX = {"id": 8, "name": "Netflix", "logo_url": "", "direct_url": "https://www.netflix.com/search?q=Matrix",
               "justwatch_url": None}
    OTHER = {"id": 999, "name": "Other Stream", "logo_url": "", "direct_url": "https://example.com", "justwatch_url": None}

    def setUp(self):
        from unittest import mock
        from django.core.cache import cache
        cache.clear()
        self.providers = {603: []}
        self.live = True
        fake_movies = {603: {"movie_id": 603, "title": "The Matrix", "year": 1999, "poster_path": None}}
        patches = [
            mock.patch.object(services, "get_movie_by_id",
                              side_effect=lambda mid, lang="PL": dict(fake_movies[int(mid)]) if int(mid) in fake_movies else None),
            mock.patch.object(tmdb, "fetch_vod_info", side_effect=self.fake_vod),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.client.post(reverse("toggle_watchlist", args=[603]))

    def fake_vod(self, movie_id, lang="PL", media_type=None, title=""):
        flat = list(self.providers.get(int(movie_id), []))
        info = {"vod_flatrate": flat, "vod_rent": [], "vod_buy": [], "vod_providers": flat, "justwatch_url": None}
        if not self.live:
            info["live"] = False
        return info

    def badge(self):
        return self.client.get(reverse("vod_alerts_badge")).content.decode()

    def expire_badge(self):
        session = self.client.session
        session["vod_alerts_badge"]["at"] -= 3600
        session.save()
        self.client.cookies[settings.SESSION_COOKIE_NAME] = session.session_key

    def test_new_netflix_title_shows_alert_until_dismissed(self):
        self.assertIn('id="vod-alerts-desktop" hx-swap-oob="true" class="hidden"', self.badge())  # first sighting

        self.providers[603] = [self.NETFLIX]
        html = self.client.get(reverse("watchlist")).content.decode()
        self.assertIn("The Matrix", html)
        self.assertIn(i18n.t("vod_alerts_title", "PL"), html)
        self.assertIn("https://www.netflix.com/search?q=Matrix", html)
        self.assertRegex(self.badge(), r'id="vod-alerts-mobile"[^>]*>1</span>')

        res = self.client.post(reverse("dismiss_vod_alerts"))
        self.assertEqual(res.status_code, 200)
        self.assertIn('<section id="vod-alerts" aria-live="polite" hidden>', res.content.decode())
        html = self.client.get(reverse("watchlist")).content.decode()
        self.assertNotIn(i18n.t("vod_alerts_title", "PL"), html)
        self.expire_badge()
        self.assertIn('class="hidden"', self.badge())

    def test_badge_is_throttled_but_watchlist_page_is_always_fresh(self):
        self.badge()
        self.providers[603] = [self.NETFLIX]
        self.assertNotIn(">1</span>", self.badge())  # cached result from the first check
        self.expire_badge()
        self.assertIn(">1</span>", self.badge())

    def test_unsubscribed_service_and_failed_tmdb_answers_never_alert(self):
        self.badge()
        self.providers[603] = [self.OTHER]
        self.live = False
        self.expire_badge()
        self.assertNotIn(">1</span>", self.badge())
        self.live = True
        self.expire_badge()
        self.assertNotIn(">1</span>", self.badge())  # 999 is not subscribed: absorbed silently
        self.client.post(reverse("set_vod_subscriptions"), {"services": ["8", "999"]})
        self.assertNotIn(">1</span>", self.badge())  # subscribing later does not resurface old availability

    def test_switching_region_starts_a_fresh_snapshot(self):
        self.badge()
        self.providers[603] = [self.NETFLIX]
        self.client.post(reverse("switch_language"), {"lang": "EN"})  # PL -> US providers
        self.assertNotIn(">1</span>", self.badge())


class SharingCodecTests(TestCase):
    def test_roundtrip_keeps_order_and_drops_duplicates(self):
        from .sharing import encode_ids, decode_token
        token, dropped = encode_ids([603, 27205, 603, "155", "junk", -4, 0])
        self.assertEqual(dropped, 0)
        self.assertEqual(decode_token(token), [603, 27205, 155])

    def test_cap_is_reported(self):
        from .sharing import encode_ids, decode_token, MAX_SHARED_TITLES
        token, dropped = encode_ids(list(range(1, MAX_SHARED_TITLES + 6)))
        self.assertEqual(dropped, 5)
        self.assertEqual(len(decode_token(token)), MAX_SHARED_TITLES)

    def test_malformed_tokens_are_rejected_without_raising(self):
        from .sharing import decode_token, MAX_SHARED_TITLES
        too_many = ".".join(["a"] * 0 + [str(i) for i in range(1, MAX_SHARED_TITLES + 2)])
        for bad in ("", ".", "a..b", "ABC", "a b", "a/b", "../x", "0", "zzzzzzzz", "a." * 5, "1" * 800, too_many, None, 5):
            self.assertIsNone(decode_token(bad), bad)

    def test_clean_name(self):
        from .sharing import clean_name, MAX_NAME_LENGTH
        self.assertEqual(clean_name("  Ala \n\t i   Ola \x00 "), "Ala i Ola")
        self.assertEqual(len(clean_name("x" * 200)), MAX_NAME_LENGTH)
        self.assertEqual(clean_name(None), "")


class SharedListFlowTests(TestCase):
    """Create a link as one visitor, open and import it as another; TMDB is mocked."""

    CATALOG = {
        603: {"movie_id": 603, "title": "The Matrix", "year": 1999, "poster_path": None},
        27205: {"movie_id": 27205, "title": "Inception", "year": 2010, "poster_path": None},
        155: {"movie_id": 155, "title": "The Dark Knight", "year": 2008, "poster_path": None},
    }

    def setUp(self):
        from unittest import mock
        from django.core.cache import cache
        cache.clear()
        lookup = lambda mid, lang="PL": dict(self.CATALOG[int(mid)]) if int(mid) in self.CATALOG else None
        vod = lambda mid, lang="PL", media_type=None, title="": {
            "vod_flatrate": [], "vod_rent": [], "vod_buy": [], "vod_providers": [], "justwatch_url": None}
        for p in (mock.patch.object(services, "get_movie_by_id", side_effect=lookup),
                  mock.patch.object(tmdb, "fetch_vod_info", side_effect=vod),
                  mock.patch.object(tmdb, "fetch_movie_details", return_value=None)):
            p.start()
            self.addCleanup(p.stop)
        self.sender = Client()
        for mid in (603, 27205):
            self.sender.post(reverse("toggle_watchlist", args=[mid]))

    def link(self, client=None):
        html = (client or self.sender).get(reverse("share_modal")).content.decode()
        import re
        return re.search(r'id="share-url"[^>]*value="([^"]+)"', html).group(1).replace("&amp;", "&")

    def test_empty_watchlist_has_nothing_to_share(self):
        html = Client().get(reverse("share_modal")).content.decode()
        self.assertNotIn('id="share-url"', html)
        self.assertIn(i18n.t("share_empty", "PL"), html)

    def test_link_carries_ids_and_custom_profile_name(self):
        from .sharing import encode_ids
        token = encode_ids([603, 27205])[0]
        self.assertTrue(self.link().endswith(f"/shared/{token}/"))
        self.sender.post(reverse("create_profile"), {"new_profile_name": "Ala & Ola"})
        self.sender.post(reverse("toggle_watchlist", args=[155]))
        link = self.link()
        self.assertIn("?n=Ala+%26+Ola", link)
        self.assertIn(encode_ids([155])[0], link)

    def test_other_visitor_sees_the_list_and_unknown_titles_are_counted(self):
        from .sharing import encode_ids
        token = encode_ids([603, 27205, 999999])[0]
        viewer = Client()
        html = viewer.get(reverse("shared_list", args=[token]) + "?n=<b>Ala</b>").content.decode()
        for expected in ("The Matrix", "Inception", i18n.t("shared_import_btn", "PL")):
            self.assertIn(expected, html)
        self.assertIn(f'{i18n.t("shared_unavailable", "PL")}: 1', html)
        self.assertIn("&lt;b&gt;Ala&lt;/b&gt;", html)
        self.assertNotIn("<b>Ala</b>", html)

    def test_invalid_token_is_a_friendly_404(self):
        res = Client().get("/shared/NOT-A-TOKEN/")
        self.assertEqual(res.status_code, 404)
        self.assertContains(res, i18n.t("shared_invalid_title", "PL"), status_code=404)
        self.assertEqual(Client().post("/shared/NOT-A-TOKEN/import/").status_code, 404)

    def test_import_adds_only_new_resolvable_titles_and_is_idempotent(self):
        from .sharing import encode_ids
        token = encode_ids([603, 27205, 155, 999999])[0]
        viewer = Client()
        viewer.post(reverse("toggle_watchlist", args=[603]))        # already on the list
        viewer.post(reverse("toggle_watched", args=[155]))          # already watched
        page = viewer.get(reverse("shared_list", args=[token])).content.decode()
        self.assertIn(i18n.t("shared_state_saved", "PL"), page)
        self.assertIn(i18n.t("shared_state_watched", "PL"), page)

        res = viewer.post(reverse("import_shared", args=[token]))
        self.assertEqual(res.status_code, 200)
        self.assertEqual(profiles.get_active_watchlist(viewer.session), [603, 27205])
        trigger = json.loads(res["HX-Trigger"])
        self.assertEqual(trigger["watchlistChanged"]["count"], 2)
        self.assertContains(res, f'{i18n.t("shared_imported_label", "PL")}: 1')

        again = viewer.post(reverse("import_shared", args=[token]))
        self.assertEqual(profiles.get_active_watchlist(viewer.session), [603, 27205])
        self.assertContains(again, i18n.t("shared_import_none", "PL"))

    def test_view_rate_limit(self):
        from .sharing import encode_ids
        from .views.sharing import SHARED_VIEW_LIMIT
        url = reverse("shared_list", args=[encode_ids([603])[0]])
        viewer = Client()
        for _ in range(SHARED_VIEW_LIMIT):
            self.assertEqual(viewer.get(url).status_code, 200)
        self.assertEqual(viewer.get(url).status_code, 429)

    def test_every_language_renders_the_shared_page(self):
        from .sharing import encode_ids
        url = reverse("shared_list", args=[encode_ids([603, 27205])[0]])
        for code in ("PL", "EN", "DE", "ES", "FR", "IT", "UK"):
            viewer = Client()
            viewer.post(reverse("switch_language"), {"lang": code})
            html = viewer.get(url).content.decode()
            self.assertIn(i18n.t("shared_import_btn", code), html)
            self.assertNotRegex(html, r">\s*(share|shared)_[a-z_]+\s*<")

    # Open Graph tags: what messengers show when the link is pasted.

    def test_link_unfurls_with_title_names_and_poster(self):
        from .sharing import encode_ids
        self.CATALOG[603] = dict(self.CATALOG[603], poster_path="/matrix.jpg")
        url = reverse("shared_list", args=[encode_ids([603, 27205])[0]])
        from urllib.parse import urlencode
        html = Client().get(url + "?" + urlencode({"n": 'Ala "&" Ola'})).content.decode()
        self.assertIn('<meta property="og:title" content="Ala &quot;&amp;&quot; Ola">', html)
        self.assertIn(f'{i18n.t("shared_total", "PL")}: 2 — The Matrix, Inception', html)
        self.assertIn('<meta property="og:image" content="https://image.tmdb.org/t/p/w500/matrix.jpg">', html)
        self.assertRegex(html, r'og:url" content="http://testserver/shared/[0-9a-z.]+/\?n=Ala')

    def test_without_poster_or_name_falls_back_to_app_icon_and_default_title(self):
        from .sharing import encode_ids
        html = Client().get(reverse("shared_list", args=[encode_ids([27205])[0]])).content.decode()
        self.assertIn(f'og:title" content="{i18n.t("shared_default_title", "PL")}"', html)
        self.assertRegex(html, r'og:image" content="http://testserver/static/icons/icon-512[\w.]*\.png"')

    def test_invalid_link_has_no_preview_tags(self):
        self.assertNotIn("og:title", Client().get("/shared/NOT-A-TOKEN/").content.decode())


class TransferCodeTests(TestCase):
    def test_codes_are_normalised_and_strict(self):
        from . import transfer
        self.assertEqual(transfer.normalize_code(" abcd-efgh "), "ABCDEFGH")
        self.assertEqual(transfer.format_code("ABCDEFGH"), "ABCD-EFGH")
        for bad in (None, "", "ABCD", "ABCD-EFGHJ", "ABCD-EFG0", "ABCD-EFGI", "ABCD-EFG!", "../../x"):
            self.assertIsNone(transfer.normalize_code(bad), bad)

    def test_code_is_single_use_and_unique(self):
        from django.core.cache import cache
        from . import transfer
        cache.clear()
        code = transfer.store({"name": "x", "watchlist": [1], "watched": [], "ratings": {}, "vod_subscriptions": []})
        self.assertEqual(transfer.peek(code)["watchlist"], [1])
        self.assertIsNotNone(transfer.consume(code))
        self.assertIsNone(transfer.consume(code))
        self.assertIsNone(transfer.peek(code))
        self.assertEqual(len({transfer.store({"name": str(i)}) for i in range(50)}), 50)

    def test_merge_never_loses_local_data(self):
        session = {}
        profiles.get_profile_data(session)
        profiles.toggle_watchlist_item(session, 1)
        profiles.toggle_watched_item(session, 2)
        profiles.set_movie_rating(session, 2, 5)
        profiles.set_vod_subscriptions(session, [8])
        counts = profiles.merge_profile_data(session, {
            "watchlist": [1, 3, 2], "watched": [4], "ratings": {"2": 1, "4": 3, "junk": 9},
            "vod_subscriptions": [119, 350]})
        profile = session["profiles"][session["active_profile"]]
        self.assertEqual(profile["watchlist"], [1, 3])          # 2 is watched locally, 4 is watched remotely
        self.assertEqual(sorted(profile["watched"]), [2, 4])
        self.assertEqual(profile["ratings"], {2: 5, 4: 3})       # local rating wins, gaps are filled
        self.assertEqual(profile["vod_subscriptions"], [119, 350])
        self.assertEqual(counts, {"watchlist": 1, "watched": 1, "ratings": 1})


class TransferFlowTests(TestCase):
    def setUp(self):
        from django.core.cache import cache
        cache.clear()
        self.computer, self.phone = Client(), Client()
        for mid in (603, 27205):
            self.computer.post(reverse("toggle_watchlist", args=[mid]))
        self.computer.post(reverse("toggle_watched", args=[155]))
        self.computer.post(reverse("rate_movie", args=[155]), {"stars": "4"})
        self.phone.post(reverse("toggle_watchlist", args=[999]))

    def create_code(self, client=None):
        import re
        html = (client or self.computer).post(reverse("transfer_create")).content.decode()
        return re.search(r"\b([A-Z2-9]{4})-([A-Z2-9]{4})\b", html).expand(r"\1\2"), html

    def test_computer_to_phone_roundtrip(self):
        code, html = self.create_code()
        self.assertIn("qrcode(0", html)
        self.assertIn(f"/transfer/{code}/", html)

        page = self.phone.get(reverse("transfer_detail", args=[code]))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, i18n.t("transfer_accept_btn", "PL"))
        # looking is free: previews and crawlers must not use the code up
        self.assertEqual(self.phone.get(reverse("transfer_detail", args=[code])).status_code, 200)

        res = self.phone.post(reverse("transfer_accept", args=[code]))
        self.assertEqual(res.status_code, 200)
        self.assertEqual(json.loads(res["HX-Trigger"])["watchlistChanged"]["count"], 3)
        profile = self.phone.session["profiles"][self.phone.session["active_profile"]]
        self.assertEqual(profile["watchlist"], [999, 603, 27205])
        self.assertEqual(profile["watched"], [155])
        self.assertEqual(profiles.get_active_ratings(self.phone.session), {155: 4})

        again = self.phone.get(reverse("transfer_detail", args=[code]))
        self.assertContains(again, i18n.t("transfer_expired_title", "PL"), status_code=404)
        replay = Client().post(reverse("transfer_accept", args=[code]))
        self.assertContains(replay, i18n.t("transfer_expired_desc", "PL"))

    def test_typed_code_is_forgiving_and_bad_codes_are_rejected(self):
        code, _ = self.create_code()
        typed = f"{code[:4].lower()} {code[4:]}"
        res = self.phone.get(reverse("transfer"), {"code": typed})
        self.assertRedirects(res, reverse("transfer_detail", args=[code]), fetch_redirect_response=False)
        bad = self.phone.get(reverse("transfer"), {"code": "nope"})
        self.assertContains(bad, i18n.t("transfer_code_invalid", "PL"))
        self.assertEqual(self.phone.get("/transfer/AAAAAAAA/").status_code, 404)

    def test_empty_profile_has_nothing_to_move(self):
        res = Client().post(reverse("transfer_create"))
        self.assertContains(res, i18n.t("transfer_nothing", "PL"))
        self.assertContains(res, i18n.t("transfer_nothing_cta", "PL"))
        self.assertNotIn("qrcode(0", res.content.decode())

    def test_page_explains_an_empty_profile_up_front_and_never_shows_a_fake_code(self):
        empty = Client().get(reverse("transfer")).content.decode()
        self.assertIn(i18n.t("transfer_nothing", "PL"), empty)
        self.assertNotIn('hx-post="/transfer/create/"', empty)         # nothing to click: no dead-end button
        filled = self.computer.get(reverse("transfer")).content.decode()
        self.assertIn('hx-post="/transfer/create/"', filled)
        self.assertNotIn(i18n.t("transfer_nothing", "PL"), filled)
        for page in (empty, filled):
            self.assertNotIn('placeholder="ABCD-EFGH"', page)           # the example must not look like a real code
            self.assertIn(i18n.t("transfer_code_hint", "PL"), page)

    def test_rate_limits(self):
        from .views.transfer import CREATE_LIMIT, LOOKUP_LIMIT
        for _ in range(CREATE_LIMIT):
            self.assertEqual(self.computer.post(reverse("transfer_create")).status_code, 200)
        self.assertEqual(self.computer.post(reverse("transfer_create")).status_code, 429)
        for _ in range(LOOKUP_LIMIT):
            self.assertEqual(self.phone.get("/transfer/AAAAAAAA/").status_code, 404)
        self.assertEqual(self.phone.get("/transfer/AAAAAAAA/").status_code, 429)

    def test_every_language_renders_both_pages(self):
        code, _ = self.create_code()
        for lang in ("PL", "EN", "DE", "ES", "FR", "IT", "UK"):
            self.computer.post(reverse("switch_language"), {"lang": lang})  # this client has data to move
            self.assertIn(i18n.t("transfer_show_code", lang), self.computer.get(reverse("transfer")).content.decode())
            self.assertIn(i18n.t("transfer_accept_btn", lang), self.computer.get(reverse("transfer_detail", args=[code])).content.decode())
            empty = Client()
            empty.post(reverse("switch_language"), {"lang": lang})
            from django.utils.html import escape
            self.assertIn(escape(i18n.t("transfer_nothing", lang)), empty.get(reverse("transfer")).content.decode())


class SignedCookieSessionTests(TestCase):
    """Profiles live in a signed cookie, so they survive an ephemeral/wiped server database."""

    def test_watchlist_survives_without_any_server_side_session_row(self):
        from django.contrib.sessions.models import Session

        client = Client()
        client.post(reverse("toggle_watchlist", args=[603]))
        self.assertEqual(Session.objects.count(), 0)
        cookie = client.cookies[settings.SESSION_COOKIE_NAME].value
        fresh = Client()  # a "new server" that only knows what the browser sends
        fresh.cookies[settings.SESSION_COOKIE_NAME] = cookie
        self.assertEqual(profiles.get_active_watchlist(fresh.session), [603])

    def test_tampered_cookie_is_ignored(self):
        client = Client()
        client.post(reverse("toggle_watchlist", args=[603]))
        cookie = client.cookies[settings.SESSION_COOKIE_NAME].value
        fresh = Client()
        fresh.cookies[settings.SESSION_COOKIE_NAME] = cookie[:-3] + "xxx"
        self.assertEqual(profiles.get_active_watchlist(fresh.session), [])

    def test_oversized_session_drops_disposable_caches_first(self):
        from movies.sessions import MAX_COOKIE_BYTES, SessionStore

        import random

        rng = random.Random(2)  # incompressible, so the snapshot genuinely pushes the cookie over the limit
        titles = {str(rng.randrange(10**6, 10**7)): [rng.randrange(10**6, 10**7)] for _ in range(700)}
        store = SessionStore()
        store["profiles"] = {"Główny": {"watchlist": [1, 2, 3], "vod_seen": {"titles": titles}}}
        store["vod_alerts_badge"] = {"at": 1, "n": 0}
        store.save()
        self.assertLessEqual(len(store.session_key), MAX_COOKIE_BYTES)
        self.assertFalse(store.overflow)
        self.assertEqual(store["profiles"]["Główny"]["watchlist"], [1, 2, 3])
        self.assertFalse("vod_seen" in store["profiles"]["Główny"])

    def test_real_overflow_keeps_previous_cookie_and_warns(self):
        import random

        from movies.sessions import SessionStore

        store = SessionStore()
        store["profiles"] = {"Główny": {"watchlist": [1]}}
        store.save()
        good = store.session_key
        rng = random.Random(1)  # incompressible ids, so the cookie really is too big
        store["profiles"] = {"Główny": {"watchlist": [rng.randrange(10**8, 10**9) for _ in range(2500)]}}
        store.save()
        self.assertTrue(store.overflow)
        self.assertEqual(store.session_key, good)

    def test_overflow_over_http_shows_toast_and_keeps_data(self):
        from unittest import mock

        client = Client()
        client.post(reverse("toggle_watchlist", args=[603]))
        before = client.cookies[settings.SESSION_COOKIE_NAME].value
        with mock.patch("movies.sessions.MAX_COOKIE_BYTES", 10):  # pretend the cookie budget is exhausted
            res = client.post(reverse("toggle_watchlist", args=[604]))
        toast = json.loads(res.headers["HX-Trigger"])["showToast"]
        self.assertEqual(toast["title"], i18n.t("toast_storage_full", "PL"))
        self.assertEqual(client.cookies[settings.SESSION_COOKIE_NAME].value, before)


class PrewarmTests(TestCase):
    def test_runs_only_under_gunicorn_or_when_forced(self):
        from movies.prewarm import should_prewarm

        self.assertTrue(should_prewarm(["/usr/bin/gunicorn", "config.wsgi"], {}))
        self.assertFalse(should_prewarm(["manage.py", "test"], {}))
        self.assertTrue(should_prewarm(["manage.py", "runserver"], {"WW_PREWARM": "1"}))
        self.assertFalse(should_prewarm(["/usr/bin/gunicorn"], {"WW_PREWARM": "0"}))

    def test_warm_renders_home_without_raising(self):
        from movies.prewarm import warm

        warm()  # best effort: must swallow any failure itself


class DeploymentHardeningTests(TestCase):
    def test_admin_is_not_exposed(self):
        self.assertEqual(Client().get("/admin/").status_code, 404)

    def test_permissions_policy_header(self):
        self.assertIn("camera=()", Client().get("/healthz").headers["Permissions-Policy"])

    def test_robots_and_custom_404(self):
        self.assertEqual(Client().get("/robots.txt").status_code, 200)
        res = Client().get("/definitely-missing/")
        self.assertEqual(res.status_code, 404)
        self.assertContains(res, "404", status_code=404)


class LazyVodBadgeTests(TestCase):
    def test_home_renders_slots_without_blocking_on_vod_lookups(self):
        from unittest import mock

        with mock.patch("movies.tmdb.fetch_vod_info", side_effect=AssertionError("home must not fetch VOD")):
            html = Client().get(reverse("index")).content.decode()
        self.assertIn("data-vod-slot=", html)

    def test_badges_endpoint_returns_a_template_per_requested_id(self):
        from unittest import mock

        info = {"vod_flatrate": [{"id": 8, "name": "Netflix", "logo_url": "https://x/n.png"}],
                "vod_providers": [{"id": 8, "name": "Netflix", "logo_url": "https://x/n.png"}], "live": True}
        with mock.patch("movies.tmdb.fetch_vod_info", return_value=info):
            res = Client().get(reverse("vod_badges_partial"), {"ids": "603,abc,603,604"})
        html = res.content.decode()
        self.assertEqual(html.count("<template data-vod-for="), 2)  # junk dropped, duplicates collapsed
        self.assertIn("https://x/n.png", html)


class ContentSecurityPolicyTests(TestCase):
    def test_policy_blocks_foreign_origins_and_plugins(self):
        csp = Client().get(reverse("index")).headers["Content-Security-Policy"]
        for part in ("default-src 'self'", "connect-src 'self'", "object-src 'none'", "frame-ancestors 'self'", "base-uri 'self'"):
            self.assertIn(part, csp)
        self.assertIn("https://image.tmdb.org", csp)

    def test_templates_do_not_need_unsafe_eval(self):
        """hx-on:* handlers are compiled with new Function(), which the policy (no 'unsafe-eval') would block."""
        import pathlib
        import re

        for path in pathlib.Path("templates").rglob("*.html"):
            self.assertIsNone(re.search(r"\shx-on[:-]", path.read_text(encoding="utf-8")), str(path))


class RecommendationRegressionTests(TestCase):
    def test_low_ratings_exclude_without_changing_other_scores(self):
        session = {}
        profiles.set_movie_rating(session, 603, 5)

        def ranking():
            return [(row["movie_id"], row["match_score"]) for row in
                    recommender.recommend_for_user(profiles.get_active_ratings(session), [], top_n=5)]

        original = ranking()
        first = original[0][0]
        for stars in (1, 2):
            profiles.set_movie_rating(session, first, stars)
            updated = ranking()
            self.assertNotIn(first, [mid for mid, _ in updated])
            self.assertEqual(updated[:4], original[1:])
        profiles.set_movie_rating(session, first, 0)
        self.assertEqual(ranking(), original)
        self.assertEqual(recommender.recommend_for_user({603: 1}, []), [])

    def test_neighbors_skip_source_and_invalid_indices_before_limit(self):
        from unittest.mock import patch

        rows = [{"movie_id": mid} for mid in (10, 20, 30)]
        neighbors = {"indices": [[1, 0, -1, 3, 2]], "scores": [[.95, .9, .8, .7, .6]]}
        with patch.object(services, "load_dataset", return_value=(rows, neighbors)), \
                patch.object(services, "get_movie_indices", return_value={10: 0}), \
                patch.object(services, "get_all_movies", return_value=rows):
            self.assertEqual(services.get_recommendations(10, 0), [])
            result = services.get_recommendations(10, 2)
            self.assertEqual([(m["movie_id"], m["match_score"]) for m in result], [(20, 95), (30, 60)])


class DatasetAndStartupTests(TestCase):
    def test_ready_does_not_inspect_or_migrate_database(self):
        from unittest.mock import patch
        from django.apps import apps
        from django.db import connection

        with patch.object(connection.introspection, "table_names", return_value=[]) as tables, \
                patch("django.core.management.call_command") as command, \
                patch("movies.prewarm.should_prewarm", return_value=False):
            apps.get_app_config("movies").ready()
        tables.assert_not_called()
        command.assert_not_called()

    def test_changed_artifact_rejected_before_loading(self):
        from unittest.mock import patch
        from django.core.management import call_command, CommandError

        with patch.object(services, "VECTORS_FILE", services.DATA_DIR / "missing.npz"), \
                patch.object(services, "load_dataset") as load:
            with self.assertRaisesRegex(CommandError, "missing.npz"):
                call_command("validate_dataset")
            load.assert_not_called()

    def test_reordered_catalog_is_rejected(self):
        from unittest.mock import patch
        from django.core.management import call_command, CommandError

        movies, neighbors = services.load_dataset()
        with patch.object(services, "load_dataset", return_value=(movies.iloc[::-1], neighbors)):
            with self.assertRaisesRegex(CommandError, "ID order"):
                call_command("validate_dataset")

    def test_invalid_matrices_are_rejected(self):
        import numpy as np
        import pandas as pd
        from django.core.management import CommandError
        from movies.management.commands.validate_dataset import validate_arrays

        ids = pd.Series([10, 20])
        for indices, scores, vectors in (
            ([[1]], [[.5]], np.eye(2)),
            ([[1], [-1]], [[.5], [.5]], np.eye(2)),
            ([[1], [0]], [[.5], [np.nan]], np.eye(2)),
            ([[1], [0]], [[.5], [.5]], np.eye(3)),
            ([[1], [0]], [[.5], [.5]], np.zeros((2, 2))),
        ):
            neighbors = {"indices": np.array(indices), "scores": np.array(scores)}
            with self.subTest(neighbors=neighbors, vectors=vectors), self.assertRaises(CommandError):
                validate_arrays(ids, neighbors, vectors, True)


class GroupRecommendationTests(TestCase):
    """Matchmaker: separate taste vectors, shared exclusions, full-catalog merge."""

    def _ids(self, recs):
        return [r["movie_id"] for r in recs]

    def test_histories_are_not_merged_into_both_profiles(self):
        split = recommender.recommend_for_group({}, [], {}, [], user1_watched=[603], user2_watched=[278])
        lopsided = recommender.recommend_for_group({}, [], {}, [], user1_watched=[603, 278], user2_watched=[])
        self.assertTrue(split and lopsided)
        self.assertNotEqual(self._ids(split)[:5], self._ids(lopsided)[:5])

    def test_swapping_people_gives_same_result(self):
        a = ({603: 5, 604: 4}, [27205])
        b = ({278: 5, 13: 2}, [680])
        ab = recommender.recommend_for_group(a[0], a[1], b[0], b[1])
        ba = recommender.recommend_for_group(b[0], b[1], a[0], a[1])
        self.assertEqual(self._ids(ab), self._ids(ba))
        self.assertEqual([r["match_score"] for r in ab], [r["match_score"] for r in ba])

    def test_everything_either_person_touched_is_excluded(self):
        u1 = {"603": 5, "604": 1, "605": 2}  # session JSON keeps string keys
        u2 = {278: 4}
        recs = recommender.recommend_for_group(
            u1, [27205], u2, [155], top_n=40, user1_watched=[624860], user2_watched=[680],
        )
        touched = {603, 604, 605, 278, 27205, 155, 624860, 680}
        self.assertEqual(len(recs), 40)
        self.assertFalse(touched & set(self._ids(recs)))

    def test_merge_uses_full_catalog_scores(self):
        import numpy as np
        u1, u2 = {603: 5}, {278: 5}
        _, s1, seen1, _ = recommender._profile_scores(u1, [], [])
        _, s2, seen2, _ = recommender._profile_scores(u2, [], [])
        s1, s2 = np.clip(s1, 0, 1), np.clip(s2, 0, 1)
        joint = recommender._joint_scores(s1, s2)
        for i in seen1 | seen2:
            joint[i] = -1
        best = int(np.argmax(joint))
        recs = recommender.recommend_for_group(u1, [], u2, [], top_n=1)
        df, _ = services.load_dataset()
        self.assertEqual(recs[0]["movie_id"], int(df.iloc[best]["movie_id"]))
        self.assertEqual(recs[0]["match_score"], int(round(joint[best] * 100)))

    def test_one_empty_profile_still_returns_and_both_empty_returns_nothing(self):
        self.assertEqual(recommender.recommend_for_group({}, [], {}, []), [])
        recs = recommender.recommend_for_group({603: 5}, [], {}, [])
        self.assertTrue(recs)
        self.assertNotIn(603, self._ids(recs))


class SafeProfileSaveTests(TestCase):
    """A change that does not fit in the cookie is never half-applied, never silently lost, never reported as saved."""

    def setUp(self):
        from django.core.cache import cache
        cache.clear()

    def _cookie(self, client):
        return client.cookies[settings.SESSION_COOKIE_NAME].value

    def _big_ids(self, n=2500, seed=1):
        import random
        rng = random.Random(seed)  # incompressible ids, so the cookie really is too big
        return [rng.randrange(10**8, 10**9) for _ in range(n)]

    def test_first_save_of_new_session_never_sends_oversized_cookie(self):
        from movies.sessions import MAX_COOKIE_BYTES, SessionStore

        store = SessionStore()
        store["lang"] = "EN"
        store["profiles"] = {"Główny": {"watched": self._big_ids()}}
        store.save()
        self.assertTrue(store.overflow)
        self.assertLessEqual(len(store.session_key), MAX_COOKIE_BYTES)
        reread = SessionStore(session_key=store.session_key)
        self.assertEqual(reread.get("lang"), "EN")
        self.assertNotIn("profiles", reread.keys())

    def test_json_endpoint_reports_unsaved_change_without_success_signals(self):
        from unittest import mock

        client = Client()
        client.post(reverse("toggle_watchlist", args=[603]))
        before = self._cookie(client)
        with mock.patch("movies.sessions.MAX_COOKIE_BYTES", 10):
            res = client.post(reverse("toggle_watchlist", args=[604]))
        body = res.json()
        self.assertIs(body["saved"], False)
        self.assertEqual(body["error"], "storage_full")
        self.assertEqual(res["X-Session-Overflow"], "1")
        trigger = json.loads(res["HX-Trigger"])
        self.assertEqual(set(trigger), {"showToast", "sessionOverflow"})  # no watchlistChanged count
        self.assertEqual(self._cookie(client), before)
        self.assertEqual(profiles.get_active_watchlist(client.session), [603])

    def test_rating_overflow_is_reported_as_not_saved(self):
        from unittest import mock

        client = Client()
        client.post(reverse("toggle_watchlist", args=[603]))
        with mock.patch("movies.sessions.MAX_COOKIE_BYTES", 10):
            res = client.post(reverse("rate_movie", args=[155]), json.dumps({"stars": 5}), content_type="application/json")
        self.assertIs(res.json()["saved"], False)
        self.assertEqual(profiles.get_active_ratings(client.session), {})

    def _upload(self, client, data):
        from django.core.files.uploadedfile import SimpleUploadedFile
        f = SimpleUploadedFile("backup.json", json.dumps(data).encode(), content_type="application/json")
        return client.post(reverse("import_profile"), {"profile_file": f})

    def test_too_big_import_is_rejected_and_keeps_previous_profile(self):
        client = Client()
        client.post(reverse("toggle_watchlist", args=[603]))
        before = self._cookie(client)
        res = self._upload(client, {"profiles": {"Główny": {"watched": self._big_ids()}}})
        self.assertEqual(res.status_code, 413)
        self.assertEqual(res.content.decode(), i18n.t("toast_storage_full", "PL"))
        self.assertEqual(self._cookie(client), before)
        self.assertEqual(profiles.get_active_watchlist(client.session), [603])  # read back on the next request

    def test_import_of_new_session_too_big_or_invalid_is_explicit(self):
        res = self._upload(Client(), {"profiles": {"Główny": {"watched": self._big_ids()}}})
        self.assertEqual(res.status_code, 413)
        from django.core.files.uploadedfile import SimpleUploadedFile
        bad = Client().post(reverse("import_profile"), {"profile_file": SimpleUploadedFile("x.json", b"{nope")})
        self.assertEqual(bad.status_code, 400)
        self.assertEqual(self._upload(Client(), {"something": "else"}).status_code, 400)

    def test_valid_import_is_applied(self):
        client = Client()
        res = self._upload(client, {"active_profile": "Ja", "profiles": {"Ja": {"watchlist": [603, 27205]}}})
        self.assertEqual(res.status_code, 302)
        self.assertEqual(profiles.get_active_watchlist(client.session), [603, 27205])

    def test_transfer_that_does_not_fit_keeps_code_and_profile(self):
        import re

        computer, phone = Client(), Client()
        computer.post(reverse("toggle_watchlist", args=[603]))
        phone.post(reverse("toggle_watchlist", args=[999]))
        s = computer.session
        s["profiles"]["Główny"]["watched"] = self._big_ids(350)
        s.save()  # just fits on the computer
        computer.cookies[settings.SESSION_COOKIE_NAME] = s.session_key
        self.assertFalse(s.overflow)
        html = computer.post(reverse("transfer_create")).content.decode()
        code = re.search(r"\b([A-Z2-9]{4})-([A-Z2-9]{4})\b", html).expand(r"\1\2")

        s = phone.session
        s["profiles"]["Główny"]["watched"] = self._big_ids(350, seed=2)
        s.save()  # the phone is nearly full too: both together do not fit
        self.assertFalse(s.overflow)
        phone.cookies[settings.SESSION_COOKIE_NAME] = s.session_key
        phone_before = self._cookie(phone)

        res = phone.post(reverse("transfer_accept", args=[code]))
        self.assertContains(res, i18n.t("toast_storage_full", "PL"))
        self.assertEqual(json.loads(res["HX-Trigger"])["showToast"]["type"], "error")
        self.assertEqual(self._cookie(phone), phone_before)
        self.assertEqual(profiles.get_active_watchlist(phone.session), [999])
        self.assertEqual(phone.get(reverse("transfer_detail", args=[code])).status_code, 200)  # not used up

    def test_shared_import_that_does_not_fit_adds_nothing(self):
        from unittest import mock
        from .sharing import encode_ids

        token = encode_ids([603, 27205, 155, 680, 13])[0]
        viewer = Client()
        viewer.post(reverse("toggle_watchlist", args=[999]))
        before = self._cookie(viewer)
        with mock.patch("movies.sessions.MAX_COOKIE_BYTES", len(before) + 4):
            res = viewer.post(reverse("import_shared", args=[token]))
        self.assertContains(res, i18n.t("toast_storage_full", "PL"))
        self.assertNotIn("watchlistChanged", json.loads(res["HX-Trigger"]))
        self.assertEqual(profiles.get_active_watchlist(viewer.session), [999])
