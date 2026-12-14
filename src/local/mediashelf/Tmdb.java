package local.mediashelf;

import java.io.*;
import java.net.*;
import java.nio.charset.StandardCharsets;
import java.util.Iterator;
import java.util.Locale;
import java.util.regex.*;
import org.json.*;

/** One-time TMDB lookups for top-level movies and shows. The key is compiled in from tmdb.key. */
final class Tmdb {
    private static final Pattern PAREN_YEAR = Pattern.compile("^(.*?)\\s*\\(((?:19|20)\\d\\d)\\)");
    private static final Pattern BARE_YEAR = Pattern.compile("^(.+)\\s+((?:19|20)\\d\\d)(?=\\s|$)");
    private static final Pattern JUNK = Pattern.compile(
        "(?i)\\s(s\\d\\d|season|complete|\\d{3,4}p|blu-?ray|brrip|bdrip|web-?dl|webrip|hdtv|dvdrip|tvrip|x26[45]|h\\.?26[45]|hevc)\\b.*$");

    static boolean enabled() { return !Secrets.TMDB.isEmpty(); }

    /** {title, year-or-null} from names like "Dark City (1998) [1080p]" or "Hannibal.S01-S03.COMPLETE.1080p". */
    static String[] parse(String name) {
        String s = name.replaceAll("\\[[^\\]]*\\]", " ");
        if (!s.contains(" ")) s = s.replace('.', ' ').replace('_', ' ');
        s = JUNK.matcher(" " + s).replaceFirst("").trim();
        String year = null;
        Matcher m = PAREN_YEAR.matcher(s);
        if (!(m.find() && !m.group(1).trim().isEmpty())) { m = BARE_YEAR.matcher(s); if (!m.find()) m = null; }
        if (m != null) { year = m.group(2); s = m.group(1); }
        s = s.replaceAll("[\\s.\\-_(]+$", "").replaceAll("\\s+", " ").trim();
        return new String[]{s, year};
    }

    /** Best match as {tmdb,type,title,year,overview,rating,poster,backdrop} plus details(), or null.
     *  Throws on network errors. */
    static JSONObject lookup(boolean tv, String name) throws Exception {
        String[] p = parse(name);
        JSONObject r = search(tv, p[0], p[1]);
        int dash = p[0].indexOf(" - ");  // "RiffTrax - 300 (2006)": the part after the dash, with its year
        if (r == null && dash > 0) r = search(tv, p[0].substring(dash + 3), p[1]);
        if (r == null && p[1] != null) r = search(tv, p[0], null);
        if (r != null) { JSONObject d = details(tv, r.getInt("tmdb")); for (Iterator<String> k = d.keys(); k.hasNext(); ) { String n = k.next(); r.put(n, d.get(n)); } }
        return r;
    }

    /** {genres:[names], runtime:minutes} for a movie; a show adds seasons, and runtime is per episode.
     *  Zero or [] where TMDB has nothing, so the entry isn't asked again. prefill.py does the same. */
    static JSONObject details(boolean tv, int id) throws Exception {
        JSONObject d = new JSONObject(new String(get("https://api.themoviedb.org/3/" + (tv ? "tv/" : "movie/") + id + "?language=en-US"), StandardCharsets.UTF_8));
        JSONArray genres = new JSONArray(), from = d.optJSONArray("genres");
        for (int i = 0; from != null && i < from.length(); i++) { String g = from.getJSONObject(i).optString("name"); if (!g.isEmpty()) genres.put(g); }
        JSONObject m = new JSONObject().put("genres", genres);
        if (tv) {
            JSONArray run = d.optJSONArray("episode_run_time");
            m.put("runtime", run != null && run.length() > 0 ? run.optInt(0) : 0).put("seasons", d.optInt("number_of_seasons"));
        } else m.put("runtime", d.optInt("runtime"));
        return m;
    }

    private static JSONObject search(boolean tv, String query, String year) throws Exception {
        if (query.isEmpty()) return null;
        String url = "https://api.themoviedb.org/3/search/" + (tv ? "tv" : "movie") + "?include_adult=false&query=" +
            URLEncoder.encode(query, "UTF-8") + (year == null ? "" : (tv ? "&first_air_date_year=" : "&year=") + year);
        JSONArray results = new JSONObject(new String(get(url), StandardCharsets.UTF_8)).optJSONArray("results");
        if (results == null || results.length() == 0) return null;
        // The year filter also matches re-releases (The Thing 1982 for "The Thing (2011)"). When the top result
        // was first released over a year from the asked year, take the first result with the same title released
        // within a year of it, if any. Festival-year names (The Witch 2015, listed 2016) keep the top result.
        // prefill.py does the same.
        JSONObject hit = results.getJSONObject(0), m = new JSONObject();
        if (year != null && off(hit, tv, year) > 1) {
            String want = query.toLowerCase(Locale.ROOT).replaceAll("[^a-z0-9]", "");
            for (int i = 0; i < results.length(); i++) {
                JSONObject r = results.getJSONObject(i);
                if (str(r, tv ? "name" : "title").toLowerCase(Locale.ROOT).replaceAll("[^a-z0-9]", "").equals(want)
                    && off(r, tv, year) <= 1) { hit = r; break; }
            }
        }
        String date = str(hit, tv ? "first_air_date" : "release_date");
        m.put("tmdb", hit.getInt("id")).put("type", tv ? "tv" : "movie").put("title", str(hit, tv ? "name" : "title"))
         .put("year", date.length() >= 4 ? date.substring(0, 4) : "").put("overview", str(hit, "overview"))
         .put("rating", hit.optDouble("vote_average", 0)).put("poster", str(hit, "poster_path"))
         .put("backdrop", str(hit, "backdrop_path"));
        return m;
    }

    static byte[] image(String size, String path) throws Exception { return get("https://image.tmdb.org/t/p/" + size + path); }

    private static String str(JSONObject o, String k) { return o.isNull(k) ? "" : o.optString(k); }

    /** Years between a result's first release and the asked year (large when it has no date). */
    private static int off(JSONObject r, boolean tv, String year) {
        String d = str(r, tv ? "first_air_date" : "release_date");
        try { return Math.abs(Integer.parseInt(d.substring(0, 4)) - Integer.parseInt(year)); } catch (Exception e) { return 9999; }
    }

    private static byte[] get(String url) throws Exception {
        boolean api = url.startsWith("https://api."), bearer = Secrets.TMDB.startsWith("eyJ");
        if (api && !bearer) url += "&api_key=" + Secrets.TMDB;
        HttpURLConnection c = (HttpURLConnection) new URL(url).openConnection();
        c.setConnectTimeout(8000); c.setReadTimeout(15000);
        if (api && bearer) c.setRequestProperty("Authorization", "Bearer " + Secrets.TMDB);
        try {
            if (c.getResponseCode() != 200) throw new IOException("TMDB HTTP " + c.getResponseCode());
            try (InputStream in = c.getInputStream()) { return Library.readAll(in); }
        } finally { c.disconnect(); }
    }
}
