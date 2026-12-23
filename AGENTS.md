# CineScope Django

- Odpowiadaj po polsku. Zachowaj istniejące nazwy produktu w interfejsie, chyba że zadanie obejmuje zmianę marki.
- Sprawdź git status i powiązany kod. Zachowaj cudze zmiany. W ramach obowiązujących uprawnień samodzielnie wybieraj szczegóły implementacji, edytuj pliki, testuj, poprawiaj regresje i sprawdzaj wynik. Pytaj, gdy decyzja istotnie zmienia cel lub zakres.
- Używaj venv/bin/python. CI korzysta z Pythona 3.11. Dodawaj testy regresji w movies/tests.py. Przy zmianach rekomendacji porównaj jakość rankingu na tych samych przykładach.
- Uwaga na movies/apps.py. Nawet check może uruchomić migracje. Testuj w tymczasowej kopii bieżącego kodu z lokalnymi zmianami, bez .env, db.sqlite3, venv i node_modules. Użyj interpretera z oryginalnego venv, pustych DATABASE_URL, TMDB_API_KEY, GEMINI_API_KEY i GOOGLE_API_KEY. W kopii wykonaj manage.py collectstatic --no-input, manage.py check oraz manage.py test.
- Nie ujawniaj sekretów. Uzyskaj zgodę przed usuwaniem danych, migracją trwałej bazy, publikacją, push lub wdrożeniem, o ile użytkownik już tego nie zlecił.
- Na koniec podaj wynik, wykonane testy, ograniczenia i krótkie uzasadnienie istotnych decyzji.
