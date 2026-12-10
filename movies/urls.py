from django.urls import path
from .views import assistant, catalog, discover, insights, preferences, pwa, roulette, sharing, transfer, watchlist

urlpatterns = [
    path('', catalog.index, name='index'),
    path('vod-badges/', catalog.vod_badges_partial, name='vod_badges_partial'),
    path('trending/partial/', catalog.trending_partial, name='trending_partial'),
    path('grid/', catalog.movie_grid_partial, name='movie_grid_partial'),

    path('search/', catalog.search_live_partial, name='search_live_partial'),
    path('movie/<int:movie_id>/', catalog.movie_modal_partial, name='movie_modal_partial'),
    path('roulette/', roulette.roulette, name='roulette'),
    path('roulette/spin/', roulette.roulette_spin_partial, name='roulette_spin_partial'),
    path('watchlist/', watchlist.watchlist, name='watchlist'),
    path('watchlist/grid-partial/', watchlist.watchlist_grid_partial, name='watchlist_grid_partial'),
    path('watchlist/toggle/<int:movie_id>/', watchlist.toggle_watchlist, name='toggle_watchlist'),
    path('watchlist/toggle-watched/<int:movie_id>/', watchlist.toggle_watched, name='toggle_watched'),
    path('watchlist/vod-modal/', watchlist.vod_subscription_modal_partial, name='vod_subscription_modal'),
    path('watchlist/set-vod-subscriptions/', watchlist.set_vod_subscriptions_view, name='set_vod_subscriptions'),
    path('watchlist/vod-alerts/badge/', watchlist.vod_alerts_badge, name='vod_alerts_badge'),
    path('share/', sharing.share_modal, name='share_modal'),
    path('transfer/', transfer.transfer_page, name='transfer'),
    path('transfer/create/', transfer.transfer_create, name='transfer_create'),
    path('transfer/<str:code>/', transfer.transfer_detail, name='transfer_detail'),
    path('transfer/<str:code>/accept/', transfer.transfer_accept, name='transfer_accept'),
    path('shared/<str:token>/', sharing.shared_list, name='shared_list'),
    path('shared/<str:token>/import/', sharing.import_shared, name='import_shared'),
    path('watchlist/vod-alerts/dismiss/', watchlist.dismiss_vod_alerts, name='dismiss_vod_alerts'),
    path('rate/<int:movie_id>/', watchlist.rate_movie, name='rate_movie'),
    path('discover/', discover.discover, name='discover'),
    path('taste-dna/', insights.taste_dna, name='taste_dna'),
    path('compare/', insights.compare, name='compare'),
    path('assistant/', assistant.assistant, name='assistant'),
    path('assistant/chat/', assistant.assistant_chat_partial, name='assistant_chat_partial'),
    path('profile/switch/', preferences.switch_profile, name='switch_profile'),
    path('profile/create/', preferences.create_profile, name='create_profile'),
    path('profile/delete/', preferences.delete_profile_view, name='delete_profile'),
    path('profile/export/', preferences.export_profile, name='export_profile'),
    path('profile/import/', preferences.import_profile, name='import_profile'),
    path('language/switch/', preferences.switch_language, name='switch_language'),

    # PWA Endpoints
    path('manifest.json', pwa.manifest_view, name='pwa_manifest'),
    path('sw.js', pwa.service_worker_view, name='service_worker'),
    path('offline/', pwa.offline_view, name='offline'),
]

