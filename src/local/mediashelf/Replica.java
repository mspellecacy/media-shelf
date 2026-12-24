package local.mediashelf;

import android.content.Context;
import android.database.Cursor;
import android.database.sqlite.SQLiteDatabase;
import android.util.Log;
import java.io.*;
import java.nio.file.Files;
import java.nio.file.StandardCopyOption;
import java.security.MessageDigest;
import java.util.*;
import jcifs.smb.SmbFile;
import jcifs.smb.SmbRandomAccessFile;
import org.json.JSONArray;
import org.json.JSONObject;

/** Immutable catalog and artwork components, activated by replacing the manifest last. */
final class Replica {
    private static final String[] PARTS = {"movies", "tv", "episodes", "catalog"};
    private static final String MANIFEST = "manifest.json";
    private final File root;
    private final File manifest;

    Replica(Context context) {
        root = new File(context.getNoBackupFilesDir(), "replica-" +
                UUID.nameUUIDFromBytes((Nas.HOST + "/" + Nas.SHARE).getBytes(java.nio.charset.StandardCharsets.UTF_8)));
        manifest = new File(root, MANIFEST);
    }

    private JSONObject current() throws Exception {
        if (!manifest.isFile()) return null;
        return new JSONObject(new String(Files.readAllBytes(manifest.toPath()), java.nio.charset.StandardCharsets.UTF_8));
    }

    private File component(JSONObject m, String key) throws Exception {
        String hash = m.getJSONObject(key).getString("sha256");
        if (!Arrays.asList(PARTS).contains(key) || !hash.matches("[a-f0-9]{64}")) throw new IOException("Invalid component");
        return new File(root, key + "-" + hash + (key.equals("catalog") ? ".sqlite" : ".pack"));
    }

    private static String digest(File f) throws Exception {
        MessageDigest md = MessageDigest.getInstance("SHA-256");
        try (InputStream in = new FileInputStream(f)) {
            byte[] buf = new byte[131072];
            for (int n; (n = in.read(buf)) > 0;) md.update(buf, 0, n);
        }
        StringBuilder hex = new StringBuilder();
        for (byte b : md.digest()) hex.append(String.format(Locale.ROOT, "%02x", b & 255));
        return hex.toString();
    }

    private void download(JSONObject m, JSONObject old, String key) throws Exception {
        JSONObject part = m.getJSONObject(key);
        long size = part.getLong("size");
        if (size < 0 || size > (8L << 30)) throw new IOException("Invalid component size");
        File dest = component(m, key);
        if (old != null && dest.equals(component(old, key)) && dest.isFile() && dest.length() == size) return;
        File tmp = new File(root, "download.tmp");
        try {
            if (old != null && !key.equals("catalog") && part.has("base")) {
                File base = component(old, key);
                if (base.isFile() && part.getString("base").equals(old.getJSONObject(key).getString("sha256"))
                        && digest(base).equals(part.getString("base")))
                    Files.copy(base.toPath(), tmp.toPath(), StandardCopyOption.REPLACE_EXISTING);
            }
            try (SmbFile file = Library.snapshotFile(dest.getName());
                 SmbRandomAccessFile in = new SmbRandomAccessFile(file, "r");
                 FileOutputStream out = new FileOutputStream(tmp, true)) {
                long offset = tmp.length();
                in.seek(offset);
                byte[] buf = new byte[131072];
                while (offset < size) {
                    int n = in.read(buf, 0, (int)Math.min(buf.length, size - offset));
                    if (n <= 0) throw new EOFException();
                    out.write(buf, 0, n);
                    offset += n;
                }
            }
            if (tmp.length() != size || !digest(tmp).equals(part.getString("sha256"))) throw new IOException("Bad " + key);
            Files.move(tmp.toPath(), dest.toPath(), StandardCopyOption.ATOMIC_MOVE);
        } finally { tmp.delete(); }
    }

    boolean installed() { return manifest.isFile(); }

    private void prune(JSONObject m, JSONObject old) throws Exception {
        Set<File> keep = new HashSet<>();
        for (String key : PARTS) {
            keep.add(component(m, key));
            if (old != null) keep.add(component(old, key));
        }
        File[] files = root.listFiles();
        if (files != null) for (File f : files)
            if (!keep.contains(f) && f.getName().matches("(movies|tv|episodes|catalog)-[a-f0-9]{64}[.](pack|sqlite)"))
                f.delete();
    }

    boolean sync() {
        synchronized (Replica.class) {
            try (SmbFile file = Library.snapshotFile(MANIFEST); InputStream in = file.getInputStream()) {
                byte[] bytes = Library.readAll(in);
                JSONObject m = new JSONObject(new String(bytes, java.nio.charset.StandardCharsets.UTF_8));
                if (m.getInt("format") != 1) throw new IOException("Unknown snapshot format");
                JSONObject old = current();
                root.mkdirs();
                Files.deleteIfExists(new File(root, "download.tmp").toPath());
                for (String key : PARTS) download(m, old, key);
                if (old != null && old.toString().equals(m.toString())) return false;
                File stage = new File(root, "manifest.tmp");
                Files.write(stage.toPath(), bytes);
                Files.move(stage.toPath(), manifest.toPath(), StandardCopyOption.ATOMIC_MOVE);
                prune(m, old);
                return true;
            } catch (Exception e) {
                Log.i(Thumbnails.TAG, "Snapshot unavailable: " + e);
                return false;
            }
        }
    }

    static final class Image {
        final File pack;
        final long start;
        final int length;
        Image(File pack, JSONArray ref) throws Exception {
            this.pack = pack;
            start = ref.getLong(2);
            length = ref.getInt(3);
        }
        byte[] read() throws IOException {
            try (RandomAccessFile f = new RandomAccessFile(pack, "r")) {
                if (start < 0 || length < 0 || length > 32 << 20 || start > f.length() - length)
                    throw new IOException("Invalid picture range");
                byte[] data = new byte[length];
                f.seek(start);
                f.readFully(data);
                return data;
            }
        }
    }

    List<Shelf.Item> read(String path, LocalCatalog local) {
        try {
            JSONObject m = current();
            if (m == null) return null;
            File catalog = component(m, "catalog");
            try (SQLiteDatabase db = SQLiteDatabase.openDatabase(catalog.getPath(), null, SQLiteDatabase.OPEN_READONLY);
                 Cursor cursor = db.rawQuery("SELECT items FROM folders WHERE path=?", new String[]{path})) {
                if (!cursor.moveToFirst()) return Collections.emptyList();
                JSONArray rows = new JSONArray(cursor.getString(0));
                Thumbnails.Dir dir = new Thumbnails.Dir(path, local, -m.getLong("version"));
                List<Shelf.Item> items = new ArrayList<>();
                Map<String,File> packs = new HashMap<>();
                for (int i = 0; i < rows.length(); i++) {
                    JSONArray row = rows.getJSONArray(i);
                    String name = row.getString(0);
                    for (int j = 5; j <= 6; j++) {
                        JSONArray ref = row.optJSONArray(j);
                        if (ref == null) continue;
                        String key = ref.getString(1);
                        if (!packs.containsKey(key)) packs.put(key, component(m, key));
                        String image = dir.cache + "/" + name + (j == 5 ? ".jpg" : ".poster.jpg");
                        dir.packed.put(image, new Image(packs.get(key), ref));
                    }
                    items.add(new Shelf.Item(dir, new JSONArray().put(name).put(row.getBoolean(1))
                        .put(row.getLong(3) * 1000L).put(row.getLong(2)).put(JSONObject.NULL)
                        .put(row.get(4)).put(!row.isNull(5)).put(!row.isNull(6))));
                }
                return items;
            }
        } catch (Exception e) { Log.w(Thumbnails.TAG, "Could not open replica", e); return null; }
    }
}
