package local.mediashelf;

import android.content.Context;
import android.database.Cursor;
import android.database.sqlite.SQLiteDatabase;
import android.database.sqlite.SQLiteOpenHelper;
import android.util.Log;
import java.util.*;
import org.json.JSONArray;
import org.json.JSONObject;

/** Disposable per-device snapshots. Only a live listing may update the shared index. */
final class LocalCatalog extends SQLiteOpenHelper {
    private static LocalCatalog instance;
    static synchronized LocalCatalog get(Context context) {
        if (instance == null) instance = new LocalCatalog(context.getApplicationContext());
        return instance;
    }

    private LocalCatalog(Context context) { super(context, "catalog.db", null, 1); }
    public void onCreate(SQLiteDatabase db) {
        db.execSQL("CREATE TABLE folders (source TEXT PRIMARY KEY, stamp INTEGER, items TEXT)");
        db.execSQL("CREATE TABLE pictures (source TEXT, stamp INTEGER, path TEXT, data BLOB, PRIMARY KEY(source,stamp,path))");
    }
    public void onUpgrade(SQLiteDatabase db, int oldVersion, int newVersion) {
        db.execSQL("DROP TABLE folders");
        db.execSQL("DROP TABLE pictures");
        onCreate(db);
    }

    private String source(String folder) { return Nas.HOST + "/" + Nas.SHARE + "/" + folder; }

    List<Shelf.Item> read(String folder) {
        try (Cursor c = getReadableDatabase().rawQuery("SELECT stamp,items FROM folders WHERE source=?",
                new String[]{source(folder)})) {
            if (!c.moveToFirst()) return null;
            long stamp = c.getLong(0), age = System.currentTimeMillis() - stamp;
            if (age < 0 || age >= 86400000L) return null;
            Thumbnails.Dir dir = new Thumbnails.Dir(folder, this, stamp);
            JSONArray rows = new JSONArray(c.getString(1));
            List<Shelf.Item> items = new ArrayList<>();
            for (int i = 0; i < rows.length(); i++) items.add(new Shelf.Item(dir, rows.getJSONArray(i)));
            return items;
        } catch (Exception e) { Log.w(Thumbnails.TAG, "Catalog miss", e); return null; }
    }

    void store(Thumbnails.Dir dir, List<Shelf.Item> items) {
        try {
            JSONArray rows = new JSONArray();
            for (Shelf.Item item : items) {
                rows.put(new JSONArray().put(item.name).put(item.folder).put(item.date).put(item.size)
                    .put(item.cover).put(dir.get(item.name)).put(dir.files.contains(item.name + ".jpg"))
                    .put(dir.files.contains(item.name + ".poster.jpg")));
            }
            SQLiteDatabase db = getWritableDatabase();
            String key = source(dir.path);
            db.execSQL("INSERT OR REPLACE INTO folders VALUES (?,?,?)", new Object[]{key, dir.stamp, rows.toString()});
            db.execSQL("DELETE FROM pictures WHERE source=? AND stamp<>?", new Object[]{key, dir.stamp});
        } catch (Exception e) { Log.w(Thumbnails.TAG, "Catalog save failed", e); }
    }

    void invalidate(Thumbnails.Dir dir) {
        try {
            getWritableDatabase().execSQL("DELETE FROM folders WHERE source=? AND stamp=?",
                new Object[]{source(dir.path), dir.stamp});
        } catch (RuntimeException e) { Log.w(Thumbnails.TAG, "Catalog invalidation failed", e); }
    }

    byte[] picture(Thumbnails.Dir dir, String path) throws Exception {
        Replica.Image image = dir.packed.get(path);
        if (image != null) return image.read();
        String key = source(dir.path);
        try (Cursor c = getReadableDatabase().rawQuery("SELECT data FROM pictures WHERE source=? AND stamp=? AND path=?",
                new String[]{key, Long.toString(dir.stamp), path})) {
            if (c.moveToFirst()) return c.getBlob(0);
        } catch (RuntimeException e) { Log.w(Thumbnails.TAG, "Picture miss", e); }
        byte[] data = Library.read(path);
        if (data.length > 0 && data.length <= 1024 * 1024) {
            try {
                SQLiteDatabase db = getWritableDatabase();
                db.execSQL("INSERT OR REPLACE INTO pictures VALUES (?,?,?,?)", new Object[]{key, dir.stamp, path, data});
                if (android.database.DatabaseUtils.longForQuery(db, "SELECT sum(length(data)) FROM pictures", null) > 128L << 20)
                    db.execSQL("DELETE FROM pictures WHERE rowid IN (SELECT rowid FROM pictures ORDER BY rowid LIMIT 64)");
            } catch (RuntimeException e) { Log.w(Thumbnails.TAG, "Picture save failed", e); }
        }
        return data;
    }
}
