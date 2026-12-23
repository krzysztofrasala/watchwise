from django.apps import AppConfig

class MoviesConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'movies'

    def ready(self):
        from .prewarm import should_prewarm, start_in_background

        if should_prewarm():
            start_in_background()
