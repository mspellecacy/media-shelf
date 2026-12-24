package local.mediashelf;

import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.media.MediaMetadataRetriever;
import android.os.Handler;
import android.os.Looper;
import android.util.Log;
import android.util.LruCache;
import android.widget.ImageView;
import java.io.ByteArrayOutputStream;
import java.nio.charset.StandardCharsets;
import java.util.*;
import java.util.concurrent.*;
import jcifs.smb.SmbFile;
import org.json.JSONObject;

/**
 * Previews are generated once and saved on the share under the library's .mediashelf mirror
 * tree: NAME.jpg (16:9 row image), NAME.poster.jpg (TMDB poster) and index.json (metadata
 * and "nothumb" markers). One worker handles one visible row at a time, newest request first.
 */
final class Thumbnails {
    static final String TAG = "MediaShelf";
    private static final int W = 480, H = 270;
    private static final String[] EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"};
    private static final LruCache<String, Bitmap> memory = new LruCache<String, Bitmap>(32 * 1024 * 1024) {
        protected int sizeOf(String key, Bitmap value) { return value.getAllocationByteCount(); }
    };
    static volatile boolean readOnly;
    private final Context context;
    private final Runnable changed;
    private final Handler main = new Handler(Looper.getMainLooper());
    // Cheap work (saved previews, TMDB) never waits behind a video still, which can take minutes
    // over slow Wi-Fi. Both queues run newest-first so the rows on screen are served first.
    // Four readers hide Wi-Fi latency (each saved preview is several SMB round trips); one generator.
    private final ThreadPoolExecutor worker = lifo(4), generator = lifo(1);
    private static ThreadPoolExecutor lifo(int threads) {
        return new ThreadPoolExecutor(threads, threads, 0, TimeUnit.SECONDS,
            new LinkedBlockingDeque<Runnable>() { public boolean offer(Runnable r) { return offerFirst(r); } });
    }

    /** The cache listing and index for one folder, read once when the folder opens. */
    static final class Dir {
        final String path, cache;
        final boolean root;
        final Set<String> files = Collections.synchronizedSet(new HashSet<>());
        private final JSONObject index;
        final Map<String,Replica.Image> packed = new HashMap<>();
        final LocalCatalog local;
        final long stamp;
        final boolean snapshot;
        Dir(String path, LocalCatalog local, long stamp) {
            this.local = local; this.stamp = stamp; snapshot = true;
            this.path = path; cache = Library.cacheDir(path); root = path.indexOf('/') < 0;
            index = new JSONObject();
        }
        void restore(String name, JSONObject meta, boolean preview, boolean poster) throws Exception {
            if (meta != null) index.put(name, meta);
            if (preview) files.add(name + ".jpg");
            if (poster) files.add(name + ".poster.jpg");
        }
        Dir(String path, LocalCatalog local) {
            this.local = local; stamp = System.currentTimeMillis(); snapshot = false;
            this.path = path; cache = Library.cacheDir(path); root = path.indexOf('/') < 0;
            JSONObject idx = new JSONObject();
            try (SmbFile d = Library.open(cache, true)) { for (String n : d.list()) files.add(n); }
            catch (Exception ignored) { /* Nothing cached yet. */ }
            if (files.contains("index.json")) {
                try { idx = new JSONObject(new String(Library.read(cache + "/index.json"), StandardCharsets.UTF_8)); }
                catch (Exception e) { Log.w(TAG, "Unreadable " + cache + "/index.json", e); }
            }
            index = idx;
        }
        synchronized JSONObject get(String name) { return index.optJSONObject(name); }
        JSONObject copy(String name) throws Exception { JSONObject e = get(name); return e == null ? new JSONObject() : new JSONObject(e.toString()); }
        synchronized void put(String name, JSONObject entry) throws Exception {
            if (snapshot) throw new IllegalStateException("Read-only snapshot");
            local.invalidate(this);
            index.put(name, entry);  // Saved under the lock so concurrent updates land in order.
            save(cache + "/index.json", index.toString(1).getBytes(StandardCharsets.UTF_8));
        }
    }

    Thumbnails(Context context, Runnable changed) { this.context = context.getApplicationContext(); this.changed = changed; }

    static void save(String path, byte[] data) {
        if (readOnly) return;
        try { Library.write(path, data); }
        catch (Exception e) { readOnly = true; Log.w(TAG, "Can't save " + path + "; previews won't be kept", e); }
    }

    static void indexImage(Map<String,String> files, String name) {
        String lower = name.toLowerCase(Locale.ROOT);
        for (String ext : EXTENSIONS) if (lower.endsWith(ext)) { files.put(lower, name); return; }
    }

    static String matchingImage(Map<String,String> images, String... stems) {
        for (String stem : stems) {
            String lower = stem.toLowerCase(Locale.ROOT);
            for (String ext : EXTENSIONS) { String match = images.get(lower + ext); if (match != null) return match; }
        }
        return null;
    }

    static String stem(String name) { int dot = name.lastIndexOf('.'); return dot > 0 ? name.substring(0, dot) : name; }

    void cancelAll() { worker.getQueue().clear(); generator.getQueue().clear(); }

    void unbind(ImageView view) {
        Object previous = view.getTag();
        if (previous instanceof Runnable) { worker.remove((Runnable)previous); generator.remove((Runnable)previous); }
        view.setTag(null);
    }

    /** Rows show the 16:9 preview; the detail pane asks for the poster when one is saved. */
    void bind(ImageView view, Shelf.Item item, boolean poster) {
        boolean usePoster = poster && item.dir.files.contains(item.name + ".poster.jpg");
        String key = item.dir.stamp + ":" + item.path + (usePoster ? "#poster" : "");
        Object tag = view.getTag();
        if (key.equals(tag instanceof Request ? ((Request)tag).key : tag)) {
            Bitmap ready = memory.get(key);  // Another view's request may have finished it already.
            if (ready != null) show(view, ready);
            return;
        }
        unbind(view);
        Bitmap cached = memory.get(key);
        if (cached != null) { show(view, cached); view.setTag(key); return; }
        view.setScaleType(ImageView.ScaleType.CENTER);
        view.setImageResource(item.folder ? android.R.drawable.ic_menu_agenda : android.R.drawable.ic_media_play);
        JSONObject entry = item.dir.get(item.name);
        boolean none = entry != null && entry.optBoolean("nothumb") && !usePoster && !item.dir.files.contains(item.name + ".jpg")
                && !(item.dir.root && Tmdb.enabled() && !entry.has("tmdb"));
        if (none || worker.isShutdown()) { view.setTag(key); return; }
        Request request = new Request(view, item, usePoster, key);
        view.setTag(request);
        worker.execute(request);
    }

    private static void show(ImageView view, Bitmap bitmap) {
        view.setScaleType(ImageView.ScaleType.FIT_CENTER);
        view.setImageBitmap(bitmap);
    }

    private final class Request implements Runnable {
        final ImageView view; final Shelf.Item item; final boolean poster; final String key;
        boolean slow;
        Request(ImageView view, Shelf.Item item, boolean poster, String key) {
            this.view = view; this.item = item; this.poster = poster; this.key = key;
        }
        public void run() {
            Bitmap bitmap = null;
            boolean enriched = false;
            long started = System.currentTimeMillis();
            try {
                bitmap = memory.get(key);  // The row and the detail pane often ask for the same image.
                if (bitmap == null) {
                    if (poster) bitmap = decode(item.dir.local.picture(item.dir, item.dir.cache + "/" + item.name + ".poster.jpg"), W, W * 3 / 2);
                    else if (item.dir.snapshot) {
                        Dir d = item.dir;
                        String path = d.files.contains(item.name + ".jpg") ? d.cache + "/" + item.name + ".jpg" : item.cover;
                        if (path != null) bitmap = decode(d.local.picture(d, path), W, H);
                    }
                    else if (slow) bitmap = generate(item);
                    else {
                        enriched = enrich(item);
                        bitmap = memory.get(key);
                        if (bitmap == null) bitmap = saved(item);
                        JSONObject entry = item.dir.get(item.name);
                        if (bitmap == null && !generator.isShutdown() && (entry == null || !entry.optBoolean("nothumb"))) {
                            slow = true; generator.execute(this);
                            if (enriched) main.post(changed);
                            return;
                        }
                    }
                    if (bitmap != null) memory.put(key, bitmap);
                }
            } catch (Throwable e) { Log.w(TAG, "No preview for " + item.path, e); }
            Log.i(TAG, "Preview " + (bitmap != null ? "ok " : "none ") + item.path + " in " + (System.currentTimeMillis() - started) + " ms");
            final Bitmap result = bitmap;
            final boolean refresh = enriched;
            main.post(() -> {
                if (worker.isShutdown()) return;
                if (view.getTag() == this && result != null) show(view, result);
                if (refresh) changed.run();
            });
        }
    }

    /** One-time TMDB lookup for a top-level movie or show; saves metadata and poster. */
    private boolean enrich(Shelf.Item item) throws Exception {
        Dir d = item.dir;
        JSONObject old = d.get(item.name);
        if (!d.root || !Tmdb.enabled() || (old != null && old.has("tmdb"))) return false;
        JSONObject match = Tmdb.lookup(d.path.equals("tv"), item.folder ? item.name : stem(item.name));
        JSONObject e = d.copy(item.name);
        if (match == null) { e.put("tmdb", 0); d.put(item.name, e); return false; }
        for (Iterator<String> k = match.keys(); k.hasNext(); ) { String n = k.next(); e.put(n, match.get(n)); }
        String poster = match.optString("poster");
        if (!poster.isEmpty()) {
            try {
                save(d.cache + "/" + item.name + ".poster.jpg", Tmdb.image("w342", poster));
                if (!readOnly) d.files.add(item.name + ".poster.jpg");
            } catch (Exception x) { Log.w(TAG, "TMDB poster for " + item.path, x); }
        }
        String backdrop = match.optString("backdrop");
        if (!backdrop.isEmpty() && item.cover == null) {
            try {
                Bitmap b = decode(Tmdb.image("w780", backdrop), W, H);
                if (b != null) memory.put(d.stamp + ":" + item.path, keep(item, b));
            } catch (Exception x) { Log.w(TAG, "TMDB backdrop for " + item.path, x); }
        }
        d.put(item.name, e);
        return true;
    }

    /** Saved preview or sibling artwork (saved once found); null means generate() on the slow queue. */
    private Bitmap saved(Shelf.Item item) throws Exception {
        Dir d = item.dir;
        if (d.files.contains(item.name + ".jpg")) {
            Bitmap saved = decode(d.local.picture(d, d.cache + "/" + item.name + ".jpg"), W, H);
            if (saved != null) return saved;
        }
        Bitmap b = item.cover != null ? cover(item.cover) : null;
        return b == null ? null : keep(item, b);
    }

    /** Folder artwork or a video still. prefill.py does the same from a wired machine. */
    private Bitmap generate(Shelf.Item item) throws Exception {
        Dir d = item.dir;
        Bitmap b = item.folder ? folder(item.path, 1) : frame(item.path);
        if (b == null) { JSONObject n = d.copy(item.name); n.put("nothumb", true); d.put(item.name, n); return null; }
        return keep(item, b);
    }

    private Bitmap keep(Shelf.Item item, Bitmap b) {
        Dir d = item.dir;
        String file = d.cache + "/" + item.name + ".jpg";
        if (b.getWidth() > W) b = Bitmap.createScaledBitmap(b, W, Math.max(1, b.getHeight() * W / b.getWidth()), true);
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        b.compress(Bitmap.CompressFormat.JPEG, 82, out);
        d.local.invalidate(d);
        save(file, out.toByteArray());
        if (!readOnly) d.files.add(item.name + ".jpg");
        return b;
    }

    private Bitmap folder(String path, int remainingLevels) throws Exception {
        String[] names;
        try (SmbFile dir = Library.open(path, true)) { names = dir.list(); }
        Arrays.sort(names, String.CASE_INSENSITIVE_ORDER);
        Map<String,String> images = new HashMap<>();
        String video = null, child = null;
        for (String name : names) {
            if (name.startsWith(".")) continue;
            if (name.endsWith("/")) { if (child == null) child = name.substring(0, name.length() - 1); }
            else if (Library.video(name)) { if (video == null) video = name; }
            else indexImage(images, name);
        }
        String title = path.substring(path.lastIndexOf('/') + 1);
        String art = matchingImage(images, "poster", "folder", "cover", title, title + "-poster", "fanart");
        if (art == null && video != null) { String base = stem(video); art = matchingImage(images, base + "-thumb", base + "-poster", base); }
        if (art != null) { Bitmap image = cover(path + "/" + art); if (image != null) return image; }
        if (video != null) return frame(path + "/" + video);
        return child != null && remainingLevels > 0 ? folder(path + "/" + child, remainingLevels - 1) : null;
    }

    private Bitmap cover(String path) {
        try { return decode(Library.read(path), W, H); } catch (Exception unreadable) { return null; }
    }

    private static Bitmap decode(byte[] data, int width, int height) {
        BitmapFactory.Options o = new BitmapFactory.Options();
        o.inJustDecodeBounds = true;
        BitmapFactory.decodeByteArray(data, 0, data.length, o);
        if (o.outWidth <= 0 || o.outHeight <= 0) return null;
        o.inJustDecodeBounds = false;
        o.inSampleSize = 1;
        while (o.outWidth / o.inSampleSize > width * 2 || o.outHeight / o.inSampleSize > height * 2) o.inSampleSize *= 2;
        return BitmapFactory.decodeByteArray(data, 0, data.length, o);
    }

    private Bitmap frame(String path) throws Exception {
        Log.i(TAG, "Frame from " + path);
        MediaMetadataRetriever media = new MediaMetadataRetriever();
        try {
            media.setDataSource(context, Library.uri(path));
            // Seek past opening logos. A proportion also works for short episodes and clips.
            String duration = media.extractMetadata(MediaMetadataRetriever.METADATA_KEY_DURATION);
            long timeUs = -1;
            if (duration != null) {
                try { timeUs = Math.min(300000L, Long.parseLong(duration) / 8) * 1000; } catch (NumberFormatException ignored) {}
            }
            Bitmap result = media.getScaledFrameAtTime(timeUs, MediaMetadataRetriever.OPTION_CLOSEST_SYNC, W, H);
            if (result == null && timeUs >= 0)
                result = media.getScaledFrameAtTime(-1, MediaMetadataRetriever.OPTION_CLOSEST_SYNC, W, H);
            return result;
        } finally { media.release(); }
    }

    void close() { worker.shutdownNow(); generator.shutdownNow(); }
}
