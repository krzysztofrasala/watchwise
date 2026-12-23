"""Content-based & hybrid recommendation logic using dense embeddings and user profiles for Cinescope Django."""

from __future__ import annotations
from typing import Any
import numpy as np
from . import services, tmdb

TOP_N = 12
MIN_STARS_FOR_PROFILE = 3

# Matchmaker blend of the two people's scores (weights sum to 1).
GROUP_WEIGHT_MEAN = 0.4
GROUP_WEIGHT_MIN = 0.2
GROUP_WEIGHT_MAX = 0.4


def recommend_movie(movie_id: int, top_n: int = TOP_N) -> list[dict[str, Any]]:
    """Return top_n most similar movies for a specific movie_id, with match scores & reasons."""
    return services.get_recommendations(movie_id, top_n=top_n)


def _int_ids(ids) -> list[int]:
    out = []
    for mid in ids or []:
        try:
            out.append(int(mid))
        except (ValueError, TypeError):
            continue
    return out


def _profile_scores(user_ratings, watchlist_ids, watched_ids):
    """Score the whole catalog for one profile.

    Returns (movies_df, sim_scores, seen_indices, top_genres). sim_scores is None
    when the profile has no positive signal or vectors are unavailable. Every
    rated (any stars), watchlisted and watched film lands in seen_indices.
    """
    movies_df, vectors, is_dense = services.load_dataset_with_vectors()
    if movies_df.empty or vectors is None:
        return movies_df, None, set(), set()

    id_to_idx = services.get_movie_indices()
    ratings: dict[int, float] = {}
    for mid, stars in (user_ratings or {}).items():
        try:
            ratings[int(mid)] = float(stars)
        except (ValueError, TypeError):
            continue
    watchlist = _int_ids(watchlist_ids)
    watched = _int_ids(watched_ids)

    seen_indices: set[int] = set()
    top_genres: set[str] = set()
    user_vector = None

    def add(mid: int, weight: float):
        nonlocal user_vector
        idx = id_to_idx[mid]
        genres = movies_df.iloc[idx].get("genres_list", [])
        if isinstance(genres, list):
            top_genres.update(genres)
        vec = vectors[idx] if is_dense else vectors[idx].toarray().ravel()
        user_vector = weight * vec if user_vector is None else user_vector + weight * vec

    for mid in watched:
        if mid in id_to_idx:
            seen_indices.add(id_to_idx[mid])

    # Ratings: all exclude the film, only positive/neutral ones inform taste (stars/5).
    for mid, stars in ratings.items():
        if mid not in id_to_idx:
            continue
        seen_indices.add(id_to_idx[mid])
        if stars >= MIN_STARS_FOR_PROFILE:
            add(mid, stars / 5.0)

    # Watchlist (0.5) and unrated watched history (0.6) also inform taste.
    watchlist_set = set(watchlist)
    for mid in watchlist:
        if mid in id_to_idx and mid not in ratings:
            seen_indices.add(id_to_idx[mid])
            add(mid, 0.5)
    for mid in watched:
        if mid in id_to_idx and mid not in ratings and mid not in watchlist_set:
            add(mid, 0.6)

    if user_vector is None:
        return movies_df, None, seen_indices, top_genres

    u_norm = np.linalg.norm(user_vector)
    if u_norm > 0:
        user_vector = user_vector / u_norm

    # Movie vectors are L2-normalized, so cosine similarity is a dot product.
    if is_dense:
        sim_scores = np.dot(vectors, user_vector)
    else:
        sim_scores = np.asarray(vectors.dot(user_vector)).ravel()
    return movies_df, np.asarray(sim_scores, dtype=np.float64), seen_indices, top_genres


def recommend_for_user(
    user_ratings: dict[int, int],
    watchlist_ids: list[int],
    top_n: int = TOP_N,
    lang: str = "PL",
    watched_ids: list[int] = None,
) -> list[dict[str, Any]]:
    """Generate personalized recommendations (V_user) based on ratings, watchlist, and watched history."""
    code = lang.upper().strip()
    movies_df, sim_scores, seen_indices, user_top_genres = _profile_scores(
        user_ratings, watchlist_ids, watched_ids
    )
    if sim_scores is None:
        return []

    sim_scores = sim_scores.copy()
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


def _joint_scores(s1, s2):
    """Blend two clipped score vectors: the mean rewards films good for both,
    the min keeps one person from being ignored, the max keeps each person's
    clear favourites (e.g. their franchise) in reach."""
    return (
        GROUP_WEIGHT_MEAN * (s1 + s2) / 2.0
        + GROUP_WEIGHT_MIN * np.minimum(s1, s2)
        + GROUP_WEIGHT_MAX * np.maximum(s1, s2)
    )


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
    """Joint recommendations for two profiles.

    Each person gets a taste vector built only from their own history. Films
    either of them rated, watchlisted or watched are excluded for both. Scores
    are combined over the full catalog before rounding and picking top_n,
    see _joint_scores.
    """
    code = lang.upper().strip()
    movies_df, s1, seen1, _ = _profile_scores(user1_ratings, user1_watchlist, user1_watched)
    _, s2, seen2, _ = _profile_scores(user2_ratings, user2_watchlist, user2_watched)
    if s1 is None and s2 is None:
        return []

    zeros = np.zeros(len(movies_df))
    s1 = zeros if s1 is None else np.clip(s1, 0.0, 1.0)
    s2 = zeros if s2 is None else np.clip(s2, 0.0, 1.0)
    joint = _joint_scores(s1, s2)
    for idx in seen1 | seen2:
        joint[idx] = -1.0

    reasons = {
        "EN": "Matches both tastes ({}%)",
        "DE": "Passt für beide ({}%)",
        "ES": "Coincide para ambos ({}%)",
        "FR": "Convient aux deux ({}%)",
        "IT": "Perfetto per entrambi ({}%)",
        "UK": "Підходить обом ({}%)",
    }
    reason_tpl = reasons.get(code, "Dopasowanie dla 2 osób ({}%)")

    results = []
    for i in np.argsort(-joint, kind="stable")[:top_n]:
        if joint[i] <= 0:
            continue
        row = movies_df.iloc[i].to_dict()
        score = int(round(float(joint[i]) * 100))
        row["match_score"] = score
        row["match_reason"] = reason_tpl.format(score)
        results.append(row)
    return results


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
