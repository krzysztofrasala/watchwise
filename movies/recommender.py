"""Content-based & hybrid recommendation logic using dense embeddings and user profiles for Cinescope Django."""

from __future__ import annotations
from typing import Any
import numpy as np
from . import services, tmdb

TOP_N = 12
MIN_STARS_FOR_PROFILE = 3


def recommend_movie(movie_id: int, top_n: int = TOP_N) -> list[dict[str, Any]]:
    """Return top_n most similar movies for a specific movie_id, with match scores & reasons."""
    return services.get_recommendations(movie_id, top_n=top_n)


def recommend_for_user(
    user_ratings: dict[int, int],
    watchlist_ids: list[int],
    top_n: int = TOP_N,
    lang: str = "PL",
    watched_ids: list[int] = None,
) -> list[dict[str, Any]]:
    """Generate personalized recommendations (V_user) based on ratings, watchlist, and watched history."""
    movies_df, vectors, is_dense = services.load_dataset_with_vectors()
    if movies_df.empty or vectors is None:
        return []

    code = lang.upper().strip()

    # Precomputed map of movie_id to df row index (O(1))
    id_to_idx = services.get_movie_indices()

    user_vector = None
    seen_indices = set()
    user_top_genres: set[str] = set()

    # Exclude already watched movies
    if watched_ids:
        for mid in watched_ids:
            try:
                mid_int = int(mid)
                if mid_int in id_to_idx:
                    seen_indices.add(id_to_idx[mid_int])
            except (ValueError, TypeError):
                continue

    # 1. Process rated movies
    for mid, stars in user_ratings.items():
        mid = int(mid)
        if mid not in id_to_idx:
            continue

        idx = id_to_idx[mid]
        seen_indices.add(idx)

        # All ratings exclude the film, only positive/neutral ones inform taste.
        if stars < MIN_STARS_FOR_PROFILE:
            continue
        weight = float(stars) / 5.0
        row = movies_df.iloc[idx]
        genres = row.get("genres_list", [])
        if isinstance(genres, list):
            user_top_genres.update(genres)

        vec = vectors[idx]
        if is_dense:
            vec_norm = vec
        else:
            vec_norm = vec.toarray().ravel()
        user_vector = (weight * vec_norm) if user_vector is None else (user_vector + weight * vec_norm)

    # 2. Process watchlist items (weight 0.5)
    for mid in watchlist_ids:
        mid = int(mid)
        if mid not in id_to_idx or mid in user_ratings:
            continue
        idx = id_to_idx[mid]
        seen_indices.add(idx)

        weight = 0.5
        row = movies_df.iloc[idx]
        genres = row.get("genres_list", [])
        if isinstance(genres, list):
            user_top_genres.update(genres)

        vec = vectors[idx]
        if is_dense:
            vec_norm = vec
        else:
            vec_norm = vec.toarray().ravel()
        user_vector = (weight * vec_norm) if user_vector is None else (user_vector + weight * vec_norm)

    # 3. Process unrated watched items (weight 0.6) so watched history also informs taste vector
    if watched_ids:
        for mid in watched_ids:
            try:
                mid = int(mid)
            except (ValueError, TypeError):
                continue
            if mid not in id_to_idx or mid in user_ratings or mid in watchlist_ids:
                continue
            idx = id_to_idx[mid]
            seen_indices.add(idx)

            weight = 0.6
            row = movies_df.iloc[idx]
            genres = row.get("genres_list", [])
            if isinstance(genres, list):
                user_top_genres.update(genres)

            vec = vectors[idx]
            if is_dense:
                vec_norm = vec
            else:
                vec_norm = vec.toarray().ravel()
            user_vector = (weight * vec_norm) if user_vector is None else (user_vector + weight * vec_norm)

    if user_vector is None:
        return []

    # Normalize V_user
    u_norm = np.linalg.norm(user_vector)
    if u_norm > 0:
        user_vector /= u_norm

    # Since movie vectors are pre-normalized to unit L2 norm in load_dataset_with_vectors,
    # cosine similarity is simply the dot product:
    if is_dense:
        sim_scores = np.dot(vectors, user_vector)
    else:
        sim_scores = np.asarray(vectors.dot(user_vector)).ravel()

    # Exclude already seen/rated movies
    for idx in seen_indices:
        sim_scores[idx] = -1.0

    # Get top-N indices
    top_indices = np.argsort(-sim_scores)[:top_n]

    recommendations = []
    n_movies = len(movies_df)

    for i in top_indices:
        if i >= n_movies or sim_scores[i] <= 0:
            continue
        row_dict = movies_df.iloc[i].to_dict()
        match_pct = int(round(max(0.0, min(1.0, float(sim_scores[i]))) * 100))
        row_dict["match_score"] = match_pct

        cand_genres = set(row_dict.get("genres_list", []))
        shared = user_top_genres.intersection(cand_genres)
        
        if shared:
            genre_str = ', '.join(sorted(shared)[:2])
            if code == "EN":
                row_dict["match_reason"] = f"Matches your taste in {genre_str}"
            elif code == "DE":
                row_dict["match_reason"] = f"Passt zu deinem Geschmack: {genre_str}"
            elif code == "ES":
                row_dict["match_reason"] = f"Coincide con tu gusto en {genre_str}"
            elif code == "FR":
                row_dict["match_reason"] = f"Correspond à vos goûts en {genre_str}"
            elif code == "IT":
                row_dict["match_reason"] = f"Corrisponde ai tuoi gusti in {genre_str}"
            elif code == "UK":
                row_dict["match_reason"] = f"Збігається з вашим смаком: {genre_str}"
            else:
                row_dict["match_reason"] = f"Dopasowane do gatunków: {genre_str}"
        else:
            if code == "EN":
                row_dict["match_reason"] = "Matches your overall film profile"
            elif code == "DE":
                row_dict["match_reason"] = "Passend zu deinem Filmprofil"
            elif code == "ES":
                row_dict["match_reason"] = "Coincide con tu perfil de cine"
            elif code == "FR":
                row_dict["match_reason"] = "Correspond à votre profil cinéma"
            elif code == "IT":
                row_dict["match_reason"] = "In linea con il tuo profilo cinema"
            elif code == "UK":
                row_dict["match_reason"] = "Відповідає вашому кіно-профілю"
            else:
                row_dict["match_reason"] = "Zgodne z Twoim ogólnym gustem filmowym"

        recommendations.append(row_dict)

    return recommendations


def recommend_for_group(
    user1_ratings: dict[int, int],
    user1_watchlist: list[int],
    user2_ratings: dict[int, int],
    user2_watchlist: list[int],
    top_n: int = TOP_N,
    lang: str = "PL",
    user1_watched: list[int] = None,
    user2_watched: list[int] = None,
) -> list[dict[str, Any]]:
    """Compute joint recommendation matching tastes of two users/profiles."""
    code = lang.upper().strip()
    joint_watched = list(dict.fromkeys((user1_watched or []) + (user2_watched or [])))
    recs1 = recommend_for_user(user1_ratings, user1_watchlist, top_n=50, lang=lang, watched_ids=joint_watched or user1_watched)
    recs2 = recommend_for_user(user2_ratings, user2_watchlist, top_n=50, lang=lang, watched_ids=joint_watched or user2_watched)

    if not recs1 and not recs2:
        return []

    scores1 = {m["movie_id"]: m.get("match_score", 0) for m in recs1}
    scores2 = {m["movie_id"]: m.get("match_score", 0) for m in recs2}

    all_mids = set(scores1.keys()).union(scores2.keys())
    combined = []

    movies_dict = {m["movie_id"]: m for m in recs1 + recs2}

    for mid in all_mids:
        s1 = scores1.get(mid, 0)
        s2 = scores2.get(mid, 0)
        avg_score = (s1 + s2) / 2.0
        min_score = min(s1, s2)
        joint_score = int(round(0.7 * avg_score + 0.3 * min_score))

        movie = movies_dict.get(mid)
        if movie:
            m_copy = dict(movie)
            m_copy["match_score"] = joint_score
            if code == "EN":
                m_copy["match_reason"] = f"Matches both tastes ({joint_score}%)"
            elif code == "DE":
                m_copy["match_reason"] = f"Passt für beide ({joint_score}%)"
            elif code == "ES":
                m_copy["match_reason"] = f"Coincide para ambos ({joint_score}%)"
            elif code == "FR":
                m_copy["match_reason"] = f"Convient aux deux ({joint_score}%)"
            elif code == "IT":
                m_copy["match_reason"] = f"Perfetto per entrambi ({joint_score}%)"
            elif code == "UK":
                m_copy["match_reason"] = f"Підходить обом ({joint_score}%)"
            else:
                m_copy["match_reason"] = f"Dopasowanie dla 2 osób ({joint_score}%)"
            combined.append((joint_score, m_copy))

    combined.sort(key=lambda x: x[0], reverse=True)
    return [m for _, m in combined[:top_n]]


def get_harmony_score(g1: str, g2: str) -> int:
    if not g1 or not g2 or g1 == "All" or g2 == "All":
        return 85
    if g1 == g2:
        return 100
    g1_lower, g2_lower = g1.lower(), g2.lower()
    pair = {g1_lower, g2_lower}
    if pair in [{'action', 'science fiction'}, {'action', 'adventure'}, {'comedy', 'romance'}, {'thriller', 'mystery'}, {'horror', 'thriller'}, {'action', 'thriller'}]:
        return 90
    if pair in [{'horror', 'romance'}, {'documentary', 'action'}, {'animation', 'horror'}]:
        return 65
    return 78


def recommend_for_vibes(g1: str, g2: str, top_n: int = TOP_N, lang: str = "PL") -> list[dict[str, Any]]:
    code = lang.upper().strip()
    all_movies = services.get_all_movies()
    if not all_movies:
        return []

    items = []
    g1_valid = g1 and g1 != "All"
    g2_valid = g2 and g2 != "All"

    for row in all_movies:
        genres_raw = row.get("genres_list", [])
        genres = [str(g).lower() for g in genres_raw] if isinstance(genres_raw, (list, tuple)) else []
        if not genres:
            continue

        match1 = (g1.lower() in genres) if g1_valid else True
        match2 = (g2.lower() in genres) if g2_valid else True

        if not (match1 or match2):
            continue

        if match1 and match2:
            score = 92
            if code == "EN":
                reason = f"Compromise: combines {g1} & {g2}"
            elif code == "DE":
                reason = f"Kompromiss: kombiniert {g1} & {g2}"
            elif code == "ES":
                reason = f"Compromiso: combina {g1} y {g2}"
            elif code == "FR":
                reason = f"Compromis : combine {g1} et {g2}"
            elif code == "IT":
                reason = f"Compromesso: combina {g1} e {g2}"
            elif code == "UK":
                reason = f"Компроміс: поєднує {g1} та {g2}"
            else:
                reason = f"Kompromis: łączy {g1} & {g2}"
        elif match1:
            score = 82
            if code == "EN":
                reason = f"For Person 1 ({g1})"
            elif code == "DE":
                reason = f"Für Person 1 ({g1})"
            elif code == "ES":
                reason = f"Para Persona 1 ({g1})"
            elif code == "FR":
                reason = f"Pour Personne 1 ({g1})"
            elif code == "IT":
                reason = f"Per Persona 1 ({g1})"
            elif code == "UK":
                reason = f"Для особи 1 ({g1})"
            else:
                reason = f"Dla Osoby 1 ({g1})"
        else:
            score = 82
            if code == "EN":
                reason = f"For Person 2 ({g2})"
            elif code == "DE":
                reason = f"Für Person 2 ({g2})"
            elif code == "ES":
                reason = f"Para Persona 2 ({g2})"
            elif code == "FR":
                reason = f"Pour Personne 2 ({g2})"
            elif code == "IT":
                reason = f"Per Persona 2 ({g2})"
            elif code == "UK":
                reason = f"Для особи 2 ({g2})"
            else:
                reason = f"Dla Osoby 2 ({g2})"

        vote_avg = float(row.get("vote_average", 0.0) or 0.0)
        quality = float(row.get("weighted_rating") or vote_avg)
        final_score = int(round(score * 0.75 + (quality * 2.5)))

        items.append((final_score, {
            "movie_id": int(row["movie_id"]),
            "title": str(row["title"]),
            "year": int(row.get("year", 0)),
            "poster_path": row.get("poster_path"),
            "backdrop_path": row.get("backdrop_path"),
            "poster_url": tmdb.get_poster_url(row.get("poster_path")),
            "backdrop_url": tmdb.get_backdrop_url(row.get("backdrop_path")),
            "vote_average": round(vote_avg, 1),
            "overview": str(row.get("overview", "")),
            "match_score": min(99, final_score),
            "match_reason": reason,
        }))

    items.sort(key=lambda x: x[0], reverse=True)
    return [m for _, m in items[:top_n]]
